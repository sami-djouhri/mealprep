"""Fehlende Zutaten aus dem Essensplan, als Auskunft fuer die Einkaufsliste.

Bis 2026-11-01 baute dieser Dienst bei jeder Planaenderung eine eigene,
gespeicherte Einkaufsliste (gemessen: 32 Listen, 621 Zeilen, keine einzige je
abgehakt). Entscheid 2026-11-01: die Liste geht im eigenen Dienst
``einkaufsliste`` auf (docker/einkaufsliste/RICHTUNG.md). Hier bleibt nur die
Rechnung, und sie speichert nichts mehr: ``GET /api/einkauf/fehlend``.

Die Vorschlaege des Lagers (Mindestbestand, Wochenverbrauch) liest die
Einkaufsliste selbst beim Lager. Sie stehen deshalb hier nicht mehr drin,
sonst kaemen sie doppelt.

Uses LagerAdapter for inventory availability instead of local StockBatch.
"""

from __future__ import annotations

import logging
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.services import haushalt, saison
from app.models import (
    Ingredient,
    MealSlot,
    Recipe,
    RecipeIngredient,
    ShoppingRule,
)
from app.schemas import StrategicInfo
from app.services.lager_adapter import LagerAdapter, LagerUnavailable

log = logging.getLogger(__name__)


def kaufmenge(bedarf: float, davon_ausser_saison: float, bestand: float) -> tuple[float, float]:
    """(zu kaufen, fehlt und ist nicht zu kaufen).

    Der Bestand deckt zuerst, was ausser Saison gebraucht wird: das ist das,
    was sich nicht nachkaufen laesst. Erst der Rest geht an die Gerichte in
    der Saison.
    """
    nicht_kaufbar = max(0.0, davon_ausser_saison - bestand)
    return max(0.0, bedarf - bestand) - nicht_kaufbar, nicht_kaufbar


