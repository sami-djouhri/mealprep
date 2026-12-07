"""Ein Rezept aus eingefuegtem Text lesen, als Entwurf fuer ein privates Rezept.

Drei Formen, in dieser Reihenfolge versucht:

1. Seitenquelltext mit schema.org-Rezept (``<script type="application/ld+json">``),
2. das JSON allein,
3. Klartext: erste Zeile Name, Abschnitte "Zutaten" und "Zubereitung"; ohne
   Ueberschriften gelten Zeilen mit einer Menge vorne als Zutaten.

Es wird nichts gespeichert und nichts aus dem Netz geholt. Das Ergebnis fuellt
das normale Rezeptformular vor, gespeichert wird erst dort.

Mengen werden nur umgerechnet, wo es ohne Raten geht: kg/l/cl/dl in g/ml,
Stueck gegen Gramm ueber das Stueckgewicht der Zutat (``stueck_g``). Loeffel,
Prisen, Dosen und Packungen haben kein festes Gewicht; solche Zeilen bekommen
einen Hinweis und keine Menge, das Formular verlangt sie dann vom Menschen.
Eine geschaetzte Menge saehe im Formular genauso aus wie eine gelesene.
"""

from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass, field

from app.models import Ingredient
from app.services.lager_abgleich import normalisieren

#: Mehr nimmt der Import nicht an (eingefuegter Seitenquelltext).
MAX_ZEICHEN = 2_000_000

#: Einheit im Text -> (Einheit der Zutat, Faktor).
EINHEITEN = {
    "g": ("g", 1), "gr": ("g", 1), "gramm": ("g", 1), "kg": ("g", 1000),
    "ml": ("ml", 1), "cl": ("ml", 10), "dl": ("ml", 100), "l": ("ml", 1000), "liter": ("ml", 1000),
    "stueck": ("piece", 1), "stk": ("piece", 1), "st": ("piece", 1),
}
#: Einheiten ohne festes Gewicht: bleiben ein Hinweis.
UNGEFAEHR = {
    "el", "essloeffel", "tl", "teeloeffel", "prise", "prisen", "msp", "messerspitze",
    "bund", "dose", "dosen", "packung", "packungen", "pck", "pkg", "paeckchen", "becher",
    "zehe", "zehen", "scheibe", "scheiben", "tasse", "tassen", "glas", "handvoll", "schuss",
    "spritzer", "zweig", "zweige", "blatt", "blaetter", "stange", "stangen", "knolle", "kopf",
    "tropfen", "wuerfel",
}
BRUECHE = {"½": 0.5, "¼": 0.25, "¾": 0.75, "⅓": 1 / 3, "⅔": 2 / 3, "⅛": 0.125}
MENGE = re.compile(
    r"^(?P<ganz>\d+(?:[.,]\d+)?)?\s*(?:(?P<z>\d+)/(?P<n>\d+)|(?P<bruch>[½¼¾⅓⅔⅛]))?"
    r"(?:\s*[-–]\s*\d+(?:[.,]\d+)?)?(?=\s|[a-zA-ZäöüÄÖÜ]|$)"
)
AUFZAEHLUNG = re.compile(r"^\s*(?:[-*•·]|\d+[.)](?=\s))\s*")
UEBER_ZUTATEN = re.compile(r"^(?:zutaten|zutat|ingredients|einkaufsliste)\b", re.I)
UEBER_SCHRITTE = re.compile(r"^(?:zubereitung|anleitung|so geht|so wird|instructions|schritte|"
                            r"arbeitsschritte|vorgehen)\b", re.I)
PORTIONEN = re.compile(r"(\d+)\s*(?:portion|person|stück|stueck|servings?)", re.I)
OPTIONAL = re.compile(r"\(\s*optional\s*\)|nach belieben|nach geschmack|optional", re.I)
SCRIPT_LDJSON = re.compile(
    r"<script[^>]*type\s*=\s*[\"']application/ld\+json[\"'][^>]*>(.*?)</script>", re.I | re.S)
