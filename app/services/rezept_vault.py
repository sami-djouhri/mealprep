"""Der gemeinsame Rezeptkatalog kommt aus dem Rezept-Vault.

Entscheid 2026-11-02: die Katalogrezepte (``owner_sub IS NULL``) und die
Zutaten leben als Markdown in ``docker/wissen-rezepte`` (Gitea
``vaults/wissen-rezepte``), nach dem Muster von ``wissen-pflanzen``: ein
Bestand, mehrere Leser. MealPrep ist einer davon, das Offline-Wissen soll der
naechste werden. Die Datei ist die Wahrheit, die Datenbank die Projektion.

Warum ein eigener Bestand und nicht die Datenbank als Quelle: Saganta-Apps sind
keine Wissensquellen (Regel 2026-08-29). Ein Rezept ist aber Wissen; als
Datei neben der App kann es der knowledge-gateway lesen, ohne die App zu fragen.

Vier Ordner, ein Notiztyp je Ordner. Die Notiz heisst wie ihr Gegenstand, die
Verweise sind Obsidian-Links (``[[Anbraten]]``):

- ``rezepte/``   Eigenschaften, ``## Zutaten`` als Liste, ``## Zubereitung``
- ``zutaten/``   Naehrwerte je 100, Einheit, Haltbarkeit
- ``techniken/`` welche Geraete eine Technik braucht
- ``geraete/``   der Kuechen-Filter (``app/services/kueche.py``): optional
  ``grundausstattung: true`` (gilt als vorhanden, bis der Nutzer es abwaehlt)
  und ``ersatz`` (Links auf Geraete, mit denen ein Rezept trotzdem geht)
- ``bilder/``    Rezeptbilder; das Rezept nennt seins im Feld ``bild`` samt
  Quelle, Urheber und Lizenz (Entscheid 2026-11-04: aus dem Kiwix-Bestand
  im Haus, nie zur Laufzeit von draussen)

Die Geraete eines Rezepts sind die seiner Techniken plus die, die es selbst
nennt. Sie werden hier ausgerechnet und mitgespeichert.

Zugeordnet wird ueber ``kennung``, nie ueber den Namen. Pläne und
Ausblendungen haengen an der Rezept-ID; ein Umbenennen im Vault darf sie nicht
brechen. Die Kennung einer Notiz aendert sich deshalb nie.

Fail-closed: ist auch nur eine Notiz fehlerhaft, wird nichts eingespielt und
der bisherige Katalog bleibt stehen. Ein halber Abgleich waere schlimmer als
keiner, weil er still einen Teil der Rezepte veralten liesse.

Pruefen ohne Datenbank (so prueft auch ``wissen-rezepte/pruefen.sh``)::

    python -m app.services.rezept_vault --pruefen /app/rezepte
"""

from __future__ import annotations

import hashlib
import logging
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import yaml

log = logging.getLogger("uvicorn.error")

ORDNER = {"rezept": "rezepte", "zutat": "zutaten", "technik": "techniken", "geraet": "geraete"}

# Vault-Schreibweise -> Einheit in der Datenbank
EINHEITEN = {"g": "g", "ml": "ml", "Stück": "piece"}
HALTBARKEIT = {"MHD", "FRESH", "NO_EXPIRY"}

FELDER = {
    "rezept": ({"typ", "kennung", "portionen", "kochzeit_min"},
               {"tags", "naehrwerte_portion", "techniken", "geraete", "wissen", "bild",
                "aliases", "ersetzt"}),
    "zutat": ({"typ", "kennung", "kategorie", "einheit", "haltbarkeit"},
              {"naehrwerte_100", "packungen", "synonyme", "wissen", "stueck_g", "saison"}),
    "technik": ({"typ", "kennung"}, {"geraete", "wissen"}),
    "geraet": ({"typ", "kennung"}, {"wissen", "grundausstattung", "ersatz"}),
}

KENNUNG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
LINK = re.compile(r"^\[\[([^\]|#]+)(?:\|[^\]]*)?\]\]$")
ZUTATZEILE = re.compile(
    r"^- (?P<menge>\d+(?:[.,]\d+)?) (?P<einheit>\S+) "
    r"\[\[(?P<ziel>[^\]|#]+)(?:\|[^\]]*)?\]\](?P<optional> \(optional\))?\s*$"
)

#: Mehr Katalogrezepte auf einmal zu loeschen verweigert der Abgleich. Ein
#: leerer oder falsch eingehaengter Vault saehe sonst aus wie "alles geloescht".
MAX_ENTFERNEN = 3

