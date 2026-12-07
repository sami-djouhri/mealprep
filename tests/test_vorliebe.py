"""Vorlieben: Essens-Duell, Rueckmeldung nach dem Essen, Wirkung im Plan."""

import random
from datetime import date, datetime, timedelta

import pytest

from app.domain import DomainError
from app.models import Ingredient, MealSlot, Recipe, RecipeIngredient, VorliebeUrteil
from app.services import vorliebe
from app.services.meal_decision import MealDecisionEngine
from app.services.recipes import RecipesService


def _rezept(db, name, zutat=None):
    r = Recipe(name=name, cook_time_min=10, portions_default=1)
    r.nutrition_per_portion = {"kcal": 300, "protein_g": 20, "carbs_g": 30, "fat_g": 10}
    db.add(r)
    db.flush()
    if zutat is not None:
        db.add(RecipeIngredient(recipe_id=r.id, ingredient_id=zutat.id, amount=100, unit="g"))
        db.flush()
    return r


def _zutat(db, name, pid):
    z = Ingredient(name_canonical=name, default_unit="g", lager_product_id=pid)
    db.add(z)
    db.flush()
    return z


def test_ohne_urteil_ist_alles_neutral(db):
    _rezept(db, "A")
    assert vorliebe.rezept_vorliebe(db) == {}


def test_duellsieger_steigt_verlierer_sinkt(db):
    a, b = _rezept(db, "A"), _rezept(db, "B")
    for _ in range(3):
        vorliebe.urteilen(db, "rezept", "duell", a.id, b.id)
    v = vorliebe.rezept_vorliebe(db)
    assert v[a.id] > 0.6 and v[b.id] < 0.4


def test_prior_haelt_zwei_siege_endlich(db):
    a, b = _rezept(db, "A"), _rezept(db, "B")
    vorliebe.urteilen(db, "rezept", "duell", a.id, b.id)
    vorliebe.urteilen(db, "rezept", "duell", a.id, b.id)
    s, _ = vorliebe.staerken(db, "rezept")
    assert 0 < s[a.id] < 3


def test_gleich_gut_bleibt_neutral(db):
    a, b = _rezept(db, "A"), _rezept(db, "B")
    vorliebe.urteilen(db, "rezept", "gleich", a.id, b.id)
    v = vorliebe.rezept_vorliebe(db)
    assert v[a.id] == pytest.approx(0.5, abs=1e-6)


def test_altes_urteil_verblasst_gegen_ein_neues(db):
    a, b = _rezept(db, "A"), _rezept(db, "B")
    alt = vorliebe.urteilen(db, "rezept", "duell", a.id, b.id)
    alt.am = datetime.now() - timedelta(days=720)  # vier Halbwertszeiten
    vorliebe.urteilen(db, "rezept", "duell", b.id, a.id)
    v = vorliebe.rezept_vorliebe(db)
    assert v[b.id] > v[a.id]


def test_oefter_und_seltener_gegen_den_anker(db):
    a, b = _rezept(db, "A"), _rezept(db, "B")
    vorliebe.urteilen(db, "rezept", "oefter", a.id)
    vorliebe.urteilen(db, "rezept", "seltener", b.id)
    v = vorliebe.rezept_vorliebe(db)
    assert v[a.id] > 0.5 > v[b.id]


def test_passt_aendert_die_wertung_nicht(db):
    a = _rezept(db, "A")
    vorliebe.urteilen(db, "rezept", "passt", a.id, slot_id=1)
    assert vorliebe.rezept_vorliebe(db) == {}
    assert vorliebe.rueckmeldungen(db, [1]) == {1: "passt"}


def test_neue_antwort_zur_selben_mahlzeit_ersetzt_die_alte(db):
    a = _rezept(db, "A")
    vorliebe.urteilen(db, "rezept", "oefter", a.id, slot_id=7)
    vorliebe.urteilen(db, "rezept", "seltener", a.id, slot_id=7)
    assert db.query(VorliebeUrteil).count() == 1
    assert vorliebe.rueckmeldungen(db, [7]) == {7: "seltener"}


def test_zutat_wirkt_auf_das_rezept(db):
    lachs, tofu = _zutat(db, "Lachs", 1), _zutat(db, "Tofu", 2)
    mit_lachs, mit_tofu = _rezept(db, "Lachsbowl", lachs), _rezept(db, "Tofubowl", tofu)
    vorliebe.urteilen(db, "zutat", "duell", lachs.id, tofu.id)
    vorliebe.urteilen(db, "zutat", "duell", lachs.id, tofu.id)
    v = vorliebe.rezept_vorliebe(db)
    assert v[mit_lachs.id] > 0.5 > v[mit_tofu.id]


