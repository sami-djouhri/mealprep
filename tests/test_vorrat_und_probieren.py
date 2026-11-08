"""Planer: nur vorschlagen, was der Vorrat hergibt; Probierliste (Owner 2026-11-06)."""

from datetime import date

from app.models import Ingredient, MealSlot, Recipe, RecipeIngredient, UserProfile, VorliebeUrteil
from app.services.meal_decision import PROBIER_BONUS, MealDecisionEngine


def _rezept(db, name, zutat, menge=100):
    r = Recipe(name=name, cook_time_min=10, portions_default=1)
    r.nutrition_per_portion = {"kcal": 400, "protein_g": 25, "carbs_g": 40, "fat_g": 12, "fiber_g": 3}
    db.add(r)
    db.flush()
    db.add(RecipeIngredient(recipe_id=r.id, ingredient_id=zutat.id, amount=menge, unit="g"))
    db.flush()
    return r


def _slot(db):
    s = MealSlot(date=date.today(), slot_type="lunch", status="planned")
    db.add(s)
    db.flush()
    return s


def test_nichts_im_vorrat_heisst_kein_vorschlag(db, mock_lager):
    reis = Ingredient(name_canonical="Reis", category="Getreide", default_unit="g", lager_product_id=1)
    db.add(reis)
    db.flush()
    _rezept(db, "Reispfanne", reis)
    # Lager gemessen, Reis fehlt.
    result = MealDecisionEngine(db, lager=mock_lager).decide_best_for_slot(_slot(db), None)
    assert result is None


def test_lager_nicht_messbar_bleibt_beim_rueckfall(db, mock_lager):
    reis = Ingredient(name_canonical="Reis", category="Getreide", default_unit="g", lager_product_id=1)
    db.add(reis)
    db.flush()
    r = _rezept(db, "Reispfanne", reis)
    mock_lager.ausgefallen = True
    result = MealDecisionEngine(db, lager=mock_lager).decide_best_for_slot(_slot(db), None)
    assert result is not None and result.selected_recipe_id == r.id


def test_gewuerz_gilt_als_vorhanden(db, mock_lager):
    paprika = Ingredient(name_canonical="Paprikapulver", category="Gewürz", default_unit="g", lager_product_id=2)
    db.add(paprika)
    db.flush()
    r = _rezept(db, "Paprikaflocken", paprika, menge=5)
    result = MealDecisionEngine(db, lager=mock_lager).decide_best_for_slot(_slot(db), None)
    assert result is not None and result.selected_recipe_id == r.id


def test_probiergericht_kommt_bis_zum_wochensoll_zum_zug(db, mock_lager):
    reis = Ingredient(name_canonical="Reis", category="Getreide", default_unit="g", lager_product_id=1)
    db.add(reis)
    db.flush()
    mock_lager.set_stock(1, "g", 5000)
    bekannt = _rezept(db, "Bekannt", reis)
    neu = _rezept(db, "Unbekannt", reis)
    db.add(UserProfile(probier_pro_woche=1))
    # Beide gleich gut; nur das zweite bekam „kenn ich nicht".
    db.add(VorliebeUrteil(ziel="rezept", art="kenne_nicht", a_id=neu.id))
    db.flush()
    erste = MealDecisionEngine(db, lager=mock_lager).decide_best_for_slot(_slot(db), None)
    assert erste.selected_recipe_id == neu.id
    vorsprung = erste.score_breakdown[str(neu.id)].total - erste.score_breakdown[str(bekannt.id)].total
    assert vorsprung >= PROBIER_BONUS - 0.01
    # Ist es eingeplant, ist das Soll der Woche erfuellt.
    s = _slot(db)
    s.planned_recipe_id = neu.id
    db.flush()
    zweite = MealDecisionEngine(db, lager=mock_lager).decide_best_for_slot(_slot(db), None, exclude_recipe_ids=set())
    rest = zweite.score_breakdown[str(neu.id)].total - zweite.score_breakdown[str(bekannt.id)].total
    assert rest < PROBIER_BONUS / 2, "nach erfuelltem Wochensoll kein Vorsprung mehr"
