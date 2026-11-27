"""Rezept-Vault: lesen, pruefen, einspielen (app/services/rezept_vault.py)."""

from pathlib import Path

import pytest
from sqlalchemy import select

from app.models import Ingredient, MealSlot, Recipe, RecipeHidden
from app.services import rezept_vault as rv


def _schreiben(wurzel: Path, ordner: str, name: str, text: str) -> None:
    (wurzel / ordner).mkdir(parents=True, exist_ok=True)
    (wurzel / ordner / f"{name}.md").write_text(text, encoding="utf-8")


@pytest.fixture
def vault(tmp_path: Path) -> Path:
    for o in rv.ORDNER.values():
        (tmp_path / o).mkdir()
    _schreiben(tmp_path, "geraete", "Topf", "---\ntyp: geraet\nkennung: topf\nwissen: []\n---\n")
    _schreiben(tmp_path, "geraete", "Herd", "---\ntyp: geraet\nkennung: herd\n---\n")
    _schreiben(tmp_path, "geraete", "Schüssel", "---\ntyp: geraet\nkennung: schuessel\n---\n")
    _schreiben(tmp_path, "techniken", "Reis kochen",
               '---\ntyp: technik\nkennung: reis-kochen\ngeraete: ["[[Topf]]", "[[Herd]]"]\n---\n')
    _schreiben(tmp_path, "zutaten", "Reis",
               "---\ntyp: zutat\nkennung: reis\nkategorie: Getreide\neinheit: g\n"
               "haltbarkeit: MHD\nnaehrwerte_100: {kcal: 350}\npackungen: [1000]\n---\n")
    _schreiben(tmp_path, "zutaten", "Hähnchenbrust",
               "---\ntyp: zutat\nkennung: haehnchenbrust\nkategorie: Protein\neinheit: g\n"
               "haltbarkeit: FRESH\n---\n")
    _schreiben(tmp_path, "rezepte", "Hähnchen mit Reis",
               "---\ntyp: rezept\nkennung: haehnchen-mit-reis\nportionen: 1\nkochzeit_min: 25\n"
               'tags: [mittagessen]\nnaehrwerte_portion: {kcal: 600}\n'
               'techniken: ["[[Reis kochen]]"]\ngeraete: ["[[Schüssel]]"]\n---\n\n'
               "## Zutaten\n\n- 120 g [[Reis]]\n- 200 g [[Hähnchenbrust]] (optional)\n\n"
               "## Zubereitung\n\nReis kochen. Hähnchen braten.\n")
    return tmp_path


def test_lesen_rechnet_geraete_aus_den_techniken(vault):
    b = rv.lesen(vault)
    (r,) = b.rezepte
    assert r.techniken == ["Reis kochen"]
    assert r.geraete == ["Herd", "Schüssel", "Topf"]
    assert [(z.zutat, z.menge, z.optional) for z in r.zutaten] == [
        ("Reis", 120.0, False), ("Hähnchenbrust", 200.0, True)]
    assert r.anleitung == "Reis kochen. Hähnchen braten."


def test_jeder_fehler_wird_gemeldet_nicht_nur_der_erste(vault):
    _schreiben(vault, "rezepte", "Kaputt",
               "---\ntyp: rezept\nkennung: Kaputt\nportionen: 0\nkochzeit_min: 5\n"
               'techniken: ["[[Gibt es nicht]]"]\nfarbe: rot\n---\n\n'
               "## Zutaten\n\n- viel [[Reis]]\n- 5 Tassen [[Reis]]\n- 5 g [[Unbekannt]]\n")
    with pytest.raises(rv.VaultFehler) as e:
        rv.lesen(vault)
    text = "\n".join(e.value.befunde)
    for erwartet in ("kennung 'Kaputt'", "portionen", "[[Gibt es nicht]]",
                     "unbekanntes Feld 'farbe'", "'- viel [[Reis]]'", "Tassen",
                     "[[Unbekannt]]"):
        assert erwartet in text


def test_leerer_vault_ist_ein_fehler_kein_alles_loeschen(tmp_path):
    for o in rv.ORDNER.values():
        (tmp_path / o).mkdir()
    with pytest.raises(rv.VaultFehler):
        rv.lesen(tmp_path)


def test_einspielen_ist_wiederholbar(db, vault):
    b = rv.lesen(vault)
    erster = rv.einspielen(db, b)
    assert (erster["rezepte_neu"], erster["zutaten_neu"]) == (1, 2)
    zweiter = rv.einspielen(db, b)
    assert (zweiter["rezepte_neu"], zweiter["rezepte_geaendert"],
            zweiter["zutaten_geaendert"]) == (0, 0, 0)
    r = db.execute(select(Recipe)).scalar_one()
    assert r.owner_sub is None and r.aus_vault
    assert r.geraete == ["Herd", "Schüssel", "Topf"]
    assert len(r.ingredients) == 2


