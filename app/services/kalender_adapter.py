"""HTTP client for the Kalender service (day-type lookups)."""

from __future__ import annotations

import logging
import time
from datetime import date, timedelta

import httpx

from app.config import settings

log = logging.getLogger(__name__)


#: Wie lange eine Kalender-Antwort gilt. Der Tagestyp aendert sich selten,
#: und jeder Dashboard-Poll fragte dieselben sieben Tage neu.
MERKER_SEKUNDEN = 300
#: So viele Tage holt eine Einzelabfrage mit.
VORAUS_TAGE = 7
_merker: dict[date, tuple[float, str]] = {}


def _merker_lesen(day: date) -> str | None:
    eintrag = _merker.get(day)
    if eintrag is None:
        return None
    seit, typ = eintrag
    if time.monotonic() - seit > MERKER_SEKUNDEN:
        _merker.pop(day, None)
        return None
    return typ


def _merker_schreiben(typen: dict[date, str]) -> None:
    jetzt = time.monotonic()
    for d, typ in typen.items():
        _merker[d] = (jetzt, typ)


def merker_leeren() -> None:
    """Fuer Tests und nach einem Tagestyp-Wechsel, der sofort gelten soll."""
    _merker.clear()


class KalenderAdapter:
    def __init__(
        self,
        base_url: str | None = None,
        feed_token: str | None = None,
        timeout: int | None = None,
    ):
        url = base_url or settings.KALENDER_BASE_URL
        self.base_url = url.rstrip("/") if url else ""
        self.feed_token = feed_token or settings.KALENDER_FEED_TOKEN
        self.timeout = timeout or settings.KALENDER_TIMEOUT_SEC

    @property
    def available(self) -> bool:
        return bool(self.base_url and self.feed_token)

    def _client(self) -> httpx.Client:
        return httpx.Client(
            base_url=self.base_url,
            timeout=self.timeout,
            headers={"Accept": "application/json"},
        )

    def _fetch_day_type(self, client: httpx.Client, day: date) -> str:
        resp = client.get(
            "/api/day-type",
            params={"date": day.isoformat(), "token": self.feed_token},
        )
        resp.raise_for_status()
        return resp.json().get("type", "frei")

    def _fetch_day_types_typen(self, client: httpx.Client, start: date, days: int) -> dict[date, str] | None:
        """Eine Anfrage fuer den ganzen Bereich (`/api/day-type/typen`, Kalender seit 2026-11-19).

        None, wenn der Kalender die Route noch nicht kennt (404): dann faellt
        der Aufrufer auf die Einzelabfragen zurueck.
        """
        resp = client.get(
            "/api/day-type/typen",
            params={"start": start.isoformat(), "tage": days, "token": self.feed_token},
        )
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        result: dict[date, str] = {}
        for zeile in resp.json():
            try:
                result[date.fromisoformat(zeile["date"])] = zeile.get("type", "frei")
            except (KeyError, TypeError, ValueError):
                continue
        return result

    def get_day_type(self, day: date) -> str:
        """Return day type for a date. Defaults to 'frei' on error."""
        if not self.available:
            return "frei"
        gemerkt = _merker_lesen(day)
        if gemerkt is not None:
            return gemerkt
        # Gleich die Woche ab diesem Tag holen: der Planer legt beim Start Tag
        # fuer Tag die Mahlzeiten an und fragte dabei jeden Tag einzeln.
        return self.get_day_types_range(day, VORAUS_TAGE).get(day, "frei")

    def get_day_types_range(self, start: date, days: int = 7) -> dict[date, str]:
        """Return day types for a range of dates.

        Seit 2026-11-19 EINE Anfrage fuer den Bereich statt einer je Tag: der
        Kalender laeuft mit 0,25 CPU, und sieben Einzelabfragen je
        Dashboard-Poll (dreimal je Seitenaufruf, 50 in einer Minute gemessen)
        verdraengten dort die Schreibzugriffe der Kalender-App (502 im BFF).
        Kennt der Kalender die Sammelroute nicht (404), wie vorher je Tag ueber
        EINEN Client. Pro-Tag fail-soft ('frei'); faellt der Client-Aufbau ganz
        aus, alle 'frei'. Antworten werden `MERKER_SEKUNDEN` lang behalten.
        """
        result: dict[date, str] = {}
        if not self.available:
            for i in range(days):
                result[start + timedelta(days=i)] = "frei"
            return result
        tage = [start + timedelta(days=i) for i in range(days)]
        fehlend = []
        for d in tage:
            gemerkt = _merker_lesen(d)
            if gemerkt is None:
                fehlend.append(d)
            else:
                result[d] = gemerkt
        if not fehlend:
            return result
        try:
            with self._client() as c:
                gesammelt = self._fetch_day_types_typen(c, fehlend[0], (fehlend[-1] - fehlend[0]).days + 1)
                if gesammelt is not None:
                    for d in fehlend:
                        result[d] = gesammelt.get(d, "frei")
                else:
                    for d in fehlend:
                        try:
                            result[d] = self._fetch_day_type(c, d)
                        except (httpx.HTTPError, Exception) as exc:
                            log.warning("Kalender day-type %s: %s", d, exc)
                            result[d] = "frei"
        except (httpx.HTTPError, Exception) as exc:
            log.warning("Kalender range nicht erreichbar: %s", exc)
            for d in fehlend:
                result.setdefault(d, "frei")
            return result
        _merker_schreiben({d: result[d] for d in fehlend})
        return result

    def needs_packed_lunch(self, day: date) -> bool:
        """True if day is 'arbeit' and NOT Friday (short day)."""
        if day.weekday() == 4:  # Friday
            return False
        return self.get_day_type(day) == "arbeit"
