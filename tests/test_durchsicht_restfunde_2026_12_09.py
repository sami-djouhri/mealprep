"""Restfunde der Logik-Durchsicht vom 2026-12-08, behoben am 2026-12-09.

Jeder Test benennt den Fehler, den es vorher gab; ein roter Test hier heisst,
dass der Fehler zurueck ist.
"""
import sqlite3
from datetime import date

from app.api import routes_planning
from app.db import _set_sqlite_pragma
from app.models import IntakeItem, MealSlot, Recipe, UserProfile
from app.services import tagestakt


def test_alter_commit_weg_stempelt_ortszeit(db, monkeypatch):
    """Vorher: /plan/meal-slots/{id}/commit liess den UTC-server_default stehen,
    eine Mahlzeit nach Mitternacht landete im Vortag (essen.slot_essen hatte
    den Ortszeit-Stempel schon). Makros mal Portionen bleiben: amount und
    nutrients passen dort zusammen, die Tagessumme liest nutrients."""
    r = Recipe(name="Reis pur")
    r.nutrition_per_portion = {"kcal": 420}
    db.add_all([r, UserProfile()])
    db.flush()
    slot = MealSlot(date=date(2026, 12, 9), slot_type="lunch", planned_recipe_id=r.id,
                    status="planned")
    db.add(slot)
    db.commit()

    class _OhneRefresh:
        def __init__(self, *a, **k):
            pass

        def refresh_all_feasibility(self):
            return 0

    monkeypatch.setattr(routes_planning, "PlanningService", _OhneRefresh)
    antwort = routes_planning.commit_slot(slot.id, portions=2, db=db)
    assert antwort["intake_nutrients"] == {"kcal": 840}
    item = db.query(IntakeItem).one()
    assert item.amount == 2
    assert abs((item.timestamp - tagestakt.jetzt()).total_seconds()) < 5
    assert item.timestamp.tzinfo is None


def test_sqlite_wartet_auf_den_tagestakt(tmp_path):
    """Vorher: busy_timeout stand auf der Vorgabe 5 s, ein Request neben dem
    Neu-Abstimmen des Tagestakts scheiterte mit database is locked."""
    con = sqlite3.connect(tmp_path / "t.db")
    try:
        _set_sqlite_pragma(con, None)
        assert con.execute("PRAGMA busy_timeout").fetchone()[0] >= 30000
    finally:
        con.close()
