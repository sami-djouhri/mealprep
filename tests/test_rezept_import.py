"""Rezept-Import aus eingefuegtem Text (app/services/rezept_import.py)."""

import asyncio
import json

import pytest

from app.api import routes_recipes
from app.models import Ingredient, Recipe
from app.schemas import RecipeCreate
from app.services import rezept_import as ri


def _zutaten(db):
    daten = [
        ("Mehl", "g", None, []), ("Zwiebeln", "piece", None, ["Zwiebel"]), ("Eier", "piece", 60, []),
        ("Paprika", "piece", 160, []), ("Milch", "ml", None, []), ("Tomaten", "g", None, []),
        ("Tomaten (Dose)", "g", None, []), ("Salz", "g", None, []), ("Rote Linsen", "g", None, []),
    ]
    aus = []
    for name, einheit, stueck_g, syn in daten:
        z = Ingredient(name_canonical=name, default_unit=einheit, stueck_g=stueck_g,
                       shelf_life_type="MHD", category="Test")
        z.synonyms = syn
        db.add(z)
        aus.append(z)
    db.commit()
    return aus


@pytest.mark.parametrize("text,menge,rest", [
    ("200 g Mehl", 200, "g Mehl"),
    ("1 1/2 kg Mehl", 1.5, "kg Mehl"),
    ("½ TL Salz", 0.5, "TL Salz"),
    ("1,5 l Milch", 1.5, "l Milch"),
    ("500g Mehl", 500, "g Mehl"),
    ("2-3 Tomaten", 2, "Tomaten"),
    ("Salz", None, "Salz"),
])
def test_menge_lesen(text, menge, rest):
    assert ri.menge_lesen(text) == (menge, rest)


def test_zeilen_werden_zugeordnet_und_umgerechnet(db):
    index = ri.Zutatenindex(_zutaten(db))
    z = ri.zeile_lesen("1,5 kg Mehl", index)
    assert (z.zutat, z.amount, z.unit, z.hinweis) == ("Mehl", 1500, "g", None)
    z = ri.zeile_lesen("2 große Zwiebeln, gewürfelt", index)
    assert (z.zutat, z.amount, z.unit) == ("Zwiebeln", 2, "piece")
    z = ri.zeile_lesen("1 Zwiebel", index)
    assert z.zutat == "Zwiebeln"
    # Gramm gegen Stueck nur ueber das Stueckgewicht
    z = ri.zeile_lesen("320 g Paprika", index)
    assert (z.zutat, z.amount, z.unit) == ("Paprika", 2, "piece")
    # Frisch vor Dose, wenn beide gleich normalisieren
    assert ri.zeile_lesen("400 g Tomaten", index).zutat == "Tomaten"
    assert ri.zeile_lesen("200 g rote Linsen", index).zutat == "Rote Linsen"
    assert ri.zeile_lesen("- 1 Ei", index).zutat == "Eier"


def test_ungefaehres_wird_nicht_geraten(db):
    index = ri.Zutatenindex(_zutaten(db))
    z = ri.zeile_lesen("2 EL Mehl", index)
    assert z.zutat == "Mehl" and z.amount is None and "kein festes Gewicht" in z.hinweis
    z = ri.zeile_lesen("2 Tomaten", index)  # Stueck, Zutat in g, kein Stueckgewicht
    assert z.amount is None and "Menge eintragen" in z.hinweis
    z = ri.zeile_lesen("Salz", index)
    assert z.zutat == "Salz" and z.amount is None and "Ohne Mengenangabe" in z.hinweis
    z = ri.zeile_lesen("100 g Kokosraspeln", index)
    assert z.ingredient_id is None and z.amount == 100 and "Keine passende Zutat" in z.hinweis
    z = ri.zeile_lesen("Salz nach Belieben", index)
    assert z.optional_bool


SCHEMA = {
    "@context": "https://schema.org",
    "@graph": [
        {"@type": "WebPage", "name": "Seite"},
        {"@type": ["Recipe"], "name": "Linsen &amp; Ei",
         "recipeYield": ["4", "4 Portionen"], "totalTime": "PT1H5M",
         "recipeIngredient": ["200 g rote Linsen", "2 Eier", "1 Prise Salz"],
         "recipeInstructions": [
             {"@type": "HowToSection", "name": "Vorbereiten",
              "itemListElement": [{"@type": "HowToStep", "text": "Linsen <b>waschen</b>."}]},
             {"@type": "HowToStep", "text": "Kochen."}],
         "nutrition": {"@type": "NutritionInformation", "calories": "350 kcal",
                       "proteinContent": "20,5 g"}},
    ],
}


