"""Abgleich der App: jede Operation genau einmal, Ablehnungen einzeln."""

from datetime import date

import pytest
from sqlalchemy import select

from app.api import routes_api, routes_app
from app.models import (
    Ingredient,
    IntakeItem,
    MealSlot,
    Recipe,
    RecipeIngredient,
    Supplement,
    SupplementLog,
    UserProfile,
)

TAG = date(2026, 11, 2)


@pytest.fixture
def welt(db, monkeypatch):
    class Planer:
        def __init__(self, *a, **k):
            pass

        def plan_range(self, *a):
            pass

        def update_feasibility(self, *a):
            pass

    monkeypatch.setattr(routes_api, "PlanningService", Planer)
    monkeypatch.setattr(routes_app, "heute", lambda: TAG)
    db.info["owner_sub"] = "nutzer-a"
    reis = Ingredient(name_canonical="Reis", default_unit="g")
    reis.nutrition_per_100 = {"kcal": 350, "protein_g": 7}
    ei = Ingredient(name_canonical="Eier", default_unit="piece")
    ei.nutrition_per_100 = {"kcal": 155}
    r = Recipe(name="Reis pur", owner_sub=None)
    r.nutrition_per_portion = {"kcal": 420}
    db.add_all([reis, ei, r, UserProfile()])
    db.flush()
    db.add(RecipeIngredient(recipe_id=r.id, ingredient_id=reis.id, amount=120, unit="g"))
    slot = MealSlot(date=TAG, slot_type="lunch", planned_recipe_id=r.id, status="planned")
    supp = Supplement(name="D3", dose="1", timing="morgens")
    db.add_all([slot, supp])
    db.commit()
    return {"db": db, "rezept": r, "slot": slot, "supp": supp, "reis": reis, "ei": ei}


def _ab(db, *ops):
    return routes_app.abgleich(routes_app.AbgleichAn(ops=[routes_app.Op(**o) for o in ops]), db)


def test_gegessen_bucht_genau_einmal(welt):
    db, slot = welt["db"], welt["slot"]
    op = {"op": "a1", "art": "gegessen", "slot_id": slot.id}
    assert _ab(db, op).angewandt == 1
    assert _ab(db, op).angewandt == 0  # derselbe Stapel noch einmal
    # Eine andere Kennung fuer dasselbe Essen (zweites Telefon): auch nur einmal.
    _ab(db, {"op": "a2", "art": "gegessen", "slot_id": slot.id})
    essen = db.execute(select(IntakeItem).where(IntakeItem.meal_slot_id == slot.id)).scalars().all()
    assert len(essen) == 1
    assert db.get(MealSlot, slot.id).status == "eaten"


def test_abgelehnte_kommt_mit_grund_und_nicht_wieder(welt):
    db = welt["db"]
    aus = _ab(db, {"op": "x1", "art": "gegessen", "slot_id": 9999},
              {"op": "x2", "art": "anpinnen", "slot_id": welt["slot"].id, "an": True})
    assert [a.op for a in aus.abgelehnt] == ["x1"]
    assert "gibt es nicht mehr" in aus.abgelehnt[0].grund
    assert aus.angewandt == 1  # die zweite lief trotzdem
    assert _ab(db, {"op": "x1", "art": "gegessen", "slot_id": 9999}).abgelehnt == []


def test_supplement_setzt_statt_umzuschalten(welt):
    db, supp = welt["db"], welt["supp"]
    _ab(db, {"op": "s1", "art": "supplement", "supplement_id": supp.id, "datum": TAG, "an": True},
        {"op": "s2", "art": "supplement", "supplement_id": supp.id, "datum": TAG, "an": True})
    assert len(db.execute(select(SupplementLog)).scalars().all()) == 1
    _ab(db, {"op": "s3", "art": "supplement", "supplement_id": supp.id, "datum": TAG, "an": False})
    assert db.execute(select(SupplementLog)).scalars().all() == []


def test_eigenes_rezept_privat_mit_gerechneten_naehrwerten(welt):
    db = welt["db"]
    op = {"op": "r1", "art": "rezept_anlegen", "name": "Reis mit Ei", "portionen": 2,
          "zutaten": [{"ingredient_id": welt["reis"].id, "menge": 200, "einheit": "g"},
                      {"ingredient_id": welt["ei"].id, "menge": 2, "einheit": "piece"}]}
    _ab(db, op)
    _ab(db, op)
    (r,) = db.execute(select(Recipe).where(Recipe.name == "Reis mit Ei")).scalars().all()
    assert r.owner_sub == "nutzer-a"
    # 200 g Reis = 700 kcal auf 2 Portionen; die Eier (Stueck) zaehlen nicht mit
    assert r.nutrition_per_portion == {"kcal": 350.0, "protein_g": 7.0}
    kat = routes_app.katalog(db)
    assert {x.name: x.eigen for x in kat.rezepte} == {"Reis mit Ei": True, "Reis pur": False}