TAG = re.compile(r"<[^>]+>")
DAUER = re.compile(r"^P(?:T)?(?:(?P<h>\d+(?:\.\d+)?)H)?(?:(?P<m>\d+(?:\.\d+)?)M)?", re.I)
ENDUNGEN = ("", "n", "en", "e", "s", "er", "nen")


@dataclass
class ImportZeile:
    text: str
    ingredient_id: int | None = None
    zutat: str | None = None
    amount: float | None = None
    unit: str = "g"
    optional_bool: bool = False
    hinweis: str | None = None


@dataclass
class Entwurf:
    name: str = ""
    portions_default: int = 1
    cook_time_min: int = 15
    instructions: str | None = None
    nutrition_per_portion: dict | None = None
    tags: list[str] = field(default_factory=list)
    zeilen: list[ImportZeile] = field(default_factory=list)
    #: Woraus gelesen wurde: "schema.org" oder "Text".
    form: str = "Text"

    @property
    def offen(self) -> int:
        """Zeilen, die der Mensch noch zuordnen oder beziffern muss."""
        return sum(1 for z in self.zeilen if z.hinweis)


# ------------------------------------------------------------- Bausteine

def _text(wert) -> str:
    if wert is None:
        return ""
    if isinstance(wert, list):
        return " ".join(_text(w) for w in wert)
    if isinstance(wert, dict):
        return _text(wert.get("text") or wert.get("name"))
    s = re.sub(r"\s+", " ", html.unescape(TAG.sub(" ", str(wert)))).strip()
    return re.sub(r" ([.,;:!?)])", r"\1", s)


def menge_lesen(text: str) -> tuple[float | None, str]:
    """Fuehrende Menge abtrennen: ("1 1/2 kg Mehl") -> (1.5, "kg Mehl")."""
    s = text.strip()
    m = MENGE.match(s)
    if not m or not (m.group("ganz") or m.group("z") or m.group("bruch")):
        return None, s
    wert = float(m.group("ganz").replace(",", ".")) if m.group("ganz") else 0.0
    if m.group("z"):
        nenner = int(m.group("n"))
        if nenner:
            wert += int(m.group("z")) / nenner
    if m.group("bruch"):
        wert += BRUECHE[m.group("bruch")]
    return wert, s[m.end():].strip()


def _schluessel(wort: str) -> str:
    return normalisieren(wort.rstrip(".,;:"))


class Zutatenindex:
    """Namen und Synonyme der Zutaten, normalisiert, mit einfachen Pluralformen."""

    def __init__(self, zutaten: list[Ingredient]):
        self.nach_id = {z.id: z for z in zutaten}
        self._index: dict[str, Ingredient] = {}
        # Ohne Klammerzusatz zuerst: "Tomaten" vor "Tomaten (Dose)", beide
        # normalisieren gleich, und das frische Ding ist der haeufigere Fall.
        for z in sorted(zutaten, key=lambda z: ("(" in z.name_canonical, len(z.name_canonical))):
            for name in [z.name_canonical, *(z.synonyms or [])]:
                k = normalisieren(name)
                if k:
                    self._index.setdefault(k, z)

    def finden(self, k: str) -> Ingredient | None:
        if not k:
            return None
        for endung in ENDUNGEN:
            if endung and k.endswith(endung) and len(k) - len(endung) >= 3:
                treffer = self._index.get(k[: -len(endung)])
            else:
                treffer = self._index.get(k + endung)
            if treffer is not None:
                return treffer
        return None

    def suchen(self, rest: str) -> Ingredient | None:
        """Laengste zusammenhaengende Wortfolge, die eine Zutat ist."""
        kopf = re.split(r",|\(| oder | für | zum | zur ", rest, maxsplit=1)[0]
        worte = [w for w in kopf.split() if _schluessel(w)]
        for laenge in range(len(worte), 0, -1):
            for start in range(0, len(worte) - laenge + 1):
                k = "".join(_schluessel(w) for w in worte[start:start + laenge])
                treffer = self.finden(k)
                if treffer is not None:
                    return treffer
        return None


