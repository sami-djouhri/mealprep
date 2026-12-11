"""Funde der Logik-Durchsicht vom 2026-12-08 (ZIELBILD 112, Welle INTERNAL).

Jeder Test benennt den Fehler, den es vorher gab; ein roter Test hier heisst,
dass der Fehler zurueck ist.
"""
from datetime import date

import pytest
from pydantic import ValidationError

from app.api import routes_api, routes_planning
from app.domain import DomainError
from app.models import Ingredient, IntakeItem, MealSlot, Recipe, UserProfile
from app.schemas import IngredientCreate, MealSlotUpdate
from app.services import essen, tagestakt
from app.services.shopping import ShoppingService

TAG = date(2026, 12, 8)


@pytest.fixture
def welt(db, monkeypatch):
    monkeypatch.setattr(routes_api, "_build_dashboard_state", lambda *a, **k: {"ok": True})
    r = Recipe(name="Reis pur")
    r.nutrition_per_portion = {"kcal": 420}
    r2 = Recipe(name="Linsen")
    r2.nutrition_per_portion = {"kcal": 380}
    db.add_all([r, r2, UserProfile()])
    db.flush()
    slot = MealSlot(date=TAG, slot_type="lunch", planned_recipe_id=r.id, status="planned")
    db.add(slot)
    db.commit()
    return {"db": db, "slot": slot, "r": r, "r2": r2}


def test_tausch_im_web_nach_gegessen_abgelehnt(welt):
    """Vorher: Tausch setzte "planned", ein zweites "gegessen" buchte doppelt."""
    db, slot = welt["db"], welt["slot"]
    essen.slot_essen(db, slot, lager=None)
    db.commit()
    with pytest.raises(DomainError):
        routes_api.swap_slot(slot.id, routes_api.SwapRequest(recipe_id=welt["r2"].id), db)
    assert db.get(MealSlot, slot.id).status == "eaten"
    assert db.query(IntakeItem).count() == 1


def test_slot_update_nach_gegessen_abgelehnt_und_fremdes_rezept(welt):
    db, slot = welt["db"], welt["slot"]
    with pytest.raises(DomainError):
        routes_planning.update_slot(slot.id, MealSlotUpdate(planned_recipe_id=999999), db)
    with pytest.raises(ValidationError):
        MealSlotUpdate(status="eaten")
    slot.status = "eaten"
    db.commit()
    with pytest.raises(DomainError):
        routes_planning.update_slot(slot.id, MealSlotUpdate(status="planned"), db)


def test_packungsgroesse_null_haengt_nicht(db):
    """Vorher: while remaining >= 0 lief mit size 0 endlos."""
    ing = Ingredient(name_canonical="Nudeln", default_unit="g")
    ing.typical_pack_sizes = [500, 0]
    db.add(ing)
    db.flush()
    packs = ShoppingService(db)._suggest_packs(ing, 1200)
    assert packs == [500, 500, 500]
    with pytest.raises(ValidationError):
        IngredientCreate(name_canonical="x", default_unit="g", typical_pack_sizes=[500, 0])


def test_gegessen_zeitstempel_in_ortszeit(welt):
    db, slot = welt["db"], welt["slot"]
    essen.slot_essen(db, slot, lager=None)
    db.flush()
    item = db.query(IntakeItem).one()
    assert item.timestamp is not None
    assert abs((item.timestamp - tagestakt.jetzt()).total_seconds()) < 5
    assert item.timestamp.tzinfo is None
