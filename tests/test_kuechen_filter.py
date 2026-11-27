"""Kuechen-Filter: geplant wird nur, was mit dem eigenen Bestand geht.

Seit 2026-11-22 merkt sich das Profil, was da ist (nicht mehr, was fehlt).
Neue Geraete gelten als fehlend, bis der Nutzer sie bestaetigt; die
Grundausstattung aus dem Vault gilt als da; ein Ersatz im Bestand reicht.
"""

import json
from datetime import date

from app.models import Ingredient, KuechenGeraet, MealSlot, Recipe, RecipeIngredient, UserProfile
from app.services import kueche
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


def _profil(db, vorhanden, bekannt):
    p = UserProfile()
    p.vorhandene_geraete = vorhanden
    p.bekannte_geraete = bekannt
    db.add(p)
    db.flush()
    return p


def _ids(db, mock_lager):
    return {r.id for r in MealDecisionEngine(db, lager=mock_lager)._load_candidates()}


def test_neue_geraete_gelten_als_fehlend_bis_bestaetigt(db, mock_lager):
    shake, bowl, slot = _aufbau(db, mock_lager)
    assert _ids(db, mock_lager) == set()
    k = kueche.stand(db)
    assert k.neu == ["Schüssel", "Standmixer"]


def test_grundausstattung_gilt_als_da_solange_unentschieden(db, mock_lager):
    shake, bowl, slot = _aufbau(db, mock_lager)
    db.add(KuechenGeraet(name="Schüssel", kennung="schuessel", grundausstattung=True))
    db.flush()
    assert _ids(db, mock_lager) == {bowl.id}
    assert kueche.stand(db).neu == ["Standmixer"]
    # Einmal abgewaehlt, bleibt sie weg: sie ist jetzt bekannt.
    _profil(db, [], ["Schüssel"])
    assert _ids(db, mock_lager) == set()


def test_bestand_aus_dem_profil(db, mock_lager):
    shake, bowl, slot = _aufbau(db, mock_lager)
    _profil(db, ["Schüssel"], ["Schüssel", "Standmixer"])
    engine = MealDecisionEngine(db, lager=mock_lager)
    assert [r.id for r in engine._load_candidates()] == [bowl.id]
    ergebnis = engine.decide_best_for_slot(slot, None)
    assert ergebnis is not None and ergebnis.selected_recipe_id == bowl.id


def test_ersatz_im_bestand_reicht(db, mock_lager):
    shake, bowl, slot = _aufbau(db, mock_lager)
    db.add(KuechenGeraet(name="Standmixer", kennung="standmixer",
                         ersatz_json=json.dumps(["Stabmixer"])))
    db.flush()
    _profil(db, ["Stabmixer", "Schüssel"], ["Stabmixer", "Schüssel", "Standmixer"])
    assert _ids(db, mock_lager) == {shake.id, bowl.id}
    k = kueche.stand(db)
    assert k.ersetzt(["Standmixer"]) == {"Standmixer": "Stabmixer"}
    assert k.luecken(["Standmixer"]) == []


def test_ausdruecklich_uebergeben_geht_vor_dem_profil(db, mock_lager):
    shake, bowl, slot = _aufbau(db, mock_lager)
    engine = MealDecisionEngine(db, lager=mock_lager, fehlende_geraete={"Schüssel"})
    assert [r.id for r in engine._load_candidates()] == [shake.id]


def test_gewinn_zaehlt_nur_rezepte_mit_genau_einer_luecke(db, mock_lager):
    k = kueche.Kueche(katalog={g: kueche.GeraetInfo(g) for g in ("A", "B", "C")},
                      vorhanden=frozenset({"C"}), bekannt=frozenset({"A", "B", "C"}))
    assert k.gewinn([["A"], ["A", "C"], ["A", "B"], ["C"]]) == {"A": 2}


def test_bekannt_waechst_nur(db, mock_lager):
    _aufbau(db, mock_lager)
    p = _profil(db, [], [])
    kueche.setzen(db, p, ["Schüssel"], ["Schüssel"])
    assert p.bekannte_geraete == ["Schüssel"]
    kueche.setzen(db, p, [], ["Standmixer"])
    assert p.bekannte_geraete == ["Schüssel", "Standmixer"]
    assert p.vorhandene_geraete == []


def test_alte_fehlliste_meint_den_ganzen_katalog(db, mock_lager):
    _aufbau(db, mock_lager)
    p = _profil(db, [], [])
    kueche.setzen_aus_fehlliste(db, p, ["Standmixer"])
    assert p.vorhandene_geraete == ["Schüssel"]
    assert kueche.stand(db, p).neu == []