BILDER = "bilder"
BILD_ENDUNGEN = {".webp", ".jpg", ".jpeg", ".png"}
#: Ohne Quelle und Lizenz kein Bild: fremde Bilder (Kochwiki, Wikipedia) sind
#: CC BY-SA und muessen ihren Urheber nennen.
BILD_FELDER = {"datei", "quelle", "urheber", "lizenz"}


class VaultFehler(Exception):
    def __init__(self, befunde: list[str]):
        super().__init__(f"{len(befunde)} Befund(e) im Rezept-Vault")
        self.befunde = befunde


@dataclass
class ZutatZeile:
    zutat: str
    menge: float
    einheit: str
    optional: bool


@dataclass
class Zutat:
    name: str
    kennung: str
    kategorie: str
    einheit: str
    haltbarkeit: str
    naehrwerte: dict | None
    packungen: list
    synonyme: list[str]
    #: Gramm je Stueck, nur bei Einheit Stueck. Damit rechnet MealPrep einen
    #: Lager-Bestand in Gramm auf Stueck um (lager_adapter.verfuegbar).
    stueck_g: float | None = None
    #: Monate (1 bis 12), in denen die Zutat im Handel zu haben ist. Leer
    #: heisst ganzjaehrig. Ausserhalb kommt sie nicht auf die Einkaufsliste,
    #: was im Lager liegt, wird trotzdem verplant (app/services/saison.py).
    saison: list[int] = field(default_factory=list)


@dataclass
class Rezept:
    name: str
    kennung: str
    portionen: int
    kochzeit_min: int
    tags: list[str]
    naehrwerte: dict | None
    techniken: list[str]
    geraete: list[str]
    zutaten: list[ZutatZeile]
    anleitung: str | None
    bild: dict | None = None
    # Weitere Namen desselben Gerichts (Obsidian-Standardfeld).
    aliases: list[str] = field(default_factory=list)
    # Kennungen zusammengefuehrter Rezepte: deren Plaene, Ausblendungen, Fotos
    # und Urteile wandern beim Einspielen hierher, statt zu verschwinden.
    ersetzt: list[str] = field(default_factory=list)


@dataclass
class Geraet:
    name: str
    kennung: str
    grundausstattung: bool = False
    ersatz: list[str] = field(default_factory=list)
    beschreibung: str = ""


@dataclass
class Bestand:
    rezepte: list[Rezept] = field(default_factory=list)
    zutaten: list[Zutat] = field(default_factory=list)
    techniken: dict[str, list[str]] = field(default_factory=dict)
    geraete: list[str] = field(default_factory=list)
    geraet_notizen: list[Geraet] = field(default_factory=list)
    fingerabdruck: str = ""


def _dateien(pfad: Path) -> list[Path]:
    return sorted(
        f for ordner in ORDNER.values() if (pfad / ordner).is_dir()
        for f in (pfad / ordner).glob("*.md")
    )


def _bilddateien(pfad: Path) -> list[Path]:
    ordner = pfad / BILDER
    return sorted(f for f in ordner.iterdir() if f.is_file()) if ordner.is_dir() else []


def fingerabdruck(pfad: Path) -> str:
    h = hashlib.sha256()
    for f in _dateien(pfad) + _bilddateien(pfad):
        h.update(str(f.relative_to(pfad)).encode())
        h.update(b"\0")
        h.update(f.read_bytes())
        h.update(b"\0")
    return h.hexdigest()


def _zerlegen(text: str) -> tuple[dict | None, str]:
    if not text.startswith("---\n"):
        return None, text
    ende = text.find("\n---\n", 4)
    if ende < 0:
        return None, text
    daten = yaml.safe_load(text[4:ende]) or {}
    return (daten if isinstance(daten, dict) else None), text[ende + 5:]


def _abschnitte(text: str) -> dict[str, str]:
    teile: dict[str, list[str]] = {}
    aktuell = None
    for zeile in text.splitlines():
        if zeile.startswith("## "):
            aktuell = zeile[3:].strip()
            teile[aktuell] = []
        elif aktuell is not None:
            teile[aktuell].append(zeile)
    return {k: "\n".join(v).strip() for k, v in teile.items()}


def _zahl(wert) -> bool:
    return isinstance(wert, (int, float)) and not isinstance(wert, bool)


