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
import hashlib
import logging
import threading
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from app.config import settings

# uvicorn.error, weil nur dort ein Handler haengt: ueber __name__ verschwand die
# Erfolgszeile (INFO) wortlos, und ob der Takt lief, war am Dienst nicht zu sehen.
log = logging.getLogger("uvicorn.error")

ZONE = ZoneInfo("Europe/Berlin")
PRUEFABSTAND_SEK = 15 * 60

_zuletzt: date | None = None
#: Fingerabdruck des Lagerbestands beim letzten Neu-Abstimmen.
_bestand_zuletzt: str | None = None
#: Planen und Neu-Abstimmen nie gleichzeitig (Takt und Vault-Abgleich laufen in Threads).
_sperre = threading.Lock()


def heute() -> date:
    return datetime.now(ZONE).date()


def jetzt() -> datetime:
    """Ortszeit ohne Zone, passend zu den DateTime-Spalten.

    Der Container laeuft auf UTC (kein TZ gesetzt): `datetime.now()` und der
    server_default `CURRENT_TIMESTAMP` liegen beide eine bis zwei Stunden vor
    der Ortszeit. Ein Abendessen um 00:30 landete so im Vortag und fehlte im
    Tagesstand (gemessen 2026-12-08 in der Durchsicht). Tage werden ueberall
    mit `heute()` in Europe/Berlin gerechnet, also gehoert der Zeitstempel
    auch dorthin."""
    return datetime.now(ZONE).replace(tzinfo=None)


def einmal_planen(tag: date) -> None:
    """Plant ab ``tag`` fuer den Vorgabe-Mandanten. Bereits geplante Tage
    ueberspringt ``plan_range`` selbst."""
    from app.db import SessionLocal
    from app.services.kalender_adapter import KalenderAdapter
    from app.services.lager_adapter import LagerAdapter
    from app.services.planning import PlanningService

    with _sperre:
        db = SessionLocal()
        db.info["owner_sub"] = settings.DEFAULT_OWNER_SUB
        try:
            svc = PlanningService(db, LagerAdapter(), KalenderAdapter())
            svc.plan_range(tag, settings.PLAN_HORIZON_DAYS)
            svc.update_feasibility(tag)
            db.commit()
        finally:
            db.close()


def neu_abstimmen(grund: str) -> dict:
    """Plan ab morgen neu auf Vorrat und Rezepte abstimmen (Owner 2026-11-08).

    Heute bleibt, wie es ist: vielleicht ist schon aufgetaut oder eingekauft.
    Nur der Vorgabe-Mandant, wie beim Tagestakt.
    """
    from app.db import SessionLocal
    from app.services.kalender_adapter import KalenderAdapter
    from app.services.lager_adapter import LagerAdapter
    from app.services.planning import PlanningService

    from app.services import lager_abgleich

    ab = heute() + timedelta(days=1)
    with _sperre:
        db = SessionLocal()
        db.info["owner_sub"] = settings.DEFAULT_OWNER_SUB
        try:
            lager = LagerAdapter()
            # Zuerst verknuepfen: ein eben eingebuchtes Produkt soll schon zaehlen.
            verknuepft = lager_abgleich.automatisch_verknuepfen(db, lager)
            if verknuepft:
                db.flush()
                log.info("Automatisch mit dem Lager verknuepft: %s", ", ".join(verknuepft))
            bericht = PlanningService(db, lager, KalenderAdapter()).neu_abstimmen(
                ab, heute() + timedelta(days=settings.PLAN_HORIZON_DAYS))
            bericht["verknuepft"] = verknuepft
            db.commit()
        finally:
            db.close()
    log.info("Neu abgestimmt (%s): %s", grund, bericht)
    return bericht


def bestand_fingerabdruck() -> str | None:
    """Fingerabdruck des Lagerbestands, None wenn das Lager nicht antwortet."""
    from app.services.lager_adapter import LagerAdapter

    bestand = LagerAdapter().bestand_gesamt()
    if bestand is None:
        return None
    roh = repr(sorted((k, round(v, 3)) for k, v in bestand.items()))
    return hashlib.sha256(roh.encode()).hexdigest()


def bestand_pruefen() -> None:
    """Hat sich der Vorrat geaendert (Einkauf eingebucht, verbraucht, weggeworfen),
    wird neu abgestimmt. Der erste Blick nach dem Start stimmt auch ab: ein Einkauf
    waehrend eines Neustarts ginge sonst verloren, und ohne spuerbaren Vorteil
    aendert das Abstimmen ohnehin nichts."""
    global _bestand_zuletzt
    fp = bestand_fingerabdruck()
    if fp is None or fp == _bestand_zuletzt:
        return
    neu_abstimmen("Lagerbestand geaendert")
    _bestand_zuletzt = fp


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
        try:
            await asyncio.to_thread(bestand_pruefen)
        except Exception:  # noqa: BLE001
            log.warning("Tagestakt: Neu-Abstimmen nach Bestandsaenderung fehlgeschlagen", exc_info=True)
        await asyncio.sleep(PRUEFABSTAND_SEK)
