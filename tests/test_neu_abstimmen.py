"""Neu abstimmen, wenn Vorrat oder Rezepte sich aendern (Owner 2026-11-08)."""

from datetime import date, timedelta

from app.models import Ingredient, MealSlot, Recipe, RecipeIngredient, UserProfile, VorliebeUrteil
from app.services.planning import PlanningService

HEUTE = date.today()
MORGEN = HEUTE + timedelta(days=1)


def _zutat(db, name, pid):
    z = Ingredient(name_canonical=name, category="Getreide", default_unit="g", lager_product_id=pid)
    db.add(z)
    db.flush()
    return z


def _rezept(db, name, zutat):
    r = Recipe(name=name, cook_time_min=10, portions_default=1, owner_sub=None)
    r.nutrition_per_portion = {"kcal": 400, "protein_g": 25, "carbs_g": 40, "fat_g": 12, "fiber_g": 3}
    r.tags = ["mittagessen"]
    db.add(r)
    db.flush()
    db.add(RecipeIngredient(recipe_id=r.id, ingredient_id=zutat.id, amount=100, unit="g"))
    db.flush()
    return r


def _slot(db, tag, rezept, **mehr):
    s = MealSlot(date=tag, slot_type="lunch", status="planned", planned_recipe_id=rezept.id, **mehr)
    db.add(s)
    db.flush()
    return s


def _abstimmen(db, lager):
    return PlanningService(db, lager).neu_abstimmen(MORGEN, HEUTE + timedelta(days=7))


def _zwei_rezepte(db, lager):
    reis, nudeln = _zutat(db, "Reis", 1), _zutat(db, "Nudeln", 2)
    lager.set_stock(1, "g", 5000)
    lager.set_stock(2, "g", 5000)
    return _rezept(db, "Reispfanne", reis), _rezept(db, "Nudelpfanne", nudeln)


def test_nicht_mehr_machbares_gericht_wird_getauscht(db, mock_lager):
    alt, neu = _zwei_rezepte(db, mock_lager)
    mock_lager.set_stock(1, "g", 0)  # Reis aufgebraucht
    s = _slot(db, MORGEN, alt)
    bericht = _abstimmen(db, mock_lager)
    assert s.planned_recipe_id == neu.id
    assert bericht["getauscht"] == 1


def test_gleichwertiges_bleibt_stehen(db, mock_lager):
    alt, _ = _zwei_rezepte(db, mock_lager)
    s = _slot(db, MORGEN, alt)
    bericht = _abstimmen(db, mock_lager)
    assert s.planned_recipe_id == alt.id
    assert bericht["getauscht"] == 0


def test_spuerbar_besseres_neues_rezept_kommt_in_den_plan(db, mock_lager):
    alt, neu = _zwei_rezepte(db, mock_lager)
    # Das zweite steht auf der Probierliste: deutlicher Vorsprung im Gesamtwert.
    db.add(UserProfile(probier_pro_woche=1))
    db.add(VorliebeUrteil(ziel="rezept", art="kenne_nicht", a_id=neu.id))
    s = _slot(db, MORGEN, alt)
    _abstimmen(db, mock_lager)
    assert s.planned_recipe_id == neu.id


def test_festgesteckt_und_heute_bleiben(db, mock_lager):
    alt, _ = _zwei_rezepte(db, mock_lager)
    mock_lager.set_stock(1, "g", 0)
    fest = _slot(db, MORGEN, alt, pinned=True)
    heute = _slot(db, HEUTE, alt)
    bericht = _abstimmen(db, mock_lager)
    assert (fest.planned_recipe_id, heute.planned_recipe_id) == (alt.id, alt.id)
    assert bericht["getauscht"] == 0


def test_ohne_vorrat_wird_der_tag_geleert(db, mock_lager):
    """Owner 2026-11-06: der Planer schlaegt nur vor, was da ist."""
    alt, _ = _zwei_rezepte(db, mock_lager)
    mock_lager.set_stock(1, "g", 0)
    mock_lager.set_stock(2, "g", 0)
    s = _slot(db, MORGEN, alt)
    bericht = _abstimmen(db, mock_lager)
    assert s.planned_recipe_id is None
    assert bericht["geleert"] == 1


