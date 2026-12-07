"""GET /api/dashboard plant nicht mehr (Entscheid 2026-11-01).

Vorher plante jeder GET sieben Tage voraus und erneuerte die Einkaufsliste;
life-ops-api war dadurch unbemerkt der Taktgeber. Jetzt liest der GET, der
POST daneben und der Tagestakt planen.
"""

import inspect
from datetime import date

import pytest

from app.api import routes_api
from app.services import tagestakt


def _aufrufe(monkeypatch):
    gesehen = []

    class Planer:
        def __init__(self, *a, **k):
            pass

        def plan_range(self, tag, tage):
            gesehen.append(("plan_range", tag))

        def update_feasibility(self, tag):
            gesehen.append(("update_feasibility", tag))

    monkeypatch.setattr(routes_api, "PlanningService", Planer)
    return gesehen


def test_planen_ist_pflichtargument():
    p = inspect.signature(routes_api._build_dashboard_state).parameters["planen"]
    assert p.kind is inspect.Parameter.KEYWORD_ONLY
    assert p.default is inspect.Parameter.empty


def test_get_ruft_keinen_planer(db, monkeypatch):
    gesehen = _aufrufe(monkeypatch)
    routes_api.get_dashboard(date(2026, 11, 1), db)
    assert gesehen == []


def test_post_plant(db, monkeypatch):
    gesehen = _aufrufe(monkeypatch)
    routes_api.post_dashboard(date(2026, 11, 1), db)
    assert ("plan_range", date(2026, 11, 1)) in gesehen


def test_tagestakt_merkt_nur_erfolg(monkeypatch):
    """Ein Fehlschlag darf den Tag nicht als erledigt merken."""
    import asyncio

    monkeypatch.setattr(tagestakt, "_zuletzt", None)
    monkeypatch.setattr(tagestakt, "heute", lambda: date(2026, 11, 1))

    def scheitert(tag):
        raise RuntimeError("Lager antwortet nicht")

    monkeypatch.setattr(tagestakt, "einmal_planen", scheitert)

    async def ein_durchlauf():
        async def stopp(_):
            raise asyncio.CancelledError

        monkeypatch.setattr(tagestakt.asyncio, "sleep", stopp)
        with pytest.raises(asyncio.CancelledError):
            await tagestakt.laufen()

    asyncio.run(ein_durchlauf())
    assert tagestakt.faellig(date(2026, 11, 1))

    monkeypatch.setattr(tagestakt, "einmal_planen", lambda tag: None)
    asyncio.run(ein_durchlauf())
    assert not tagestakt.faellig(date(2026, 11, 1))
