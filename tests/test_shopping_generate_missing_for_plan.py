"""Fehlende Zutaten: Rechnung und der Weg /api/einkauf/fehlend (via MockLager)."""

from datetime import date, timedelta

from app.models import (
    Ingredient,
    MealSlot,
    Recipe,
    RecipeIngredient,
    ShoppingRule,
)
from app.services.shopping import ShoppingService


def test_shopping_generates_missing_for_plan(db, mock_lager):
    today = date.today()

    # Ingredients with lager_product_ids
    ing_reis = Ingredient(name_canonical="Reis", default_unit="g", lager_product_id=10)
    ing_haehnchen = Ingredient(name_canonical="Haehnchenbrust", default_unit="g", lager_product_id=20)
    db.add_all([ing_reis, ing_haehnchen])
    db.flush()

    # Mock Lager stock: plenty of Reis, NO Haehnchenbrust
    mock_lager.set_stock(10, "g", 1000)
    # product 20 not set -> defaults to 0.0

    # Recipe needing both
    recipe = Recipe(name="Chicken Rice", cook_time_min=25)
    db.add(recipe)
    db.flush()
    db.add(RecipeIngredient(recipe_id=recipe.id, ingredient_id=ing_reis.id, amount=100, unit="g"))
    db.add(RecipeIngredient(recipe_id=recipe.id, ingredient_id=ing_haehnchen.id, amount=200, unit="g"))
    db.flush()

    # Plan a slot with this recipe
    slot = MealSlot(
        date=today, slot_type="dinner", status="planned",
        planned_recipe_id=recipe.id,
    )
    db.add(slot)
    db.flush()

    svc = ShoppingService(db, lager=mock_lager)
    zeilen = svc.fehlende_zutaten(today, days_ahead=1)

    haehnchen_lines = [z for z in zeilen if z["ingredient_id"] == ing_haehnchen.id]
    assert len(haehnchen_lines) == 1, f"Expected 1 line for Haehnchen, got {len(haehnchen_lines)}"

    line = haehnchen_lines[0]
    assert line["needed_amount"] >= 200
    assert "MISSING_FOR_PLAN" in line["reason_codes"]
    assert line["lager_product_id"] == 20
    assert line["gerichte"] == ["Chicken Rice"]

    # Reis should NOT appear (enough in stock)
    reis_lines = [z for z in zeilen if z["ingredient_id"] == ing_reis.id]
    assert len(reis_lines) == 0, "Reis should not be on shopping list (enough stock)"


def test_weg_fehlend_antwortform(db, mock_lager, monkeypatch):
    """Die Form, die docker/einkaufsliste (app/nachbarn.py) liest."""
    from app.api import routes_shopping

    monkeypatch.setattr(routes_shopping, "ShoppingService",
                        lambda d: ShoppingService(d, lager=mock_lager))
    zutat = Ingredient(name_canonical="Koriander", default_unit="g")
    db.add(zutat)
    db.flush()
    rezept = Recipe(name="Chili", cook_time_min=30)
    db.add(rezept)
    db.flush()
    db.add(RecipeIngredient(recipe_id=rezept.id, ingredient_id=zutat.id, amount=20, unit="g"))
    db.add(MealSlot(date=date.today(), slot_type="dinner", status="planned",
                    planned_recipe_id=rezept.id))
    db.flush()

    antwort = routes_shopping.fehlende_zutaten(tage=7, db=db)

    assert antwort["tage"] == 7
    assert antwort["zutaten"] == [{
        "zutat_id": zutat.id, "name": "Koriander", "menge": 20.0, "einheit": "g",
        "lager_product_id": None, "gerichte": ["Chili"],
        "gerichte_tage": {"Chili": [date.today().isoformat()]},
        "gruende": ["MISSING_FOR_PLAN"],
    }]
    assert antwort["nur_gewaehlt"] is False


def test_weg_fehlend_nur_gewaehlte_gerichte(db, mock_lager, monkeypatch):
    """Owner 2026-11-08: der Nachtplan kauft nicht ein, nur festgesteckte Slots."""
    from datetime import timedelta

    from app.api import routes_shopping

    monkeypatch.setattr(routes_shopping, "ShoppingService",
                        lambda d: ShoppingService(d, lager=mock_lager))
    banane = Ingredient(name_canonical="Banane", default_unit="piece")
    hack = Ingredient(name_canonical="Hack", default_unit="g")
    db.add_all([banane, hack])
    db.flush()
    pancakes = Recipe(name="Pancakes", cook_time_min=15)
    chili = Recipe(name="Chili", cook_time_min=30)
    db.add_all([pancakes, chili])
    db.flush()
    db.add(RecipeIngredient(recipe_id=pancakes.id, ingredient_id=banane.id, amount=2, unit="piece"))
    db.add(RecipeIngredient(recipe_id=chili.id, ingredient_id=hack.id, amount=250, unit="g"))
    morgen = date.today() + timedelta(days=1)
    uebermorgen = date.today() + timedelta(days=2)
    db.add(MealSlot(date=morgen, slot_type="breakfast", status="planned",
                    planned_recipe_id=pancakes.id))
    db.add(MealSlot(date=morgen, slot_type="dinner", status="planned",
                    planned_recipe_id=chili.id, pinned=True))
    db.add(MealSlot(date=uebermorgen, slot_type="dinner", status="planned",
                    planned_recipe_id=chili.id, pinned=True))
    oel = Ingredient(name_canonical="Olivenöl", default_unit="ml")
    db.add(oel)
    db.flush()
    db.add(ShoppingRule(ingredient_id=oel.id, min_stock=500, unit="ml"))
    db.flush()

    gewaehlt = routes_shopping.fehlende_zutaten(tage=7, nur_gewaehlt=True, db=db)
    assert gewaehlt["nur_gewaehlt"] is True
    assert [(z["name"], z["menge"]) for z in gewaehlt["zutaten"]] == [("Hack", 500.0)]
    assert gewaehlt["zutaten"][0]["gerichte_tage"] == {
        "Chili": [morgen.isoformat(), uebermorgen.isoformat()]}

    alle = routes_shopping.fehlende_zutaten(tage=7, db=db)
    assert sorted(z["name"] for z in alle["zutaten"]) == ["Banane", "Hack", "Olivenöl"]


def test_weg_fehlend_503_wenn_bestand_nicht_messbar(db, mock_lager, monkeypatch):
    import pytest
    from fastapi import HTTPException

    from app.api import routes_shopping

    mock_lager.ausgefallen = True
    monkeypatch.setattr(routes_shopping, "ShoppingService",
                        lambda d: ShoppingService(d, lager=mock_lager))
    zutat = Ingredient(name_canonical="Reis", default_unit="g", lager_product_id=10)
    db.add(zutat)
    db.flush()
    rezept = Recipe(name="Reispfanne", cook_time_min=20)
    db.add(rezept)
    db.flush()
    db.add(RecipeIngredient(recipe_id=rezept.id, ingredient_id=zutat.id, amount=100, unit="g"))
    db.add(MealSlot(date=date.today(), slot_type="dinner", status="planned",
                    planned_recipe_id=rezept.id))
    db.flush()

    with pytest.raises(HTTPException) as fehler:
        routes_shopping.fehlende_zutaten(tage=7, db=db)
    assert fehler.value.status_code == 503


def test_alte_adresse_leitet_zur_einkaufsliste():
    from app.api import routes_shopping
    from app.config import settings

    antwort = routes_shopping.zur_einkaufsliste()
    assert antwort.status_code == 302
    assert antwort.headers["location"] == settings.EINKAUFSLISTE_URL