def test_will_nicht_blendet_aus_und_zurueck_wieder_ein(db):
    a = _rezept(db, "A")
    u = vorliebe.urteilen(db, "rezept", "will_nicht", a.id, kennung="op-1")
    assert a.id in RecipesService(db).hidden_recipe_ids()
    assert vorliebe.zuruecknehmen(db, kennung="op-1") is True
    assert a.id not in RecipesService(db).hidden_recipe_ids()
    assert db.get(VorliebeUrteil, u.id) is None


@pytest.mark.parametrize("ziel,art,b", [
    ("zutat", "oefter", None),
    ("zutat", "will_nicht", None),
    ("rezept", "duell", None),
    ("rezept", "unsinn", None),
])
def test_ungueltige_urteile_werden_abgelehnt(db, ziel, art, b):
    a = _rezept(db, "A")
    with pytest.raises(DomainError):
        vorliebe.urteilen(db, ziel, art, a.id, b)


def test_duell_gegen_sich_selbst_abgelehnt(db):
    a = _rezept(db, "A")
    with pytest.raises(DomainError):
        vorliebe.urteilen(db, "rezept", "duell", a.id, a.id)


def test_paare_lassen_kenne_nicht_aus_und_halten_fest(db):
    a, b, c = _rezept(db, "A"), _rezept(db, "B"), _rezept(db, "C")
    vorliebe.urteilen(db, "rezept", "kenne_nicht", c.id)
    rng = random.Random(1)
    for _ in range(20):
        p = vorliebe.paare(db, "rezept", rng=rng)[0]
        assert {p["a"]["id"], p["b"]["id"]} == {a.id, b.id}
    p = vorliebe.paare(db, "rezept", fest=a.id, rng=rng)[0]
    assert a.id in (p["a"]["id"], p["b"]["id"])


def test_kenne_nicht_pause_endet_mit_einem_spaeteren_urteil(db):
    a, b, c = _rezept(db, "A"), _rezept(db, "B"), _rezept(db, "C")
    vorliebe.urteilen(db, "rezept", "kenne_nicht", c.id)
    db.flush()
    vorliebe.urteilen(db, "rezept", "ja", c.id)
    db.flush()
    gezogen = {k for _ in range(30) for p in vorliebe.paare(db, "rezept", rng=random.Random(_))
               for k in (p["a"]["id"], p["b"]["id"])}
    assert c.id in gezogen
    assert c.id in {k["id"] for k in vorliebe.stapel_karten(db, anzahl=5)}


def test_paare_ohne_uebersprungene_solange_zwei_bleiben(db):
    a, b, c, d = (_rezept(db, n) for n in "ABCD")
    rng = random.Random(4)
    for _ in range(20):
        p = vorliebe.paare(db, "rezept", rng=rng, ohne={a.id, b.id})[0]
        assert {p["a"]["id"], p["b"]["id"]} == {c.id, d.id}
    # Bleiben keine zwei, spielen die Uebersprungenen wieder mit.
    assert vorliebe.paare(db, "rezept", rng=rng, ohne={a.id, b.id, c.id})


def test_paare_ohne_ueber_die_route(db):
    from app.api.routes_vorliebe import paare
    a, b, c, d = (_rezept(db, n) for n in "ABCD")
    for _ in range(10):
        p = paare(ziel="rezept", anzahl=1, fest=None, ohne=f"{a.id},{b.id},x", db=db)["paare"][0]
        assert {p["a"]["id"], p["b"]["id"]} == {c.id, d.id}


def test_paare_ziehen_ohne_alle_paare_zu_bauen(db):
    # Zwei Stufen: die Zahl der Gewinn-Rechnungen waechst linear, nicht quadratisch.
    for i in range(60):
        _rezept(db, f"R{i}")
    zaehler = {"n": 0}
    echt = vorliebe.gewinn
    def zaehlend(*a):
        zaehler["n"] += 1
        return echt(*a)
    vorliebe.gewinn = zaehlend
    try:
        assert len(vorliebe.paare(db, "rezept", anzahl=1, rng=random.Random(1))) == 1
    finally:
        vorliebe.gewinn = echt
    assert zaehler["n"] < 60     # vorher 60*59/2 = 1770


