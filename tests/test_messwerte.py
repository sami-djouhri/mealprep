"""`/metrics`: die Gegenrichtung des Lager-Abgleichs als Zahl fuer Prometheus.

Wichtig sind zwei Dinge: die Zahl stimmt mit der Zutatenseite ueberein, und ein
Lager-Ausfall erscheint als fehlende Zahl, nie als 0 (das hiesse „alles
verknuepft").
"""
from __future__ import annotations

import pytest
from sqlalchemy.orm import sessionmaker

from app import messwerte
from app.models import Ingredient
from app.services.lager_adapter import LagerAdapter


class LagerAttrappe(LagerAdapter):
    def __init__(self, produkte, bestand):
        super().__init__(base_url="http://mock-lager", timeout=1)
        self._produkte, self._bestand = produkte, bestand

    def search_products(self, q=None, category=None, limit: int = 500, bereich=None):
        return self._produkte

    def bestand_gesamt(self):
        return self._bestand


PRODUKTE = [
    {"id": 1, "name": "Mehl", "default_unit": "g"},
    {"id": 2, "name": "Salz", "default_unit": "g"},
    {"id": 3, "name": "Reis", "default_unit": "g"},
]


@pytest.fixture
def umgebung(db, monkeypatch):
    db.add(Ingredient(name_canonical="Reis", category="Test", default_unit="g",
                      shelf_life_type="MHD", lager_product_id=3))
    db.add(Ingredient(name_canonical="Paprika", category="Test", default_unit="piece",
                      shelf_life_type="MHD"))
    db.commit()
    monkeypatch.setattr(messwerte, "engine", db.get_bind())
    monkeypatch.setattr(messwerte, "SessionLocal", sessionmaker(bind=db.get_bind()))
    monkeypatch.setattr(messwerte.settings, "DEFAULT_OWNER_SUB", "probe-sub")
    monkeypatch.setattr(messwerte, "_lager_stand", {"zeit": None, "werte": None})
    return lambda: LagerAttrappe(PRODUKTE, {(1, "g"): 500.0, (2, "g"): 0.0})


def _werte(text: str) -> dict[str, float]:
    return {z.split()[0]: float(z.split()[1]) for z in text.splitlines() if z and not z.startswith("#")}


def test_zahlen_stimmen(umgebung, monkeypatch):
    monkeypatch.setattr(messwerte, "_lager_erreichbar", lambda adapter: True)
    w = _werte(messwerte.metriken(jetzt=1000.0, adapter_fabrik=umgebung))
    assert w["mealprep_zutaten"] == 2
    assert w["mealprep_zutaten_ohne_lager"] == 1
    assert w["mealprep_lager_erreichbar"] == 1
    assert w["mealprep_lager_produkte_ohne_zutat"] == 2          # Mehl und Salz
    assert w["mealprep_lager_produkte_ohne_zutat_mit_bestand"] == 1  # nur Mehl


def test_lager_aus_heisst_keine_zahl_statt_null(umgebung, monkeypatch):
    monkeypatch.setattr(messwerte, "_lager_erreichbar", lambda adapter: False)
    w = _werte(messwerte.metriken(jetzt=1000.0, adapter_fabrik=umgebung))
    assert w["mealprep_lager_erreichbar"] == 0
    assert "mealprep_lager_produkte_ohne_zutat" not in w
    assert "mealprep_lager_produkte_ohne_zutat_mit_bestand" not in w


def test_lager_wird_hoechstens_alle_zehn_minuten_gefragt(umgebung, monkeypatch):
    rufe = []
    monkeypatch.setattr(messwerte, "_lager_erreichbar", lambda adapter: rufe.append(1) or True)
    messwerte.metriken(jetzt=1000.0, adapter_fabrik=umgebung)
    w = _werte(messwerte.metriken(jetzt=1300.0, adapter_fabrik=umgebung))
    assert len(rufe) == 1
    assert w["mealprep_lager_messung_alter_sekunden"] == 300
    messwerte.metriken(jetzt=1000.0 + messwerte.LAGER_FRISCH_S, adapter_fabrik=umgebung)
    assert len(rufe) == 2


def test_keine_namen_in_den_metriken(umgebung, monkeypatch):
    monkeypatch.setattr(messwerte, "_lager_erreichbar", lambda adapter: True)
    text = messwerte.metriken(jetzt=1000.0, adapter_fabrik=umgebung)
    for name in ("Mehl", "Salz", "Reis", "Paprika", "probe-sub"):
        assert name not in text
    assert "{" not in text  # keine Labels
