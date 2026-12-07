"""KalenderAdapter: eine Sammelanfrage je Bereich und ein kurzer Merker (seit 2026-11-19).

Vorher sieben Einzelabfragen je Dashboard-Poll, dreimal je Seitenaufruf; der
Kalender (0,25 CPU) kam damit nicht mehr zu den Schreibzugriffen der App.
"""

from datetime import date, timedelta

import httpx
import pytest

from app.services import kalender_adapter
from app.services.kalender_adapter import KalenderAdapter


class _Attrappe(KalenderAdapter):
    def __init__(self, handler):
        super().__init__(base_url="http://kalender.test", feed_token="t", timeout=1)
        self.anfragen: list[str] = []

        def _mit_protokoll(request: httpx.Request) -> httpx.Response:
            self.anfragen.append(request.url.path)
            return handler(request)

        self._transport = httpx.MockTransport(_mit_protokoll)

    def _client(self) -> httpx.Client:
        return httpx.Client(base_url=self.base_url, timeout=self.timeout, transport=self._transport)


START = date(2027, 3, 1)  # Montag


def _typen_antwort(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/api/day-type/typen":
        tage = int(request.url.params["tage"])
        start = date.fromisoformat(request.url.params["start"])
        zeilen = []
        for i in range(tage):
            d = start + timedelta(days=i)
            zeilen.append({"date": d.isoformat(), "type": "arbeit" if d.weekday() < 5 else "frei"})
        return httpx.Response(200, json=zeilen)
    if request.url.path == "/api/day-type":
        d = date.fromisoformat(request.url.params["date"])
        return httpx.Response(200, json={"date": d.isoformat(), "type": "schule" if d.weekday() < 5 else "frei"})
    return httpx.Response(404)


@pytest.fixture(autouse=True)
def _leerer_merker():
    kalender_adapter.merker_leeren()
    yield
    kalender_adapter.merker_leeren()


def test_bereich_ist_eine_anfrage():
    a = _Attrappe(_typen_antwort)
    typen = a.get_day_types_range(START, 7)
    assert a.anfragen == ["/api/day-type/typen"]
    assert typen[START] == "arbeit"
    assert typen[START + timedelta(days=5)] == "frei"
    assert len(typen) == 7


def test_alter_kalender_ohne_sammelroute_faellt_auf_einzelabfragen_zurueck():
    def nur_einzel(request):
        if request.url.path == "/api/day-type/typen":
            return httpx.Response(404)
        return _typen_antwort(request)

    a = _Attrappe(nur_einzel)
    typen = a.get_day_types_range(START, 3)
    assert a.anfragen == ["/api/day-type/typen"] + ["/api/day-type"] * 3
    assert typen[START] == "schule"


def test_merker_spart_die_zweite_runde():
    a = _Attrappe(_typen_antwort)
    a.get_day_types_range(START, 7)
    a.get_day_types_range(START, 7)
    assert a.get_day_type(START + timedelta(days=2)) == "arbeit"
    assert a.needs_packed_lunch(START) is True
    assert a.anfragen == ["/api/day-type/typen"]


def test_kalender_weg_heisst_frei():
    def kaputt(request):
        raise httpx.ConnectError("zu")

    a = _Attrappe(kaputt)
    typen = a.get_day_types_range(START, 2)
    assert typen == {START: "frei", START + timedelta(days=1): "frei"}
    # Ein Fehler wird nicht gemerkt: der naechste Aufruf fragt wieder.
    assert kalender_adapter._merker_lesen(START) is None


def test_einzelabfrage_holt_die_woche_mit():
    a = _Attrappe(_typen_antwort)
    for i in range(6):
        a.needs_packed_lunch(START + timedelta(days=i))
    assert a.anfragen == ["/api/day-type/typen"]