def test_paare_zutaten_nur_aus_planbaren_rezepten(db):
    lachs, tofu, rest = _zutat(db, "Lachs", 1), _zutat(db, "Tofu", 2), _zutat(db, "Ungenutzt", 3)
    _rezept(db, "L", lachs)
    _rezept(db, "T", tofu)
    paare = vorliebe.paare(db, "zutat", anzahl=5, rng=random.Random(2))
    assert len(paare) == 5
    for p in paare:
        assert {p["a"]["id"], p["b"]["id"]} == {lachs.id, tofu.id}
        assert rest.id not in (p["a"]["id"], p["b"]["id"])


def test_zutaten_duell_nur_innerhalb_einer_gruppe(db):
    """Owner 2026-11-06: welches Obst lieber, welche Huelsenfrucht lieber."""
    apfel = Ingredient(name_canonical="Apfel", category="Obst", default_unit="g", lager_product_id=11)
    birne = Ingredient(name_canonical="Birne", category="Obst", default_unit="g", lager_product_id=12)
    lachs = Ingredient(name_canonical="Lachsfilet", category="Protein", default_unit="g", lager_product_id=13)
    huhn = Ingredient(name_canonical="Hähnchenbrust", category="Protein", default_unit="g", lager_product_id=14)
    bohnen = Ingredient(name_canonical="Kidneybohnen (Dose)", category="Konserve", default_unit="g", lager_product_id=15)
    for z in (apfel, birne, lachs, huhn, bohnen):
        db.add(z)
        db.flush()
        _rezept(db, "R " + z.name_canonical, z)
    assert [vorliebe.duell_gruppe(z) for z in (lachs, huhn, bohnen)] == ["Fisch", "Fleisch", "Hülsenfrüchte"]
    paare = vorliebe.paare(db, "zutat", anzahl=8, rng=random.Random(3))
    assert paare, "Obst gegen Obst muss spielbar sein"
    for p in paare:
        assert p["a"]["gruppe"] == p["b"]["gruppe"] == "Obst"


def test_zu_wenig_fuer_ein_duell(db):
    _rezept(db, "Allein")
    assert vorliebe.paare(db, "rezept") == []


def test_rangliste(db):
    a, b, c = _rezept(db, "A"), _rezept(db, "B"), _rezept(db, "C")
    vorliebe.urteilen(db, "rezept", "duell", a.id, b.id)
    r = vorliebe.rangliste(db, "rezept")
    assert [e["id"] for e in r["eintraege"]] == [a.id, b.id]
    assert r["eintraege"][0]["wert"] > 50 > r["eintraege"][1]["wert"]
    assert r["ohne_urteil"] == 1 and c.id not in [e["id"] for e in r["eintraege"]]


def test_gewichte_bleiben_summe_eins_und_rangfolge_der_phase():
    w = MealDecisionEngine._gewichte(None)
    assert sum(w.values()) == pytest.approx(1.0)
    assert w["w_pref"] == pytest.approx(vorliebe.GEWICHT_IM_PLAN)
    assert w["w_macro"] > w["w_pref"]  # die Makros fuehren


def test_planer_nimmt_bei_sonst_gleichen_rezepten_das_lieblingsgericht(db, mock_lager):
    a, b = _rezept(db, "A"), _rezept(db, "B")
    slot = MealSlot(date=date.today(), slot_type="snack", status="planned")
    db.add(slot)
    db.flush()
    for _ in range(3):
        vorliebe.urteilen(db, "rezept", "duell", b.id, a.id)
    ergebnis = MealDecisionEngine(db, lager=mock_lager).decide_best_for_slot(slot, None)
    assert ergebnis.selected_recipe_id == b.id
    assert any("Magst du" in g for g in ergebnis.explanation)
    assert ergebnis.score_breakdown[str(b.id)].vorliebe > 0.5


def test_varianz_sinkt_mit_jedem_urteil(db):
    a, b, c = _rezept(db, "A"), _rezept(db, "B"), _rezept(db, "C")
    vorliebe.urteilen(db, "rezept", "duell", a.id, b.id)
    _, _, v1 = vorliebe.schaetzung(db, "rezept")
    for _ in range(4):
        vorliebe.urteilen(db, "rezept", "duell", a.id, b.id)
    _, _, v5 = vorliebe.schaetzung(db, "rezept")
    assert v5[a.id] < v1[a.id] < vorliebe.PRIOR_SIGMA ** 2
    assert c.id not in v5


