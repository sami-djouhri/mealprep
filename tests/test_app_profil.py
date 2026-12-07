"""Das Profil in der App (seit 2026-11-14): Phase, Koerperdaten, Haushalt und
Probieren gehen als Abgleich-Arten durch dieselben Funktionen wie die
Formulare der Webseite, und der Abgleich liefert das ganze Profil zurueck."""

import asyncio
from datetime import date, timedelta

import pytest
from starlette.datastructures import FormData

from app.api import routes_api, routes_app, routes_dashboard
from app.models import MealSlot, Recipe, UserProfile
from app.services.goals import GoalsService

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
    p = UserProfile(height_cm=180, weight_kg=80, sex="male", activity_level="moderate",
                    birth_date=date(1990, 1, 1), body_fat_pct=18.0)
    r = Recipe(name="Reis pur")
    r.nutrition_per_portion = {"kcal": 420}
    db.add_all([p, r])
    db.flush()
    morgen = MealSlot(date=TAG + timedelta(days=1), slot_type="dinner", planned_recipe_id=r.id, status="planned")
    db.add(morgen)
    db.commit()
    return {"db": db, "profil": p, "morgen": morgen}


def _ab(db, *ops):
    return routes_app.abgleich(routes_app.AbgleichAn(ops=[routes_app.Op(**o) for o in ops]), db)


def test_abgleich_liefert_das_ganze_profil(welt):
    aus = _ab(welt["db"])
    p = aus.profil
    assert p.koerper.weight_kg == 80 and p.koerper.body_fat_pct == 18.0
    assert p.bmr > 0 and p.tdee > p.bmr
    assert p.ziele.kcal > 0
    assert p.ziel.satz.startswith("Du isst ")
    assert p.ziel.protein_pct + p.ziel.carbs_pct + p.ziel.fat_pct == 100
    assert set(p.haushalt_regeln) == {"breakfast", "packed_lunch", "lunch", "dinner", "snack"}
    assert p.probierliste == []


def test_ziel_kopf_ist_derselbe_wie_auf_der_webseite(welt):
    db = welt["db"]
    svc = routes_dashboard.ProfileService(db)
    pr = svc.get_or_create()
    web = routes_dashboard.ziel_kopf(svc, pr, svc.derive_daily_targets(pr), svc.calc_tdee(pr))
    app = _ab(db).profil.ziel
    assert (app.satz, app.bilanz, app.abzeichen) == (
        web["goal_statement"], web["deficit_or_surplus"], web["goal_phase_label"])


def test_phase_schaltet_um_und_unbekannte_wird_abgelehnt(welt):
    db = welt["db"]
    aus = _ab(db, {"op": "p1", "art": "phase", "richtung": "aufbau"})
    assert aus.angewandt == 1
    assert GoalsService(db).get_active().richtung == "aufbau"
    assert (aus.profil.ziel.richtung, aus.profil.ziel.quelle) == ("aufbau", "phase")
    assert aus.profil.ziel.abzeichen == "Aufbauphase"
    nein = _ab(db, {"op": "p2", "art": "phase", "richtung": "zaubern"})
    assert nein.abgelehnt[0].grund == "Unbekannte Phase"


def test_koerperdaten_wie_das_formular(welt):
    db = welt["db"]
    aus = _ab(db, {"op": "k1", "art": "koerperdaten",
                   "koerper": {"weight_kg": 78.5, "birth_date": "1991-05-04", "waist_cm": 85}})
    assert aus.angewandt == 1
    k = aus.profil.koerper
    assert k.weight_kg == 78.5 and k.birth_date == date(1991, 5, 4) and k.waist_cm == 85
    assert k.height_cm == 180, "nicht mitgeschickte Pflichtfelder bleiben"
    assert k.body_fat_pct is None, "nicht mitgeschickte freie Felder werden geleert wie im Formular"


def test_koerperdaten_ausserhalb_der_grenzen_abgelehnt(welt):
    db = welt["db"]
    aus = _ab(db, {"op": "k2", "art": "koerperdaten", "koerper": {"height_cm": 20}},
              {"op": "k3", "art": "koerperdaten", "koerper": {"sex": "x"}},
              {"op": "k4", "art": "koerperdaten", "koerper": {"activity_level": "faul"}})
    assert [a.op for a in aus.abgelehnt] == ["k2", "k3", "k4"]
    assert "height_cm" in aus.abgelehnt[0].grund
    assert db.get(UserProfile, welt["profil"].id).height_cm == 180


def test_haushalt_gilt_ab_heute_und_regeln_werden_gefiltert(welt):
    db = welt["db"]
    aus = _ab(db, {"op": "h1", "art": "haushalt", "haushalt_personen": 2,
                   "regeln": {"dinner": "immer", "lunch": "quatsch", "fremd": "immer"}})
    assert aus.angewandt == 1
    assert aus.profil.haushalt_personen == 2
    assert aus.profil.haushalt_regeln["dinner"] == "immer"
    assert db.get(MealSlot, welt["morgen"].id).personen == 2
    assert _ab(db, {"op": "h2", "art": "haushalt"}).abgelehnt[0].grund == "Personenzahl fehlt"
    _ab(db, {"op": "h3", "art": "haushalt", "haushalt_personen": 99})
    assert db.get(UserProfile, welt["profil"].id).haushalt_personen == 8


def test_probieren_wird_begrenzt(welt):
    db = welt["db"]
    assert _ab(db, {"op": "w1", "art": "probieren", "anzahl": 9}).profil.probier_pro_woche == 7
    assert _ab(db, {"op": "w2", "art": "probieren", "anzahl": 0}).profil.probier_pro_woche == 0


class _Formular:
    def __init__(self, **werte):
        self._daten = FormData(list(werte.items()))

    async def form(self):
        return self._daten


def test_formulare_der_webseite_gehen_weiter(welt, monkeypatch):
    db = welt["db"]
    monkeypatch.setattr("app.services.tagestakt.heute", lambda: TAG)
    antwort = asyncio.run(routes_dashboard.profile_update_body(
        _Formular(height_cm="181", weight_kg="79", sex="male", birth_date="", activity_level="light",
                  body_fat_pct="", waist_cm="", target_weight_kg="75", kcal_target_override=""), db))
    assert antwort.status_code == 303
    p = db.get(UserProfile, welt["profil"].id)
    assert (p.height_cm, p.weight_kg, p.activity_level, p.target_weight_kg, p.body_fat_pct) == (181, 79, "light", 75, None)
    asyncio.run(routes_dashboard.profile_update_haushalt(
        _Formular(haushalt_personen="3", zu_zweit_dinner="immer"), db))
    assert db.get(UserProfile, welt["profil"].id).haushalt_personen == 3
    assert db.get(MealSlot, welt["morgen"].id).personen == 3
    asyncio.run(routes_dashboard.profile_update_probieren(_Formular(probier_pro_woche="4"), db))
    assert db.get(UserProfile, welt["profil"].id).probier_pro_woche == 4
