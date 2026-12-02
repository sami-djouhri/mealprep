"""Saison je Zutat: ausserhalb nicht einkaufen, was im Lager liegt, verplanen.

Anlass: Spargel gibt es nicht das ganze Jahr. Im November kam er trotzdem auf
die Einkaufsliste, sobald jemand ein Spargelgericht von Hand plante.
"""

from datetime import date

import pytest

from app.models import Ingredient, MealSlot, Recipe, RecipeIngredient, ShoppingRule
from app.services import rezept_vault as rv
from app.services import saison
from app.services.meal_decision import MealDecisionEngine
from app.services.shopping import ShoppingService, kaufmenge
from tests.test_rezept_vault import _schreiben, vault  # noqa: F401

NOVEMBER = date(2026, 11, 30)
MAI = date(2027, 5, 3)


def test_in_saison():
    assert saison.in_saison([], NOVEMBER)
    assert saison.in_saison([4, 5, 6], MAI)
    assert not saison.in_saison([4, 5, 6], NOVEMBER)
    # Ueber den Jahreswechsel: Kuerbis September bis Februar
    assert saison.in_saison([9, 10, 11, 12, 1, 2], date(2027, 1, 10))


@pytest.mark.parametrize("bedarf,aus,bestand,erwartet", [
    (500, 500, 0, (0, 500)),      # nur ausser Saison, nichts da: nichts kaufen
    (500, 500, 200, (0, 300)),    # Bestand wird verplant, Rest nicht gekauft
    (500, 500, 800, (0, 0)),      # alles da
    (10, 4, 2, (6, 2)),           # Bestand deckt zuerst das Unkaufbare
    (10, 4, 5, (5, 0)),
    (10, 0, 3, (7, 0)),           # ganz in der Saison: wie bisher
])
def test_kaufmenge(bedarf, aus, bestand, erwartet):
    assert kaufmenge(bedarf, aus, bestand) == pytest.approx(erwartet)


def _spargel_plan(db, tag, lager_id=30):
    spargel = Ingredient(name_canonical="Spargel (weiß)", category="Gemüse", default_unit="g",
                         shelf_life_type="FRESH", lager_product_id=lager_id)
    spargel.saison = [4, 5, 6]
    reis = Ingredient(name_canonical="Reis", default_unit="g", lager_product_id=31)
    db.add_all([spargel, reis])
    db.flush()
    rezept = Recipe(name="Spargelrisotto", cook_time_min=30)
    db.add(rezept)
    db.flush()
    db.add(RecipeIngredient(recipe_id=rezept.id, ingredient_id=spargel.id, amount=500, unit="g"))
    db.add(RecipeIngredient(recipe_id=rezept.id, ingredient_id=reis.id, amount=100, unit="g"))
    slot = MealSlot(date=tag, slot_type="dinner", status="planned", planned_recipe_id=rezept.id,
                    pinned=True)
    db.add(slot)
    db.flush()
    return spargel, reis, rezept, slot


def test_ausser_saison_nicht_auf_die_liste(db, mock_lager):
    spargel, reis, _, _ = _spargel_plan(db, NOVEMBER)
    zeilen, ausser = ShoppingService(db, lager=mock_lager).fehlend_und_ausser_saison(NOVEMBER, 3)
    assert {z["ingredient_id"] for z in zeilen} == {reis.id}
    assert len(ausser) == 1
    assert ausser[0]["ingredient_id"] == spargel.id
    assert ausser[0]["menge"] == 500
    assert ausser[0]["gerichte"] == ["Spargelrisotto"]


def test_ausser_saison_bestand_wird_verplant(db, mock_lager):
    _spargel_plan(db, NOVEMBER)
    mock_lager.set_stock(30, "g", 600)
    zeilen, ausser = ShoppingService(db, lager=mock_lager).fehlend_und_ausser_saison(NOVEMBER, 3)
    assert ausser == []
    # Auch kein Vorlauf-Nachkauf (LOW_RUNWAY) fuer eine Zutat ohne Saison
    assert all(z["ingredient_id"] != 30 and z["lager_product_id"] != 30 for z in zeilen)
    # und der Planer haelt das Gericht fuer machbar
    engine = MealDecisionEngine(db, lager=mock_lager)
    rezept = db.query(Recipe).filter_by(name="Spargelrisotto").one()
    mock_lager.set_stock(31, "g", 500)
    assert engine._has_required_ingredients(rezept)


def test_in_saison_wie_bisher(db, mock_lager):
    spargel, _, _, _ = _spargel_plan(db, MAI)
    zeilen, ausser = ShoppingService(db, lager=mock_lager).fehlend_und_ausser_saison(
        date(2027, 5, 1), 7)
    assert ausser == []
    assert any(z["ingredient_id"] == spargel.id and z["needed_amount"] == 500 for z in zeilen)


def test_mindestregel_ruht_ausser_saison(db, mock_lager):
    spargel, _, _, _ = _spargel_plan(db, NOVEMBER)
    db.add(ShoppingRule(ingredient_id=spargel.id, min_stock=200, target_stock=500, unit="g"))
    db.flush()
    zeilen, _ = ShoppingService(db, lager=mock_lager).fehlend_und_ausser_saison(NOVEMBER, 3)
    assert all(z["ingredient_id"] != spargel.id for z in zeilen)


def test_wochenliste_nennt_ausser_saison(db, mock_lager):
    spargel, _, _, _ = _spargel_plan(db, NOVEMBER)
    mock_lager.set_stock(30, "g", 200)
    zeilen = ShoppingService(db, lager=mock_lager).get_weekly_shopping_list(NOVEMBER, 7)
    z = next(z for z in zeilen if z["ingredient_id"] == spargel.id)
    assert z["to_buy"] == 0
    assert z["ausser_saison"] == 300


def test_fehlende_zutat_traegt_saison(db, mock_lager):
    spargel, _, rezept, slot = _spargel_plan(db, NOVEMBER)
    engine = MealDecisionEngine(db, lager=mock_lager)
    fehlt = {m["name"]: m for m in engine._get_missing_ingredients(rezept, 1, slot.date)}
    assert fehlt["Spargel (weiß)"]["ausser_saison"] is True
    assert fehlt["Reis"]["ausser_saison"] is False
    fehlt_mai = engine._get_missing_ingredients(rezept, 1, MAI)
    assert not any(m["ausser_saison"] for m in fehlt_mai)


def _zutat(wurzel, zusatz):
    _schreiben(wurzel, "zutaten", "Rhabarber",
               "---\ntyp: zutat\nkennung: rhabarber\nkategorie: Gemüse\neinheit: g\n"
               f"haltbarkeit: FRESH\n{zusatz}---\n")


def test_vault_liest_saison(vault):  # noqa: F811
    _zutat(vault, "saison: [6, 4, 5]\n")
    z = next(z for z in rv.lesen(vault).zutaten if z.name == "Rhabarber")
    assert z.saison == [4, 5, 6]


@pytest.mark.parametrize("zusatz", [
    "saison: []\n", "saison: [0, 5]\n", "saison: [13]\n", "saison: [5, 5]\n",
    "saison: Mai\n", "saison: [true]\n",
    "saison: [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12]\n",
])
def test_vault_weist_falsche_saison_ab(vault, zusatz):  # noqa: F811
    _zutat(vault, zusatz)
    with pytest.raises(rv.VaultFehler) as e:
        rv.lesen(vault)
    assert any("saison" in b for b in e.value.befunde)
