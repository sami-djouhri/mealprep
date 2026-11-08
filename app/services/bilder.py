"""Rezeptbilder: eigenes Foto, Bild aus dem Vault, sonst ein Sinnbild.

Entscheid 2026-11-04: Bilder kommen aus dem Kiwix-Bestand im Haus
(Kochwiki, Wikipedia) und liegen mit Urheber und Lizenz im Rezept-Vault. Ein
eigenes Foto geht vor. Fehlt beides, zeichnet der Dienst ein Sinnbild aus
Mahlzeitart und Kochgeschirr, damit Web und App nie eine leere Flaeche zeigen.

Eine Adresse fuer alles: ``GET /recipes/{id}/bild`` liefert immer ein Bild.
``bild_url`` haengt ``?v=<stand>`` an, ein neues Foto trifft also keinen alten
Zwischenspeicher.

Ein Handyfoto traegt in seinen EXIF-Daten den Aufnahmeort. Gespeichert wird
deshalb nie die hochgeladene Datei, sondern ein neu geschriebenes WebP ohne
Metadaten, gedreht nach der EXIF-Ausrichtung und auf ``FOTO_KANTE`` verkleinert.
"""

from __future__ import annotations

import hashlib
import io
from pathlib import Path
from xml.sax.saxutils import escape

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.domain import DomainError
from app.models import Recipe, RezeptFoto
from app.services.rezept_vault import BILDER

FOTO_KANTE = 1200
FOTO_QUALITAET = 80
FOTO_MAX_BYTES = 12 * 1024 * 1024
# Schutz vor Bildbomben: ein 12-MB-JPEG kann sich auf Gigabytes entpacken.
FOTO_MAX_PIXEL = 40_000_000

