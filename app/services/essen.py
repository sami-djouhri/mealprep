"""Eine geplante Mahlzeit als gegessen buchen: im Lager anbrechen, Aufnahme merken.

Gemeinsamer Kern fuer die Web-Oberflaeche (``POST /api/slots/{id}/commit``) und
den Abgleich der App (``app/api/routes_app.py``).

Ein schon gegessener Slot wird nicht noch einmal gebucht. Bis zum
2026-11-02 fehlte diese Pruefung: zweimal abschicken (Doppeltipp, Neuladen,
eine App, die nach einem Abbruch denselben Stapel noch einmal schickt) zog die
Zutaten zweimal vom Lager ab und zaehlte die Mahlzeit doppelt in die Makros.
"""

from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain import DomainError
from app.models import Ingredient, IntakeItem, MealSlot, Recipe, RecipeIngredient
from app.services import haushalt
from app.services.lager_adapter import LagerAdapter

log = logging.getLogger(__name__)


def slot_essen(db: Session, slot: MealSlot, lager: LagerAdapter | None = None) -> bool:
    """Bucht den Slot als gegessen. ``False``, wenn er es schon war.

    Das Abbuchen im Lager ist wie bisher im Web "best effort": ist das Lager
    nicht erreichbar, gilt die Mahlzeit trotzdem als gegessen, und der Fehler
    steht im Protokoll. Committet nicht.
    """
    if slot.status == "eaten":
        return False
    if not slot.planned_recipe_id:
        raise DomainError("Kein Rezept geplant für diesen Slot", {"slot_id": slot.id})
    recipe = db.get(Recipe, slot.planned_recipe_id)
    if not recipe:
        raise DomainError("Rezept nicht gefunden", {"recipe_id": slot.planned_recipe_id})

    lager = lager or LagerAdapter()
    try:
        # Keine Mengen mehr (Owner 2026-11-14): was zum Kochen geoeffnet
        # wurde, gilt im Lager als angebrochen und zaehlt nicht mehr fuer den
        # Mindestbestand. Weg ist es erst, wenn es als aufgebraucht ausgebucht wird.
        produkte = []
        for ri in db.execute(
            select(RecipeIngredient).where(RecipeIngredient.recipe_id == recipe.id)
        ).scalars().all():
            if ri.optional_bool:
                continue
            ing = db.get(Ingredient, ri.ingredient_id)
            if ing and ing.lager_product_id:
                produkte.append(ing.lager_product_id)
        if produkte:
            lager.anbrechen(produkte)
    except Exception as exc:  # noqa: BLE001  wie bisher: Essen zaehlt auch ohne Lager
        log.warning("Anbrechen im Lager gescheitert: %s", exc)

    intake = IntakeItem(source_type="RECIPE_PORTION", source_id=recipe.id, amount=1,
                        unit="portion", meal_slot_id=slot.id)
    intake.nutrients = dict(recipe.nutrition_per_portion or {})
    db.add(intake)
    slot.status = "eaten"
    db.flush()
    return True