def test_umbenennen_behaelt_die_rezept_id(db, vault):
    rv.einspielen(db, rv.lesen(vault))
    alt = db.execute(select(Recipe)).scalar_one().id
    alt_datei = vault / "rezepte" / "Hähnchen mit Reis.md"
    (vault / "rezepte" / "Hähnchen und Reis.md").write_text(alt_datei.read_text())
    alt_datei.unlink()
    bericht = rv.einspielen(db, rv.lesen(vault))
    r = db.execute(select(Recipe)).scalar_one()
    assert (r.id, r.name) == (alt, "Hähnchen und Reis")
    assert bericht["rezepte_entfernt"] == []


def test_alte_datenbank_wird_ueber_die_kennung_uebernommen(db, vault):
    """So sieht die Datenbank nach Migration 0016 aus: ASCII-Name, Kennung gesetzt."""
    z = Ingredient(name_canonical="Haehnchenbrust", kennung="haehnchenbrust",
                   lager_product_id=7)
    r = Recipe(name="Haehnchen mit Reis", kennung="haehnchen-mit-reis", owner_sub=None)
    db.add_all([z, r])
    db.flush()
    rv.einspielen(db, rv.lesen(vault))
    assert db.get(Ingredient, z.id).name_canonical == "Hähnchenbrust"
    assert db.get(Ingredient, z.id).lager_product_id == 7  # gehoert der App, nicht dem Vault
    assert len(db.execute(select(Recipe)).scalars().all()) == 1


def test_private_rezepte_und_app_zutaten_bleiben_unberuehrt(db, vault):
    privat = Recipe(name="Mein Rezept", owner_sub="nutzer-a")
    app_zutat = Ingredient(name_canonical="Mehl")
    db.add_all([privat, app_zutat])
    db.flush()
    bericht = rv.einspielen(db, rv.lesen(vault))
    assert db.get(Recipe, privat.id) is not None
    assert bericht["zutaten_nur_app"] == ["Mehl"]


def test_entfernen_raeumt_plaene_und_ausblendungen(db, vault):
    rv.einspielen(db, rv.lesen(vault))
    r = db.execute(select(Recipe)).scalar_one()
    from datetime import date

    db.add(RecipeHidden(owner_sub="nutzer-b", recipe_id=r.id))
    slot = MealSlot(owner_sub="nutzer-b", date=date(2026, 11, 2), slot_type="lunch",
                    planned_recipe_id=r.id)
    db.add(slot)
    db.flush()
    _schreiben(vault, "rezepte", "Nur Reis",
               "---\ntyp: rezept\nkennung: nur-reis\nportionen: 1\nkochzeit_min: 20\n---\n\n"
               "## Zutaten\n\n- 100 g [[Reis]]\n")
    (vault / "rezepte" / "Hähnchen mit Reis.md").unlink()
    bericht = rv.einspielen(db, rv.lesen(vault))
    assert bericht["rezepte_entfernt"] == ["Hähnchen mit Reis"]
    assert db.get(MealSlot, slot.id).planned_recipe_id is None
    assert db.execute(select(RecipeHidden)).scalars().all() == []


def test_zu_viele_loeschungen_auf_einmal_werden_verweigert(db, vault):
    for i in range(4):
        db.add(Recipe(name=f"Alt {i}", kennung=f"alt-{i}", owner_sub=None))
    db.flush()
    with pytest.raises(rv.VaultFehler) as e:
        rv.einspielen(db, rv.lesen(vault))
    assert "4 Katalogrezepte" in e.value.befunde[0]
    assert db.execute(select(Recipe).where(Recipe.kennung == "haehnchen-mit-reis")).first() is None


def test_der_echte_vault_ist_gueltig():
    """Laeuft nur, wenn der Vault eingehaengt ist (run-tests.sh haengt ihn ein)."""
    pfad = Path("/app/rezepte")
    if not (pfad / "rezepte").is_dir():
        pytest.skip("Rezept-Vault nicht eingehaengt")
    b = rv.lesen(pfad)
    assert len(b.rezepte) >= 45


def _nur_reis(vault: Path, extra: str = "") -> None:
    _schreiben(vault, "rezepte", "Nur Reis",
               "---\ntyp: rezept\nkennung: nur-reis\nportionen: 1\nkochzeit_min: 20\n"
               f"{extra}---\n\n## Zutaten\n\n- 100 g [[Reis]]\n")