def test_eigenes_rezept_aendern_und_loeschen(welt):
    db = welt["db"]
    _ab(db, {"op": "r1", "art": "rezept_anlegen", "name": "Reis mit Ei", "portionen": 2,
             "zutaten": [{"ingredient_id": welt["reis"].id, "menge": 200, "einheit": "g"}]})
    (r,) = db.execute(select(Recipe).where(Recipe.name == "Reis mit Ei")).scalars().all()
    aus = _ab(db, {"op": "r2", "art": "rezept_aendern", "recipe_id": r.id, "name": "Reis gross",
                   "portionen": 1, "kochzeit_min": 25, "anleitung": "kochen",
                   "zutaten": [{"ingredient_id": welt["reis"].id, "menge": 100, "einheit": "g"},
                               {"ingredient_id": welt["ei"].id, "menge": 1, "einheit": "piece"}]})
    assert aus.abgelehnt == []
    db.refresh(r)
    assert (r.name, r.portions_default, r.cook_time_min, r.instructions) == ("Reis gross", 1, 25, "kochen")
    assert r.nutrition_per_portion == {"kcal": 350.0, "protein_g": 7.0}
    assert sorted(ri.unit for ri in r.ingredients) == ["g", "piece"]
    rid = r.id
    _ab(db, {"op": "r3", "art": "rezept_loeschen", "recipe_id": rid})
    assert db.get(Recipe, rid) is None


def test_katalogrezept_laesst_sich_nicht_aendern(welt):
    db, r = welt["db"], welt["rezept"]
    r.kennung = "reis-pur"  # aus dem Rezept-Vault
    db.commit()
    aus = _ab(db, {"op": "k1", "art": "rezept_loeschen", "recipe_id": r.id},
              {"op": "k2", "art": "rezept_aendern", "recipe_id": r.id, "name": "x",
               "zutaten": [{"ingredient_id": welt["reis"].id, "menge": 1, "einheit": "g"}]})
    assert [a.op for a in aus.abgelehnt] == ["k1", "k2"]
    assert "Katalogrezept" in aus.abgelehnt[0].grund
    assert db.get(Recipe, r.id).name == "Reis pur"


def test_kueche_und_nachtragen(welt):
    db = welt["db"]
    welt["rezept"].geraete_json = '["Standmixer", "Topf"]'
    db.commit()
    aus = _ab(db, {"op": "k1", "art": "kueche", "fehlend": ["Standmixer"]},
              {"op": "n1", "art": "nachtragen", "label": "Döner", "kcal": 700, "datum": TAG})
    assert aus.profil.fehlende_geraete == ["Standmixer"]
    assert aus.profil.vorhandene_geraete == ["Topf"]
    assert [i.label for i in aus.stand.adhoc_intakes] == ["Döner"]


def test_kueche_neuer_weg_mit_bestand(welt):
    db = welt["db"]
    welt["rezept"].geraete_json = '["Standmixer", "Topf", "Waffeleisen"]'
    db.commit()
    aus = _ab(db, {"op": "k1", "art": "kueche", "habe": ["Topf"], "gezeigt": ["Topf", "Standmixer"]})
    assert aus.profil.vorhandene_geraete == ["Topf"]
    # Nie gezeigt, also weiter neu und nicht vorhanden.
    assert aus.profil.neue_geraete == ["Waffeleisen"]
    assert aus.profil.fehlende_geraete == ["Standmixer", "Waffeleisen"]


def test_wahl_ueber_den_abgleich_genau_einmal_und_ganz_zurueck(welt, db):
    from app.models import VorliebeUrteil
    ids = []
    for i in range(6):
        r = Recipe(name=f"W{i}", owner_sub=None)
        db.add(r)
        db.flush()
        ids.append(r.id)
    db.commit()
    op = {"op": "wahl-1", "art": "vorliebe", "urteil": "wahl",
          "gewaehlt": ids[:3], "uebrig": ids[3:]}
    _ab(db, op)
    _ab(db, op)
    assert db.query(VorliebeUrteil).filter_by(kennung="wahl-1").count() == 9
    _ab(db, {"op": "zurueck-1", "art": "vorliebe_zurueck", "bezug": "wahl-1"})
    assert db.query(VorliebeUrteil).count() == 0
