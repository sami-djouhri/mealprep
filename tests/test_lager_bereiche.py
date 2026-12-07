"""Nur Lebensmittel und Getraenke aus dem Lager werden zu Zutaten.

Anlass: unter "Rezepte > Zutaten" standen Batterien und Allzweckreiniger im
Block "Im Lager vorhanden, hier unbekannt", weil der Abgleich den ganzen
Lager-Katalog las, auch Haushalt und Konsumgueter.
"""

import pytest

from app.domain import DomainError
from app.models import Ingredient
from app.services import lager_abgleich

PRODUKTE = [
    {"id": 1, "name": "Mehl", "default_unit": "g", "bereich": "lebensmittel"},
    {"id": 2, "name": "Allzweckreiniger", "default_unit": "ml", "bereich": "haushalt"},
    {"id": 3, "name": "Batterien AA", "default_unit": "piece", "bereich": "konsumgueter"},
    {"id": 4, "name": "Kaffee", "default_unit": "g", "bereich": "getraenke"},
    # Ohne Feld: lager-Standard, also Lebensmittel.
    {"id": 5, "name": "Salz", "default_unit": "g"},
    {"id": 6, "name": "Ibuprofen", "default_unit": "piece", "bereich": "apotheke"},
]


@pytest.fixture
def lager(mock_lager):
    mock_lager.set_produkte([dict(p) for p in PRODUKTE])
    return mock_lager


def test_haushaltsartikel_fehlen_in_lager_ohne_zutat(db, lager):
    namen = {p.lager_product_name for p in lager_abgleich.produkte_ohne_zutat(db, lager)}
    assert namen == {"Mehl", "Kaffee", "Salz"}


def test_vorschlaege_nur_aus_zutat_bereichen(db, lager):
    db.add(Ingredient(name_canonical="Allzweckreiniger", default_unit="ml",
                      shelf_life_type="MHD"))
    db.add(Ingredient(name_canonical="Kaffee", default_unit="g", shelf_life_type="MHD"))
    db.commit()
    namen = {v.lager_product_name for v in lager_abgleich.vorschlaege(db, lager)}
    assert namen == {"Kaffee"}


def test_uebernehmen_eines_haushaltsartikels_wird_abgelehnt(db, lager):
    with pytest.raises(DomainError) as fehler:
        lager_abgleich.zutat_aus_produkt(db, 2, lager)
    assert fehler.value.details["bereich"] == "haushalt"
    assert db.query(Ingredient).count() == 0


def test_getraenk_wird_uebernommen(db, lager):
    zutat = lager_abgleich.zutat_aus_produkt(db, 4, lager)
    assert zutat.name_canonical == "Kaffee"
    assert zutat.lager_product_id == 4


def test_verknuepfen_nur_mit_zutat_bereichen(db, lager):
    z = Ingredient(name_canonical="Reiniger", default_unit="ml", shelf_life_type="MHD")
    db.add(z)
    db.commit()
    assert lager_abgleich.bekannte_produkt_ids(lager) == {1, 4, 5}
    assert lager_abgleich.uebernehmen(db, [(z.id, 2)], lager) == []
    assert z.lager_product_id is None


def test_nur_putzmittel_im_lager_ist_kein_ausfall(db, mock_lager):
    """Ein Katalog ohne Lebensmittel heisst nicht "lager antwortet nicht"."""
    mock_lager.set_produkte([dict(PRODUKTE[1])])
    assert lager_abgleich.bekannte_produkt_ids(mock_lager) == set()


def test_route_zutat_aus_lager_lehnt_haushalt_mit_422_ab(db, lager, monkeypatch):
    """Direkt gerufen wie in test_recipe_hidden; der DomainError-Handler macht
    daraus 422."""
    import asyncio

    from app.api import routes_inventory
    from app.main import domain_error_handler
    from app.schemas import ZutatAusLagerAnfrage

    monkeypatch.setattr(lager_abgleich, "LagerAdapter", lambda: lager)
    with pytest.raises(DomainError) as fehler:
        routes_inventory.zutat_aus_lager(ZutatAusLagerAnfrage(lager_product_ids=[2]), db)
    antwort = asyncio.run(domain_error_handler(None, fehler.value))
    assert antwort.status_code == 422
    assert db.query(Ingredient).count() == 0