def lesen(pfad: Path) -> Bestand:
    """Liest und prueft den ganzen Vault. Wirft ``VaultFehler`` mit allen Befunden."""
    befunde: list[str] = []
    notizen: dict[str, dict[str, tuple[dict, str]]] = {t: {} for t in ORDNER}

    for typ, ordner in ORDNER.items():
        if not (pfad / ordner).is_dir():
            befunde.append(f"{ordner}/: Ordner fehlt")
            continue
        kennungen: dict[str, str] = {}
        for datei in sorted((pfad / ordner).glob("*.md")):
            ort = f"{ordner}/{datei.name}"
            try:
                daten, rumpf = _zerlegen(datei.read_text(encoding="utf-8"))
            except (yaml.YAMLError, UnicodeDecodeError) as e:
                befunde.append(f"{ort}: Kopf nicht lesbar ({e.__class__.__name__})")
                continue
            if daten is None:
                befunde.append(f"{ort}: kein Eigenschaftskopf zwischen --- und ---")
                continue
            pflicht, erlaubt = FELDER[typ]
            for f in sorted(pflicht - daten.keys()):
                befunde.append(f"{ort}: Pflichtfeld '{f}' fehlt")
            for f in sorted(daten.keys() - pflicht - erlaubt):
                befunde.append(f"{ort}: unbekanntes Feld '{f}'")
            if daten.get("typ") != typ:
                befunde.append(f"{ort}: typ ist '{daten.get('typ')}', erwartet '{typ}'")
            k = daten.get("kennung")
            if not isinstance(k, str) or not KENNUNG.match(k):
                befunde.append(f"{ort}: kennung '{k}' ist keine Kennung (a-z, 0-9, -)")
            elif k in kennungen:
                befunde.append(f"{ort}: kennung '{k}' schon vergeben an {kennungen[k]}")
            else:
                kennungen[k] = datei.name
            if not isinstance(daten.get("wissen", []), list):
                befunde.append(f"{ort}: wissen muss eine Liste sein")
            notizen[typ][datei.stem] = (daten, rumpf)

    def verweise(ort: str, daten: dict, feld: str, ziel_typ: str) -> list[str]:
        wert = daten.get(feld) or []
        if not isinstance(wert, list):
            befunde.append(f"{ort}: {feld} muss eine Liste von Links sein")
            return []
        namen = []
        for eintrag in wert:
            m = LINK.match(eintrag) if isinstance(eintrag, str) else None
            if not m:
                befunde.append(f"{ort}: {feld} enthaelt '{eintrag}', erwartet \"[[Name]]\"")
            elif m.group(1) not in notizen[ziel_typ]:
                befunde.append(f"{ort}: {feld} verweist auf [[{m.group(1)}]], "
                               f"die Notiz fehlt in {ORDNER[ziel_typ]}/")
            else:
                namen.append(m.group(1))
        return namen

    bestand = Bestand(geraete=sorted(notizen["geraet"]))

    for name, (daten, rumpf) in sorted(notizen["geraet"].items()):
        ort = f"geraete/{name}.md"
        grund = daten.get("grundausstattung", False)
        if not isinstance(grund, bool):
            befunde.append(f"{ort}: grundausstattung muss true oder false sein")
            grund = False
        ersatz = verweise(ort, daten, "ersatz", "geraet")
        if name in ersatz:
            befunde.append(f"{ort}: ersatz nennt das Geraet selbst")
        bestand.geraet_notizen.append(Geraet(
            name=name, kennung=str(daten.get("kennung")), grundausstattung=grund,
            ersatz=[e for e in ersatz if e != name],
            beschreibung=rumpf.strip().split("\n\n")[0].strip(),
        ))

    for name, (daten, _) in notizen["technik"].items():
        bestand.techniken[name] = verweise(f"techniken/{name}.md", daten, "geraete", "geraet")

    for name, (daten, _) in notizen["zutat"].items():
        ort = f"zutaten/{name}.md"
        einheit = daten.get("einheit")
        if einheit not in EINHEITEN:
            befunde.append(f"{ort}: einheit '{einheit}' unbekannt ({', '.join(EINHEITEN)})")
        if daten.get("haltbarkeit") not in HALTBARKEIT:
            befunde.append(f"{ort}: haltbarkeit '{daten.get('haltbarkeit')}' unbekannt "
                           f"({', '.join(sorted(HALTBARKEIT))})")
        nw = daten.get("naehrwerte_100")
        if nw is not None and not (isinstance(nw, dict) and all(_zahl(v) for v in nw.values())):
            befunde.append(f"{ort}: naehrwerte_100 muss Name: Zahl sein")
        pk = daten.get("packungen") or []
        if not (isinstance(pk, list) and all(_zahl(v) for v in pk)):
            befunde.append(f"{ort}: packungen muss eine Liste von Zahlen sein")
        syn = daten.get("synonyme") or []
        if not (isinstance(syn, list) and all(isinstance(s, str) for s in syn)):
            befunde.append(f"{ort}: synonyme muss eine Liste von Texten sein")
        stueck_g = daten.get("stueck_g")
        if stueck_g is not None:
            if not (_zahl(stueck_g) and stueck_g > 0):
                befunde.append(f"{ort}: stueck_g muss eine Zahl ueber 0 sein")
                stueck_g = None
            elif einheit != "Stück":
                befunde.append(f"{ort}: stueck_g gibt es nur bei einheit Stück")
                stueck_g = None
        saison = daten.get("saison")
        if saison is None:
            saison = []
        elif not (isinstance(saison, list)
                  and all(isinstance(m, int) and not isinstance(m, bool) and 1 <= m <= 12
                          for m in saison)
                  and 0 < len(set(saison)) == len(saison) < 12):
            befunde.append(f"{ort}: saison muss eine Liste verschiedener Monate 1 bis 12 sein, "
                           "nicht leer und nicht alle zwoelf (ganzjaehrig: Feld weglassen)")
            saison = []
        bestand.zutaten.append(Zutat(
            name=name, kennung=str(daten.get("kennung")),
            kategorie=str(daten.get("kategorie") or ""),
            einheit=EINHEITEN.get(einheit, "g"), haltbarkeit=str(daten.get("haltbarkeit")),
            naehrwerte=nw, packungen=list(pk) if isinstance(pk, list) else [],
            synonyme=list(syn) if isinstance(syn, list) else [],
            stueck_g=float(stueck_g) if stueck_g is not None else None,
            saison=sorted(saison),
        ))

    for name, (daten, rumpf) in notizen["rezept"].items():
        ort = f"rezepte/{name}.md"
        portionen, kochzeit = daten.get("portionen"), daten.get("kochzeit_min")
        if not (isinstance(portionen, int) and portionen >= 1):
            befunde.append(f"{ort}: portionen muss eine ganze Zahl ab 1 sein")
        if not (isinstance(kochzeit, int) and kochzeit >= 0):
            befunde.append(f"{ort}: kochzeit_min muss eine ganze Zahl ab 0 sein")
        tags = daten.get("tags") or []
        if not (isinstance(tags, list) and all(isinstance(t, str) for t in tags)):
            befunde.append(f"{ort}: tags muss eine Liste von Texten sein")
            tags = []
        nw = daten.get("naehrwerte_portion")
        if nw is not None and not (isinstance(nw, dict) and all(_zahl(v) for v in nw.values())):
            befunde.append(f"{ort}: naehrwerte_portion muss Name: Zahl sein")
        techniken = verweise(ort, daten, "techniken", "technik")
        eigene = verweise(ort, daten, "geraete", "geraet")
        geraete = sorted({g for t in techniken for g in bestand.techniken.get(t, [])} | set(eigene))

        teile = _abschnitte(rumpf)
        zeilen: list[ZutatZeile] = []
        for zeile in (teile.get("Zutaten") or "").splitlines():
            if not zeile.strip():
                continue
            m = ZUTATZEILE.match(zeile)
            if not m:
                befunde.append(f"{ort}: Zutatenzeile '{zeile}' passt nicht zu "
                               "'- 80 g [[Name]]' (optional: ' (optional)' am Ende)")
                continue
            if m["einheit"] not in EINHEITEN:
                befunde.append(f"{ort}: Einheit '{m['einheit']}' unbekannt ({', '.join(EINHEITEN)})")
                continue
            if m["ziel"] not in notizen["zutat"]:
                befunde.append(f"{ort}: [[{m['ziel']}]] fehlt in zutaten/")
                continue
            zeilen.append(ZutatZeile(
                zutat=m["ziel"], menge=float(m["menge"].replace(",", ".")),
                einheit=EINHEITEN[m["einheit"]], optional=bool(m["optional"]),
            ))
        if not zeilen:
            befunde.append(f"{ort}: Abschnitt '## Zutaten' fehlt oder ist leer")
        bild = daten.get("bild")
        if bild is not None:
            if not (isinstance(bild, dict) and set(bild) == BILD_FELDER
                    and all(isinstance(v, str) and v.strip() for v in bild.values())):
                befunde.append(f"{ort}: bild braucht genau {', '.join(sorted(BILD_FELDER))} "
                               "als nicht leere Texte")
                bild = None
            elif ("/" in bild["datei"] or Path(bild["datei"]).suffix.lower() not in BILD_ENDUNGEN):
                befunde.append(f"{ort}: bild.datei '{bild['datei']}' muss ein Dateiname in "
                               f"{BILDER}/ sein ({', '.join(sorted(BILD_ENDUNGEN))})")
                bild = None
            elif not (pfad / BILDER / bild["datei"]).is_file():
                befunde.append(f"{ort}: bild.datei '{bild['datei']}' fehlt in {BILDER}/")
                bild = None
        aliases = daten.get("aliases") or []
        if not (isinstance(aliases, list) and all(isinstance(a, str) and a.strip() for a in aliases)):
            befunde.append(f"{ort}: aliases muss eine Liste von Namen sein")
            aliases = []
        ersetzt = daten.get("ersetzt") or []
        if not (isinstance(ersetzt, list) and all(isinstance(k, str) and KENNUNG.match(k) for k in ersetzt)):
            befunde.append(f"{ort}: ersetzt muss eine Liste von Kennungen sein (a-z, 0-9, -)")
            ersetzt = []
        bestand.rezepte.append(Rezept(
            name=name, kennung=str(daten.get("kennung")),
            portionen=portionen if isinstance(portionen, int) else 1,
            kochzeit_min=kochzeit if isinstance(kochzeit, int) else 0,
            tags=tags, naehrwerte=nw, techniken=techniken, geraete=geraete,
            zutaten=zeilen, anleitung=teile.get("Zubereitung") or None, bild=bild,
            aliases=[a.strip() for a in aliases], ersetzt=list(ersetzt),
        ))

    # Ein Name gehoert genau einem Rezept, eine ersetzte Kennung genau einem
    # Nachfolger, und was ersetzt ist, darf nicht zugleich als Notiz bestehen.
    namen = {r.name: r.name for r in bestand.rezepte}
    kennungen = {r.kennung for r in bestand.rezepte}
    nachfolger: dict[str, str] = {}
    for r in bestand.rezepte:
        for a in r.aliases:
            if a in namen and namen[a] != r.name:
                befunde.append(f"rezepte/{r.name}.md: Alias '{a}' ist schon Name oder Alias "
                               f"von '{namen[a]}'")
            namen.setdefault(a, r.name)
        for k in r.ersetzt:
            if k == r.kennung or k in kennungen:
                befunde.append(f"rezepte/{r.name}.md: ersetzt '{k}', die Notiz dazu gibt es "
                               "aber noch (erst löschen, dann ersetzen)")
            elif k in nachfolger:
                befunde.append(f"rezepte/{r.name}.md: '{k}' ersetzt schon '{nachfolger[k]}'")
            nachfolger.setdefault(k, r.name)

    if not bestand.rezepte and not befunde:
        befunde.append("rezepte/: keine einzige Notiz, falsch eingehängt?")
    if befunde:
        raise VaultFehler(befunde)
    bestand.fingerabdruck = fingerabdruck(pfad)
    return bestand