def test_paare_meiden_das_laengst_geklaerte(db):
    """A gegen B ist zwanzigmal entschieden; gezogen werden sollen fast nur
    Paare mit C, D, E, ueber die noch nichts bekannt ist."""
    a, b = _rezept(db, "A"), _rezept(db, "B")
    neu = [_rezept(db, n).id for n in "CDE"]
    for _ in range(20):
        vorliebe.urteilen(db, "rezept", "duell", a.id, b.id)
    rng = random.Random(7)
    paare = vorliebe.paare(db, "rezept", anzahl=12, rng=rng)
    mit_neuem = sum(1 for p in paare if p["a"]["id"] in neu or p["b"]["id"] in neu)
    assert mit_neuem >= 11
    assert not any({p["a"]["id"], p["b"]["id"]} == {a.id, b.id} for p in paare)


def test_vorrat_verteilt_sich(db):
    ids = [_rezept(db, f"R{i}").id for i in range(10)]
    paare = vorliebe.paare(db, "rezept", anzahl=10, rng=random.Random(3))
    gezogen = {k for p in paare for k in (p["a"]["id"], p["b"]["id"])}
    assert len(gezogen) >= 8 and gezogen <= set(ids)


def test_fest_bleibt_erster_eintrag(db):
    ids = [_rezept(db, f"R{i}").id for i in range(5)]
    p = vorliebe.paare(db, "rezept", anzahl=1, fest=ids[2], rng=random.Random(1))[0]
    assert ids[2] in (p["a"]["id"], p["b"]["id"])


def test_wahl_runde_hat_sechs_verschiedene(db):
    for i in range(8):
        _rezept(db, f"R{i}")
    runden = vorliebe.wahl_runden(db, anzahl=2, rng=random.Random(2))
    assert len(runden) == 2
    for r in runden:
        assert r["waehlen"] == 3 and len({k["id"] for k in r["karten"]}) == 6


def test_wahl_braucht_sechs_im_bestand(db):
    for i in range(5):
        _rezept(db, f"R{i}")
    assert vorliebe.wahl_runden(db) == []


def test_wahl_zaehlt_wie_drei_duelle_und_geht_ganz_zurueck(db):
    r = [_rezept(db, f"R{i}").id for i in range(6)]
    kennung = vorliebe.waehlen(db, r[:3], r[3:])
    assert db.query(VorliebeUrteil).filter_by(kennung=kennung).count() == 9
    v = vorliebe.rezept_vorliebe(db)
    assert min(v[k] for k in r[:3]) > 0.5 > max(v[k] for k in r[3:])
    _, menge = vorliebe.staerken(db, "rezept")
    assert menge[r[0]] == pytest.approx(1.0)  # drei Zeilen zu je einem Drittel
    assert vorliebe.rangliste(db, "rezept")["urteile_gesamt"] == 1
    assert vorliebe.zuruecknehmen(db, kennung=kennung)
    assert db.query(VorliebeUrteil).count() == 0


def test_wahl_lehnt_ueberschneidung_und_doppelte_runde_ab(db):
    r = [_rezept(db, f"R{i}").id for i in range(6)]
    with pytest.raises(DomainError):
        vorliebe.waehlen(db, r[:3], r[2:])
    vorliebe.waehlen(db, r[:3], r[3:], kennung="op-1")
    with pytest.raises(DomainError):
        vorliebe.waehlen(db, r[:3], r[3:], kennung="op-1")
    with pytest.raises(DomainError):
        vorliebe.urteilen(db, "rezept", "wahl", r[0], r[1])


def test_stapel_unbedingt_staerker_als_ja_eher_nicht_darunter(db):
    a, b, c = _rezept(db, "A"), _rezept(db, "B"), _rezept(db, "C")
    vorliebe.urteilen(db, "rezept", "unbedingt", a.id)
    vorliebe.urteilen(db, "rezept", "ja", b.id)
    vorliebe.urteilen(db, "rezept", "eher_nicht", c.id)
    v = vorliebe.rezept_vorliebe(db)
    assert v[a.id] > v[b.id] > 0.5 > v[c.id]


