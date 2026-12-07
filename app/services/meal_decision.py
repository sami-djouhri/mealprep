"""Deterministic meal-decision engine with explainability.

Uses LagerAdapter for ingredient availability and expiry checks.
"""

from __future__ import annotations

import logging
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.config import settings
from app.models import GoalPhase, MealSlot, Recipe, RecipeHidden, RecipeIngredient, UserProfile
from app.schemas import DayNutritionContext, DecisionResult, GoalMatchInfo, ScoreBreakdown
from app.services import haushalt, saison, vorliebe
from app.services.lager_adapter import LagerAdapter

log = logging.getLogger(__name__)


MAHLZEIT_TAGS = {"fruehstueck", "mittagessen", "abendessen", "snack"}


def slot_passung(recipe: Recipe, slot_type: str | None) -> float:
    """1.0 passt, 0.0 passt nicht (nach den Regeln oben)."""
    tags = set(recipe.tags or [])
    if slot_type == "breakfast":
        return 1.0 if "fruehstueck" in tags else 0.0
    if slot_type in ("lunch", "dinner", "packed_lunch"):
        if not tags & MAHLZEIT_TAGS:
            return 1.0
        return 1.0 if tags & {"mittagessen", "abendessen"} else 0.0
    return 1.0


def passend_zum_slot(recipes: list[Recipe], slot_type: str | None) -> list[Recipe]:
    passend = [r for r in recipes if slot_passung(r, slot_type) >= 1.0]
    return passend or recipes


#: Vorsprung eines Probiergerichts im Gesamtwert (Gewichte summieren zu 1).
PROBIER_BONUS = 0.25
#: Zutaten-Kategorien, die beim Vorratscheck als vorhanden gelten.
GRUNDVORRAT = {"Gewürz", "Fett"}


