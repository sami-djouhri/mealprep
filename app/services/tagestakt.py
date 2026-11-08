"""Einmal am Tag planen, ausdruecklich statt als Nebenwirkung eines Lesepfads.

Bis zum 2026-11-01 plante ``GET /api/dashboard/{tag}`` bei jedem Aufruf
sieben Tage voraus und loeste damit ``auto_refresh`` der Einkaufsliste aus.
Der eigentliche Taktgeber war dadurch life-ops-api, das den GET taeglich fuer
seine Tagesansicht ruft: in sieben Tagen stand kein einziges POST im Log, und
trotzdem entstand jeden Tag um Mitternacht eine neue Einkaufsliste. Ein Prober
oder Vorablader haette genauso planen koennen. Entscheid 2026-11-01: der
GET liest nur, die App plant beim Oeffnen per POST, und dieser Takt plant
einmal taeglich fuer den Vorgabe-Mandanten, so wie es der Abruf vorher tat.

Nur der Vorgabe-Mandant: genau den traf auch der headerlose Abruf von
life-ops. Andere Mandanten planen, wenn sie die App oeffnen.

Der Tag ist Europe/Berlin, nicht die Uhr des Containers (UTC): sonst plante
der Takt um ein Uhr nachts Ortszeit fuer den Vortag.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime
from zoneinfo import ZoneInfo

from app.config import settings

# uvicorn.error, weil nur dort ein Handler haengt: ueber __name__ verschwand die
# Erfolgszeile (INFO) wortlos, und ob der Takt lief, war am Dienst nicht zu sehen.
log = logging.getLogger("uvicorn.error")

ZONE = ZoneInfo("Europe/Berlin")
PRUEFABSTAND_SEK = 15 * 60

_zuletzt: date | None = None


def heute() -> date:
    return datetime.now(ZONE).date()


def einmal_planen(tag: date) -> None:
    """Plant ab ``tag`` fuer den Vorgabe-Mandanten. Bereits geplante Tage
    ueberspringt ``plan_range`` selbst."""
    from app.db import SessionLocal
    from app.services.kalender_adapter import KalenderAdapter
    from app.services.lager_adapter import LagerAdapter
    from app.services.planning import PlanningService

    db = SessionLocal()
    db.info["owner_sub"] = settings.DEFAULT_OWNER_SUB
    try:
        svc = PlanningService(db, LagerAdapter(), KalenderAdapter())
        svc.plan_range(tag, settings.PLAN_HORIZON_DAYS)
        svc.update_feasibility(tag)
        db.commit()
    finally:
        db.close()


def faellig(jetzt: date) -> bool:
    return _zuletzt != jetzt


async def laufen() -> None:
    """Endlosschleife fuer die Lebensdauer des Dienstes.

    ⚠️ Ein Fehlschlag merkt den Tag **nicht** als erledigt: der naechste
    Durchlauf in einer Viertelstunde versucht es wieder. Ein Lager, das um
    Mitternacht kurz nicht antwortet, kostet sonst einen ganzen Tag Plan.
    """
    global _zuletzt
    while True:
        tag = heute()
        if faellig(tag):
            try:
                await asyncio.to_thread(einmal_planen, tag)
                _zuletzt = tag
                log.info("Tagestakt: ab %s geplant", tag.isoformat())
            except Exception:  # noqa: BLE001 - der Takt darf den Dienst nicht mitnehmen
                log.warning("Tagestakt: Planen ab %s fehlgeschlagen", tag.isoformat(), exc_info=True)
        await asyncio.sleep(PRUEFABSTAND_SEK)