def test_frueherer_tag_verbraucht_den_vorrat_zuerst(db, mock_lager):
    """Heute geplanter Reis zaehlt: reicht der Rest nicht, wird morgen getauscht."""
    alt, neu = _zwei_rezepte(db, mock_lager)
    mock_lager.set_stock(1, "g", 100)  # genau eine Portion
    _slot(db, HEUTE, alt)
    s = _slot(db, MORGEN, alt)
    _abstimmen(db, mock_lager)
    assert s.planned_recipe_id == neu.id


def test_unbekannte_zutat_ist_nicht_da(db, mock_lager):
    """Owner 2026-11-08: was das Lager nicht kennt, plant der Planer nicht ein."""
    _, neu = _zwei_rezepte(db, mock_lager)
    lachs = Ingredient(name_canonical="Lachsfilet", category="Protein", default_unit="g")
    db.add(lachs)
    db.flush()
    unbekannt = _rezept(db, "Lachs", lachs)
    s = _slot(db, MORGEN, unbekannt)
    _abstimmen(db, mock_lager)
    assert s.planned_recipe_id not in (None, unbekannt.id)


def test_nicht_zwei_tage_hintereinander(db, mock_lager):
    alt, neu = _zwei_rezepte(db, mock_lager)
    erster = _slot(db, MORGEN, alt)
    zweiter = _slot(db, MORGEN + timedelta(days=1), alt)
    _abstimmen(db, mock_lager)
    assert {erster.planned_recipe_id, zweiter.planned_recipe_id} == {alt.id, neu.id}


def test_vorgekochtes_darf_zwei_tage(db, mock_lager):
    alt, _ = _zwei_rezepte(db, mock_lager)
    alt.tags = ["mittagessen", "meal-prep"]
    _slot(db, MORGEN, alt)
    zweiter = _slot(db, MORGEN + timedelta(days=1), alt)
    _abstimmen(db, mock_lager)
    assert zweiter.planned_recipe_id == alt.id


def test_automatisch_verknuepft_nur_eindeutiges(db, mock_lager):
    from app.services import lager_abgleich

    lachs = Ingredient(name_canonical="Lachsfilet", category="Protein", default_unit="g")
    tomaten = Ingredient(name_canonical="Tomaten", category="Gemüse", default_unit="g")
    paprika = Ingredient(name_canonical="Paprika", category="Gemüse", default_unit="piece")
    huhn = Ingredient(name_canonical="Hähnchenbrust", category="Protein", default_unit="g")
    db.add_all([lachs, tomaten, paprika, huhn])
    db.flush()
    mock_lager.set_produkte([
        {"id": 31, "name": "Lachsfilet", "default_unit": "g"},
        {"id": 32, "name": "Tomaten (Dose)", "default_unit": "g"},   # andere Zutat
        {"id": 33, "name": "Paprika", "default_unit": "g"},          # andere Einheit
        {"id": 34, "name": "Haehnchenbrust", "default_unit": "g"},   # Umlaut umgeschrieben
    ])
    verknuepft = lager_abgleich.automatisch_verknuepfen(db, mock_lager)
    assert sorted(verknuepft) == ["Hähnchenbrust", "Lachsfilet"]
    assert (tomaten.lager_product_id, paprika.lager_product_id) == (None, None)


def test_nicht_machbarer_auto_snack_faellt_weg(db, mock_lager):
    alt, _ = _zwei_rezepte(db, mock_lager)
    mock_lager.set_stock(1, "g", 0)
    snack = MealSlot(date=MORGEN, slot_type="snack", status="planned", planned_recipe_id=alt.id)
    fest = MealSlot(date=MORGEN, slot_type="snack", status="planned", planned_recipe_id=alt.id, pinned=True)
    db.add_all([snack, fest])
    db.flush()
    bericht = _abstimmen(db, mock_lager)
    assert bericht["snacks_entfernt"] == 1
    assert db.get(MealSlot, snack.id) is None and db.get(MealSlot, fest.id) is not None