def test_schema_org_aus_seitenquelltext(db):
    seite = ("<html><head><script type='application/ld+json'>" + json.dumps(SCHEMA)
             + "</script></head><body><p>Viel Werbung</p></body></html>")
    e = ri.lesen(seite, _zutaten(db))
    assert e.form == "schema.org"
    assert (e.name, e.portions_default, e.cook_time_min) == ("Linsen & Ei", 4, 65)
    assert e.instructions == "Linsen waschen.\nKochen."
    assert [(z.zutat, z.amount) for z in e.zeilen] == [("Rote Linsen", 200), ("Eier", 2), ("Salz", None)]
    assert e.offen == 1
    assert e.nutrition_per_portion["kcal"] == 350 and e.nutrition_per_portion["protein_g"] == 20.5


def test_klartext_mit_ueberschriften(db):
    text = ("Linsensuppe\nFür 2 Portionen\n\nZutaten\n- 200 g rote Linsen\n- 1 Zwiebel\n\n"
            "Zubereitung\n1. Zwiebel würfeln.\n2. Alles 20 Minuten kochen.\n")
    e = ri.lesen(text, _zutaten(db))
    assert (e.name, e.portions_default, e.form) == ("Linsensuppe", 2, "Text")
    assert [z.zutat for z in e.zeilen] == ["Rote Linsen", "Zwiebeln"]
    assert e.instructions == "Zwiebel würfeln.\nAlles 20 Minuten kochen."


def test_klartext_ohne_ueberschriften(db):
    e = ri.lesen("Omelett\n2 Eier\n100 ml Milch\nVerquirlen und braten.", _zutaten(db))
    assert e.name == "Omelett"
    assert [(z.zutat, z.amount) for z in e.zeilen] == [("Eier", 2), ("Milch", 100)]
    assert e.instructions == "Verquirlen und braten."


def test_zu_langer_text_wird_abgewiesen(db):
    with pytest.raises(ValueError):
        ri.lesen("x" * (ri.MAX_ZEICHEN + 1), [])


def test_anlegen_ueber_die_api_speichert_die_zubereitung(db):
    """Fehler bis 2026-11-28: create_recipe liess instructions fallen."""
    out = routes_recipes.create_recipe(
        RecipeCreate(name="Probe", instructions="Schritt eins.\nSchritt zwei."), db)
    assert db.get(Recipe, out.id).instructions == "Schritt eins.\nSchritt zwei."


class _Anfrage:
    """Gerade genug Request fuer die Formular-Routen."""

    def __init__(self, felder):
        self._felder = felder

    async def form(self):
        from starlette.datastructures import FormData
        return FormData(self._felder)


def test_formular_anlegen_speichert_die_zubereitung(db):
    anfrage = _Anfrage([("name", "Probe"), ("instructions", " Schritt eins. ")])
    asyncio.run(routes_recipes.recipe_create_from_form(anfrage, db))
    r = db.query(Recipe).filter_by(name="Probe").one()
    assert r.instructions == "Schritt eins."


def test_vorschau_rendert_mit_markierten_zeilen(db):
    """Das Formular mit Import-Entwurf: Hinweiskopf und Vorbelegung als JSON."""
    zutaten = _zutaten(db)
    e = ri.lesen("Linsensuppe\nZutaten\n200 g rote Linsen\n2 EL Mehl\nZubereitung\nKochen.", zutaten)

    class _R:
        url = type("U", (), {"path": "/rezepte/import"})()
        query_params: dict = {}
        headers: dict = {}
        cookies: dict = {}
        scope = {"type": "http"}

    html = routes_recipes.templates.get_template("recipe_form.html").render(
        request=_R(), all_ingredients=zutaten, recipe=e, import_zeilen=[z.__dict__ for z in e.zeilen],
        import_form=e.form, import_offen=e.offen, active_nav="recipes")
    assert "1 Zeile braucht" in html
    assert '"zutat": "Rote Linsen"' in html and "kein festes Gewicht" in html
    assert 'value="Linsensuppe"' in html
    seite = routes_recipes.templates.get_template("recipe_import.html").render(
        request=_R(), active_nav="recipes", text="", fehler="Darin war kein Rezept zu erkennen.")
    assert "meldung-fehler" in seite
