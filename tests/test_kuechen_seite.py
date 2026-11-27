"""Profil "Meine Küche" und Rezeptliste rendern mit dem Kuechen-Bestand."""

import json

from starlette.requests import Request

from app.models import KuechenGeraet, Recipe, UserProfile


def _anfrage(pfad: str) -> Request:
    return Request({"type": "http", "method": "GET", "path": pfad, "headers": [],
                    "query_string": b"", "server": ("t", 80), "scheme": "http",
                    "root_path": "", "app": None})


def _welt(db):
    db.add(KuechenGeraet(name="Herd", kennung="herd", grundausstattung=True))
    db.add(KuechenGeraet(name="Sparschäler", kennung="sparschaeler", ersatz_json='["Messer"]'))
    db.add(Recipe(name="Suppe", cook_time_min=10, geraete_json=json.dumps(["Herd"])))
    db.add(Recipe(name="Kartoffeln", cook_time_min=10, geraete_json=json.dumps(["Herd", "Sparschäler"])))
    db.add(Recipe(name="Waffeln", cook_time_min=10, geraete_json=json.dumps(["Waffeleisen"])))
    p = UserProfile()
    p.vorhandene_geraete = ["Messer"]
    p.bekannte_geraete = ["Messer", "Sparschäler"]
    db.add(p)
    db.commit()


def test_kuechen_seite_ordnet_neu_grund_und_weitere(db):
    from app.api.routes_dashboard import _kuechen_seite
    _welt(db)
    seite = _kuechen_seite(db, db.query(UserProfile).one())
    assert [g["name"] for g in seite["kueche_neu"]] == ["Waffeleisen"]
    assert [g["name"] for g in seite["kueche_grund"]] == ["Herd"]
    assert seite["kueche_grund"][0]["hat"]
    weitere = {g["name"]: g for g in seite["kueche_weitere"]}
    assert weitere["Sparschäler"]["ersatz"] == ["Messer"]
    # Suppe und Kartoffeln (Messer statt Sparschäler), Waffeln nicht.
    assert (seite["kueche_machbar"], seite["kueche_rezepte"]) == (2, 3)
    assert seite["kueche_neu"][0]["gewinn"] == 1


def test_profilseite_und_rezeptliste_rendern(db, monkeypatch):
    from app.api import routes_dashboard, routes_recipes
    _welt(db)
    html = routes_dashboard.profile_page(_anfrage("/profil"), flash="", flash_art="", db=db).body.decode()
    assert 'id="kueche"' in html and "Neu im Katalog" in html and "Waffeleisen" in html
    assert "2</b> von 3 Rezepten" in html
    liste = routes_recipes.recipes_list_page(
        _anfrage("/rezepte"), q="", tags="", max_time=None, max_kcal=None, flash="",
        show_hidden=False, auch_ohne_geraet=False, db=db).body.decode()
    assert "Suppe" in liste and "Waffeln" not in liste and "Alle (+1)" in liste
    alle = routes_recipes.recipes_list_page(
        _anfrage("/rezepte"), q="", tags="", max_time=None, max_kcal=None, flash="",
        show_hidden=False, auch_ohne_geraet=True, db=db).body.decode()
    assert "Waffeln" in alle and "fehlt: Waffeleisen" in alle