# ---------------------------------------------------------------------------
# In die Datenbank einspielen
# ---------------------------------------------------------------------------

def _alle(db, stmt):
    # Am Mandanten vorbei: der Katalog gehoert allen, und beim Loeschen muessen
    # auch fremde Ausblendungen und Plaene mit.
    return db.execute(stmt.execution_options(skip_tenant=True)).unique().scalars().all()


def einspielen(db, bestand: Bestand, max_entfernen: int = MAX_ENTFERNEN) -> dict:
    """Gleicht Zutaten und Katalogrezepte an den Vault an. Committet nicht."""
    import json

    from sqlalchemy import select

    from app.models import (Ingredient, KuechenGeraet, MealSlot, Recipe, RecipeHidden,
                            RecipeIngredient, RezeptFoto)

    bericht = {"zutaten_neu": 0, "zutaten_geaendert": 0, "rezepte_neu": 0,
               "rezepte_geaendert": 0, "rezepte_entfernt": [], "rezepte_zusammengefuehrt": [],
               "zutaten_nur_app": []}

    zutaten = list(_alle(db, select(Ingredient)))
    rezepte = [r for r in _alle(db, select(Recipe)) if r.owner_sub is None]

    vault_kennungen = {r.kennung for r in bestand.rezepte}
    umzug = {alt: v.kennung for v in bestand.rezepte for alt in v.ersetzt}
    entfernen = [r for r in rezepte if r.kennung and r.kennung not in vault_kennungen]
    # Zusammengefuehrte zaehlen nicht gegen die Grenze: sie stehen ausdruecklich
    # in einem ersetzt-Feld, ein falsch eingehaengter Vault kann das nicht.
    ohne_nachfolger = [r for r in entfernen if r.kennung not in umzug]
    if len(ohne_nachfolger) > max_entfernen:
        raise VaultFehler([
            f"Der Abgleich wuerde {len(ohne_nachfolger)} Katalogrezepte loeschen "
            f"(Grenze {max_entfernen}): {', '.join(r.name for r in ohne_nachfolger[:8])}. "
            "Ist der Vault richtig eingehängt? Gewollt: REZEPT_VAULT_MAX_ENTFERNEN anheben."
        ])

    def json_gleich(spalte, wert):
        return (json.loads(spalte) if spalte else None) == wert

    # --- Geraete (Kuechen-Filter) ----------------------------------------
    # Kein Schutz wie bei Rezepten: an einer Geraete-Zeile haengt nichts als
    # ihre Eigenschaften, der Bestand des Nutzers merkt sich Namen.
    geraete_ist = {g.kennung: g for g in _alle(db, select(KuechenGeraet))}
    vault_geraete = {g.kennung for g in bestand.geraet_notizen}
    for kennung, g in geraete_ist.items():
        if kennung not in vault_geraete:
            db.delete(g)
    db.flush()
    for v in bestand.geraet_notizen:
        g = geraete_ist.get(v.kennung)
        if g is None:
            g = KuechenGeraet(kennung=v.kennung, name=v.name)
            db.add(g)
        g.name = v.name
        g.grundausstattung = v.grundausstattung
        g.ersatz_json = json.dumps(v.ersatz, ensure_ascii=False) if v.ersatz else None
        g.beschreibung = v.beschreibung or None
    db.flush()

    # --- Zutaten ---------------------------------------------------------
    nach_kennung = {z.kennung: z for z in zutaten if z.kennung}
    nach_name = {z.name_canonical: z for z in zutaten}
    zutat_id: dict[str, Ingredient] = {}
    for v in bestand.zutaten:
        z = nach_kennung.get(v.kennung)
        if z is None:
            # In der App angelegt (etwa aus dem Lager) und jetzt im Vault: uebernehmen.
            kandidat = nach_name.get(v.name)
            z = kandidat if kandidat is not None and kandidat.kennung is None else None
        if z is None:
            z = Ingredient(name_canonical=v.name, kennung=v.kennung)
            db.add(z)
            bericht["zutaten_neu"] += 1
        else:
            vorher = (z.kennung, z.name_canonical, z.category, z.default_unit,
                      z.shelf_life_type)
            gleich = (vorher == (v.kennung, v.name, v.kategorie, v.einheit, v.haltbarkeit)
                      and json_gleich(z.nutrition_per_100_json, v.naehrwerte)
                      and (z.typical_pack_sizes or []) == v.packungen
                      and (z.synonyms or []) == v.synonyme
                      and z.stueck_g == v.stueck_g
                      and z.saison == v.saison)
            if not gleich:
                bericht["zutaten_geaendert"] += 1
        z.kennung = v.kennung
        z.name_canonical = v.name
        z.category = v.kategorie
        z.default_unit = v.einheit
        z.shelf_life_type = v.haltbarkeit
        z.nutrition_per_100_json = json.dumps(v.naehrwerte, ensure_ascii=False) if v.naehrwerte else None
        z.typical_pack_sizes = v.packungen
        z.synonyms = v.synonyme
        z.stueck_g = v.stueck_g
        z.saison = v.saison
        zutat_id[v.name] = z
    db.flush()
    vault_zutaten = {v.kennung for v in bestand.zutaten}
    bericht["zutaten_nur_app"] = sorted(
        z.name_canonical for z in zutaten if z.kennung not in vault_zutaten
    )

    # --- Rezepte ---------------------------------------------------------
    nach_kennung_r = {r.kennung: r for r in rezepte if r.kennung}
    nach_name_r = {r.name: r for r in rezepte if r.kennung is None}
    for v in bestand.rezepte:
        r = nach_kennung_r.get(v.kennung) or nach_name_r.get(v.name)
        soll_zutaten = [(zutat_id[z.zutat].id, z.menge, z.einheit, z.optional) for z in v.zutaten]
        if r is None:
            r = Recipe(owner_sub=None, name=v.name)
            db.add(r)
            bericht["rezepte_neu"] += 1
            ist_zutaten = None
        else:
            ist_zutaten = [(ri.ingredient_id, ri.amount, ri.unit, bool(ri.optional_bool))
                           for ri in sorted(r.ingredients, key=lambda x: x.id)]
            gleich = ((r.kennung, r.name, r.portions_default, r.cook_time_min, r.instructions)
                      == (v.kennung, v.name, v.portionen, v.kochzeit_min, v.anleitung)
                      and r.tags == v.tags and r.techniken == v.techniken
                      and r.geraete == v.geraete
                      and json_gleich(r.nutrition_per_portion_json, v.naehrwerte)
                      and json_gleich(r.bild_json, v.bild)
                      and r.aliases == v.aliases
                      and ist_zutaten == soll_zutaten)
            if not gleich:
                bericht["rezepte_geaendert"] += 1
        r.kennung = v.kennung
        r.name = v.name
        r.portions_default = v.portionen
        r.cook_time_min = v.kochzeit_min
        r.instructions = v.anleitung
        r.tags = v.tags
        r.nutrition_per_portion_json = (
            json.dumps(v.naehrwerte, ensure_ascii=False) if v.naehrwerte else None)
        r.bild_json = json.dumps(v.bild, ensure_ascii=False, sort_keys=True) if v.bild else None
        r.aliases_json = json.dumps(v.aliases, ensure_ascii=False) if v.aliases else None
        r.techniken_json = json.dumps(v.techniken, ensure_ascii=False)
        r.geraete_json = json.dumps(v.geraete, ensure_ascii=False)
        db.flush()
        if ist_zutaten != soll_zutaten:
            for ri in list(r.ingredients):
                db.delete(ri)
            db.flush()
            for ing_id, menge, einheit, optional in soll_zutaten:
                db.add(RecipeIngredient(recipe_id=r.id, ingredient_id=ing_id, amount=menge,
                                        unit=einheit, optional_bool=optional, owner_sub=None))
            db.flush()
            db.expire(r, ["ingredients"])

    nach_kennung_neu = {r.kennung: r for r in _alle(db, select(Recipe)) if r.kennung}
    for r in entfernen:
        ziel = nach_kennung_neu.get(umzug.get(r.kennung))
        if ziel is not None:
            _umhaengen(db, r.id, ziel.id)
            bericht["rezepte_zusammengefuehrt"].append(f"{r.name} -> {ziel.name}")
        for h in _alle(db, select(RecipeHidden).where(RecipeHidden.recipe_id == r.id)):
            db.delete(h)
        for f in _alle(db, select(RezeptFoto).where(RezeptFoto.recipe_id == r.id)):
            db.delete(f)
        for slot in _alle(db, select(MealSlot).where(MealSlot.planned_recipe_id == r.id)):
            slot.planned_recipe_id = None
        for ri in list(r.ingredients):
            db.delete(ri)
        db.flush()
        db.delete(r)
        if ziel is None:
            bericht["rezepte_entfernt"].append(r.name)
    db.flush()
    return bericht