def zeile_lesen(text: str, index: Zutatenindex) -> ImportZeile:
    roh = _text(text)
    zeile = ImportZeile(text=roh, optional_bool=bool(OPTIONAL.search(roh)))
    menge, rest = menge_lesen(AUFZAEHLUNG.sub("", roh))
    einheit_text = None
    if rest:
        erstes = rest.split()[0]
        k = _schluessel(erstes)
        if k in EINHEITEN or k in UNGEFAEHR:
            einheit_text = k
            rest = rest[len(erstes):].strip()

    zutat = index.suchen(rest)
    if zutat is None:
        zeile.hinweis = "Keine passende Zutat gefunden: bitte wählen oder entfernen."
        if menge is not None and einheit_text in EINHEITEN:
            zeile.unit, faktor = EINHEITEN[einheit_text]
            zeile.amount = round(menge * faktor, 2)
        return zeile

    zeile.ingredient_id, zeile.zutat, zeile.unit = zutat.id, zutat.name_canonical, zutat.default_unit
    if menge is None:
        zeile.hinweis = "Ohne Mengenangabe: bitte Menge eintragen."
        return zeile
    if einheit_text in UNGEFAEHR:
        zeile.hinweis = f"„{erstes}“ hat kein festes Gewicht: Menge in {_einheit_name(zutat.default_unit)} eintragen."
        return zeile

    einheit, faktor = EINHEITEN.get(einheit_text or "stueck")
    wert = menge * faktor
    if einheit != zutat.default_unit:
        if einheit == "g" and zutat.default_unit == "piece" and zutat.stueck_g:
            wert = wert / zutat.stueck_g
        elif einheit == "piece" and zutat.default_unit == "g" and zutat.stueck_g:
            wert = wert * zutat.stueck_g
        else:
            zeile.hinweis = (f"Im Text {menge:g} {_einheit_name(einheit)}, die Zutat wird in "
                             f"{_einheit_name(zutat.default_unit)} geführt: Menge eintragen.")
            return zeile
    zeile.amount = round(wert, 2)
    return zeile


def _einheit_name(einheit: str) -> str:
    return {"piece": "Stück"}.get(einheit, einheit)


def _minuten(wert) -> int | None:
    m = DAUER.match(str(wert or "").strip())
    if not m or not (m.group("h") or m.group("m")):
        return None
    return round(float(m.group("h") or 0) * 60 + float(m.group("m") or 0))


def _zahl_vorne(wert) -> float | None:
    m = re.search(r"\d+(?:[.,]\d+)?", _text(wert))
    return float(m.group(0).replace(",", ".")) if m else None


# ---------------------------------------------------------- schema.org

def _rezept_suchen(daten) -> dict | None:
    if isinstance(daten, list):
        for d in daten:
            treffer = _rezept_suchen(d)
            if treffer:
                return treffer
        return None
    if not isinstance(daten, dict):
        return None
    typ = daten.get("@type")
    typen = typ if isinstance(typ, list) else [typ]
    if "Recipe" in typen:
        return daten
    for schluessel in ("@graph", "mainEntity", "itemListElement"):
        treffer = _rezept_suchen(daten.get(schluessel))
        if treffer:
            return treffer
    return None


def _schritte(wert) -> list[str]:
    if wert is None:
        return []
    if isinstance(wert, str):
        return [s for s in (x.strip() for x in _text_zeilen(wert)) if s]
    if isinstance(wert, list):
        aus = []
        for w in wert:
            aus.extend(_schritte(w))
        return aus
    if isinstance(wert, dict):
        if wert.get("itemListElement"):
            return _schritte(wert["itemListElement"])
        t = _text(wert.get("text") or wert.get("name"))
        return [t] if t else []
    return []


def _text_zeilen(wert: str) -> list[str]:
    roh = re.sub(r"<br\s*/?>|</p>|</li>", "\n", wert, flags=re.I)
    return [_text(z) for z in roh.splitlines()]


