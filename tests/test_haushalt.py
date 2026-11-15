"""Haushalt: fuer wie viele gekocht wird, und was damit rechnet."""

from datetime import date, timedelta

from app.models import Ingredient, IntakeItem, MealSlot, Recipe, RecipeIngredient, UserProfile
from app.services import haushalt
from app.services.essen import slot_essen
from app.services.meal_decision import MealDecisionEngine
from app.services.shopping import ShoppingService

HEUTE = date(2026, 11, 3)


def _profil(db, personen=2, **regeln):
    p = UserProfile(haushalt_personen=personen)
    p.zu_zweit = regeln
    db.add(p)
    db.flush()
    return p


def _rezept(db, pid=1, menge=100):
    z = Ingredient(name_canonical=f"Zutat {pid}", default_unit="g", lager_product_id=pid)
    db.add(z)
    db.flush()
    r = Recipe(name=f"Gericht {pid}", cook_time_min=10)
    r.nutrition_per_portion = {"kcal": 500, "protein_g": 30}
    db.add(r)
    db.flush()
    db.add(RecipeIngredient(recipe_id=r.id, ingredient_id=z.id, amount=menge, unit="g"))
    db.flush()
    return r


def _slot(db, typ="dinner", tag=HEUTE, rezept=None, **kw):
    s = MealSlot(date=tag, slot_type=typ, status="planned",
                 planned_recipe_id=rezept.id if rezept else None, **kw)
    db.add(s)
    db.flush()
    return s


def test_ohne_haushalt_bleibt_alles_bei_einer_person(db):
    p = UserProfile()
    db.add(p)
    db.flush()
    for typ in haushalt.MAHLZEITEN:
        assert haushalt.personen(p, typ, mitnahme_tag=False) == 1
    assert haushalt.personen(None, "dinner", False) == 1


def test_vorgabe_fuer_zwei():
    p = UserProfile(haushalt_personen=2)
    assert haushalt.personen(p, "breakfast", True) == 2
    assert haushalt.personen(p, "dinner", True) == 2
    assert haushalt.personen(p, "lunch", mitnahme_tag=True) == 1   # Arbeitstag
    assert haushalt.personen(p, "lunch", mitnahme_tag=False) == 2  # frei, Freitag
    assert haushalt.personen(p, "packed_lunch", True) == 1
    assert haushalt.personen(p, "snack", False) == 1


def test_eigene_regel_geht_vor_und_unsinn_heisst_nur_ich(db):
    p = _profil(db, dinner="nie", snack="immer", lunch="quatsch")
    assert haushalt.personen(p, "dinner", False) == 1
    assert haushalt.personen(p, "snack", False) == 2
    assert haushalt.personen(p, "lunch", False) == 1


def test_anwenden_liest_den_mitnahme_tag_an_den_slots_und_laesst_festes_und_gegessenes(db):
    _profil(db)
    arbeit = [_slot(db, "packed_lunch"), _slot(db, "lunch"), _slot(db, "dinner")]
    frei_mittag = _slot(db, "lunch", tag=HEUTE + timedelta(days=4))
    fest = _slot(db, "dinner", tag=HEUTE + timedelta(days=1), personen=1, personen_fest=True)
    gegessen = MealSlot(date=HEUTE + timedelta(days=1), slot_type="breakfast", status="eaten", personen=1)
    db.add(gegessen)
    db.flush()
    haushalt.ab_heute_anwenden(db, HEUTE)
    assert [s.personen for s in arbeit] == [1, 1, 2]
    assert frei_mittag.personen == 2
    assert fest.personen == 1
    assert gegessen.personen == 1


def test_setzen_ist_fest_und_begrenzt(db):
    s = _slot(db)
    haushalt.setzen(s, 99)
    assert s.personen == haushalt.HOECHSTENS and s.personen_fest


def test_machbarkeit_rechnet_fuer_alle(db, mock_lager):
    r = _rezept(db, pid=1, menge=100)
    mock_lager.set_stock(1, "g", 150)
    allein, zu_zweit = _slot(db, personen=1), _slot(db, personen=2)
    engine = MealDecisionEngine(db, lager=mock_lager)
    assert engine.score_all_for_slot(allein, None)[0]["feasible"] is True
    kandidat = engine.score_all_for_slot(zu_zweit, None)[0]
    assert kandidat["feasible"] is False
    assert kandidat["missing_ingredients"][0]["needed"] == 200


def test_reservierung_zaehlt_doppelt(db, mock_lager):
    r = _rezept(db, pid=1, menge=100)
    mock_lager.set_stock(1, "g", 300)
    engine = MealDecisionEngine(db, lager=mock_lager)
    engine.reserve_recipe(r, faktor=2)
    assert engine._get_available_cached(1, "g") == 100


def test_essen_bricht_an_statt_abzuziehen_und_zaehlt_eine_portion(db, mock_lager):
    r = _rezept(db, pid=1, menge=100)
    mock_lager.set_stock(1, "g", 300)
    s = _slot(db, rezept=r, personen=2)
    assert slot_essen(db, s, mock_lager) is True
    assert mock_lager.get_available(1, "g") == 300  # keine Menge (Owner 2026-11-14)
    assert mock_lager.angebrochen == [1]
    aufnahme = db.query(IntakeItem).one()
    assert aufnahme.amount == 1 and aufnahme.nutrients["kcal"] == 500


def test_einkauf_rechnet_fuer_alle(db, mock_lager):
    r = _rezept(db, pid=1, menge=100)
    _slot(db, rezept=r, personen=2)
    _slot(db, typ="snack", rezept=r, personen=1)
    zeilen = ShoppingService(db, lager=mock_lager).fehlende_zutaten(HEUTE, days_ahead=1)
    assert zeilen[0]["bedarf_brutto"] == 300