def _umhaengen(db, alt_id: int, neu_id: int) -> None:
    """Alles, was am alten Rezept haengt, auf den Nachfolger.

    Plaene, Esseintraege und Urteile ziehen einfach um. Ausblendung und eigenes
    Foto sind je Nutzer eins: hat der Nutzer beim Nachfolger schon eins, bleibt
    dessen, das alte faellt danach mit dem Rezept.
    """
    from sqlalchemy import select

    from app.models import IntakeItem, MealSlot, RecipeHidden, RezeptFoto, VorliebeUrteil

    for slot in _alle(db, select(MealSlot).where(MealSlot.planned_recipe_id == alt_id)):
        slot.planned_recipe_id = neu_id
    for item in _alle(db, select(IntakeItem).where(IntakeItem.source_type == "RECIPE_PORTION",
                                                   IntakeItem.source_id == alt_id)):
        item.source_id = neu_id
    for u in _alle(db, select(VorliebeUrteil).where(VorliebeUrteil.ziel == "rezept")):
        if u.a_id == alt_id:
            u.a_id = neu_id
        if u.b_id == alt_id:
            u.b_id = neu_id
    for modell in (RecipeHidden, RezeptFoto):
        schon = {x.owner_sub for x in _alle(db, select(modell).where(modell.recipe_id == neu_id))}
        for x in _alle(db, select(modell).where(modell.recipe_id == alt_id)):
            if x.owner_sub not in schon:
                felder = {c.name: getattr(x, c.name) for c in modell.__table__.columns}
                felder["recipe_id"] = neu_id
                db.add(modell(**felder))
    db.flush()


