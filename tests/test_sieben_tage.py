"""Sieben Tage Essen im Haus (Owner 2026-12-04, einkaufsliste/RICHTUNG.md E1 bis E19)."""

from datetime import date, timedelta

import pytest

from app.models import Ingredient, MealSlot, Recipe, RecipeIngredient
from app.schemas import DailyMacroTargets
from app.services import sieben_tage
from app.services.lager_adapter import LagerUnavailable
from app.services.profile import ProfileService

HEUTE = date(2026, 6, 1)


@pytest.fixture(autouse=True)
def _ziel(monkeypatch):
    # Ein Gericht je Tag mit 1000 kcal und 50 g Protein erreicht das Ziel genau.
    monkeypatch.setattr(ProfileService, "derive_daily_targets",
                        lambda self, profile=None: DailyMacroTargets(kcal=1000, protein_g=50))


def _zutat(db, name, pid, kategorie="Getreide", saison=None):
    z = Ingredient(name_canonical=name, category=kategorie, default_unit="g", lager_product_id=pid)
    if saison:
        z.saison = saison
    db.add(z)
    db.flush()
    return z


def _rezept(db, name, zutaten, kcal=1000, protein=50):
    r = Recipe(name=name, cook_time_min=10, portions_default=1, owner_sub=None)
    r.nutrition_per_portion = {"kcal": kcal, "protein_g": protein}
    db.add(r)
    db.flush()
    for z, menge in zutaten:
        db.add(RecipeIngredient(recipe_id=r.id, ingredient_id=z.id, amount=menge, unit="g"))
    db.flush()
    return r


def _woche(db, rezept, tage=7, **mehr):
    for i in range(tage):
        db.add(MealSlot(date=HEUTE + timedelta(days=i), slot_type="lunch", status="planned",
                        planned_recipe_id=rezept.id, **mehr))
    db.flush()


def _rechnen(db, lager):
    return sieben_tage.rechnen(db, lager, HEUTE)


def test_voller_vorrat_deckt_alle_sieben_tage(db, mock_lager):
    reis = _zutat(db, "Reis", 1)
    _woche(db, _rezept(db, "Reispfanne", [(reis, 100)]))
    mock_lager.set_stock(1, "g", 700)
    erg = _rechnen(db, mock_lager)
    assert erg["gedeckt_bis"] == (HEUTE + timedelta(days=6)).isoformat()
    assert erg["zutaten"] == []


def test_vorrat_reicht_drei_tage_der_rest_fehlt(db, mock_lager):
    reis = _zutat(db, "Reis", 1)
    _woche(db, _rezept(db, "Reispfanne", [(reis, 100)]))
    mock_lager.set_stock(1, "g", 300)
    erg = _rechnen(db, mock_lager)
    assert erg["gedeckt_bis"] == (HEUTE + timedelta(days=2)).isoformat()
    (zeile,) = erg["zutaten"]
    assert (zeile["name"], zeile["menge"], zeile["marken"]) == ("Reis", 400, ["automatisch"])
    assert zeile["ab"] == (HEUTE + timedelta(days=3)).isoformat()


def test_abgelaufener_posten_zaehlt_am_essenstag_nicht(db, mock_lager):
    """E4: Vorrat zaehlt nur, wenn er am Essenstag noch gut ist."""
    reis = _zutat(db, "Reis", 1)
    _woche(db, _rezept(db, "Reispfanne", [(reis, 100)]))
    mock_lager.set_posten(1, "g", [(700, HEUTE + timedelta(days=1))])
    erg = _rechnen(db, mock_lager)
    assert erg["gedeckt_bis"] == (HEUTE + timedelta(days=1)).isoformat()
    assert erg["zutaten"][0]["menge"] == 500


def test_aeltestes_mhd_wird_zuerst_verbraucht(db, mock_lager):
    reis = _zutat(db, "Reis", 1)
    _woche(db, _rezept(db, "Reispfanne", [(reis, 100)]))
    # 200 g ohne MHD, 500 g bis Tag 4: zuerst die 500 g, dann die haltbaren.
    mock_lager.set_posten(1, "g", [(200, None), (500, HEUTE + timedelta(days=4))])
    erg = _rechnen(db, mock_lager)
    assert erg["gedeckt_bis"] == (HEUTE + timedelta(days=6)).isoformat()


def test_tagesziel_unter_neunzig_prozent_ist_nicht_gedeckt(db, mock_lager):
    reis = _zutat(db, "Reis", 1)
    _woche(db, _rezept(db, "Reissalat", [(reis, 100)], kcal=880))
    mock_lager.set_stock(1, "g", 700)
    erg = _rechnen(db, mock_lager)
    assert erg["gedeckt_bis"] is None
    assert erg["tage"][0]["ziel_erreicht"] is False and erg["tage"][0]["aus_vorrat"] is True