class ShoppingService:
    def __init__(self, db: Session, lager: LagerAdapter | None = None):
        self.db = db
        self.lager = lager or LagerAdapter()

    def fehlende_zutaten(self, date_from: date, days_ahead: int = 7,
                         nur_gewaehlt: bool = False) -> list[dict]:
        """Was den geplanten Gerichten im Fenster fehlt, gegen den Bestand.

        Eine Zeile je Zutat: ``ingredient_id``, ``needed_amount`` (Fehlmenge
        nach Bestandsabzug), ``bedarf_brutto``, ``unit``, ``suggested_packs``,
        ``reason_codes``, ``lager_product_id``, ``gerichte`` (Rezeptnamen) und
        ``gerichte_tage`` (je Rezeptname die Tage im Fenster, ISO).

        ``nur_gewaehlt``: nur Slots, die jemand gewaehlt hat (``pinned``), und
        ohne die Mindestregeln dieses Dienstes (siehe Stufe 2).
        Entscheid 2026-11-08: der Nachtplan fuellt jeden Tag fuenf
        Slots von selbst, und die Einkaufsliste kaufte dafuer ein (22 Bananen,
        43 Eier), obwohl in sieben Tagen kein Gericht gewaehlt war.

        Der Bestand wird **einmal** geholt und dann aus dem Schnappschuss
        beantwortet. Vorher rief diese Rechnung einmal je Zutat an, und bei 47
        Zutaten lief sie damit in lagers Deckel von 60 Anfragen je Minute.
        Die abgewiesenen Aufrufe kamen als 429 zurueck, ``get_available``
        machte daraus eine 0, und die Liste entstand aus lauter Nullen: alles
        zu kaufen, nichts vorhanden. Sie sah dabei voellig unauffaellig aus.

        Laesst sich der Bestand nicht messen, wirft sie ``LagerUnavailable``.
        Eine Liste aus unbekanntem Bestand ist schlechter als keine: sie
        sieht aus wie eine Auskunft.
        """
        return self.fehlend_und_ausser_saison(date_from, days_ahead, nur_gewaehlt)[0]

    def fehlend_und_ausser_saison(self, date_from: date, days_ahead: int = 7,
                                  nur_gewaehlt: bool = False) -> tuple[list[dict], list[dict]]:
        """Wie ``fehlende_zutaten``, dazu was fehlt und nicht gekauft wird.

        Die zweite Liste nennt je Zutat, was den Gerichten am Tag des Essens
        ausser Saison fehlt (app/services/saison.py): ``ingredient_id``,
        ``menge``, ``unit``, ``gerichte``, ``gerichte_tage``. Sie ist ein
        Hinweis, kein Einkauf.
        """
        try:
            return self._fehlende_zutaten(date_from, days_ahead, nur_gewaehlt)
        finally:
            self.lager.schnappschuss_verwerfen()

    def _fehlende_zutaten(self, date_from: date, days_ahead: int,
                          nur_gewaehlt: bool = False) -> tuple[list[dict], list[dict]]:
        if self.lager.available and not self.lager.schnappschuss_laden(erneuern=True):
            raise LagerUnavailable(
                "Bestand nicht messbar. Eine Einkaufsliste aus unbekanntem "
                "Bestand wäre eine Behauptung, keine Auskunft."
            )
        date_to = date_from + timedelta(days=days_ahead)

        # 1) Gather requirements from planned meals
        bedingungen = [
            MealSlot.date >= date_from,
            MealSlot.date < date_to,
            MealSlot.planned_recipe_id.isnot(None),
            MealSlot.status != "eaten",
        ]
        if nur_gewaehlt:
            bedingungen.append(MealSlot.pinned.is_(True))
        planned_slots = list(
            self.db.execute(select(MealSlot).where(*bedingungen)).scalars().all()
        )

        required: dict[int, dict] = {}  # ingredient_id -> {amount, unit, reasons, lager_product_id}
        for slot in planned_slots:
            ri_rows = list(
                self.db.execute(
                    select(RecipeIngredient).where(
                        RecipeIngredient.recipe_id == slot.planned_recipe_id
                    )
                ).scalars().all()
            )
            for ri in ri_rows:
                if ri.optional_bool:
                    continue
                ing = self.db.get(Ingredient, ri.ingredient_id)
                entry = required.setdefault(ri.ingredient_id, {
                    "amount": 0.0, "unit": ri.unit, "reasons": set(),
                    "lager_product_id": ing.lager_product_id if ing else None,
                    "stueck_g": ing.stueck_g if ing else None,
                })
                # Fuer alle, die an diesem Slot mitessen (app/services/haushalt.py)
                entry["amount"] += ri.amount * haushalt.faktor(slot)
                entry["reasons"].add("MISSING_FOR_PLAN")
                entry.setdefault("rezepte", set()).add(slot.planned_recipe_id)
                entry.setdefault("termine", set()).add((slot.planned_recipe_id, slot.date))
                if saison.ausser_saison(ing, slot.date):
                    entry["aus_saison"] = (entry.get("aus_saison", 0.0)
                                           + ri.amount * haushalt.faktor(slot))
                    entry.setdefault("aus_termine", set()).add((slot.planned_recipe_id, slot.date))

        rules = [] if nur_gewaehlt else list(
            self.db.execute(select(ShoppingRule)).scalars().all())
        for rule in rules:
            ing = self.db.get(Ingredient, rule.ingredient_id)
            if saison.ausser_saison(ing, date_from):
                continue
            lager_pid = ing.lager_product_id if ing else None
            avail = self._get_available_from_lager(lager_pid, rule.unit,
                                                   ing.stueck_g if ing else None)
            if avail < rule.min_stock:
                target = rule.target_stock or rule.min_stock
                entry = required.setdefault(rule.ingredient_id, {
                    "amount": 0.0, "unit": rule.unit, "reasons": set(),
                    "lager_product_id": lager_pid,
                    "stueck_g": ing.stueck_g if ing else None,
                })
                entry["amount"] = max(entry["amount"], target)
                entry["reasons"].add("BELOW_MIN_STOCK")

        # 3) Subtract available stock (from Lager)
        #    Was ausser Saison gebraucht wird, nimmt sich den Bestand zuerst:
        #    der Rest davon ist nicht zu kaufen und steht in ``ausser``.
        lines_data: list[dict] = []
        ausser: list[dict] = []
        already_listed: set[int] = set()
        for ing_id, req in required.items():
            avail = self._get_available_from_lager(req.get("lager_product_id"), req["unit"],
                                                   req.get("stueck_g"))
            needed, nicht_kaufbar = kaufmenge(req["amount"], req.get("aus_saison", 0.0), avail)
            if nicht_kaufbar > 0.001:
                ausser.append({
                    "ingredient_id": ing_id,
                    "menge": round(nicht_kaufbar, 1),
                    "unit": req["unit"],
                    "gerichte": self._gerichte({r for r, _ in req["aus_termine"]}),
                    "gerichte_tage": self._gerichte_tage(req["aus_termine"]),
                })
                # Fuer den Vorlauf in Stufe 4 zaehlt sie als gelistet: wer
                # schon nicht kaufen kann, kauft auch keinen Vorrat dazu.
                already_listed.add(ing_id)
            if needed <= 0.001:
                continue
            ingredient = self.db.get(Ingredient, ing_id)
            packs = self._suggest_packs(ingredient, needed) if ingredient else []
            lines_data.append({
                "ingredient_id": ing_id,
                "needed_amount": round(needed, 1),
                # Der rohe Bedarf reist mit, damit das Anzeigen ihn genau
                # einmal gegen den dann aktuellen Bestand halten kann.
                "bedarf_brutto": round(req["amount"], 1),
                "unit": req["unit"],
                "suggested_packs": packs,
                "reason_codes": sorted(req["reasons"]),
                "lager_product_id": req.get("lager_product_id"),
                "gerichte": self._gerichte(req.get("rezepte")),
                "gerichte_tage": self._gerichte_tage(req.get("termine")),
            })
            already_listed.add(ing_id)

        # 4) Min-stock runway: ensure enough stock for MIN_STOCK_RUNWAY_DAYS
        #    after all planned meals are cooked
        if days_ahead > 0:
            for ing_id, req in required.items():
                if ing_id in already_listed:
                    continue  # already on the list from Stage 3
                if saison.ausser_saison(self.db.get(Ingredient, ing_id), date_from):
                    continue  # heute nicht zu kaufen, also auch kein Vorrat
                avail = self._get_available_from_lager(req.get("lager_product_id"), req["unit"],
                                                       req.get("stueck_g"))
                remaining_after_plan = avail - req["amount"]
                if remaining_after_plan < 0:
                    continue  # handled by Stage 3
                avg_daily = req["amount"] / days_ahead
                if avg_daily <= 0:
                    continue
                runway = remaining_after_plan / avg_daily
                if runway < settings.MIN_STOCK_RUNWAY_DAYS:
                    target = settings.MIN_STOCK_RUNWAY_DAYS * avg_daily
                    deficit = target - remaining_after_plan
                    if deficit > 0.001:
                        ingredient = self.db.get(Ingredient, ing_id)
                        packs = self._suggest_packs(ingredient, deficit) if ingredient else []
                        lines_data.append({
                            "ingredient_id": ing_id,
                            "needed_amount": round(deficit, 1),
                            # Roh heisst hier: was der Plan braucht PLUS der
                            # Vorlauf danach. Gegen den Bestand gehalten
                            # ergibt das wieder genau dieses Defizit.
                            "bedarf_brutto": round(req["amount"] + target, 1),
                            "unit": req["unit"],
                            "suggested_packs": packs,
                            "reason_codes": ["LOW_RUNWAY"],
                            "lager_product_id": req.get("lager_product_id"),
                            "gerichte": self._gerichte(req.get("rezepte")),
                            "gerichte_tage": self._gerichte_tage(req.get("termine")),
                        })

        return lines_data, ausser

    def _gerichte_tage(self, termine: set[tuple[int, date]] | None) -> dict[str, list[str]]:
        if not termine:
            return {}
        namen = dict(self.db.execute(
            select(Recipe.id, Recipe.name).where(Recipe.id.in_({r for r, _ in termine}))
        ).all())
        tage: dict[str, set[date]] = {}
        for rezept_id, tag in termine:
            if namen.get(rezept_id):
                tage.setdefault(namen[rezept_id], set()).add(tag)
        return {name: [t.isoformat() for t in sorted(ts)] for name, ts in sorted(tage.items())}

    def _gerichte(self, rezept_ids: set[int] | None) -> list[str]:
        if not rezept_ids:
            return []
        namen = self.db.execute(
            select(Recipe.name).where(Recipe.id.in_(rezept_ids))
        ).scalars().all()
        return sorted(n for n in namen if n)

    def compute_strategic_info(
        self, date_from: date, days_ahead: int = 3
    ) -> dict[int, StrategicInfo]:
        """Compute strategic shopping info per ingredient_id.

        Returns dict mapping ingredient_id -> StrategicInfo.
        """
        date_to = date_from + timedelta(days=days_ahead)

        # Gather planned slots in window
        planned_slots = list(
            self.db.execute(
                select(MealSlot).where(
                    MealSlot.date >= date_from,
                    MealSlot.date < date_to,
                    MealSlot.planned_recipe_id.isnot(None),
                    MealSlot.status != "eaten",
                )
            ).scalars().all()
        )

        # Count meals per ingredient and sum daily usage
        ing_meals: dict[int, int] = {}  # ingredient_id -> count of meals
        ing_total: dict[int, float] = {}  # ingredient_id -> total amount needed
        ing_unit: dict[int, str] = {}

        for slot in planned_slots:
            ri_rows = list(
                self.db.execute(
                    select(RecipeIngredient).where(
                        RecipeIngredient.recipe_id == slot.planned_recipe_id
                    )
                ).scalars().all()
            )
            for ri in ri_rows:
                if ri.optional_bool:
                    continue
                ing_meals[ri.ingredient_id] = ing_meals.get(ri.ingredient_id, 0) + 1
                ing_total[ri.ingredient_id] = (ing_total.get(ri.ingredient_id, 0)
                                               + ri.amount * haushalt.faktor(slot))
                ing_unit[ri.ingredient_id] = ri.unit

        result: dict[int, StrategicInfo] = {}
        for ing_id, total_amount in ing_total.items():
            meals_count = ing_meals.get(ing_id, 0)
            daily_avg = total_amount / max(days_ahead, 1)

            # Determine primary nutrient
            ing = self.db.get(Ingredient, ing_id)
            primary_nutrient = ""
            if ing and ing.nutrition_per_100:
                n = ing.nutrition_per_100
                nutrients = [
                    (n.get("protein_g", 0) if isinstance(n, dict) else 0, "Protein"),
                    (n.get("carbs_g", 0) if isinstance(n, dict) else 0, "Kohlenhydrate"),
                    (n.get("fat_g", 0) if isinstance(n, dict) else 0, "Fett"),
                ]
                nutrients.sort(key=lambda x: x[0], reverse=True)
                if nutrients[0][0] > 0:
                    primary_nutrient = nutrients[0][1]

            # Impact days: how many days this amount covers
            impact_days = total_amount / daily_avg if daily_avg > 0 else 0

            # Efficiency hint
            name = ing.name_canonical if ing else f"#{ing_id}"
            unit = ing_unit.get(ing_id, "g")
            hint = ""
            if primary_nutrient and impact_days >= 2:
                hint = f"Mit {total_amount:.0f}{unit} {name} deckst du {impact_days:.0f} Tage {primary_nutrient}bedarf"
            elif meals_count > 1:
                hint = f"Für {meals_count} geplante Mahlzeiten benötigt"

            result[ing_id] = StrategicInfo(
                impact_days=round(impact_days, 1),
                impact_meals=meals_count,
                primary_nutrient=primary_nutrient,
                efficiency_hint=hint,
            )

        return result

    def get_weekly_shopping_list(
        self, start_date: date, days: int = 7
    ) -> list[dict]:
        """Aggregate all ingredients needed across planned meals for a date range.

        Groups by ingredient, sums quantities, checks Lager stock,
        and returns a list of items with: ingredient_name, total_needed,
        unit, in_stock, to_buy.

        Der Bestand kommt aus einem Schnappschuss, nicht aus einem Aufruf
        je Zutat: dieselbe Schleife, die beim Erzeugen der Einkaufsliste in
        lagers Anfragedeckel lief (429 je Aufruf, stillschweigend als 0
        gelesen). Anders als dort ist eine unvollstaendige Wochenuebersicht
        keine Katastrophe, deshalb wird hier nicht abgebrochen, sondern
        weitergerechnet wie bisher.
        """
        self.lager.schnappschuss_laden()
        date_to = start_date + timedelta(days=days)

        # Gather planned slots in the range
        planned_slots = list(
            self.db.execute(
                select(MealSlot).where(
                    MealSlot.date >= start_date,
                    MealSlot.date < date_to,
                    MealSlot.planned_recipe_id.isnot(None),
                    MealSlot.status != "eaten",
                )
            ).scalars().all()
        )

        # Aggregate ingredient requirements
        required: dict[int, dict] = {}
        for slot in planned_slots:
            ri_rows = list(
                self.db.execute(
                    select(RecipeIngredient).where(
                        RecipeIngredient.recipe_id == slot.planned_recipe_id
                    )
                ).scalars().all()
            )
            for ri in ri_rows:
                if ri.optional_bool:
                    continue
                ing = self.db.get(Ingredient, ri.ingredient_id)
                entry = required.setdefault(ri.ingredient_id, {
                    "amount": 0.0,
                    "unit": ri.unit,
                    "lager_product_id": ing.lager_product_id if ing else None,
                    "stueck_g": ing.stueck_g if ing else None,
                    "name": ing.name_canonical if ing else f"#{ri.ingredient_id}",
                    "category": ing.category if ing else None,
                })
                entry["amount"] += ri.amount * haushalt.faktor(slot)
                if saison.ausser_saison(ing, slot.date):
                    entry["aus_saison"] = (entry.get("aus_saison", 0.0)
                                           + ri.amount * haushalt.faktor(slot))

        # Build result with stock comparison
        result: list[dict] = []
        for ing_id, req in required.items():
            in_stock = self._get_available_from_lager(
                req.get("lager_product_id"), req["unit"], req.get("stueck_g")
            )
            to_buy, nicht_kaufbar = kaufmenge(req["amount"], req.get("aus_saison", 0.0), in_stock)
            result.append({
                "ingredient_id": ing_id,
                "ingredient_name": req["name"],
                "category": req.get("category") or "",
                "total_needed": round(req["amount"], 1),
                "unit": req["unit"],
                "in_stock": round(in_stock, 1),
                "to_buy": round(to_buy, 1),
                # Fehlt ausser Saison: wird nicht gekauft (app/services/saison.py)
                "ausser_saison": round(nicht_kaufbar, 1),
            })

        # Sort: items to buy first, then alphabetically
        result.sort(key=lambda x: (-x["to_buy"], x["ingredient_name"]))
        self.lager.schnappschuss_verwerfen()
        return result

    # ----- internal -----

    def _get_available_from_lager(self, lager_product_id: int | None, unit: str,
                                  stueck_g: float | None = None) -> float:
        if not lager_product_id:
            return 0.0
        return self.lager.verfuegbar(lager_product_id, unit, stueck_g)

    @staticmethod
    def _suggest_packs(ingredient: Ingredient, needed: float) -> list[int]:
        sizes = [s for s in (ingredient.typical_pack_sizes or []) if isinstance(s, (int, float)) and s > 0]
        if not sizes:
            return []
        sizes_sorted = sorted(sizes, reverse=True)
        packs: list[int] = []
        remaining = needed
        for size in sizes_sorted:
            while remaining >= size - 0.001:  # FIXED: prevent infinite loop
                packs.append(size)
                remaining -= size
        if remaining > 0.001 and sizes_sorted:
            packs.append(sizes_sorted[-1])
        return packs
