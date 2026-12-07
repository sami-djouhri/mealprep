"""Rezeptbilder: Vault-Feld bild, eigenes Foto ohne Metadaten, Sinnbild."""

import io
from pathlib import Path

import pytest

from app.domain import DomainError
from app.models import Recipe, RezeptFoto
from app.services import bilder
from app.services import rezept_vault as rv
from app.services.recipes import RecipesService
from tests.test_rezept_vault import _schreiben, vault  # noqa: F401  (Fixture)

BILD = ('bild: {"datei": "reis.webp", "quelle": "Kochwiki, Reis", '
        '"urheber": "Beispiel", "lizenz": "CC BY-SA 3.0"}\n')


def _mit_bild(vault: Path, kopf: str = BILD, datei: bool = True) -> None:
    pfad = vault / "rezepte" / "Hähnchen mit Reis.md"
    text = pfad.read_text(encoding="utf-8").replace("kochzeit_min: 25\n", "kochzeit_min: 25\n" + kopf)
    pfad.write_text(text, encoding="utf-8")
    if datei:
        (vault / "bilder").mkdir(exist_ok=True)
        (vault / "bilder" / "reis.webp").write_bytes(b"RIFF....WEBP")


def test_bild_aus_dem_vault_mit_hinweis(db, vault, monkeypatch):  # noqa: F811
    _mit_bild(vault)
    rv.einspielen(db, rv.lesen(vault))
    r = db.query(Recipe).filter_by(kennung="haehnchen-mit-reis").one()
    assert r.bild["lizenz"] == "CC BY-SA 3.0"
    monkeypatch.setattr(bilder, "vault_pfad", lambda: vault)
    info = bilder.bild_info(r, None)
    assert info["art"] == "vault" and "Beispiel" in info["hinweis"]
    daten, mime = bilder.ausliefern(db, r)
    assert daten == b"RIFF....WEBP" and mime == "image/webp"


def test_bild_ohne_lizenz_oder_datei_ist_ein_befund(vault):  # noqa: F811
    _mit_bild(vault, kopf='bild: {"datei": "reis.webp"}\n')
    with pytest.raises(rv.VaultFehler) as e:
        rv.lesen(vault)
    assert any("bild braucht" in b for b in e.value.befunde)


def test_fehlende_bilddatei_ist_ein_befund(vault):  # noqa: F811
    _mit_bild(vault, datei=False)
    with pytest.raises(rv.VaultFehler) as e:
        rv.lesen(vault)
    assert any("fehlt in bilder/" in b for b in e.value.befunde)


def test_bild_aendert_den_fingerabdruck(vault):  # noqa: F811
    _mit_bild(vault)
    vorher = rv.fingerabdruck(vault)
    (vault / "bilder" / "reis.webp").write_bytes(b"RIFF..neu..WEBP")
    assert rv.fingerabdruck(vault) != vorher


def test_ohne_bild_ein_sinnbild_nach_mahlzeit_und_geschirr(db):
    r = Recipe(name="Pfannkuchen", cook_time_min=10)
    r.tags = ["fruehstueck"]
    r.geraete_json = '["Pfanne", "Herd"]'
    db.add(r)
    db.flush()
    daten, mime = bilder.ausliefern(db, r)
    svg = daten.decode()
    assert mime == "image/svg+xml" and "#f59e42" in svg and "<circle" in svg
    assert bilder.bild_info(r, None)["art"] == "sinnbild"


def test_sinnbild_maskiert_den_namen(db):
    r = Recipe(name='<script>"x"</script>', cook_time_min=10)
    db.add(r)
    db.flush()
    assert "<script>" not in bilder.sinnbild(r)


def _jpeg_mit_ort() -> bytes:
    from PIL import Image
    bild = Image.new("RGB", (3000, 2000), (200, 120, 40))
    exif = Image.Exif()
    exif[0x8825] = {2: (51, 0, 0)}  # GPS-Block
    exif[0x0112] = 6                 # Ausrichtung: um 90 Grad drehen
    aus = io.BytesIO()
    bild.save(aus, "JPEG", exif=exif)
    return aus.getvalue()


def test_eigenes_foto_ohne_metadaten_gedreht_und_verkleinert(db):
    from PIL import Image
    r = Recipe(name="Eigenes", cook_time_min=5)
    db.add(r)
    db.flush()
    f = bilder.foto_speichern(db, r, _jpeg_mit_ort())
    with Image.open(io.BytesIO(f.daten)) as b:
        assert b.format == "WEBP"
        assert max(b.size) == bilder.FOTO_KANTE
        assert b.size[1] > b.size[0]  # nach EXIF gedreht: hochkant
        assert not b.getexif()
    assert bilder.bild_info(r, f.stand)["art"] == "foto"
    daten, mime = bilder.ausliefern(db, r)
    assert mime == "image/webp" and daten == f.daten


def test_neues_foto_ersetzt_das_alte(db):
    r = Recipe(name="Eigenes", cook_time_min=5)
    db.add(r)
    db.flush()
    a = bilder.foto_speichern(db, r, _jpeg_mit_ort()).stand
    from PIL import Image
    aus = io.BytesIO()
    Image.new("RGB", (50, 50), (1, 2, 3)).save(aus, "PNG")
    b = bilder.foto_speichern(db, r, aus.getvalue()).stand
    assert a != b and db.query(RezeptFoto).count() == 1


def test_kein_bild_wird_abgelehnt(db):
    r = Recipe(name="Eigenes", cook_time_min=5)
    db.add(r)
    db.flush()
    for roh in (b"", b"kein bild"):
        with pytest.raises(DomainError):
            bilder.foto_speichern(db, r, roh)


def test_rezept_loeschen_nimmt_das_foto_mit(db):
    r = Recipe(name="Eigenes", cook_time_min=5, owner_sub="a")
    db.add(r)
    db.flush()
    bilder.foto_speichern(db, r, _jpeg_mit_ort())
    assert RecipesService(db).delete(r.id)
    db.flush()
    assert db.query(RezeptFoto).count() == 0