def test_offene_mahlzeit_ist_nicht_gedeckt(db, mock_lager):
    reis = _zutat(db, "Reis", 1)
    _woche(db, _rezept(db, "Reispfanne", [(reis, 100)]))
    mock_lager.set_stock(1, "g", 700)
    db.add(MealSlot(date=HEUTE + timedelta(days=2), slot_type="dinner", status="planned"))
    db.flush()
    erg = _rechnen(db, mock_lager)
    assert erg["gedeckt_bis"] == (HEUTE + timedelta(days=1)).isoformat()
    assert erg["tage"][2]["offene_mahlzeiten"] == 1


def test_angepinnt_nach_der_woche_kommt_fuer_spaeter(db, mock_lager):
    """E7: angepinnte Gerichte nach den sieben Tagen sofort, markiert mit Tag."""
    reis, lachs = _zutat(db, "Reis", 1), _zutat(db, "Lachs", 2, kategorie="Protein")
    _woche(db, _rezept(db, "Reispfanne", [(reis, 100)]))
    mock_lager.set_stock(1, "g", 700)
    spaeter = HEUTE + timedelta(days=10)
    lachsgericht = _rezept(db, "Lachsteller", [(lachs, 150)])
    db.add(MealSlot(date=spaeter, slot_type="dinner", status="planned",
                    planned_recipe_id=lachsgericht.id, pinned=True))
    # Automatisches nach der Woche zaehlt nicht.
    db.add(MealSlot(date=spaeter, slot_type="lunch", status="planned", planned_recipe_id=lachsgericht.id))
    db.flush()
    erg = _rechnen(db, mock_lager)
    assert erg["gedeckt_bis"] == (HEUTE + timedelta(days=6)).isoformat()
    (zeile,) = erg["zutaten"]
    assert (zeile["name"], zeile["menge"], zeile["marken"]) == ("Lachs", 150, ["fuer_spaeter"])
    assert zeile["gerichte_tage"] == {"Lachsteller": [spaeter.isoformat()]}


def test_angepinnt_in_der_woche_traegt_die_marke(db, mock_lager):
    reis = _zutat(db, "Reis", 1)
    _woche(db, _rezept(db, "Reispfanne", [(reis, 100)]), tage=1, pinned=True)
    erg = _rechnen(db, mock_lager)
    assert erg["zutaten"][0]["marken"] == ["angepinnt"]


def test_ausser_saison_wird_nicht_gekauft(db, mock_lager):
    spargel = _zutat(db, "Spargel", 1, kategorie="Gemüse", saison=[4, 5])
    _woche(db, _rezept(db, "Spargelteller", [(spargel, 200)]), tage=1)
    erg = _rechnen(db, mock_lager)
    assert erg["zutaten"] == []
    assert erg["ausser_saison"][0]["name"] == "Spargel"


def test_grundvorrat_gilt_als_da_und_gegessenes_verbraucht_nichts(db, mock_lager):
    oel, reis = _zutat(db, "Olivenöl", None, kategorie="Fett"), _zutat(db, "Reis", 1)
    r = _rezept(db, "Reispfanne", [(oel, 10), (reis, 100)])
    db.add(MealSlot(date=HEUTE, slot_type="lunch", status="eaten", planned_recipe_id=r.id))
    _woche(db, r, tage=1)  # zweite Portion heute
    mock_lager.set_stock(1, "g", 100)
    erg = _rechnen(db, mock_lager)
    assert erg["zutaten"] == []
    assert erg["tage"][0]["kcal_anteil"] == 2.0


def test_stueck_zutat_nimmt_aus_gramm_posten(db, mock_lager):
    ei = Ingredient(name_canonical="Ei", category="Protein", default_unit="piece",
                    lager_product_id=1, stueck_g=60)
    db.add(ei)
    db.flush()
    r = Recipe(name="Rührei", cook_time_min=5, portions_default=1, owner_sub=None)
    r.nutrition_per_portion = {"kcal": 1000, "protein_g": 50}
    db.add(r)
    db.flush()
    db.add(RecipeIngredient(recipe_id=r.id, ingredient_id=ei.id, amount=2, unit="piece"))
    db.add(MealSlot(date=HEUTE, slot_type="breakfast", status="planned", planned_recipe_id=r.id))
    db.flush()
    mock_lager.set_stock(1, "g", 120)
    assert _rechnen(db, mock_lager)["zutaten"] == []


def test_lager_nicht_messbar_wirft(db, mock_lager):
    mock_lager.ausgefallen = True
    with pytest.raises(LagerUnavailable):
        _rechnen(db, mock_lager)
