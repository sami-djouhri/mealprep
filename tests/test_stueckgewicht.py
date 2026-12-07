"""Stueckgewicht: Zutat in Stueck gegen ein Lager-Produkt in Gramm.

Anlass: Paprika steht im Rezept-Vault in Stueck, im Lager in Gramm (200 g im
Vorrat). Ohne Umrechnung liess sich die Zutat nie verknuepfen. Das
Stueckgewicht (Feld ``stueck_g``) ist derselbe Wert, mit dem die Werkzeuge
im Vault die Naehrwerte rechnen.
"""

from pathlib import Path

import pytest

from app.models import Ingredient
from app.services import lager_abgleich
from app.services import rezept_vault as rv
from app.services.lager_adapter import einheiten_passen
from app.services.meal_decision import MealDecisionEngine
from tests.test_lager_abgleich import LagerMitProdukten
from tests.test_rezept_vault import _schreiben, vault  # noqa: F401


def test_gramm_bestand_zaehlt_als_stueck(mock_lager):
    mock_lager.set_stock(15, "g", 200)
    mock_lager.set_stock(15, "piece", 1)
    assert mock_lager.verfuegbar(15, "piece", 160) == pytest.approx(2.25)


def test_ohne_stueckgewicht_wird_nichts_umgerechnet(mock_lager):
    mock_lager.set_stock(15, "g", 200)
    assert mock_lager.verfuegbar(15, "piece") == 0.0
    # Gramm bleibt Gramm, auch wenn ein Stueckgewicht mitkommt.
    assert mock_lager.verfuegbar(15, "g", 160) == 200


def test_einheiten_passen():
    assert einheiten_passen("g", "g")
    assert not einheiten_passen("piece", "g")
    assert einheiten_passen("piece", "g", 160)
    # Nur die eine Richtung: Gramm-Zutat gegen Stueck-Produkt bleibt ein Konflikt.
    assert not einheiten_passen("g", "piece", 160)
    assert not einheiten_passen("piece", None, 160)


def test_planer_rechnet_mit_umgerechnetem_bestand(db, mock_lager):
    mock_lager.set_stock(15, "g", 320)
    engine = MealDecisionEngine(db, lager=mock_lager)
    assert engine._get_available_cached(15, "piece", 160) == pytest.approx(2.0)


def _paprika(db, stueck_g=None):
    z = Ingredient(name_canonical="Paprika", category="Gemüse", default_unit="piece",
                   shelf_life_type="FRESH", stueck_g=stueck_g)
    db.add(z)
    db.commit()
    return z


def test_vorschlag_mit_stueckgewicht_ist_kein_konflikt(db):
    _paprika(db, stueck_g=160)
    lager = LagerMitProdukten([{"id": 15, "name": "Paprika", "default_unit": "g"}])
    v = lager_abgleich.vorschlaege(db, lager)[0]
    assert v.einheit_gleich is True
    assert "160 g je Stueck" in v.hinweis


def test_vorschlag_ohne_stueckgewicht_bleibt_konflikt(db):
    _paprika(db)
    lager = LagerMitProdukten([{"id": 15, "name": "Paprika", "default_unit": "g"}])
    v = lager_abgleich.vorschlaege(db, lager)[0]
    assert v.einheit_gleich is False
    assert "stueck_g" in v.hinweis


def test_abhilfe_nur_bei_stueck_gegen_gramm(db):
    z = Ingredient(name_canonical="Passierte Tomaten", category="Konserve", default_unit="ml",
                   shelf_life_type="MHD")
    db.add(z)
    db.commit()
    lager = LagerMitProdukten([{"id": 16, "name": "Passierte Tomaten", "default_unit": "g"}])
    v = lager_abgleich.vorschlaege(db, lager)[0]
    assert v.einheit_gleich is False
    assert "stueck_g" not in v.hinweis


def _stueck_zutat(wurzel: Path, zusatz: str, einheit: str = "Stück") -> None:
    _schreiben(wurzel, "zutaten", "Paprika",
               f"---\ntyp: zutat\nkennung: paprika\nkategorie: Gemüse\neinheit: {einheit}\n"
               f"haltbarkeit: FRESH\n{zusatz}---\n")


def test_vault_liest_stueckgewicht(vault):  # noqa: F811
    _stueck_zutat(vault, "stueck_g: 160\n")
    z = next(z for z in rv.lesen(vault).zutaten if z.name == "Paprika")
    assert z.stueck_g == 160.0


@pytest.mark.parametrize("zusatz,einheit,befund", [
    ("stueck_g: 0\n", "Stück", "Zahl ueber 0"),
    ("stueck_g: viel\n", "Stück", "Zahl ueber 0"),
    ("stueck_g: 160\n", "g", "nur bei einheit Stück"),
])
def test_vault_weist_falsches_stueckgewicht_ab(vault, zusatz, einheit, befund):  # noqa: F811
    _stueck_zutat(vault, zusatz, einheit)
    with pytest.raises(rv.VaultFehler) as e:
        rv.lesen(vault)
    assert any(befund in b for b in e.value.befunde)


def test_einspielen_uebernimmt_stueckgewicht(db, vault):  # noqa: F811
    _stueck_zutat(vault, "stueck_g: 160\n")
    rv.einspielen(db, rv.lesen(vault))
    db.commit()
    z = db.query(Ingredient).filter_by(kennung="paprika").one()
    assert z.stueck_g == 160.0
    _stueck_zutat(vault, "")
    bericht = rv.einspielen(db, rv.lesen(vault))
    assert z.stueck_g is None
    assert bericht["zutaten_geaendert"] == 1
