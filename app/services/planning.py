"""Planning service: local slot management and meal planning."""

from __future__ import annotations

import copy
import logging
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.config import settings
from app.models import MealSlot, GoalPhase, Recipe, RecipeIngredient
from app.schemas import DayNutritionContext, DecisionResult, MealSlotOut, PlanDayResult
from app.services import haushalt
from app.services.kalender_adapter import KalenderAdapter
from app.services.lager_adapter import LagerAdapter
from app.services.meal_decision import MealDecisionEngine
from app.services.profile import ProfileService

log = logging.getLogger(__name__)


class PlanningService:
    def __init__(
        self,
        db: Session,
        lager: LagerAdapter | None = None,
        kalender: KalenderAdapter | None = None,
    ):
        self.db = db
        self.lager = lager or LagerAdapter()
        self.kalender = kalender or KalenderAdapter()
        self.profile_svc = ProfileService(db)
        # Ausgeschlossene Zutaten aus dem Profil (einen Allergen-Filter gibt es nicht mehr)
        profile = self.profile_svc.get_or_create()
        self._excluded_ids: set[int] = set(profile.excluded_ingredient_ids)
        self.engine = MealDecisionEngine(
            db, self.lager,
            excluded_ingredient_ids=self._excluded_ids,
        )

    def plan_day(self, target_date: date) -> PlanDayResult:
        """Ensure slots exist, decide recipes using Lager availability.

        Respects pinned slots: they keep their recipe and contribute to
        the day's nutrition context but are not re-planned.
        """
        slots = self._ensure_default_slots(target_date)

        phase = self.db.execute(
            select(GoalPhase).where(GoalPhase.is_active.is_(True))
        ).scalar_one_or_none()

        # Build day-aware nutrition context from profile
        targets = self.profile_svc.derive_daily_targets()
        all_slots = [s for s in slots if s.status != "eaten"]
        day_context = DayNutritionContext(
            targets=targets,
            slot_count_total=len(all_slots) or 1,
            slot_index=0,
        )

        # Pre-fill context with nutrition from eaten and pinned slots
        for slot in slots:
            if slot.status == "eaten" or slot.pinned:
                if slot.planned_recipe_id:
                    recipe = self.db.get(Recipe, slot.planned_recipe_id)
                    if recipe and recipe.nutrition_per_portion:
                        day_context.add_planned(recipe.nutrition_per_portion)

        decisions: list[DecisionResult] = []
        used_recipe_ids: set[int] = self._nachbartage(target_date)
        # Collect already-used recipe IDs from pinned/eaten slots
        for slot in slots:
            if (slot.pinned or slot.status == "eaten") and slot.planned_recipe_id:
                used_recipe_ids.add(slot.planned_recipe_id)

        for slot in slots:
            if slot.status == "eaten" or slot.pinned:
                continue
            result = self.engine.decide_best_for_slot(
                slot, phase,
                exclude_recipe_ids=used_recipe_ids,
                day_context=day_context,
                einkaufen=self._einkaufen(target_date),
            )
            if result:
                slot.planned_recipe_id = result.selected_recipe_id
                used_recipe_ids.add(result.selected_recipe_id)
                decisions.append(result)
                # Reserve ingredients so subsequent days see reduced stock
                recipe = self.db.get(Recipe, result.selected_recipe_id)
                if recipe:
                    if recipe.nutrition_per_portion:
                        day_context.add_planned(recipe.nutrition_per_portion)
                    self.engine.reserve_recipe(recipe, haushalt.faktor(slot))

        self.db.commit()

        slot_outs = [self._slot_to_out(s) for s in slots]
        return PlanDayResult(date=target_date, decisions=decisions, slots=slot_outs)

    def plan_range(self, start_date: date, days: int | None = None) -> None:
        """Plan multiple days with cross-day ingredient reservations.

        Tracks ingredient usage across all days so the decision engine
        sees reduced stock for later days (no over-planning).
        After main slots, auto-snacks fill remaining macro deficits.
        """
        days = days or settings.PLAN_HORIZON_DAYS
        reservations: dict[tuple[int, str], float] = {}

        # Pass 1: ensure slots exist and collect reservations from
        # already-planned/pinned/eaten slots
        for i in range(days):
            d = start_date + timedelta(days=i)
            slots = self._ensure_default_slots(d)
            for s in slots:
                if s.planned_recipe_id and (s.pinned or s.status == "eaten"):
                    self._add_recipe_reservations(reservations, s.planned_recipe_id, haushalt.faktor(s))

        # Pass 2: plan unplanned slots day-by-day with shared reservations
        phase = self.db.execute(
            select(GoalPhase).where(GoalPhase.is_active.is_(True))
        ).scalar_one_or_none()

        for i in range(days):
            d = start_date + timedelta(days=i)
            slots = self._get_local_slots(d)
            needs_planning = any(
                s.planned_recipe_id is None and s.status != "eaten" and not s.pinned
                for s in slots
            )
            if needs_planning:
                self._plan_day_with_reservations(d, reservations, phase)

        # Pass 3: auto-snacks for each day
        for i in range(days):
            d = start_date + timedelta(days=i)
            self._maybe_add_snacks(d, reservations, phase)

        self.db.commit()

    def neu_abstimmen(self, ab: date, bis: date) -> dict:
        """Stimmt den Plan [ab, bis) neu auf Vorrat und Rezeptbestand ab.

        Owner 2026-11-08: kommt ein Rezept dazu oder aendert sich der Vorrat,
        soll der Plan nicht stehen bleiben, nur weil die Tage schon belegt sind.
        Je Tag wird der bestehende Plan gegen einen neu gerechneten gehalten,
        beide gegen denselben Vorrat (abzueglich dessen, was frueher geplant ist):

        * Getauscht wird, wenn ein geplantes Gericht nicht mehr machbar ist,
          oder wenn jeder Tausch im Schnitt ``ABSTIMM_MARGE`` mehr Wert bringt.
          Sonst bleibt der Tag, damit man sich auf den Plan verlassen kann.
        * Nie angefasst: festgesteckte und gegessene Mahlzeiten und die
          automatischen Snacks. Tage vor ``ab`` (heute) zaehlen nur als Verbrauch.
        * Gibt der Vorrat fuer eine Mahlzeit nichts her, bleibt sie leer
          (Owner 2026-11-06: der Planer schlaegt nur vor, was da ist).
        """
        bericht = {"tage": 0, "getauscht": 0, "geleert": 0, "gefuellt": 0, "snacks_entfernt": 0,
                   "snacks_getauscht": 0}
        self.lager.schnappschuss_laden(erneuern=True)
        try:
            phase = self.db.execute(
                select(GoalPhase).where(GoalPhase.is_active.is_(True))
            ).scalar_one_or_none()
            reserviert: dict[tuple[int, str], float] = {}
            # Was vor ``ab`` geplant ist und alles Feste verbraucht Vorrat zuerst.
            # Der Tag vor ``ab`` ist heute (Europe/Berlin, vom Aufrufer bestimmt).
            heute = ab - timedelta(days=1)
            for i in range((bis - heute).days):
                d = heute + timedelta(days=i)
                for s in self._get_local_slots(d):
                    fest = s.pinned or s.status == "eaten" or s.slot_type == "snack" or d < ab
                    if s.planned_recipe_id and fest:
                        self._add_recipe_reservations(reserviert, s.planned_recipe_id, haushalt.faktor(s))

            for i in range((bis - ab).days):
                d = ab + timedelta(days=i)
                pruefer = self._motor({})
                tages_ids = {s.planned_recipe_id for s in self._get_local_slots(d) if s.planned_recipe_id}
                for s in self._get_local_slots(d):
                    if (s.slot_type == "snack" and not s.pinned and s.status != "eaten"
                            and s.planned_recipe_id):
                        r = self.db.get(Recipe, s.planned_recipe_id)
                        if r is None or pruefer.wert(r, s, phase) is not None:
                            continue
                        ersatz = [c["recipe"] for c in pruefer.score_all_for_slot(
                                      s, phase, include_infeasible=False, tag_filter="snack")
                                  if c["recipe"].id not in tages_ids]
                        if ersatz:
                            s.planned_recipe_id = ersatz[0].id
                            tages_ids.add(ersatz[0].id)
                            bericht["snacks_getauscht"] += 1
                        elif not (self._einkaufen(d) and pruefer.einkauf_erlaubt(r, s)):
                            self.db.delete(s)
                            bericht["snacks_entfernt"] += 1
                self.db.flush()
                slots = self._get_local_slots(d)
                beweglich = [s for s in slots if not s.pinned and s.status != "eaten"
                             and s.slot_type != "snack"]
                if not beweglich:
                    continue
                bericht["tage"] += 1
                ctx = DayNutritionContext(targets=self.profile_svc.derive_daily_targets(),
                                          slot_count_total=len(slots) or 1, slot_index=0)
                fest_ids: set[int] = set()
                for s in slots:
                    if s not in beweglich and s.planned_recipe_id:
                        r = self.db.get(Recipe, s.planned_recipe_id)
                        if r and r.nutrition_per_portion:
                            ctx.add_planned(r.nutrition_per_portion)
                        fest_ids.add(s.planned_recipe_id)

                nachbarn = self._nachbartage(d)
                alt_ids, alt_summe, kaputt = self._tag_bewerten(beweglich, reserviert, ctx, phase, nachbarn)
                neu_ids, neu_summe = self._tag_neu_rechnen(beweglich, reserviert, ctx, phase,
                                                           fest_ids | nachbarn, alt_ids)
                tausch = [i for i, (a, n) in enumerate(zip(alt_ids, neu_ids)) if a != n]
                nehmen = bool(tausch) and (
                    kaputt or neu_summe - alt_summe >= settings.ABSTIMM_MARGE * len(tausch))
                gewaehlt = neu_ids if nehmen else alt_ids
                if nehmen:
                    for i in tausch:
                        s, a, n = beweglich[i], alt_ids[i], neu_ids[i]
                        s.planned_recipe_id = n
                        key = "geleert" if n is None else "gefuellt" if a is None else "getauscht"
                        bericht[key] += 1
                    log.info("Neu abgestimmt %s: %d Tausch(e), Wert %.2f -> %.2f%s", d.isoformat(),
                             len(tausch), alt_summe, neu_summe, ", Gericht nicht machbar" if kaputt else "")
                for s, rid in zip(beweglich, gewaehlt):
                    if rid is not None:
                        self._add_recipe_reservations(reserviert, rid, haushalt.faktor(s))
            self.db.flush()
            # Reicht ein Tag nach dem Abstimmen nicht ans Tagesziel, kommt ein
            # Snack dazu, aus dem Vorrat oder zum Einkaufen (E1b).
            for i in range((bis - ab).days):
                self._maybe_add_snacks(ab + timedelta(days=i), dict(reserviert), phase)
            for i in range((bis - ab).days):
                self.update_feasibility(ab + timedelta(days=i))
        finally:
            self.lager.schnappschuss_verwerfen()
        return bericht

    @staticmethod
    def _einkaufen(d: date) -> bool:
        """Liegt ``d`` in den sieben Tagen, fuer die eingekauft wird?

        Owner 2026-12-04 (einkaufsliste/RICHTUNG.md, E1 bis E19): mindestens
        sieben Tage Essen im Haus. Gibt der Vorrat fuer eine Mahlzeit darin
        nichts her, waehlt der Planer ein Gericht zum Einkaufen, statt sie leer
        zu lassen; spaeter bleibt es beim Entscheid vom 06.11.
        """
        from app.services.tagestakt import heute
        return d < heute() + timedelta(days=settings.PLAN_HORIZON_DAYS)

    def _nachbartage(self, d: date) -> set[int]:
        """Rezepte am Vortag und am Folgetag, die nicht gleich wieder dran sein sollen.

        Owner 2026-11-08: dasselbe Gericht nicht an zwei Tagen hintereinander.
        Vorgekochtes (Tag ``meal-prep``) darf, es ist ja fuer mehrere Tage gekocht.
        Die Regel ist weich: bleibt sonst nichts uebrig, nimmt der Planer es doch.
        """
        ids: set[int] = set()
        for nachbar in (d - timedelta(days=1), d + timedelta(days=1)):
            for s in self._get_local_slots(nachbar):
                if s.planned_recipe_id and s.slot_type != "snack":
                    r = self.db.get(Recipe, s.planned_recipe_id)
                    if r is not None and "meal-prep" not in (r.tags or []):
                        ids.add(r.id)
        return ids

    def _motor(self, reserviert: dict[tuple[int, str], float]) -> MealDecisionEngine:
        # Eigene Kopie der Reservierungen: Probe-Rechnungen duerfen den Tag nicht belegen.
        return MealDecisionEngine(self.db, self.lager, ingredient_reservations=dict(reserviert),
                                  excluded_ingredient_ids=self._excluded_ids)

    def _tag_bewerten(self, slots, reserviert, ctx, phase, nachbarn=frozenset()):
        """Bestehender Plan: Wert je Slot und ob ein Gericht nicht mehr machbar ist
        (oder gegen die Abwechslung verstoesst: gleich wie am Nachbartag)."""
        motor, ctx = self._motor(reserviert), copy.deepcopy(ctx)
        ids, summe, kaputt = [], 0.0, False
        for s in slots:
            ids.append(s.planned_recipe_id)
            r = self.db.get(Recipe, s.planned_recipe_id) if s.planned_recipe_id else None
            if r is None:
                # Leer in den sieben Tagen ist immer eine Luecke (E1): sonst
                # fuellte sie ein Gericht zum Einkaufen nur, wenn es die Marge
                # schlaegt, und das schafft es mit dem Einkaufsabzug selten.
                kaputt = kaputt or self._einkaufen(s.date)
                continue
            w = motor.wert(r, s, phase, ctx)
            if w is None or r.id in nachbarn:
                kaputt = True
                if w is None:
                    continue
            summe += w
            motor.reserve_recipe(r, haushalt.faktor(s))
            if r.nutrition_per_portion:
                ctx.add_planned(r.nutrition_per_portion)
        return ids, summe, kaputt

    def _tag_neu_rechnen(self, slots, reserviert, ctx, phase, fest_ids, alt_ids=None):
        """Wie der Planer den Tag heute waehlen wuerde, ohne etwas zu schreiben.

        Gibt der Vorrat nichts her und stand schon ein Gericht zum Einkaufen
        da, bleibt es, solange es erlaubt ist (Saison, Nachbartag, ausgeblendet).
        Sonst sprang die Wahl bei jeder Bestandsaenderung zwischen zwei fast
        gleich guten Gerichten, und die Einkaufsliste mit ihr.
        """
        motor, ctx = self._motor(reserviert), copy.deepcopy(ctx)
        ids, summe, benutzt = [], 0.0, set(fest_ids)
        alt_ids = alt_ids or [None] * len(slots)
        for s, alt in zip(slots, alt_ids):
            ergebnis = motor.decide_best_for_slot(s, phase, exclude_recipe_ids=benutzt, day_context=ctx,
                                                  einkaufen=self._einkaufen(s.date))
            if ergebnis is None:
                ids.append(None)
                continue
            rid = ergebnis.selected_recipe_id
            neu = self.db.get(Recipe, rid)
            alt_r = self.db.get(Recipe, alt) if alt is not None else None
            if (alt_r is not None and alt != rid and alt not in benutzt
                    and not motor._has_required_ingredients(neu, haushalt.faktor(s))
                    and motor.einkauf_erlaubt(alt_r, s)):
                rid = alt
            ids.append(rid)
            benutzt.add(rid)
            bd = ergebnis.score_breakdown.get(str(rid))
            summe += bd.total if bd is not None else 0.0
            r = self.db.get(Recipe, rid)
            motor.reserve_recipe(r, haushalt.faktor(s))
            if r.nutrition_per_portion:
                ctx.add_planned(r.nutrition_per_portion)
        return ids, summe

    def _plan_day_with_reservations(
        self,
        target_date: date,
        reservations: dict[tuple[int, str], float],
        phase: GoalPhase | None,
    ) -> None:
        """Plan a single day using shared cross-day reservations."""
        slots = self._get_local_slots(target_date)
        engine = MealDecisionEngine(
            self.db, self.lager,
            ingredient_reservations=reservations,
            excluded_ingredient_ids=self._excluded_ids,
        )

        targets = self.profile_svc.derive_daily_targets()
        plannable = [s for s in slots if s.status != "eaten"]
        day_context = DayNutritionContext(
            targets=targets,
            slot_count_total=len(plannable) or 1,
            slot_index=0,
        )

        # Pre-fill context from eaten/pinned slots
        for slot in slots:
            if slot.status == "eaten" or slot.pinned:
                if slot.planned_recipe_id:
                    recipe = self.db.get(Recipe, slot.planned_recipe_id)
                    if recipe and recipe.nutrition_per_portion:
                        day_context.add_planned(recipe.nutrition_per_portion)

        used_recipe_ids: set[int] = self._nachbartage(target_date)
        for slot in slots:
            if (slot.pinned or slot.status == "eaten") and slot.planned_recipe_id:
                used_recipe_ids.add(slot.planned_recipe_id)

        for slot in slots:
            if slot.status == "eaten" or slot.pinned:
                continue
            if slot.planned_recipe_id is not None:
                continue
            result = engine.decide_best_for_slot(
                slot, phase,
                exclude_recipe_ids=used_recipe_ids,
                day_context=day_context,
                einkaufen=self._einkaufen(target_date),
            )
            if result:
                slot.planned_recipe_id = result.selected_recipe_id
                used_recipe_ids.add(result.selected_recipe_id)
                recipe = self.db.get(Recipe, result.selected_recipe_id)
                if recipe:
                    if recipe.nutrition_per_portion:
                        day_context.add_planned(recipe.nutrition_per_portion)
                    engine.reserve_recipe(recipe, haushalt.faktor(slot))

        self.db.flush()

    def _maybe_add_snacks(
        self,
        target_date: date,
        reservations: dict[tuple[int, str], float],
        phase: GoalPhase | None,
    ) -> None:
        """Add auto-snack slots if daily nutrition has a significant deficit."""
        slots = self._get_local_slots(target_date)
        existing_snack_count = sum(1 for s in slots if s.slot_type == "snack")
        if existing_snack_count >= settings.MAX_SNACKS_PER_DAY:
            return

        targets = self.profile_svc.derive_daily_targets()
        day_nutrition = {"kcal": 0.0, "protein_g": 0.0}

        used_recipe_ids: set[int] = set()
        for s in slots:
            if s.planned_recipe_id:
                used_recipe_ids.add(s.planned_recipe_id)
                recipe = self.db.get(Recipe, s.planned_recipe_id)
                if recipe and recipe.nutrition_per_portion:
                    n = recipe.nutrition_per_portion
                    day_nutrition["kcal"] += n.get("kcal", 0)
                    day_nutrition["protein_g"] += n.get("protein_g", 0)

        threshold = 1.0 - settings.TAGESZIEL_ANTEIL
        kcal_deficit_pct = 1.0 - (day_nutrition["kcal"] / targets.kcal) if targets.kcal > 0 else 0
        protein_deficit_pct = 1.0 - (day_nutrition["protein_g"] / targets.protein_g) if targets.protein_g > 0 else 0

        if kcal_deficit_pct <= threshold and protein_deficit_pct <= threshold:
            return

        snacks_to_add = min(
            settings.MAX_SNACKS_PER_DAY - existing_snack_count,
            2,  # hard cap per pass
        )

        engine = MealDecisionEngine(
            self.db, self.lager,
            ingredient_reservations=reservations,
            excluded_ingredient_ids=self._excluded_ids,
        )
        day_context = DayNutritionContext(
            targets=targets,
            slot_count_total=len(slots) + snacks_to_add,
            slot_index=len(slots),
        )
        day_context.planned_so_far.kcal = day_nutrition["kcal"]
        day_context.planned_so_far.protein_g = day_nutrition["protein_g"]

        for _ in range(snacks_to_add):
            snack_slot = MealSlot(date=target_date, slot_type="snack", status="planned")
            self.db.add(snack_slot)
            haushalt.anwenden(self.db, slots + [snack_slot])
            self.db.flush()

            candidates = engine.score_all_for_slot(
                snack_slot, phase,
                day_context=day_context,
                include_infeasible=False,
                tag_filter="snack",
            )
            # Filter out already-used recipes
            candidates = [c for c in candidates if c["recipe"].id not in used_recipe_ids]
            if not candidates and self._einkaufen(target_date):
                # Gibt der Vorrat keinen Snack her, einer zum Einkaufen (E1b).
                wahl = engine.einkauf_wahl(
                    snack_slot, phase,
                    [c["recipe"] for c in engine.score_all_for_slot(
                        snack_slot, phase, day_context=day_context, tag_filter="snack")
                     if c["recipe"].id not in used_recipe_ids],
                    day_context)
                if wahl is not None:
                    candidates = [{"recipe": self.db.get(Recipe, wahl.selected_recipe_id)}]

            if not candidates:
                # No suitable snack found, remove the empty slot
                self.db.delete(snack_slot)
                self.db.flush()
                break

            best = candidates[0]["recipe"]
            snack_slot.planned_recipe_id = best.id
            used_recipe_ids.add(best.id)
            engine.reserve_recipe(best, haushalt.faktor(snack_slot))
            if best.nutrition_per_portion:
                day_context.add_planned(best.nutrition_per_portion)
                day_nutrition["kcal"] += best.nutrition_per_portion.get("kcal", 0)
                day_nutrition["protein_g"] += best.nutrition_per_portion.get("protein_g", 0)

            # Re-check deficit
            kcal_deficit_pct = 1.0 - (day_nutrition["kcal"] / targets.kcal) if targets.kcal > 0 else 0
            protein_deficit_pct = 1.0 - (day_nutrition["protein_g"] / targets.protein_g) if targets.protein_g > 0 else 0
            if kcal_deficit_pct <= threshold and protein_deficit_pct <= threshold:
                break

        self.db.flush()

    def _add_recipe_reservations(
        self,
        reservations: dict[tuple[int, str], float],
        recipe_id: int,
        faktor: int = 1,
    ) -> None:
        """Add ingredient amounts from a recipe to the reservations dict."""
        ri_rows = list(
            self.db.execute(
                select(RecipeIngredient)
                .where(RecipeIngredient.recipe_id == recipe_id)
                .options(joinedload(RecipeIngredient.ingredient))
            ).scalars().all()
        )
        for ri in ri_rows:
            if ri.optional_bool:
                continue
            ing = ri.ingredient
            if not ing or not ing.lager_product_id:
                continue
            key = (ing.lager_product_id, ri.unit)
            reservations[key] = reservations.get(key, 0) + ri.amount * faktor

    def plan_week(self, start_date: date, profile_id: int = 1) -> list[dict]:
        """Plan an entire week (7 days) starting from start_date.

        Delegates to plan_range for cross-day ingredient reservations,
        then returns a summary of each day with planned meals.
        Skips days that already have all slots planned.
        """
        days = 7

        # Use plan_range for optimal cross-day planning
        self.plan_range(start_date, days)

        # Build summary
        slot_order = {
            "breakfast": 0, "packed_lunch": 1,
            "lunch": 2, "dinner": 3, "snack": 4,
        }
        slot_labels = {
            "breakfast": "Frühstück",
            "packed_lunch": "Mitnahme",
            "lunch": "Mittagessen",
            "dinner": "Abendessen",
            "snack": "Snack",
        }

        summary: list[dict] = []
        for i in range(days):
            d = start_date + timedelta(days=i)
            slots = self._get_local_slots(d)
            slots.sort(key=lambda s: slot_order.get(s.slot_type, 99))

            day_meals: list[dict] = []
            for slot in slots:
                recipe_name = None
                recipe_id = None
                nutrition = None
                if slot.planned_recipe_id:
                    recipe = self.db.get(Recipe, slot.planned_recipe_id)
                    if recipe:
                        recipe_name = recipe.name
                        recipe_id = recipe.id
                        nutrition = recipe.nutrition_per_portion
                day_meals.append({
                    "slot_id": slot.id,
                    "slot_type": slot.slot_type,
                    "slot_label": slot_labels.get(slot.slot_type, slot.slot_type),
                    "recipe_id": recipe_id,
                    "recipe_name": recipe_name,
                    "nutrition": nutrition,
                    "status": slot.status,
                    "pinned": slot.pinned,
                })

            summary.append({
                "date": d,
                "meals": day_meals,
            })

        return summary

    def replan_day(self, target_date: date) -> PlanDayResult:
        """Reset non-eaten slots and re-plan from scratch.

        Removes pins, deletes non-eaten slots, re-creates them
        (kalender-aware slot count), and runs plan_day.
        """
        existing = self._get_local_slots(target_date)
        for slot in existing:
            if slot.status != "eaten":
                self.db.delete(slot)
        self.db.flush()

        return self.plan_day(target_date)

    def update_feasibility(self, target_date: date) -> None:
        """Update feasibility_status and missing_ingredients for all planned slots on a date."""
        slots = self._get_local_slots(target_date)
        for slot in slots:
            if not slot.planned_recipe_id or slot.status == "eaten":
                slot.feasibility_status = "unknown"
                slot.missing_ingredients_json = None
                continue
            recipe = self.db.get(Recipe, slot.planned_recipe_id)
            if not recipe:
                slot.feasibility_status = "unknown"
                slot.missing_ingredients_json = None
                continue
            missing = self.engine._get_missing_ingredients(recipe, haushalt.faktor(slot), slot.date)
            if not missing:
                slot.feasibility_status = "feasible"
                slot.missing_ingredients = []
            else:
                # Check if partially feasible (some but not all ingredients missing)
                has_required = self.engine._has_required_ingredients(recipe, haushalt.faktor(slot))
                slot.feasibility_status = "feasible" if has_required else "infeasible"
                slot.missing_ingredients = missing
        self.db.commit()

    def refresh_all_feasibility(self) -> int:
        """Re-check feasibility for all dates with planned (non-eaten) slots.

        Called after stock changes (e.g. meal committed/consumed) to keep
        the persisted feasibility_status and missing_ingredients up to date
        across all planned days, not just the current day.

        Uses a fresh MealDecisionEngine (empty availability cache) so that
        Lager queries reflect the latest stock levels.

        Returns the number of dates refreshed.  Gracefully skips if Lager
        is unavailable (no-op rather than failure).
        """
        if not self.lager.available:
            return 0

        planned_dates = self.get_planned_dates()
        if not planned_dates:
            return 0

        # Use a fresh engine instance so the availability cache starts
        # empty and all Lager queries hit current stock.
        fresh_engine = MealDecisionEngine(
            self.db, self.lager,
            excluded_ingredient_ids=self._excluded_ids,
        )

        for target_date in planned_dates:
            slots = self._get_local_slots(target_date)
            for slot in slots:
                if not slot.planned_recipe_id or slot.status == "eaten":
                    slot.feasibility_status = "unknown"
                    slot.missing_ingredients_json = None
                    continue
                recipe = self.db.get(Recipe, slot.planned_recipe_id)
                if not recipe:
                    slot.feasibility_status = "unknown"
                    slot.missing_ingredients_json = None
                    continue
                missing = fresh_engine._get_missing_ingredients(recipe, haushalt.faktor(slot), slot.date)
                if not missing:
                    slot.feasibility_status = "feasible"
                    slot.missing_ingredients = []
                else:
                    has_required = fresh_engine._has_required_ingredients(recipe, haushalt.faktor(slot))
                    slot.feasibility_status = "feasible" if has_required else "infeasible"
                    slot.missing_ingredients = missing

        self.db.commit()
        return len(planned_dates)

    def get_planned_dates(self) -> list[date]:
        """Return dates that have planned (non-eaten) slots with recipes."""
        rows = self.db.execute(
            select(MealSlot.date)
            .where(
                MealSlot.planned_recipe_id.isnot(None),
                MealSlot.status != "eaten",
            )
            .distinct()
            .order_by(MealSlot.date)
        ).scalars().all()
        return list(rows)

    # ----- helpers -----

    def _get_local_slots(self, target_date: date) -> list[MealSlot]:
        return list(
            self.db.execute(
                select(MealSlot).where(MealSlot.date == target_date)
            ).scalars().all()
        )

    def _ensure_default_slots(self, target_date: date) -> list[MealSlot]:
        existing = self._get_local_slots(target_date)
        existing_types = {s.slot_type for s in existing}

        # Determine which slot types this day needs
        defaults = ["breakfast", "lunch", "dinner"]
        if self.kalender.needs_packed_lunch(target_date):
            defaults = ["breakfast", "packed_lunch", "lunch", "dinner"]

        # Add missing slot types
        new_slots = []
        for st in defaults:
            if st not in existing_types:
                s = MealSlot(date=target_date, slot_type=st, status="planned")
                self.db.add(s)
                self.db.flush()
                new_slots.append(s)

        # Remove packed_lunch if no longer needed and slot is untouched
        if "packed_lunch" not in defaults and "packed_lunch" in existing_types:
            for s in existing:
                if (
                    s.slot_type == "packed_lunch"
                    and s.status != "eaten"
                    and not s.pinned
                ):
                    self.db.delete(s)
                    existing = [x for x in existing if x.id != s.id]

        # Personen je Mahlzeit nach der Haushaltsregel. Auch an schon
        # bestehenden Slots: ein Tag kann seine Mitnahme verloren haben.
        aktuelle = [s for s in self._get_local_slots(target_date)
                    if s not in self.db.deleted]
        if haushalt.anwenden(self.db, aktuelle) or new_slots:
            self.db.commit()

        # Return all slots for this date, ordered by a defined slot order
        all_slots = self._get_local_slots(target_date)
        slot_order = {"breakfast": 0, "packed_lunch": 1, "lunch": 2, "dinner": 3, "snack": 4}
        all_slots.sort(key=lambda s: slot_order.get(s.slot_type, 99))
        return all_slots

    @staticmethod
    def _slot_to_out(slot: MealSlot) -> MealSlotOut:
        recipe_name = None
        if slot.planned_recipe and slot.planned_recipe_id:
            recipe_name = slot.planned_recipe.name
        return MealSlotOut(
            id=slot.id,
            date=slot.date,
            slot_type=slot.slot_type,
            status=slot.status,
            planned_recipe_id=slot.planned_recipe_id,
            planned_recipe_name=recipe_name,
        )
