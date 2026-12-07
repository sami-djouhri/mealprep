"""Der Allergen-Zweig ist stillgelegt (Entscheid 2026-10-24).

Eine Funktion, die aussieht, als wuerde sie schuetzen, ist schlechter als
keine: sie stuetzte sich auf Allergen-Marken an 0 von 52 Zutaten. Diese Tests
halten fest, dass der Zweig nicht still zurueckkommt und die Ausschlussliste,
die wirkt, weiter wirkt.
"""

import inspect
from pathlib import Path

from app.services.meal_decision import MealDecisionEngine

APP = Path(__file__).resolve().parent.parent / "app"


def test_engine_kennt_keinen_allergen_parameter():
    assert "user_allergens" not in inspect.signature(MealDecisionEngine.__init__).parameters


def test_keine_pflegeoberflaeche_und_kein_profilfeld_mehr():
    assert not (APP / "templates" / "ingredient_allergens.html").exists()
    profil = (APP / "templates" / "profile.html").read_text()
    assert "allergies[]" not in profil and "intolerances[]" not in profil


def test_ausschlussliste_bleibt():
    assert "excluded_ingredient_ids" in inspect.signature(MealDecisionEngine.__init__).parameters
    profil = (APP / "templates" / "profile.html").read_text()
    assert "/profil/ausschluesse" in profil
