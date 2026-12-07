"""Koerperdaten am einen Ort: shell-api (`GET/PATCH /api/me/koerper`).

Entscheid 24.10., Schnitt am 21.11.: Geburtsdatum, Groesse, Gewicht,
Koerperfett und Geschlecht liegen zentral in shell-api; Fitness und MealPrep
lesen von dort. Der Gewichts-**Verlauf** bleibt in Fitness (`body_metric`), das
nach einer Messung den aktuellen Wert dorthin schreibt. Die lokalen Spalten
(`nutzerprofil.koerpergroesse_cm` usw., in MealPrep `user_profile`) bleiben als
Zwischenspeicher, damit keine Berechnung umgebaut werden muss und der Dienst
ohne shell-api weiterrechnet.

Regeln, die man der Kopie nicht ansieht:

* **Zentral gewinnt.** Beim Lesen werden die lokalen Spalten auf den zentralen
  Stand gezogen (`abgleichen`). Damit eine eigene Aenderung nicht vom alten
  zentralen Stand ueberschrieben wird, schreibt jede Aenderung **sofort**
  (`schreiben`); scheitert das, wird fuer diesen Mandanten eine Weile nicht
  gezogen.
* **Leere zentrale Zeile wird gefuellt**, nicht geleert: der erste Dienst, der
  liest, gibt seine Werte hinein (Umzug ohne eigenes Skript).
* **Nie headerlos:** ohne Mandant oder ohne Geheimnis passiert nichts. Ein
  Aufruf ohne `sub` gaebe es nicht, aber ein Fehler hier darf nie die Daten
  eines anderen Kontos treffen.

⚠️ Byte-gleiche Kopie in `docker/mealprep/app/services/koerper_zentral.py`;
nur die Feldzuordnung steht beim Aufrufer.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import time

import httpx

logger = logging.getLogger(__name__)

_ZEITGRENZE_S = 2.0
_MERKDAUER_S = 60.0
_PAUSE_NACH_FEHLER_S = 300.0
FELDER = ("geburtsdatum", "groesse_cm", "gewicht_kg", "koerperfett_pct", "geschlecht")

_gemerkt: dict[str, tuple[float, dict | None]] = {}
_pause_bis: dict[str, float] = {}
_zaehler = {"lesen": 0, "schreiben": 0, "fehler": 0}
_letzter_fehler: str | None = None


def _einstellung(name: str, vorgabe: str) -> str:
    # Beide Dienste fuehren `app.config.settings`; die Umgebung ist der Rueckfall.
    try:
        from app.config import settings
        wert = getattr(settings, name, "") or ""
    except Exception:  # noqa: BLE001
        wert = ""
    return wert or os.environ.get(name, vorgabe)


def _basis() -> str:
    return _einstellung("SHELL_API_BASE_URL", "http://saganta-shell-api:8000").rstrip("/")


def _geheimnis() -> str:
    return _einstellung("SAGANTA_BACKEND_SECRET", "")


def _b64(roh: bytes) -> str:
    return base64.urlsafe_b64encode(roh).rstrip(b"=").decode()


def _token(sub: str) -> str:
    """HS256-JWT fuer shell-api, 60 s gueltig. Gleiches Format wie die BFFs."""
    jetzt = int(time.time())
    kopf = _b64(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    nutzlast = _b64(json.dumps(
        {"iss": "saganta", "sub": sub, "aud": "shell-api", "iat": jetzt, "exp": jetzt + 60},
        separators=(",", ":"),
    ).encode())
    signatur = hmac.new(_geheimnis().encode(), f"{kopf}.{nutzlast}".encode(), hashlib.sha256).digest()
    return f"{kopf}.{nutzlast}.{_b64(signatur)}"


def _fehler(text: str, sub: str) -> None:
    global _letzter_fehler
    _zaehler["fehler"] += 1
    _letzter_fehler = text[:200]
    _pause_bis[sub] = time.monotonic() + _PAUSE_NACH_FEHLER_S
    logger.warning("Koerperdaten zentral: %s", text)


def lesen(sub: str | None) -> dict | None:
    """Zentraler Stand oder None (kein Mandant, kein Geheimnis, nicht erreichbar)."""
    if not sub or not _geheimnis():
        return None
    if time.monotonic() < _pause_bis.get(sub, 0):
        return None
    gemerkt = _gemerkt.get(sub)
    if gemerkt and time.monotonic() - gemerkt[0] < _MERKDAUER_S:
        return gemerkt[1]
    try:
        r = httpx.get(f"{_basis()}/api/me/koerper",
                      headers={"Authorization": f"Bearer {_token(sub)}"}, timeout=_ZEITGRENZE_S)
        r.raise_for_status()
        daten = {k: r.json().get(k) for k in FELDER}
        _zaehler["lesen"] += 1
    except Exception as e:  # noqa: BLE001 -- ohne shell-api rechnet der Dienst lokal weiter
        _fehler(f"lesen: {e}", sub)
        return None
    _gemerkt[sub] = (time.monotonic(), daten)
    return daten


def schreiben(sub: str | None, felder: dict) -> bool:
    """Nur die genannten Felder setzen (PATCH). False, wenn es nicht ankam."""
    felder = {k: v for k, v in felder.items() if k in FELDER}
    if not sub or not _geheimnis() or not felder:
        return False
    try:
        r = httpx.patch(f"{_basis()}/api/me/koerper", json=felder,
                        headers={"Authorization": f"Bearer {_token(sub)}"}, timeout=_ZEITGRENZE_S)
        r.raise_for_status()
        _zaehler["schreiben"] += 1
    except Exception as e:  # noqa: BLE001
        _fehler(f"schreiben: {e}", sub)
        return False
    _gemerkt[sub] = (time.monotonic(), {k: r.json().get(k) for k in FELDER})
    _pause_bis.pop(sub, None)
    return True


def abgleichen(sub: str | None, lokal: dict) -> dict:
    """Gibt die Felder zurueck, die lokal zu aendern sind (zentral gewinnt).

    `lokal` nennt die eigenen Werte in zentraler Benennung. Ist die zentrale
    Zeile ganz leer, werden die eigenen Werte hineingeschrieben und nichts
    geaendert.
    """
    zentral = lesen(sub)
    if zentral is None:
        return {}
    if all(zentral.get(k) is None for k in FELDER):
        vorhanden = {k: v for k, v in lokal.items() if v is not None}
        if vorhanden:
            schreiben(sub, vorhanden)
        return {}
    return {k: zentral[k] for k in lokal if zentral.get(k) is not None and zentral[k] != lokal[k]}


def _vergessen() -> None:
    """Fuer Tests."""
    _gemerkt.clear()
    _pause_bis.clear()
