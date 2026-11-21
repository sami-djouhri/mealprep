"""Fachliche Messwerte von mealprep fuer Prometheus (`/metrics`).

Warum es diese Datei gibt: mealprep hatte bis zum 2026-11-21 kein `/metrics`
und keinen Prometheus-Job, beobachtet war nur `lifeops_integration_erreichbar`,
also ob der Dienst antwortet. Die am 2026-10-24 gebaute Zahl „Produkte im Lager
ohne Zutat" stand allein auf der Zutatenseite: sie wuchs unbemerkt wieder zu,
sobald im Lager etwas Neues eingebucht wurde. Dieselbe Lage hatte medien vor dem
24.10. und lager vor seinen Fachmetriken.

Ausgegeben wird das Textformat von Hand, wie bei medien: eine Handvoll
Anzahlen rechtfertigt keine neue Abhaengigkeit im Image.

**Nicht gemessen ist nicht 0.** Ist lager nicht erreichbar, fehlen die beiden
Lager-Zahlen ganz, und `mealprep_lager_erreichbar` steht auf 0. Eine 0 hiesse
„alles verknuepft" und waere genau die falsche Entwarnung. ``search_products``
liefert bei einem Ausfall still eine leere Liste, deshalb fragt diese Datei
lagers `/health` vorher selbst.

Gefragt wird lager hoechstens alle ``LAGER_FRISCH_S`` Sekunden. Prometheus
holt alle 30 bis 60 s ab, und jeder Abruf kostete zwei Anfragen in lagers
Deckel von 60 je Minute, in den dieselbe Kette am 2026-09-12 schon einmal
gelaufen ist.

Die Lager-Seite gilt dem Bediener des Hauses (``DEFAULT_OWNER_SUB``), wie die
headerlosen internen Aufrufe auch; ohne ihn gibt es keine Lager-Zahlen.

⚠️ **Keine Produktnamen, keine Kategorien, keine Mandanten-Kennungen in den
Labels.** Was hier steht, liegt danach in Prometheus, in Grafana und in jedem
Backup davon, und der Endpunkt ist ohne Anmeldung erreichbar.
"""

from __future__ import annotations

import logging
import time
from typing import Callable

from sqlalchemy import text

from app.config import settings
from app.db import SessionLocal, engine
from app.services import lager_abgleich
from app.services.lager_adapter import LagerAdapter

log = logging.getLogger("mealprep.messwerte")

LAGER_FRISCH_S = 600.0

_lager_stand: dict = {"zeit": None, "werte": None}


def _lager_erreichbar(adapter: LagerAdapter) -> bool:
    if not adapter.available:
        return False
    try:
        with adapter._client() as c:
            return c.get("/health").status_code == 200
    except Exception as exc:  # noqa: BLE001  (jede Art Ausfall heisst: nicht gemessen)
        log.warning("Lager fuer Messwerte nicht erreichbar: %s", exc)
        return False


def _lager_messen(adapter_fabrik: Callable[[], LagerAdapter]) -> dict | None:
    """Zahlen der Gegenrichtung, ``None`` wenn lager sie nicht liefern kann."""
    if not settings.DEFAULT_OWNER_SUB:
        return None
    adapter = adapter_fabrik()
    if not _lager_erreichbar(adapter):
        return None
    db = SessionLocal()
    db.info["owner_sub"] = settings.DEFAULT_OWNER_SUB
    try:
        fehlend = lager_abgleich.produkte_ohne_zutat(db, adapter)
    finally:
        db.close()
    return {
        "ohne_zutat": len(fehlend),
        "ohne_zutat_mit_bestand": sum(1 for p in fehlend if (p.bestand or 0.0) > 0),
    }


def _lager_werte(jetzt: float, adapter_fabrik: Callable[[], LagerAdapter]) -> tuple[dict | None, float]:
    zeit = _lager_stand["zeit"]
    if zeit is None or jetzt - zeit >= LAGER_FRISCH_S:
        _lager_stand["werte"] = _lager_messen(adapter_fabrik)
        _lager_stand["zeit"] = zeit = jetzt
    return _lager_stand["werte"], jetzt - zeit


def metriken(jetzt: float | None = None, adapter_fabrik: Callable[[], LagerAdapter] | None = None) -> str:
    jetzt = time.monotonic() if jetzt is None else jetzt
    fabrik = adapter_fabrik or (lambda: LagerAdapter(owner_sub=settings.DEFAULT_OWNER_SUB))
    zeilen: list[str] = []

    def messwert(name: str, hilfe: str, wert) -> None:  # noqa: ANN001
        zeilen.append(f"# HELP {name} {hilfe}")
        zeilen.append(f"# TYPE {name} gauge")
        zeilen.append(f"{name} {wert}")

    # Roh an der Engine, nicht ueber das ORM: Zutaten gehoeren allen, und das
    # Mandanten-Scoping der Session soll diese Zahl nicht beruehren.
    with engine.connect() as v:
        zutaten = v.execute(text("SELECT COUNT(*) FROM ingredient")).scalar() or 0
        ohne_lager = v.execute(text(
            "SELECT COUNT(*) FROM ingredient WHERE lager_product_id IS NULL")).scalar() or 0
    messwert("mealprep_zutaten", "Zutaten im Katalog.", zutaten)
    messwert("mealprep_zutaten_ohne_lager", "Zutaten ohne verknuepftes Lager-Produkt.", ohne_lager)

    werte, alter = _lager_werte(jetzt, fabrik)
    messwert("mealprep_lager_erreichbar",
             "1, wenn die Lager-Zahlen gemessen werden konnten. Bei 0 fehlen sie, statt 0 zu zeigen.",
             0 if werte is None else 1)
    messwert("mealprep_lager_messung_alter_sekunden",
             "Sekunden seit der letzten Messung der Lager-Zahlen (hoechstens 600).", round(alter, 1))
    if werte is not None:
        messwert("mealprep_lager_produkte_ohne_zutat",
                 "Produkte im Lager, zu denen es in mealprep keine Zutat gibt.", werte["ohne_zutat"])
        messwert("mealprep_lager_produkte_ohne_zutat_mit_bestand",
                 "Davon mit Bestand: Vorrat, den die Planung nicht sieht.", werte["ohne_zutat_mit_bestand"])
    return "\n".join(zeilen) + "\n"
