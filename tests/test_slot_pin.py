"""Fixieren im Web: Route /api/slots/{id}/pin setzt und loest, gegessen bleibt unberuehrt."""
from datetime import date

import pytest

from app.api import routes_api
from app.domain import DomainError
from app.models import MealSlot, Recipe, UserProfile

TAG = date(2026, 11, 2)


@pytest.fixture
def welt(db, monkeypatch):
    monkeypatch.setattr(routes_api, "_build_dashboard_state", lambda *a, **k: {"ok": True})
    r = Recipe(name="Reis pur")
    r.nutrition_per_portion = {"kcal": 420}
    db.add_all([r, UserProfile()])
    db.flush()
    slot = MealSlot(date=TAG, slot_type="lunch", planned_recipe_id=r.id, status="planned")
    leer = MealSlot(date=TAG, slot_type="dinner", status="planned")
    db.add_all([slot, leer])
    db.commit()
    return {"db": db, "slot": slot, "leer": leer}


def test_fixieren_und_loesen(welt):
    db, slot = welt["db"], welt["slot"]
    routes_api.slot_pin(slot.id, routes_api.PinAn(an=True), db)
    assert db.get(MealSlot, slot.id).pinned is True
    routes_api.slot_pin(slot.id, routes_api.PinAn(an=False), db)
    assert db.get(MealSlot, slot.id).pinned is False


def test_ohne_rezept_nicht_fixierbar(welt):
    with pytest.raises(DomainError):
        routes_api.slot_pin(welt["leer"].id, routes_api.PinAn(an=True), welt["db"])


def test_gegessen_bleibt(welt):
    db, slot = welt["db"], welt["slot"]
    slot.status = "eaten"
    db.commit()
    with pytest.raises(DomainError):
        routes_api.slot_pin(slot.id, routes_api.PinAn(an=False), db)


def test_unbekannter_slot(welt):
    with pytest.raises(DomainError):
        routes_api.slot_pin(99999, routes_api.PinAn(an=True), welt["db"])
