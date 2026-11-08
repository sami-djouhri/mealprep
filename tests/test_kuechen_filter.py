"""Kuechen-Filter: Rezepte, die ein fehlendes Geraet brauchen, werden nicht geplant."""

import json
from datetime import date

from app.models import Ingredient, MealSlot, Recipe, RecipeIngredient, UserProfile
from app.services.meal_decision import MealDecisionEngine


def _rezept(db, name, geraete, zutat):
    r = Recipe(name=name, cook_time_min=10, geraete_json=json.dumps(geraete))
    r.nutrition_per_portion = {"kcal": 300, "protein_g": 20, "carbs_g": 30, "fat_g": 10}
    db.add(r)
    db.flush()
    db.add(RecipeIngredient(recipe_id=r.id, ingredient_id=zutat.id, amount=100, unit="g"))
    db.flush()
    return r


def _aufbau(db, mock_lager):
    zutat = Ingredient(name_canonical="Skyr", default_unit="g", lager_product_id=1)
    db.add(zutat)
    db.flush()
    mock_lager.set_stock(1, "g", 1000)
    shake = _rezept(db, "Shake", ["Standmixer"], zutat)
    bowl = _rezept(db, "Bowl", ["Schüssel"], zutat)
    slot = MealSlot(date=date.today(), slot_type="snack", status="planned")
    db.add(slot)
    db.flush()
    return shake, bowl, slot


def test_ohne_eintrag_im_profil_bleibt_alles_planbar(db, mock_lager):
    shake, bowl, slot = _aufbau(db, mock_lager)
    ids = {r.id for r in MealDecisionEngine(db, lager=mock_lager)._load_candidates()}
    assert ids == {shake.id, bowl.id}


def test_fehlendes_geraet_aus_dem_profil_nimmt_das_rezept_raus(db, mock_lager):
    shake, bowl, slot = _aufbau(db, mock_lager)
    profil = UserProfile()
    profil.fehlende_geraete = ["Standmixer"]
    db.add(profil)
    db.flush()
    engine = MealDecisionEngine(db, lager=mock_lager)
    assert [r.id for r in engine._load_candidates()] == [bowl.id]
    ergebnis = engine.decide_best_for_slot(slot, None)
    assert ergebnis is not None and ergebnis.selected_recipe_id == bowl.id


def test_ausdruecklich_uebergeben_geht_vor_dem_profil(db, mock_lager):
    shake, bowl, slot = _aufbau(db, mock_lager)
    engine = MealDecisionEngine(db, lager=mock_lager, fehlende_geraete={"Schüssel"})
    assert [r.id for r in engine._load_candidates()] == [shake.id]