def test_stapel_ja_halb_so_viel_wie_oefter_gegen_anker(db):
    """Ja zaehlt halb so viel wie ein Duell, ``oefter`` wie zwei: also ein Viertel."""
    a, b = _rezept(db, "A"), _rezept(db, "B")
    for _ in range(4):
        vorliebe.urteilen(db, "rezept", "ja", a.id)
    vorliebe.urteilen(db, "rezept", "oefter", b.id)
    v = vorliebe.rezept_vorliebe(db)
    assert v[a.id] == pytest.approx(v[b.id], abs=1e-6)


def test_stapel_nur_fuer_rezepte(db):
    z = _zutat(db, "Lachs", 1)
    with pytest.raises(DomainError):
        vorliebe.urteilen(db, "zutat", "ja", z.id)


def test_stapel_zuerst_ohne_urteil_dann_unsicherste(db):
    a, b, c = _rezept(db, "A"), _rezept(db, "B"), _rezept(db, "C")
    for _ in range(5):
        vorliebe.urteilen(db, "rezept", "duell", a.id, b.id)
    vorliebe.urteilen(db, "rezept", "ja", b.id)
    karten = vorliebe.stapel_karten(db, anzahl=3, rng=random.Random(2))
    assert [k["id"] for k in karten][0] == c.id
    # a hat weniger Urteile als b, ist also unsicherer.
    assert [k["id"] for k in karten][1:] == [a.id, b.id]
    assert [k["id"] for k in vorliebe.stapel_karten(db, ohne={c.id})][0] == a.id


def test_stapel_laesst_kenne_nicht_und_ausgeblendete_aus(db):
    a, b, c = _rezept(db, "A"), _rezept(db, "B"), _rezept(db, "C")
    vorliebe.urteilen(db, "rezept", "kenne_nicht", a.id)
    vorliebe.urteilen(db, "rezept", "will_nicht", b.id)
    assert [k["id"] for k in vorliebe.stapel_karten(db, anzahl=5)] == [c.id]
    # Nach einem Stapel-Urteil ist es nicht mehr auf der Probierliste.
    vorliebe.urteilen(db, "rezept", "ja", a.id)
    assert a.id not in vorliebe.probierliste(db)


def test_rangliste_reiht_vorsichtig(db):
    """Zwei Siege gegen Unbewertete gegen acht „Unbedingt“ und zwei „seltener“: der
    Schaetzwert des Doppelsiegers ist hoeher, gereiht wird er trotzdem dahinter, weil
    hinter dem anderen zehn Urteile stehen (Owner-Wahl 2026-12-06)."""
    fest, wackel = _rezept(db, "Fest"), _rezept(db, "Wackel")
    x, y = _rezept(db, "X"), _rezept(db, "Y")
    for _ in range(8):
        vorliebe.urteilen(db, "rezept", "unbedingt", fest.id)
    for _ in range(2):
        vorliebe.urteilen(db, "rezept", "seltener", fest.id)
    for gegner in (x, y):
        vorliebe.urteilen(db, "rezept", "duell", wackel.id, gegner.id)
    s, _, var = vorliebe.schaetzung(db, "rezept")
    r = vorliebe.rangliste(db, "rezept")["eintraege"]
    assert s[wackel.id] > s[fest.id] and var[wackel.id] > var[fest.id]
    assert [e["id"] for e in r][:2] == [fest.id, wackel.id]


def test_rangliste_bewegung_seit_dreissig_tagen(db):
    a, b, c = _rezept(db, "A"), _rezept(db, "B"), _rezept(db, "C")
    alt = datetime.now() - timedelta(days=40)
    u = vorliebe.urteilen(db, "rezept", "duell", a.id, b.id)
    u.am = alt
    for _ in range(3):
        vorliebe.urteilen(db, "rezept", "duell", b.id, a.id)
    vorliebe.urteilen(db, "rezept", "seltener", c.id)
    db.flush()
    r = {e["id"]: e for e in vorliebe.rangliste(db, "rezept")["eintraege"]}
    assert r[b.id]["bewegung"] == 1 and r[a.id]["bewegung"] == -1
    assert r[c.id]["neu"] is True and r[c.id]["bewegung"] is None


def test_rangliste_ohne_alten_stand_ohne_bewegung(db):
    a, b = _rezept(db, "A"), _rezept(db, "B")
    vorliebe.urteilen(db, "rezept", "duell", a.id, b.id)
    assert all("bewegung" not in e and "neu" not in e for e in vorliebe.rangliste(db, "rezept")["eintraege"])
