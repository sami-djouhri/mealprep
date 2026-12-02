"""Feste Adresse eines Katalogrezepts (/rezepte/vault/<kennung>), Ziel der Rezept-Belege aus Wissen."""

import pytest

from app.api.routes_recipes import _recipe_to_out, recipe_nach_kennung
from app.domain import DomainError
from app.models import Recipe


def test_kennung_leitet_auf_die_nummer(db):
    r = Recipe(name="Linsensuppe", portions_default=2, cook_time_min=30, owner_sub=None,
               kennung="linsensuppe")
    db.add(r)
    db.flush()
    antwort = recipe_nach_kennung("linsensuppe", db)
    assert antwort.status_code == 303
    assert antwort.headers["location"] == f"/rezepte/{r.id}"
    assert _recipe_to_out(r, foto_stand="").kennung == "linsensuppe"


def test_unbekannte_kennung_ist_kein_rezept(db):
    with pytest.raises(DomainError):
        recipe_nach_kennung("gibt-es-nicht", db)