def test_zusammenfuehren_haengt_alles_auf_den_nachfolger(db, vault):
    """Owner 2026-11-08: ein Gericht, mehrere Namen. Der Doppelte faellt, was an
    ihm hing, zieht um, sein Name bleibt als Alias und die Suche findet ihn."""
    from datetime import date, datetime

    from app.models import IntakeItem, RezeptFoto, VorliebeUrteil
    from app.services.recipes import RecipesService

    _nur_reis(vault)
    rv.einspielen(db, rv.lesen(vault))
    alt = db.execute(select(Recipe).where(Recipe.kennung == "haehnchen-mit-reis")).scalar_one()
    neu = db.execute(select(Recipe).where(Recipe.kennung == "nur-reis")).scalar_one()
    alt_id, neu_id = alt.id, neu.id
    slot = MealSlot(owner_sub="nutzer-b", date=date(2026, 11, 9), slot_type="lunch",
                    planned_recipe_id=alt_id)
    essen = IntakeItem(owner_sub="nutzer-b", timestamp=datetime(2026, 11, 8, 12),
                       source_type="RECIPE_PORTION", source_id=alt_id, amount=1, unit="portion")
    urteil = VorliebeUrteil(owner_sub="nutzer-b", ziel="rezept", art="duell", a_id=neu_id, b_id=alt_id)
    db.add_all([slot, essen, urteil,
                RecipeHidden(owner_sub="nutzer-b", recipe_id=alt_id),
                RecipeHidden(owner_sub="nutzer-c", recipe_id=alt_id),
                RecipeHidden(owner_sub="nutzer-c", recipe_id=neu_id),
                RezeptFoto(owner_sub="nutzer-b", recipe_id=alt_id, daten=b"x", stand="1")])
    db.flush()

    (vault / "rezepte" / "Hähnchen mit Reis.md").unlink()
    _nur_reis(vault, 'aliases: ["Hähnchen mit Reis"]\nersetzt: [haehnchen-mit-reis]\n')
    bericht = rv.einspielen(db, rv.lesen(vault), max_entfernen=0)

    assert bericht["rezepte_zusammengefuehrt"] == ["Hähnchen mit Reis -> Nur Reis"]
    assert bericht["rezepte_entfernt"] == []
    assert db.get(Recipe, alt_id) is None
    assert db.get(MealSlot, slot.id).planned_recipe_id == neu_id
    assert db.get(IntakeItem, essen.id).source_id == neu_id
    assert db.get(VorliebeUrteil, urteil.id).b_id == neu_id
    versteckt = {(h.owner_sub, h.recipe_id) for h in db.execute(select(RecipeHidden)).scalars()}
    assert versteckt == {("nutzer-b", neu_id), ("nutzer-c", neu_id)}
    assert [(f.owner_sub, f.recipe_id) for f in db.execute(select(RezeptFoto)).scalars()] == [
        ("nutzer-b", neu_id)]
    assert db.get(Recipe, neu_id).aliases == ["Hähnchen mit Reis"]
    gefunden = RecipesService(db).filter(q="Hähnchen", include_hidden=True)
    assert [r.id for r in gefunden] == [neu_id]

    zweiter = rv.einspielen(db, rv.lesen(vault), max_entfernen=0)
    assert (zweiter["rezepte_zusammengefuehrt"], zweiter["rezepte_geaendert"]) == ([], 0)


def test_ersetzt_und_aliases_werden_geprueft(vault):
    _nur_reis(vault, 'aliases: ["Hähnchen mit Reis"]\nersetzt: [haehnchen-mit-reis, Gross]\n')
    with pytest.raises(rv.VaultFehler) as e:
        rv.lesen(vault)
    text = "\n".join(e.value.befunde)
    assert "ersetzt muss eine Liste von Kennungen" in text
    assert "Alias 'Hähnchen mit Reis' ist schon Name" in text


def test_geraete_mit_grundausstattung_und_ersatz_landen_in_der_tabelle(db, vault):
    from app.models import KuechenGeraet
    _schreiben(vault, "geraete", "Topf",
               "---\ntyp: geraet\nkennung: topf\ngrundausstattung: true\n---\n\nZum Kochen.\n\nMehr.\n")
    _schreiben(vault, "geraete", "Schüssel",
               '---\ntyp: geraet\nkennung: schuessel\nersatz: ["[[Topf]]"]\n---\n')
    rv.einspielen(db, rv.lesen(vault))
    zeilen = {g.name: g for g in db.execute(select(KuechenGeraet)).scalars()}
    assert set(zeilen) == {"Herd", "Schüssel", "Topf"}
    assert zeilen["Topf"].grundausstattung and zeilen["Topf"].beschreibung == "Zum Kochen."
    assert zeilen["Schüssel"].ersatz == ["Topf"] and not zeilen["Schüssel"].grundausstattung
    (vault / "geraete" / "Herd.md").unlink()
    _schreiben(vault, "techniken", "Reis kochen",
               '---\ntyp: technik\nkennung: reis-kochen\ngeraete: ["[[Topf]]"]\n---\n')
    rv.einspielen(db, rv.lesen(vault))
    assert {g.name for g in db.execute(select(KuechenGeraet)).scalars()} == {"Schüssel", "Topf"}


def test_geraete_felder_werden_geprueft(vault):
    _schreiben(vault, "geraete", "Topf",
               '---\ntyp: geraet\nkennung: topf\ngrundausstattung: ja\nersatz: ["[[Topf]]", "[[Wok]]"]\n---\n')
    with pytest.raises(rv.VaultFehler) as e:
        rv.lesen(vault)
    text = "\n".join(e.value.befunde)
    for erwartet in ("grundausstattung muss true oder false", "nennt das Geraet selbst", "[[Wok]]"):
        assert erwartet in text