# ---------------------------------------------------------------------------
# Im Dienst: beim Start und dann alle paar Minuten, wenn sich etwas geaendert hat
# ---------------------------------------------------------------------------

#: Letzter Lauf, fuer GET /api/katalog/vault.
stand: dict = {"pfad": None, "zuletzt": None, "fingerabdruck": None, "ergebnis": None,
               "befunde": [], "bericht": None}


def abgleichen(pfad: Path, erzwingen: bool = False) -> dict:
    """Ein Abgleich, wenn sich der Vault seit dem letzten geaendert hat."""
    from app.config import settings
    from app.db import SessionLocal

    stand["pfad"] = str(pfad)
    if not (pfad / ORDNER["rezept"]).is_dir():
        stand.update(ergebnis="nicht_eingehaengt", zuletzt=_jetzt())
        return stand
    fp = fingerabdruck(pfad)
    if not erzwingen and fp == stand["fingerabdruck"] and stand["ergebnis"] == "ok":
        return stand
    stand["zuletzt"] = _jetzt()
    try:
        bestand = lesen(pfad)
        db = SessionLocal()
        try:
            bericht = einspielen(db, bestand, settings.REZEPT_VAULT_MAX_ENTFERNEN)
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()
    except VaultFehler as e:
        stand.update(ergebnis="fehler", befunde=e.befunde, fingerabdruck=fp)
        log.error("Rezept-Vault nicht eingespielt, %d Befund(e), erster: %s",
                  len(e.befunde), e.befunde[0])
        return stand
    stand.update(ergebnis="ok", befunde=[], bericht=bericht, fingerabdruck=fp)
    if bericht["rezepte_neu"] or bericht["rezepte_geaendert"] or bericht["rezepte_zusammengefuehrt"]:
        from app.services import tagestakt
        try:
            tagestakt.neu_abstimmen("Rezept-Vault geaendert")
        except Exception:  # noqa: BLE001  der Katalog ist eingespielt, das Abstimmen holt der Takt nach
            log.warning("Neu-Abstimmen nach dem Vault-Abgleich fehlgeschlagen", exc_info=True)
    log.info("Rezept-Vault eingespielt: %d Rezepte, %d Zutaten; neu %d/%d, geaendert %d/%d, "
             "entfernt %s", len(bestand.rezepte), len(bestand.zutaten),
             bericht["rezepte_neu"], bericht["zutaten_neu"], bericht["rezepte_geaendert"],
             bericht["zutaten_geaendert"], bericht["rezepte_entfernt"] or "nichts")
    return stand


