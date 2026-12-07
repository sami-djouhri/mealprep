"""Shared test fixtures: in-memory SQLite session + MockLagerAdapter."""

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.models import *  # noqa: F401,F403
from app.services.lager_adapter import LagerAdapter


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:")

    @event.listens_for(engine, "connect")
    def _set_pragma(dbapi_conn, _):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    session = Session()
    try:
        yield session
    finally:
        session.close()


class MockLagerAdapter(LagerAdapter):
    """In-memory mock that replaces HTTP calls with dictionary lookups.

    Diese Attrappe ist zweimal zur Fehlerquelle geworden, nicht zur
    Absicherung: ``search_products`` und ``list_stock`` gaben hier eine Liste
    zurueck, waehrend lager paginiert antwortet, und die Tests waren gruen,
    obwohl der echte Aufruf gescheitert waere. Deshalb gilt hier: die
    Signaturen muessen zum echten Adapter passen (``test_attrappe_treu.py``
    prueft das), und wo lager eine Form liefert, liefert die Attrappe
    dieselbe.
    """

    def __init__(self):
        super().__init__(base_url="http://mock-lager", timeout=1)
        self._stock: dict[tuple[int, str], float] = {}
        self._posten: dict[tuple[int, str], list] = {}
        self._expiring: list[dict] = []
        self._critical: list[dict] = []
        self._forecast: list[dict] = []
        self.angebrochen: list[int] = []
        #: Verbrauchsraten je Produkt, wie sie der Sammelabruf liefert.
        self._raten_daten: dict[int, dict] = {}
        #: Produktkatalog, wie ihn `/api/products` liefert (ausgepackt).
        self._produkte: list[dict] = []
        #: Auf True setzen, um einen Lager-Ausfall nachzustellen.
        self.ausgefallen = False

    def set_stock(self, product_id: int, unit: str, qty: float) -> None:
        self._stock[(product_id, unit)] = qty

    def set_expiring(self, entries: list[dict]) -> None:
        self._expiring = entries

    def set_critical(self, entries: list[dict]) -> None:
        self._critical = entries

    def set_forecast(self, entries: list[dict]) -> None:
        self._forecast = entries

    def set_turnover(self, product_id: int, avg_daily: float, unit: str = "g") -> None:
        self._raten_daten[product_id] = {"avg_daily": avg_daily, "unit": unit}

    # Override query methods
    def get_available(self, product_id: int, unit: str = "g") -> float:
        return self._stock.get((product_id, unit), 0.0)

    def get_expiring(self, days: int = 7) -> list[dict]:
        return self._expiring

    def set_verplanen(self, entries: list[dict]) -> None:
        self._verplanen = entries

    def get_verplanen(self) -> list[dict]:
        return getattr(self, "_verplanen", [])

    def search_products(self, q=None, category=None, limit: int = 500,
                        bereich=None) -> list[dict]:
        # Wie lager: ohne ``bereich`` alles, mit ihm nur dieser Bereich; ein
        # Produkt ohne Feld ist Lebensmittel (Standard in lager/app/models.py).
        if bereich is None:
            return list(self._produkte)
        return [p for p in self._produkte
                if (p.get("bereich") or "lebensmittel") == bereich]

    def set_produkte(self, produkte: list[dict]) -> None:
        self._produkte = produkte

    def bestand_gesamt(self) -> dict[tuple[int, str], float] | None:
        if self.ausgefallen:
            return None
        return dict(self._stock)

    def set_posten(self, product_id: int, unit: str, posten: list[tuple[float, object]]) -> None:
        """Posten mit MHD; die Summe gilt auch fuer ``set_stock``-Leser."""
        self._posten[(product_id, unit)] = list(posten)
        self._stock[(product_id, unit)] = sum(m for m, _ in posten)

    def bestand_posten(self):
        if self.ausgefallen:
            return None
        return {k: list(self._posten.get(k, [(v, None)])) for k, v in self._stock.items() if v > 0}

    def verbrauchsraten(self, days: int = 30) -> dict[int, dict] | None:
        if self.ausgefallen:
            return None
        return dict(self._raten_daten)

    def get_turnover(self, product_id: int, days: int = 30) -> dict:
        # Nachgebaut statt geerbt: sonst versucht das Original einen echten
        # HTTP-Aufruf, sobald ein Test `get_turnover` ohne `raten_laden` ruft.
        quelle = self._raten if self._raten is not None else self._raten_daten
        return quelle.get(product_id, {"avg_daily": 0, "unit": ""})

    def get_critical(self) -> list[dict]:
        return self._critical

    # Override mutation methods
    def anbrechen(self, product_ids, source="mealprep") -> list[dict]:
        self.angebrochen.extend(product_ids)
        return [{"product_id": p, "ergebnis": "angebrochen", "stock_entry_id": None}
                for p in product_ids]

    def get_expiry_forecast(self) -> list[dict]:
        return self._forecast


class MockFitnessAdapter:
    """Attrappe fuer den Fitness-Anschluss.

    Absichtlich keine Unterklasse von ``FitnessAdapter``: hier wird nur
    festgelegt, was fitness antwortet, und jede Methode, die mealprep
    braucht, muss bewusst hier stehen. ``test_attrappe_treu.py`` haelt die
    Signaturen gegen das Original.
    """

    def __init__(self, niveau=None, trainingstag=None, erreichbar: bool = True):
        self.available = True
        self._niveau = niveau
        self._trainingstag = trainingstag
        self._erreichbar = erreichbar

    def aktivitaetsniveau(self) -> dict | None:
        return self._niveau if self._erreichbar else None

    def ist_trainingstag(self, tag) -> dict:
        if not self._erreichbar:
            return {"training": False, "quelle": "keine", "erreichbar": False}
        if self._trainingstag is None:
            return {"training": False, "quelle": "keine", "erreichbar": True}
        return dict(self._trainingstag)

    def tageskontext(self, tag) -> dict:
        if not self._erreichbar:
            return {"reachable": False, "planned_day": None, "workouts": []}
        return {"reachable": True, "planned_day": None, "workouts": []}


@pytest.fixture
def mock_lager():
    return MockLagerAdapter()


@pytest.fixture(autouse=True)
def _koerper_zentral_aus(monkeypatch):
    """Kein Test spricht shell-api an, ausser er stellt den Baustein selbst ein."""
    from app.services import koerper_zentral

    koerper_zentral._vergessen()
    monkeypatch.setattr(koerper_zentral, "_geheimnis", lambda: "")
    yield
    koerper_zentral._vergessen()