class MealDecisionEngine:
    def __init__(
        self,
        db: Session,
        lager: LagerAdapter | None = None,
        ingredient_reservations: dict[tuple[int, str], float] | None = None,
        excluded_ingredient_ids: set[int] | None = None,
        fehlende_geraete: set[str] | None = None,
    ):
        self.db = db
        self.lager = lager or LagerAdapter()
        # Availability cache: (product_id, unit) -> qty
        self._availability_cache: dict[tuple[int, str], float] = {}
        # Expiring product IDs (loaded once per decision round)
        self._expiring_product_ids: set[int] | None = None
        # Cross-day ingredient reservations from already-planned slots
        self._ingredient_reservations: dict[tuple[int, str], float] = (
            ingredient_reservations or {}
        )
        # Excluded ingredient IDs from user profile
        self._excluded_ingredient_ids: set[int] = excluded_ingredient_ids or set()
        # Kuechen-Filter. None heisst: aus dem Profil lesen. So wirkt er an
        # jeder Stelle, die eine Engine baut, ohne dass jede ihn durchreicht.
        self._fehlende_geraete = fehlende_geraete
        self._kuechen_stand = None
        # Vorliebe je Rezept aus Duell und Rueckmeldungen, einmal je Engine.
        self._vorliebe: dict[int, float] | None = None
        # Probierliste („kenn ich nicht"), einmal je Engine.
        self._probier: set[int] | None = None

    def decide_best_for_slot(
        self,
        slot: MealSlot,
        phase: GoalPhase | None,
        exclude_recipe_ids: set[int] | None = None,
        day_context: DayNutritionContext | None = None,
        einkaufen: bool = False,
    ) -> DecisionResult | None:
        """``einkaufen``: gibt der Vorrat nichts her, ein Gericht waehlen, fuer
        das eingekauft wird (sieben Tage Essen im Haus, ``einkauf_wahl``)."""
        recipes = self._load_candidates()
        if not recipes:
            return None

        max_cook = settings.DEFAULT_MAX_COOK_TIME_MIN
        slot_constraints = slot.constraints or {}
        if "max_cook_time" in slot_constraints:
            max_cook = slot_constraints["max_cook_time"]

        # 0) Filter: passt zur Mahlzeit (Fruehstueck zum Fruehstueck)
        recipes = passend_zum_slot(recipes, slot.slot_type)

        # 1) Filter: cook time
        candidates = [r for r in recipes if r.cook_time_min <= max_cook]
        if not candidates:
            candidates = recipes  # fallback: ignore cook time filter

        # 1b) Exclude already-selected recipes (dedup within a day)
        if exclude_recipe_ids:
            deduped = [r for r in candidates if r.id not in exclude_recipe_ids]
            if deduped:
                candidates = deduped

        # 2) Filter: must-have ingredients available (via Lager), fuer so
        # viele Personen, wie an diesem Slot essen (app/services/haushalt.py)
        faktor = haushalt.faktor(slot)
        feasible = []
        for r in candidates:
            if self._has_required_ingredients(r, faktor):
                feasible.append(r)
        if not feasible:
            if self.lager.schnappschuss_laden():
                if einkaufen:
                    return self.einkauf_wahl(slot, phase, candidates, day_context)
                return None
            feasible = candidates

        probier = self._probierliste()
        probier_offen = bool(probier) and self._probier_rest(slot, probier) > 0

        # 3) Score
        weights = self._gewichte(phase)

        scored: list[tuple[Recipe, ScoreBreakdown]] = [
            (r, self._bewertung(r, slot, weights, max_cook, day_context,
                                probier_offen and r.id in probier))
            for r in feasible
        ]

        scored.sort(key=lambda x: x[1].total, reverse=True)

        best, best_bd = scored[0]
        alternatives = [r.id for r, _ in scored[1:3]]
        explanation = self._build_explanation(best, best_bd, weights, day_context)
        breakdown = {str(r.id): bd for r, bd in scored}

        return DecisionResult(
            selected_recipe_id=best.id,
            selected_recipe_name=best.name,
            alternatives=alternatives,
            explanation=explanation,
            score_breakdown=breakdown,
        )

    def fehlanteil(self, recipe: Recipe, faktor: int = 1) -> float:
        """Anteil der Pflichtzutaten (ohne Grundvorrat), die der Vorrat nicht deckt."""
        pflicht = [ri for ri in recipe.ingredients if not ri.optional_bool and ri.ingredient
                   and (ri.ingredient.category or "") not in GRUNDVORRAT]
        if not pflicht:
            return 0.0
        fehlt = sum(
            1 for ri in pflicht
            if not ri.ingredient.lager_product_id
            or self._get_available_cached(ri.ingredient.lager_product_id, ri.unit,
                                          ri.ingredient.stueck_g) < ri.amount * faktor - 0.001
        )
        return fehlt / len(pflicht)

    def einkauf_erlaubt(self, recipe: Recipe, slot: MealSlot) -> bool:
        """Darf der Planer dieses Gericht fuer ``slot`` einkaufen lassen?

        Nicht, wenn ihm eine Zutat fehlt, die am Essenstag ausser Saison ist
        (E19), und nicht, wenn es ausgeblendet, ausgeschlossen oder in dieser
        Kueche nicht machbar ist (``_load_candidates``)."""
        if recipe.id not in {r.id for r in self._load_candidates()}:
            return False
        faktor = haushalt.faktor(slot)
        return not any(m["ausser_saison"]
                       for m in self._get_missing_ingredients(recipe, faktor, slot.date))

    def einkauf_wahl(self, slot: MealSlot, phase: GoalPhase | None, candidates: list[Recipe],
                     day_context: DayNutritionContext | None = None) -> DecisionResult | None:
        """Das beste Gericht, fuer das eingekauft wird (Owner 2026-12-04, E5).

        Bewertet wie jede Wahl, abzueglich ``EINKAUF_STRAFE`` mal dem Anteil
        fehlender Zutaten: was der Vorrat zum Teil deckt, gewinnt, und bald
        Ablaufendes zieht ueber die MHD-Wertung mit. Gerichte mit fehlender
        Zutat ausser Saison waehlt die Auffuellung nie (E19).
        """
        faktor = haushalt.faktor(slot)
        erlaubt = [r for r in candidates
                   if not any(m["ausser_saison"]
                              for m in self._get_missing_ingredients(r, faktor, slot.date))]
        if not erlaubt:
            return None
        weights = self._gewichte(phase)
        max_cook = (slot.constraints or {}).get("max_cook_time", settings.DEFAULT_MAX_COOK_TIME_MIN)
        bewertet = []
        for r in erlaubt:
            bd = self._bewertung(r, slot, weights, max_cook, day_context, False)
            bd.total = round(bd.total - settings.EINKAUF_STRAFE * self.fehlanteil(r, faktor), 4)
            bewertet.append((r, bd))
        bewertet.sort(key=lambda x: (-x[1].total, x[0].id))
        best, best_bd = bewertet[0]
        return DecisionResult(
            selected_recipe_id=best.id,
            selected_recipe_name=best.name,
            alternatives=[r.id for r, _ in bewertet[1:3]],
            explanation=["Wird eingekauft: der Vorrat gibt für diese Mahlzeit nichts her."],
            score_breakdown={str(r.id): bd for r, bd in bewertet},
        )

    def _bewertung(self, r: Recipe, slot: MealSlot, weights: dict[str, float], max_cook: int,
                   day_context: DayNutritionContext | None, probier: bool) -> ScoreBreakdown:
        """Der Gesamtwert eines Rezepts fuer einen Slot, wie ihn die Wahl benutzt."""
        macro = self._macro_gap_score(r, day_context)
        expiry = self._expiry_utilization_score(r)
        effort = self._effort_score(r, max_cook)
        slot_c = slot_passung(r, slot.slot_type)
        var = self._variety_score(r, day_context)
        pref = self._vorliebe_score(r)
        total = (weights["w_macro"] * macro + weights["w_mhd"] * expiry + weights["w_eff"] * effort
                 + weights["w_slot"] * slot_c + weights["w_variety"] * var + weights["w_pref"] * pref)
        if probier:
            total += PROBIER_BONUS
        return ScoreBreakdown(
            macro_fit=round(macro, 4), expiry_util=round(expiry, 4), effort=round(effort, 4),
            slot_compat=round(slot_c, 4), variety=round(var, 4), vorliebe=round(pref, 4),
            total=round(total, 4),
        )

    def wert(self, recipe: Recipe, slot: MealSlot, phase: GoalPhase | None,
             day_context: DayNutritionContext | None = None) -> float | None:
        """Wert eines schon gewaehlten Rezepts, mit derselben Rechnung wie die Wahl.

        ``None``, wenn der Vorrat es nicht mehr hergibt (und das Lager gemessen
        ist): fuer das Neu-Abstimmen ist das Gericht dann nicht mehr machbar.
        """
        if not self._has_required_ingredients(recipe, haushalt.faktor(slot)) \
                and self.lager.schnappschuss_laden():
            return None
        max_cook = (slot.constraints or {}).get("max_cook_time", settings.DEFAULT_MAX_COOK_TIME_MIN)
        probier = self._probierliste()
        bonus = bool(probier) and recipe.id in probier and self._probier_rest(slot, probier) > 0
        return self._bewertung(recipe, slot, self._gewichte(phase), max_cook, day_context, bonus).total

    def reserve_recipe(self, recipe: Recipe, faktor: int = 1) -> None:
        """Reserve ingredients of a recipe for later planning rounds.

        ``faktor``: fuer wie viele Personen gekocht wird (``haushalt.faktor``).
        """
        for ri in recipe.ingredients:
            if ri.optional_bool:
                continue
            ing = ri.ingredient
            if not ing or not ing.lager_product_id:
                continue
            key = (ing.lager_product_id, ri.unit)
            self._ingredient_reservations[key] = (
                self._ingredient_reservations.get(key, 0) + ri.amount * faktor
            )
        # Invalidate cache for affected keys
        for key in list(self._availability_cache.keys()):
            if key in self._ingredient_reservations:
                del self._availability_cache[key]

    def score_all_for_slot(
        self,
        slot: MealSlot,
        phase: GoalPhase | None,
        day_context: DayNutritionContext | None = None,
        include_infeasible: bool = True,
        tag_filter: str | None = None,
    ) -> list[dict]:
        """Score all recipes for a slot and return full candidate list.

        Returns list of dicts with keys:
          recipe, score, feasible, missing_ingredients
        Sorted by total score descending, feasible first.
        """
        recipes = self._load_candidates()
        if tag_filter:
            recipes = [r for r in recipes if tag_filter in r.tags]
        if not recipes:
            return []

        weights = self._gewichte(phase)
        wm, we, wf = weights["w_macro"], weights["w_mhd"], weights["w_eff"]
        ws, wv, wp = weights["w_slot"], weights["w_variety"], weights["w_pref"]
        max_cook = settings.DEFAULT_MAX_COOK_TIME_MIN

        faktor = haushalt.faktor(slot)
        results = []
        for r in recipes:
            feasible = self._has_required_ingredients(r, faktor)
            missing = self._get_missing_ingredients(r, faktor, slot.date) if not feasible else []

            macro = self._macro_gap_score(r, day_context)
            expiry = self._expiry_utilization_score(r)
            effort = self._effort_score(r, max_cook)
            slot_c = slot_passung(r, slot.slot_type)
            var = self._variety_score(r, day_context)
            pref = self._vorliebe_score(r)
            total = wm * macro + we * expiry + wf * effort + ws * slot_c + wv * var + wp * pref
            bd = ScoreBreakdown(
                macro_fit=round(macro, 4),
                expiry_util=round(expiry, 4),
                effort=round(effort, 4),
                slot_compat=round(slot_c, 4),
                variety=round(var, 4),
                vorliebe=round(pref, 4),
                total=round(total, 4),
            )

            if not include_infeasible and not feasible:
                continue

            results.append({
                "recipe": r,
                "score": bd,
                "feasible": feasible,
                "missing_ingredients": missing,
            })

        # Sort: feasible first, then by total score descending
        results.sort(key=lambda x: (not x["feasible"], -x["score"].total))
        return results

    def compute_goal_match(
        self,
        recipe: Recipe,
        day_context: DayNutritionContext | None = None,
    ) -> GoalMatchInfo:
        """Compute how well a recipe matches the current day's goals."""
        # Macro fit score
        macro_score = self._macro_gap_score(recipe, day_context)
        goal_match_pct = int(round(macro_score * 100))

        # Macro balance label
        n = recipe.nutrition_per_portion or {}
        protein = n.get("protein_g", 0)
        carbs = n.get("carbs_g", 0)
        fat = n.get("fat_g", 0)

        def balance_label(val: float, name: str, low: float, high: float) -> str:
            if val < low:
                return f"{name}:niedrig"
            elif val > high:
                return f"{name}:hoch"
            return f"{name}:gut"

        # Rough heuristic thresholds for a single meal
        p_label = balance_label(protein, "P", 15, 60)
        k_label = balance_label(carbs, "K", 20, 80)
        f_label = balance_label(fat, "F", 5, 35)
        macro_balance = f"{p_label} {k_label} {f_label}"

        # Prep score: multi-portion + moderate cook time
        portions = recipe.portions_default or 1
        cook_time = recipe.cook_time_min or 0
        portion_score = min(portions / 4, 1.0)  # up to 4 portions = 1.0
        time_score = max(0, 1.0 - cook_time / 60) if cook_time > 0 else 0.5
        prep_score_pct = int(round((0.6 * portion_score + 0.4 * time_score) * 100))

        feasible = self._has_required_ingredients(recipe)

        return GoalMatchInfo(
            goal_match_pct=goal_match_pct,
            macro_balance=macro_balance,
            prep_score_pct=prep_score_pct,
            feasible=feasible,
        )

    def _get_missing_ingredients(self, recipe: Recipe, faktor: int = 1,
                                 tag: date | None = None) -> list[dict]:
        """Return list of missing ingredients with needed/available amounts.

        ``tag``: der Tag des Gerichts. Damit traegt jede Zeile
        ``ausser_saison`` (app/services/saison.py): fehlt sie, wird sie an
        diesem Tag nicht eingekauft.
        """
        missing = []
        for ri in recipe.ingredients:
            if ri.optional_bool:
                continue
            ing = ri.ingredient
            if not ing or (ing.category or "") in GRUNDVORRAT:
                continue
            avail = (self._get_available_cached(ing.lager_product_id, ri.unit, ing.stueck_g)
                     if ing.lager_product_id else 0.0)
            if avail < ri.amount * faktor - 0.001:
                missing.append({
                    "name": ing.name_canonical,
                    "needed": ri.amount * faktor,
                    "available": round(avail, 1),
                    "unit": ri.unit,
                    "ausser_saison": tag is not None and saison.ausser_saison(ing, tag),
                })
        return missing

    # ----- scoring components -----

    @staticmethod
    def _gewichte(phase: GoalPhase | None) -> dict[str, float]:
        """Die Gewichte der Phase plus der Anteil der Vorliebe.

        Entscheid 2026-11-03: die Vorliebe steuert spuerbar mit, die
        Makros fuehren. Traegt die Phase kein eigenes ``w_pref``, bekommt die
        Vorliebe ``GEWICHT_IM_PLAN`` und die uebrigen fuenf werden im selben
        Verhaeltnis gestaucht; so bleibt die Rangfolge der Phase erhalten und
        die Summe gleich.
        """
        w = dict(phase.scoring_weights if phase and phase.scoring_weights else
                 {"w_macro": 0.35, "w_mhd": 0.25, "w_eff": 0.15, "w_slot": 0.10, "w_variety": 0.15})
        for k, v in (("w_macro", 0.35), ("w_mhd", 0.25), ("w_eff", 0.15),
                     ("w_slot", 0.10), ("w_variety", 0.15)):
            w.setdefault(k, v)
        if "w_pref" not in w:
            rest = 1.0 - vorliebe.GEWICHT_IM_PLAN
            for k in ("w_macro", "w_mhd", "w_eff", "w_slot", "w_variety"):
                w[k] = w[k] * rest
            w["w_pref"] = vorliebe.GEWICHT_IM_PLAN
        return w

    def _probierliste(self) -> set[int]:
        if self._probier is None:
            self._probier = vorliebe.probierliste(self.db)
        return self._probier

    def _probier_rest(self, slot: MealSlot, probier: set[int]) -> int:
        """Wie viele Probiergerichte in der Woche dieses Slots noch Platz haben."""
        profil = self.db.execute(select(UserProfile)).scalars().first()
        soll = profil.probier_pro_woche if profil else 1
        if soll <= 0:
            return 0
        montag = slot.date - timedelta(days=slot.date.weekday())
        schon = self.db.execute(
            select(func.count(MealSlot.id)).where(
                MealSlot.date >= montag, MealSlot.date < montag + timedelta(days=7),
                MealSlot.planned_recipe_id.in_(probier),
            )
        ).scalar_one()
        return soll - schon

    def _vorliebe_score(self, recipe: Recipe) -> float:
        """0 bis 1, ohne Urteil neutral 0,5 (``app/services/vorliebe.py``)."""
        if self._vorliebe is None:
            self._vorliebe = vorliebe.rezept_vorliebe(self.db)
        return self._vorliebe.get(recipe.id, vorliebe.NEUTRAL)

    def _macro_fit_score_legacy(self, recipe: Recipe) -> float:
        """Original isolated macro score (protein/kcal ratio). Used as fallback."""
        n = recipe.nutrition_per_portion
        if not n:
            return 0.0
        kcal = n.get("kcal", 1) or 1
        protein = n.get("protein_g", 0) or 0
        ratio = protein / kcal  # higher is better
        absolute_bonus = min(protein / 50.0, 1.0)  # up to 50g protein = 1.0
        return min((ratio * 30 + absolute_bonus) / 2.0, 1.0)

    def _macro_gap_score(
        self, recipe: Recipe, day_context: DayNutritionContext | None
    ) -> float:
        """Score how well this recipe fills the remaining daily macro gap."""
        if day_context is None:
            return self._macro_fit_score_legacy(recipe)

        n = recipe.nutrition_per_portion
        if not n:
            return 0.0

        remaining = day_context.remaining
        slots_left = day_context.slots_left

        # Ideal values for this slot = remaining / slots_left
        ideal_kcal = remaining.kcal / slots_left
        ideal_protein = remaining.protein_g / slots_left
        ideal_carbs = remaining.carbs_g / slots_left
        ideal_fat = remaining.fat_g / slots_left
        ideal_fiber = remaining.fiber_g / slots_left

        actual = {
            "kcal": n.get("kcal", 0),
            "protein_g": n.get("protein_g", 0),
            "carbs_g": n.get("carbs_g", 0),
            "fat_g": n.get("fat_g", 0),
            "fiber_g": n.get("fiber_g", 0),
        }

        def closeness(act: float, ideal: float) -> float:
            if ideal <= 0:
                return 1.0 if act <= 0 else 0.5
            return max(0.0, 1.0 - abs(act - ideal) / ideal)

        scores = {
            "protein": closeness(actual["protein_g"], ideal_protein),
            "kcal": closeness(actual["kcal"], ideal_kcal),
            "fat": closeness(actual["fat_g"], ideal_fat),
            "carbs": closeness(actual["carbs_g"], ideal_carbs),
            "fiber": closeness(actual["fiber_g"], ideal_fiber),
        }

        # Weighted average: Protein 35%, kcal 25%, Fat 15%, Carbs 15%, Fiber 10%
        return (
            0.35 * scores["protein"]
            + 0.25 * scores["kcal"]
            + 0.15 * scores["fat"]
            + 0.15 * scores["carbs"]
            + 0.10 * scores["fiber"]
        )

    def _variety_score(
        self, recipe: Recipe, day_context: DayNutritionContext | None
    ) -> float:
        """Score macro-profile diversity vs. what has been planned so far."""
        if day_context is None or day_context.slot_index == 0:
            return 0.5  # neutral for first slot or no context

        n = recipe.nutrition_per_portion
        if not n:
            return 0.5

        def macro_profile(kcal: float, protein: float, carbs: float, fat: float):
            """Return (pct_protein, pct_carbs, pct_fat) of kcal."""
            if kcal <= 0:
                return (0.33, 0.33, 0.33)
            return (
                (protein * 4) / kcal,
                (carbs * 4) / kcal,
                (fat * 9) / kcal,
            )

        # Profile of this recipe
        r_profile = macro_profile(
            n.get("kcal", 0),
            n.get("protein_g", 0),
            n.get("carbs_g", 0),
            n.get("fat_g", 0),
        )

        # Average profile of what's been planned so far
        sf = day_context.planned_so_far
        sf_kcal = sf.kcal or 1
        avg_profile = macro_profile(sf_kcal, sf.protein_g, sf.carbs_g, sf.fat_g)

        # Euclidean distance between profiles (max theoretical ~1.0)
        diff = sum((a - b) ** 2 for a, b in zip(r_profile, avg_profile)) ** 0.5
        # Normalize: max realistic distance ~1.0, cap at 1.0
        return min(diff / 0.8, 1.0)

    def _expiry_utilization_score(self, recipe: Recipe) -> float:
        """Score based on how many required ingredients use expiring stock (via Lager)."""
        if self._expiring_product_ids is None:
            self._load_expiring_product_ids()

        count_expiring = 0
        total_required = 0
        for ri in recipe.ingredients:
            if ri.optional_bool:
                continue
            total_required += 1
            ing = ri.ingredient
            if ing and ing.lager_product_id and ing.lager_product_id in self._expiring_product_ids:
                count_expiring += 1
        if total_required == 0:
            return 0.0
        return count_expiring / total_required

    def _effort_score(self, recipe: Recipe, max_cook: int) -> float:
        if max_cook <= 0:
            return 1.0
        return max(0.0, 1.0 - recipe.cook_time_min / max_cook)

    # ----- helpers -----

    def _has_required_ingredients(self, recipe: Recipe, faktor: int = 1) -> bool:
        for ri in recipe.ingredients:
            if ri.optional_bool:
                continue
            ing = ri.ingredient
            if not ing:
                continue
            if (ing.category or "") in GRUNDVORRAT:
                continue
            if not ing.lager_product_id:
                return False
            avail = self._get_available_cached(ing.lager_product_id, ri.unit, ing.stueck_g)
            if avail < ri.amount * faktor - 0.001:
                return False
        return True

    def _get_available_cached(self, product_id: int, unit: str,
                              stueck_g: float | None = None) -> float:
        key = (product_id, unit)
        if key not in self._availability_cache:
            # Der Zwischenspeicher hier fasst WIEDERHOLTE Fragen nach
            # demselben Produkt zusammen, nicht die Zahl der Produkte. Bei
            # vielen Rezepten sind das immer noch Dutzende Aufrufe, und lager
            # deckelt bei 60 je Minute. Ein einmal geladener Schnappschuss
            # beantwortet alle davon ohne einen weiteren Aufruf; ist keiner
            # geladen, geht `get_available` wie bisher ueber HTTP.
            self.lager.schnappschuss_laden()
            raw = self.lager.verfuegbar(product_id, unit, stueck_g)
            reserved = self._ingredient_reservations.get(key, 0)
            self._availability_cache[key] = max(0, raw - reserved)
        return self._availability_cache[key]

    def _load_expiring_product_ids(self) -> None:
        entries = self.lager.get_expiring(days=settings.EXPIRY_THRESHOLD_DAYS)
        entries = list(entries) + list(self.lager.get_verplanen())
        self._expiring_product_ids = {
            e.get("product_id") for e in entries if e.get("product_id")
        }

    def _load_candidates(self) -> list[Recipe]:
        recipes = list(
            self.db.execute(
                select(Recipe).options(
                    joinedload(Recipe.ingredients).joinedload(RecipeIngredient.ingredient)
                )
            )
            .unique()
            .scalars()
            .all()
        )
        # Vom Nutzer ausgeblendete Rezepte ("nicht vorschlagen"): tenant-gescoped.
        hidden = {
            rid for (rid,) in self.db.execute(select(RecipeHidden.recipe_id)).all()
        }
        if hidden:
            recipes = [r for r in recipes if r.id not in hidden]
        if self._excluded_ingredient_ids:
            recipes = [
                r for r in recipes
                if not any(
                    ri.ingredient_id in self._excluded_ingredient_ids
                    and not ri.optional_bool
                    for ri in r.ingredients
                )
            ]
        if self._fehlende_geraete is not None:
            fehlend = self._fehlende_geraete
            recipes = [r for r in recipes if not fehlend.intersection(r.geraete)]
        else:
            kueche = self._kueche()
            recipes = [r for r in recipes if kueche.machbar(r.geraete)]
        return recipes

    def _kueche(self):
        """Kuechen-Bestand aus dem Profil, einmal je Engine (app/services/kueche.py)."""
        if self._kuechen_stand is None:
            from app.services import kueche
            self._kuechen_stand = kueche.stand(self.db)
        return self._kuechen_stand

    def _build_explanation(
        self,
        recipe: Recipe,
        bd: ScoreBreakdown,
        weights: dict,
        day_context: DayNutritionContext | None = None,
    ) -> list[str]:
        reasons: list[tuple[float, str]] = []
        if bd.macro_fit > 0.3:
            if day_context is not None:
                rem = day_context.remaining
                reasons.append((
                    bd.macro_fit * weights.get("w_macro", 0.35),
                    f"Fuellt Tagesluecke gut (noch {rem.protein_g:.0f}g Protein, {rem.kcal:.0f} kcal offen)",
                ))
            else:
                reasons.append((
                    bd.macro_fit * weights.get("w_macro", 0.35),
                    f"Gutes Makroprofil (Protein/kcal-Verhaeltnis: {bd.macro_fit:.2f})",
                ))
        if bd.expiry_util > 0:
            reasons.append((
                bd.expiry_util * weights.get("w_mhd", 0.25),
                f"Nutzt bald ablaufende Zutaten oder Vorrat, der dran ist ({bd.expiry_util:.0%} der Zutaten)",
            ))
        if bd.effort > 0.5:
            reasons.append((
                bd.effort * weights.get("w_eff", 0.15),
                f"Schnelle Zubereitung ({recipe.cook_time_min} min)",
            ))
        if bd.variety > 0.6 and weights.get("w_variety", 0.15) > 0:
            reasons.append((
                bd.variety * weights.get("w_variety", 0.15),
                "Bringt Abwechslung bei den Makros",
            ))
        if bd.vorliebe >= 0.62:
            reasons.append((
                (bd.vorliebe - vorliebe.NEUTRAL) * 2 * weights.get("w_pref", 0),
                "Magst du (aus Duell und Rückmeldungen nach dem Essen)",
            ))
        reasons.append((
            bd.slot_compat * weights.get("w_slot", 0.10),
            "Passt zum Slot-Typ",
        ))
        reasons.sort(key=lambda x: x[0], reverse=True)
        return [r[1] for r in reasons[:3]]