def _jetzt() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


async def laufen() -> None:
    import asyncio

    from app.config import settings

    pfad = Path(settings.REZEPT_VAULT_PFAD)
    while True:
        try:
            await asyncio.to_thread(abgleichen, pfad)
        except Exception:  # noqa: BLE001  der Takt darf den Dienst nicht beenden
            log.exception("Rezept-Vault: Abgleich gescheitert")
        await asyncio.sleep(settings.REZEPT_VAULT_ABSTAND_SEK)


def _main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[0] != "--pruefen":
        print("Aufruf: python -m app.services.rezept_vault --pruefen <vault-pfad>")
        return 2
    try:
        b = lesen(Path(argv[1]))
    except VaultFehler as e:
        for befund in e.befunde:
            print(f"FEHLER {befund}")
        print(f"{len(e.befunde)} Befund(e), nichts wuerde eingespielt")
        return 1
    ohne = [r.name for r in b.rezepte if not r.techniken and not r.geraete]
    print(f"ok: {len(b.rezepte)} Rezepte, {len(b.zutaten)} Zutaten, "
          f"{len(b.techniken)} Techniken, {len(b.geraete)} Geraete")
    benutzt = {g for t in b.techniken.values() for g in t} | {
        g for r in b.rezepte for g in r.geraete}
    if set(b.geraete) - benutzt:
        print(f"Hinweis: Geraete ohne Verwendung: {', '.join(sorted(set(b.geraete) - benutzt))}")
    if ohne:
        print(f"Hinweis: ohne Technik und Geraet: {', '.join(ohne)}")
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