MIME = {".webp": "image/webp", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png"}

# Mahlzeitfarben wie in styles.css (--meal-*), Reihenfolge = Vorrang.
FARBEN = (
    ("fruehstueck", "#f59e42"),
    ("mittagessen", "#34d399"),
    ("abendessen", "#a78bfa"),
    ("snack", "#38bdf8"),
)
FARBE_SONST = "#d4a24c"

# Strichzeichnungen im 24er-Raster (wie die Navigation), nach Kochgeschirr.
# Erstes passendes Geraet gewinnt.
SINNBILDER = (
    ("Standmixer", '<path d="M8 3h8l-1 11H9z"/><path d="M9 14h6v3a2 2 0 0 1-2 2h-2a2 2 0 0 1-2-2z"/>'
                   '<path d="M7 21h10"/><path d="M10 7h4"/>'),
    ("Toaster", '<rect x="3" y="9" width="18" height="11" rx="3"/><path d="M8 9V6a2 2 0 0 1 2-2h0'
                'a2 2 0 0 1 2 2v3"/><path d="M13 9V6a2 2 0 0 1 2-2h0a2 2 0 0 1 2 2v3"/>'
                '<path d="M7 14h2"/>'),
    ("Pfanne", '<circle cx="9" cy="13" r="6"/><path d="M15 13h7"/><path d="M7 11c1-1 3-1 4 0"/>'),
    ("Topf", '<path d="M4 9h16v8a3 3 0 0 1-3 3H7a3 3 0 0 1-3-3z"/><path d="M2 9h20"/>'
             '<path d="M9 5c0-1 1-2 3-2s3 1 3 2"/><path d="M12 5v4"/>'),
    ("Schüssel", '<path d="M3 11h18a9 9 0 0 1-18 0z"/><path d="M8 21h8"/>'
                 '<path d="M9 7c0-1.5 1-2 1-3"/><path d="M13 7c0-1.5 1-2 1-3"/>'),
)
# Der Name sagt oft mehr als das Geschirr: eine Linsensuppe braucht auch eine
# Pfanne fuer die Zwiebeln, gemeint ist aber der Topf.
NAMENSHINWEISE = (
    ("Pfanne", ("pfanne", "omelette", "pancake", "rührei", "ruehrei", "bratkartoffel", "schnitzel")),
    ("Topf", ("suppe", "eintopf", "curry", "chili", "gulasch", "risotto", "porridge", "bolognese")),
    ("Schüssel", ("bowl", "salat", "joghurt", "quark", "skyr", "oats", "müsli")),
    ("Toaster", ("toast",)),
    ("Standmixer", ("shake", "smoothie")),
)
SINNBILD_SONST = ('<circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="4.5"/>'
                  '<path d="M3 4v5a2 2 0 0 0 2 2"/>')


def vault_pfad() -> Path:
    return Path(settings.REZEPT_VAULT_PFAD)


def _vault_datei(r: Recipe) -> Path | None:
    b = r.bild
    if not b or not b.get("datei"):
        return None
    datei = vault_pfad() / BILDER / Path(b["datei"]).name
    return datei if datei.is_file() else None


def foto(db: Session, recipe_id: int) -> RezeptFoto | None:
    return db.execute(select(RezeptFoto).where(RezeptFoto.recipe_id == recipe_id)).scalars().first()


def fotos_je_rezept(db: Session, ids: list[int]) -> dict[int, str]:
    """Stand des eigenen Fotos je Rezept, ohne die Bilddaten zu laden."""
    if not ids:
        return {}
    return dict(db.execute(
        select(RezeptFoto.recipe_id, RezeptFoto.stand).where(RezeptFoto.recipe_id.in_(ids))
    ).all())


def bild_info(r: Recipe, foto_stand: str | None) -> dict:
    """Was Web und App ueber das Bild wissen muessen: Adresse, Art, Hinweis."""
    if foto_stand:
        return {"url": f"/recipes/{r.id}/bild?v={foto_stand}", "art": "foto", "hinweis": None}
    b = r.bild
    if b:
        stand = hashlib.sha1(r.bild_json.encode()).hexdigest()[:10]
        hinweis = f"Bild: {b['urheber']}, {b['lizenz']} ({b['quelle']})"
        return {"url": f"/recipes/{r.id}/bild?v={stand}", "art": "vault", "hinweis": hinweis}
    return {"url": f"/recipes/{r.id}/bild?v=s1", "art": "sinnbild", "hinweis": None}


def adresse(r: Recipe) -> str:
    """Bildadresse samt Stand, mit eigenem Foto, wenn die Sitzung eins kennt."""
    from sqlalchemy.orm import object_session

    db = object_session(r)
    stand = fotos_je_rezept(db, [r.id]).get(r.id) if db is not None else None
    return bild_info(r, stand)["url"]


def ausliefern(db: Session, r: Recipe) -> tuple[bytes, str]:
    """Bilddaten und MIME-Typ, in der Reihenfolge Foto, Vault, Sinnbild."""
    f = foto(db, r.id)
    if f is not None:
        return f.daten, "image/webp"
    datei = _vault_datei(r)
    if datei is not None:
        return datei.read_bytes(), MIME.get(datei.suffix.lower(), "application/octet-stream")
    return sinnbild(r).encode(), "image/svg+xml"


def sinnbild(r: Recipe) -> str:
    tags = set(r.tags or [])
    farbe = next((f for t, f in FARBEN if t in tags), FARBE_SONST)
    geraete = set(r.geraete or [])
    name = r.name.lower()
    nach_name = next((g for g, woerter in NAMENSHINWEISE if any(w in name for w in woerter)), None)
    gesucht = [nach_name] if nach_name else []
    gesucht += [g for g, _ in SINNBILDER if g in geraete]
    zeichen = dict(SINNBILDER).get(gesucht[0]) if gesucht else SINNBILD_SONST
    # Leichte Abwandlung je Rezept, damit zwei Pfannengerichte nebeneinander
    # nicht wie dieselbe Kachel aussehen: Lage des Lichts aus dem Namen.
    h = int(hashlib.sha1(r.name.encode()).hexdigest()[:4], 16)
    cx, cy = 30 + h % 40, 25 + (h >> 6) % 40
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 300" '
        f'role="img" aria-label="{escape(r.name)}">'
        f'<defs><radialGradient id="g" cx="{cx}%" cy="{cy}%" r="85%">'
        f'<stop offset="0" stop-color="{farbe}" stop-opacity=".34"/>'
        f'<stop offset="1" stop-color="{farbe}" stop-opacity="0"/></radialGradient></defs>'
        '<rect width="400" height="300" fill="#1f1b15"/>'
        '<rect width="400" height="300" fill="url(#g)"/>'
        f'<g transform="translate(152 102) scale(4)" fill="none" stroke="{farbe}" '
        'stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" opacity=".9">'
        f'{zeichen}</g></svg>'
    )


def foto_speichern(db: Session, r: Recipe, rohdaten: bytes) -> RezeptFoto:
    """Schreibt das eigene Foto neu (siehe Kopf). Committet nicht."""
    from PIL import Image, ImageOps, UnidentifiedImageError

    if not rohdaten:
        raise DomainError("Kein Bild hochgeladen")
    if len(rohdaten) > FOTO_MAX_BYTES:
        raise DomainError(f"Bild zu groß (höchstens {FOTO_MAX_BYTES // 1024 // 1024} MB)")
    Image.MAX_IMAGE_PIXELS = FOTO_MAX_PIXEL
    try:
        with Image.open(io.BytesIO(rohdaten)) as roh:
            if roh.width * roh.height > FOTO_MAX_PIXEL:
                raise DomainError("Bild hat zu viele Pixel")
            bild = ImageOps.exif_transpose(roh).convert("RGB")
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError) as e:
        raise DomainError("Datei ist kein lesbares Bild") from e
    bild.thumbnail((FOTO_KANTE, FOTO_KANTE))
    aus = io.BytesIO()
    bild.save(aus, "WEBP", quality=FOTO_QUALITAET, method=4)
    daten = aus.getvalue()
    stand = hashlib.sha1(daten).hexdigest()[:12]
    f = foto(db, r.id)
    if f is None:
        f = RezeptFoto(recipe_id=r.id, daten=daten, stand=stand)
        db.add(f)
    else:
        f.daten, f.stand = daten, stand
    db.flush()
    return f


def foto_loeschen(db: Session, recipe_id: int) -> bool:
    f = foto(db, recipe_id)
    if f is None:
        return False
    db.delete(f)
    db.flush()
    return True