def aus_schema(rezept: dict, index: Zutatenindex) -> Entwurf:
    e = Entwurf(form="schema.org", name=_text(rezept.get("name"))[:200])
    ertrag = rezept.get("recipeYield")
    if isinstance(ertrag, list):
        ertrag = next((y for y in ertrag if _zahl_vorne(y)), None)
    portionen = _zahl_vorne(ertrag)
    if portionen and 0 < portionen <= 50:
        e.portions_default = int(portionen)
    zeit = _minuten(rezept.get("totalTime")) or (
        (_minuten(rezept.get("prepTime")) or 0) + (_minuten(rezept.get("cookTime")) or 0))
    if zeit:
        e.cook_time_min = zeit
    schritte = _schritte(rezept.get("recipeInstructions"))
    e.instructions = "\n".join(schritte) or None
    zutaten = rezept.get("recipeIngredient") or rezept.get("ingredients") or []
    if isinstance(zutaten, str):
        zutaten = [zutaten]
    e.zeilen = [zeile_lesen(z, index) for z in zutaten if _text(z)]
    nw = rezept.get("nutrition")
    if isinstance(nw, dict):
        werte = {
            "kcal": _zahl_vorne(nw.get("calories")),
            "protein_g": _zahl_vorne(nw.get("proteinContent")),
            "carbs_g": _zahl_vorne(nw.get("carbohydrateContent")),
            "fat_g": _zahl_vorne(nw.get("fatContent")),
            "fiber_g": _zahl_vorne(nw.get("fiberContent")),
        }
        if werte["kcal"]:
            e.nutrition_per_portion = {k: v or 0 for k, v in werte.items()}
    return e


# --------------------------------------------------------------- Klartext

def aus_klartext(text: str, index: Zutatenindex) -> Entwurf:
    e = Entwurf()
    zeilen = [z.strip() for z in text.splitlines()]
    modus = None
    zutaten, schritte = [], []
    for z in zeilen:
        if not z:
            continue
        if UEBER_ZUTATEN.match(z):
            modus = "zutaten"
            continue
        if UEBER_SCHRITTE.match(z):
            modus = "schritte"
            continue
        if not e.name and modus is None:
            e.name = AUFZAEHLUNG.sub("", z)[:200]
            continue
        if modus is None and not zutaten and PORTIONEN.search(z) and len(z) < 60:
            e.portions_default = min(50, int(PORTIONEN.search(z).group(1)) or 1)
            continue
        if modus == "zutaten":
            zutaten.append(z)
        elif modus == "schritte":
            schritte.append(AUFZAEHLUNG.sub("", z))
        elif menge_lesen(AUFZAEHLUNG.sub("", z))[0] is not None:
            zutaten.append(z)
        else:
            schritte.append(AUFZAEHLUNG.sub("", z))
    e.zeilen = [zeile_lesen(z, index) for z in zutaten]
    e.instructions = "\n".join(schritte) or None
    return e


def lesen(text: str, zutaten: list[Ingredient]) -> Entwurf:
    if len(text) > MAX_ZEICHEN:
        raise ValueError(f"Mehr als {MAX_ZEICHEN // 1_000_000} Millionen Zeichen, bitte nur das Rezept einfügen.")
    index = Zutatenindex(zutaten)
    kandidaten = SCRIPT_LDJSON.findall(text)
    if not kandidaten and text.lstrip().startswith(("{", "[")):
        kandidaten = [text]
    for roh in kandidaten:
        try:
            daten = json.loads(roh.strip())
        except ValueError:
            continue
        rezept = _rezept_suchen(daten)
        if rezept:
            return aus_schema(rezept, index)
    if "<" in text and ">" in text and re.search(r"<(?:html|body|div|p|li)\b", text, re.I):
        # Seitenquelltext ohne schema.org: Tags raus, dann wie Klartext.
        text = "\n".join(_text_zeilen(re.sub(r"<(script|style)\b.*?</\1>", "", text, flags=re.I | re.S)))
    return aus_klartext(text, index)
