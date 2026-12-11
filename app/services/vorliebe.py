"""Vorlieben aus Essens-Duell und Rueckmeldung nach dem Essen.

Entscheid 2026-11-03 (drei Fragen): Duell in App **und** Web, Rezepte
**und** Zutaten, dazu nach "gegessen" die Frage "oefter / passt / seltener".
Die Vorliebe steuert den Plan spuerbar mit (``GEWICHT_IM_PLAN``), die Makros
fuehren weiter.

Wie gerechnet wird
==================

Gespeichert ist nur das Protokoll (``VorliebeUrteil``). Die Wertung entsteht bei
jeder Abfrage neu als gewichtetes Bradley-Terry-Modell: jedes Duell ist ein
Vergleich zweier Staerken, ein "oefter" ein gewonnener, ein "seltener" ein
verlorener Vergleich gegen einen festen Anker bei 0. Ohne Urteil steht ein
Eintrag bei 0, das ist neutral und heisst im Plan 0,5.

* **Urteile verblassen** wie in medien (``HALBWERTSZEIT_TAGE``): nach einem
  halben Jahr zaehlt ein Urteil halb. Geschmack aendert sich, und eine alte
  Meinung soll die heutige nicht fuer immer ueberstimmen.
* **Der Prior zieht zur Mitte** (``PRIOR_SIGMA``). Ohne ihn liefe ein Rezept,
  das jedes seiner zwei Duelle gewonnen hat, gegen unendlich.
* Zutaten wirken anteilig auf jedes Rezept, das sie (nicht optional) enthaelt:
  Mittel ueber die bewerteten Zutaten, mal ``ZUTAT_ANTEIL``.

Rueckgaengig loescht die Zeile; weil nichts zwischengespeichert ist, stimmt die
naechste Rechnung ohne Nachfuehren.

Kluegere Paare und "Drei aus sechs" (Auftrag 2026-11-04)
==============================================================

* **Paare nach Erkenntnisgewinn.** Je Eintrag schaetzt ``schaetzung`` neben
  der Staerke auch ihre Unsicherheit (Laplace-Naeherung: Varianz = 1 durch die
  Kruemmung der Log-Likelihood samt Prior). Ein Urteil ueber a gegen b sagt
  ungefaehr ``p(1-p) * (Var a + Var b)``: am meisten bei zwei Unsicheren, die
  etwa gleich stark sind. Gezogen wird mit diesem Wert hoch ``SCHAERFE``, damit
  es nicht jedes Mal dasselbe Paar ist; innerhalb eines Vorrats von Paaren
  schrumpft die Varianz der schon gezogenen, so verteilt sich der Vorrat.
* **"Drei aus sechs"** (``wahl``): sechs Gerichte, drei davon gewaehlt. Jedes
  gewaehlte gewinnt gegen jedes uebrige, die neun Zeilen teilen sich eine
  Kennung und zaehlen zusammen wie drei Duelle (``WAHL_GEWICHT``). Zurueck
  nimmt die ganze Runde.

Der Stapel (Auftrag 2026-11-07)
=====================================

Ein Gericht nach dem anderen, vier Antworten: Unbedingt / Ja / Eher nicht /
Nie. Die ersten drei sind ein Vergleich gegen den Anker wie "oefter"/"seltener";
Ja und Eher nicht zaehlen halb so viel wie ein Duell, Unbedingt wie ein ganzes
(``STAPEL_GEWICHT``, Owner-Wahl). "Nie" ist ``will_nicht``, "Kenn ich nicht" wie
im Duell. Reihenfolge (``stapel_karten``): zuerst Gerichte ohne Urteil, dann die
unsichersten.
"""

from __future__ import annotations

import math
import random
import uuid
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain import DomainError
from app.services import tagestakt
from app.models import Ingredient, Recipe, RecipeIngredient, UserProfile, VorliebeUrteil
from app.services import bilder
from app.services.recipes import RecipesService
from app.services.kueche import stand as kueche_stand

ZIELE = ("rezept", "zutat")
VERGLEICHE = ("duell", "gleich")
WAHL = "wahl"
NACH_DEM_ESSEN = ("oefter", "passt", "seltener")
STAPEL = ("unbedingt", "ja", "eher_nicht")
ARTEN = VERGLEICHE + NACH_DEM_ESSEN + STAPEL + ("kenne_nicht", "will_nicht", WAHL)

HALBWERTSZEIT_TAGE = 180
PRIOR_SIGMA = 1.5
# "oefter"/"seltener" kommen seltener vor als Duelle und tragen mehr Aussage
# (gerade gegessen, nicht nur verglichen): zaehlen deshalb wie zwei.
ESSEN_GEWICHT = 2.0
ZUTAT_ANTEIL = 0.5
KENNE_NICHT_PAUSE_TAGE = 90
GEDAECHTNIS_PAARE = 30
GEWICHT_IM_PLAN = 0.20
# Eine Wahl drei aus sechs ergibt neun Vergleiche; zusammen wie drei Duelle.
WAHL_GROESSE = 6
WAHL_ANZAHL = 3
WAHL_GEWICHT = 1.0 / 3
# Exponent auf den Erkenntnisgewinn beim Ziehen: hoeher = gezielter, niedriger
# = mehr Abwechslung. 3 laesst das beste Viertel meist gewinnen.
SCHAERFE = 3.0
NEUTRAL = 0.5
# Stapel: Ergebnis gegen den Anker und Gewicht (ein Duell = 1).
STAPEL_GEWICHT = {"unbedingt": (1.0, 1.0), "ja": (1.0, 0.5), "eher_nicht": (0.0, 0.5)}

_ANKER = ("anker",)


def _sigmoid(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-x))


def _gewicht(am: datetime | None, jetzt: datetime) -> float:
    if am is None:
        return 1.0
    tage = max(0.0, (jetzt - am).total_seconds() / 86400)
    return 0.5 ** (tage / HALBWERTSZEIT_TAGE)


def _protokoll(db: Session, ziel: str, bis: datetime | None = None) -> list[VorliebeUrteil]:
    q = select(VorliebeUrteil).where(VorliebeUrteil.ziel == ziel)
    if bis is not None:
        q = q.where(VorliebeUrteil.am <= bis)
    return list(db.execute(q.order_by(VorliebeUrteil.id)).scalars())


def staerken(db: Session, ziel: str, jetzt: datetime | None = None) -> tuple[dict[int, float], dict[int, float]]:
    """Staerke je Kennung (0 = neutral) und das gewichtete Urteilsgewicht je Kennung."""
    s, menge, _ = schaetzung(db, ziel, jetzt)
    return s, menge


def schaetzung(db: Session, ziel: str, jetzt: datetime | None = None, bis: datetime | None = None
               ) -> tuple[dict[int, float], dict[int, float], dict[int, float]]:
    """Wie ``staerken``, dazu die Varianz je Kennung. Ein Eintrag ohne Urteil
    fehlt in allen drei; seine Varianz ist der Prior (``PRIOR_SIGMA`` hoch 2).
    ``bis`` laesst juengere Urteile weg (Stand von damals, mit ``jetzt`` = ``bis``)."""
    jetzt = jetzt or datetime.now()
    vergleiche: list[tuple[object, object, float, float]] = []  # a, b, ergebnis fuer a, gewicht
    for u in _protokoll(db, ziel, bis):
        w = _gewicht(u.am, jetzt)
        if u.art == "duell" and u.b_id is not None:
            vergleiche.append((u.a_id, u.b_id, 1.0, w))
        elif u.art == "gleich" and u.b_id is not None:
            vergleiche.append((u.a_id, u.b_id, 0.5, w))
        elif u.art == WAHL and u.b_id is not None:
            vergleiche.append((u.a_id, u.b_id, 1.0, w * WAHL_GEWICHT))
        elif u.art == "oefter":
            vergleiche.append((u.a_id, _ANKER, 1.0, w * ESSEN_GEWICHT))
        elif u.art == "seltener":
            vergleiche.append((u.a_id, _ANKER, 0.0, w * ESSEN_GEWICHT))
        elif u.art in STAPEL_GEWICHT:
            ergebnis, faktor = STAPEL_GEWICHT[u.art]
            vergleiche.append((u.a_id, _ANKER, ergebnis, w * faktor))
    s: dict[object, float] = {}
    menge: dict[object, float] = {}
    for a, b, _, w in vergleiche:
        for k in (a, b):
            s.setdefault(k, 0.0)
            menge[k] = menge.get(k, 0.0) + w
    s.pop(_ANKER, None)
    menge.pop(_ANKER, None)
    if not s:
        return {}, {}, {}

    # Koordinatenweises Newton-Verfahren: je Eintrag ein Schritt auf der
    # Log-Likelihood samt Prior. Bei einigen Dutzend Eintraegen und ein paar
    # hundert Urteilen konvergiert das in wenigen Durchlaeufen.
    je: dict[object, list[tuple[object, float, float]]] = {k: [] for k in s}
    for a, b, y, w in vergleiche:
        if a in je:
            je[a].append((b, y, w))
        if b in je:
            je[b].append((a, 1.0 - y, w))
    prior = 1.0 / PRIOR_SIGMA ** 2
    for _ in range(40):
        groesste = 0.0
        for k, liste in je.items():
            g = -s[k] * prior
            h = prior
            for gegner, y, w in liste:
                sg = 0.0 if gegner is _ANKER else s[gegner]
                p = _sigmoid(s[k] - sg)
                g += w * (y - p)
                h += w * p * (1 - p)
            schritt = g / h
            s[k] += schritt
            groesste = max(groesste, abs(schritt))
        if groesste < 1e-4:
            break
    varianz = {}
    for k, liste in je.items():
        h = prior
        for gegner, _y, w in liste:
            p = _sigmoid(s[k] - (0.0 if gegner is _ANKER else s[gegner]))
            h += w * p * (1 - p)
        varianz[int(k)] = 1.0 / h
    return ({int(k): v for k, v in s.items()}, {int(k): v for k, v in menge.items()}, varianz)


def gewinn(sa: float, va: float, sb: float, vb: float) -> float:
    """Erwarteter Erkenntnisgewinn eines Urteils a gegen b (siehe Kopf)."""
    p = _sigmoid(sa - sb)
    return p * (1 - p) * (va + vb)


def rezept_vorliebe(db: Session, jetzt: datetime | None = None) -> dict[int, float]:
    """Vorliebe je Rezept zwischen 0 und 1, nur fuer Rezepte mit irgendeinem Urteil.

    Ein fehlender Eintrag heisst neutral (``NEUTRAL``).
    """
    rezepte, _ = staerken(db, "rezept", jetzt)
    zutaten, _ = staerken(db, "zutat", jetzt)
    if not rezepte and not zutaten:
        return {}
    zutaten_je: dict[int, list[float]] = {}
    if zutaten:
        for rid, zid in db.execute(
            select(RecipeIngredient.recipe_id, RecipeIngredient.ingredient_id)
            .where(RecipeIngredient.optional_bool.is_(False))
        ).all():
            if zid in zutaten:
                zutaten_je.setdefault(rid, []).append(zutaten[zid])
    ergebnis = {}
    for rid in set(rezepte) | set(zutaten_je):
        z = zutaten_je.get(rid)
        wert = rezepte.get(rid, 0.0) + (ZUTAT_ANTEIL * sum(z) / len(z) if z else 0.0)
        ergebnis[rid] = _sigmoid(wert)
    return ergebnis


# ------------------------------------------------------------------ Bestand

def _profil(db: Session) -> UserProfile | None:
    return db.execute(select(UserProfile)).scalars().first()


def _rezept_bestand(db: Session) -> list[Recipe]:
    """Was der Planer ueberhaupt vorschlagen kann: sichtbar, ohne ausgeschlossene
    Zutat, ohne fehlendes Geraet. Ueber ein Rezept, das nie in den Plan kommt,
    lohnt kein Duell."""
    p = _profil(db)
    aus = list(p.excluded_ingredient_ids) if p else []
    kueche = kueche_stand(db, p)
    rezepte = RecipesService(db).list_all(excluded_ingredient_ids=aus or None)
    return [r for r in rezepte if kueche.machbar(r.geraete)]


def _zutat_bestand(db: Session, rezepte: list[Recipe]) -> dict[int, Ingredient]:
    p = _profil(db)
    aus = set(p.excluded_ingredient_ids) if p else set()
    ids = {ri.ingredient_id for r in rezepte for ri in r.ingredients
           if not ri.optional_bool and ri.ingredient_id not in aus}
    if not ids:
        return {}
    return {z.id: z for z in db.execute(select(Ingredient).where(Ingredient.id.in_(ids))).scalars()}


def _rezept_karte(r: Recipe) -> dict:
    n = r.nutrition_per_portion or {}
    return {"id": r.id, "name": r.name, "kcal": round(n.get("kcal") or 0),
            "protein_g": round(n.get("protein_g") or 0), "kochzeit_min": r.cook_time_min,
            "tags": list(r.tags or [])[:4], "bild_url": bilder.adresse(r)}


DUELL_GRUPPEN = ("Obst", "Gemüse", "Hülsenfrüchte", "Getreide", "Fleisch", "Fisch",
                 "Milch", "Nüsse", "Gewürze", "Sonstiges")
_FISCH = ("lachs", "thunfisch", "fisch", "forelle", "makrele", "garnele", "hering", "kabeljau", "sardine")
_HUELSEN = ("bohne", "linse", "kichererbse", "erbse")
_KATEGORIE_ZU_GRUPPE = {
    "obst": "Obst", "gemüse": "Gemüse", "hülsenfrüchte": "Hülsenfrüchte",
    "getreide": "Getreide", "beilage": "Getreide", "milchprodukt": "Milch",
    "nüsse": "Nüsse", "gewürz": "Gewürze",
}


def duell_gruppe(z: Ingredient) -> str:
    """Die Duell-Gruppe einer Zutat aus Kategorie und Name."""
    name = (z.name_canonical or "").lower()
    kat = (z.category or "").strip().lower()
    if kat == "protein":
        if any(w in name for w in _FISCH):
            return "Fisch"
        if name.startswith("eier") or "tofu" in name:
            return "Sonstiges"
        return "Fleisch"
    if kat == "konserve":
        if any(w in name for w in _HUELSEN):
            return "Hülsenfrüchte"
        if "ananas" in name:
            return "Obst"
        if "kokosmilch" in name:
            return "Sonstiges"
        return "Gemüse"
    return _KATEGORIE_ZU_GRUPPE.get(kat, "Sonstiges")


def _zutat_karte(z: Ingredient, anzahl: int) -> dict:
    return {"id": z.id, "name": z.name_canonical, "kategorie": z.category,
            "gruppe": duell_gruppe(z), "in_rezepten": anzahl}


def _pausiert(db: Session, ziel: str, jetzt: datetime) -> set[int]:
    """Was gerade „kenn ich nicht" ruht: das juengste Urteil darueber ist ein
    ``kenne_nicht`` aus den letzten ``KENNE_NICHT_PAUSE_TAGE``.

    Seit 2026-12-06 wie ``probierliste``: folgt ein anderes Urteil (gegessen und
    „oefter", Stapel, Duell), ist die Pause vorbei. Vorher ruhte ein Gericht drei
    Monate, auch wenn es inzwischen gekocht und bewertet war."""
    seit = jetzt - timedelta(days=KENNE_NICHT_PAUSE_TAGE)
    letzte: dict[int, tuple[str, datetime | None]] = {}
    for a_id, b_id, art, am in db.execute(
        select(VorliebeUrteil.a_id, VorliebeUrteil.b_id, VorliebeUrteil.art, VorliebeUrteil.am)
        .where(VorliebeUrteil.ziel == ziel).order_by(VorliebeUrteil.id)
    ).all():
        for k in (a_id, b_id):
            if k is not None:
                letzte[k] = (art, am)
    return {k for k, (art, am) in letzte.items() if art == "kenne_nicht" and am is not None and am >= seit}


def _juengste_paare(db: Session, ziel: str) -> set[frozenset]:
    zeilen = db.execute(
        select(VorliebeUrteil.a_id, VorliebeUrteil.b_id)
        .where(VorliebeUrteil.ziel == ziel, VorliebeUrteil.b_id.is_not(None))
        .order_by(VorliebeUrteil.id.desc()).limit(GEDAECHTNIS_PAARE)
    ).all()
    return {frozenset((a, b)) for a, b in zeilen}


def paare(db: Session, ziel: str, anzahl: int = 1, fest: int | None = None,
          rng: random.Random | None = None, jetzt: datetime | None = None,
          ohne: set[int] | None = None) -> list[dict]:
    """Bis zu ``anzahl`` Paare fuer das Duell.

    Bevorzugt Eintraege mit wenig Urteilen, als Gegner einen mit aehnlicher
    Staerke (dort sagt ein Urteil am meisten). Paare der juengsten Urteile und
    Eintraege mit "kenn ich nicht" (``KENNE_NICHT_PAUSE_TAGE``) bleiben aussen
    vor. ``fest`` haelt den ersten Eintrag, wie nach "kenn ich nicht" in medien.
    ``ohne`` sind die in dieser Sitzung uebersprungenen (seit 2026-12-06, wie medien);
    bleiben ohne sie keine zwei uebrig, spielen sie wieder mit.
    """
    if ziel not in ZIELE:
        raise DomainError(f"Unbekanntes Ziel {ziel!r}")
    rng = rng or random.Random()
    jetzt = jetzt or datetime.now()
    karten, frei = _spielbar(db, ziel, jetzt, fest)
    if ohne:
        ohne_sie = [k for k in frei if k not in ohne or k == fest]
        if len(ohne_sie) >= 2:
            frei = ohne_sie
    if len(frei) < 2:
        return []
    s, _menge, var = schaetzung(db, ziel, jetzt)
    var = {k: var.get(k, PRIOR_SIGMA ** 2) for k in frei}
    gesehen = _juengste_paare(db, ziel)

    gruppe_von = (lambda k: karten[k]["gruppe"]) if ziel == "zutat" else (lambda k: None)
    groesse: dict = {}
    for k in frei:
        groesse[gruppe_von(k)] = groesse.get(gruppe_von(k), 0) + 1
    ergebnis: list[dict] = []
    for _ in range(max(1, min(anzahl, 20))):
        if fest is not None and fest in var and groesse.get(gruppe_von(fest), 0) >= 2:
            a = fest
            fest = None
        else:
            spielbar = [k for k in frei if groesse[gruppe_von(k)] >= 2]
            if not spielbar:
                break
            mittel = sum(var[k] for k in spielbar) / len(spielbar)
            a = rng.choices(spielbar, weights=[(var[k] + mittel) ** SCHAERFE for k in spielbar])[0]
        alle = [k for k in frei if k != a and gruppe_von(k) == gruppe_von(a)]
        kandidaten = [k for k in alle if frozenset((a, k)) not in gesehen] or alle
        werte = [gewinn(s.get(a, 0.0), var[a], s.get(k, 0.0), var[k]) ** SCHAERFE for k in kandidaten]
        b = rng.choices(kandidaten, weights=werte)[0]
        gesehen.add(frozenset((a, b)))
        # Das gezogene Urteil kommt erst noch; fuer den Rest des Vorrats so
        # tun, als waere es da (ein Urteil bei p = 0,5 senkt die Kruemmung um
        # 0,25), sonst bestuende der Vorrat aus zwoelfmal demselben Eintrag.
        for k in (a, b):
            var[k] = 1.0 / (1.0 / var[k] + 0.25)
        links, rechts = (a, b) if rng.random() < 0.5 else (b, a)
        ergebnis.append({"ziel": ziel, "a": karten[links], "b": karten[rechts]})
    return ergebnis


def _spielbar(db: Session, ziel: str, jetzt: datetime, fest: int | None = None
              ) -> tuple[dict[int, dict], list[int]]:
    """Karten je Kennung und die, die gerade spielen duerfen (ohne Pause)."""
    rezepte = _rezept_bestand(db)
    if ziel == "rezept":
        karten = {r.id: _rezept_karte(r) for r in rezepte}
    else:
        zaehler: dict[int, int] = {}
        for r in rezepte:
            for zid in {ri.ingredient_id for ri in r.ingredients if not ri.optional_bool}:
                zaehler[zid] = zaehler.get(zid, 0) + 1
        karten = {zid: _zutat_karte(z, zaehler.get(zid, 0))
                  for zid, z in _zutat_bestand(db, rezepte).items()}
    pause = _pausiert(db, ziel, jetzt)
    frei = [k for k in karten if k not in pause]
    if fest is not None and fest in karten and fest not in frei:
        frei.append(fest)
    return karten, frei


def wahl_runden(db: Session, anzahl: int = 1, rng: random.Random | None = None,
                jetzt: datetime | None = None) -> list[dict]:
    """Bis zu ``anzahl`` Runden "Drei aus sechs" (nur Rezepte).

    Die sechs werden nacheinander gezogen: der erste nach seiner Unsicherheit,
    jeder weitere nach dem Erkenntnisgewinn gegen die schon gezogenen. So
    stehen in einer Runde Gerichte, ueber die eine Wahl am meisten sagt.
    """
    rng = rng or random.Random()
    jetzt = jetzt or datetime.now()
    karten, frei = _spielbar(db, "rezept", jetzt)
    if len(frei) < WAHL_GROESSE:
        return []
    s, _menge, var = schaetzung(db, "rezept", jetzt)
    var = {k: var.get(k, PRIOR_SIGMA ** 2) for k in frei}
    runden = []
    for _ in range(max(1, min(anzahl, 10))):
        auswahl = [rng.choices(frei, weights=[var[k] ** SCHAERFE for k in frei])[0]]
        while len(auswahl) < WAHL_GROESSE:
            rest = [k for k in frei if k not in auswahl]
            werte = [sum(gewinn(s.get(k, 0.0), var[k], s.get(j, 0.0), var[j]) for j in auswahl)
                     ** SCHAERFE for k in rest]
            auswahl.append(rng.choices(rest, weights=werte)[0])
        for k in auswahl:
            var[k] = 1.0 / (1.0 / var[k] + 0.25 * WAHL_ANZAHL * WAHL_GEWICHT)
        rng.shuffle(auswahl)
        runden.append({"ziel": "rezept", "waehlen": WAHL_ANZAHL,
                       "karten": [karten[k] for k in auswahl]})
    return runden


def stapel_karten(db: Session, anzahl: int = 1, ohne: set[int] | None = None,
                  rng: random.Random | None = None, jetzt: datetime | None = None) -> list[dict]:
    """Die naechsten ``anzahl`` Gerichte fuer den Stapel (Owner-Wahl 2026-11-07).

    Zuerst die ohne jedes Urteil, untereinander gemischt, damit nicht jedes
    Mal dieselben oben stehen; dann die unsichersten (groesste Varianz). ``ohne``
    sind die in dieser Sitzung schon gezeigten. Pausierte ("kenn ich nicht") und
    ausgeblendete fehlen wie im Duell.
    """
    rng = rng or random.Random()
    jetzt = jetzt or datetime.now()
    karten, frei = _spielbar(db, "rezept", jetzt)
    frei = [k for k in frei if k not in (ohne or set())]
    _s, menge, var = schaetzung(db, "rezept", jetzt)
    neu = [k for k in frei if k not in menge]
    rng.shuffle(neu)
    alt = sorted((k for k in frei if k in menge), key=lambda k: -var.get(k, 0.0))
    return [karten[k] for k in (neu + alt)[:max(1, min(anzahl, 30))]]


# ------------------------------------------------------------------ Urteile

def urteilen(db: Session, ziel: str, art: str, a_id: int, b_id: int | None = None,
             slot_id: int | None = None, kennung: str | None = None) -> VorliebeUrteil:
    """Ein Urteil ins Protokoll. Committet nicht.

    * ``duell``: a hat gegen b gewonnen; ``gleich``: beide gleich gut.
    * ``oefter``/``passt``/``seltener``: nach dem Essen, nur fuer Rezepte. Mit
      ``slot_id`` ersetzt eine neue Antwort die alte zu derselben Mahlzeit,
      sonst zaehlte ein Umentscheiden doppelt.
    * ``kenne_nicht``: setzt den Eintrag fuer eine Weile aus dem Duell.
    * ``will_nicht``: nur fuer Rezepte, blendet es aus wie "nicht vorschlagen".
    * ``unbedingt``/``ja``/``eher_nicht``: der Stapel, nur fuer Rezepte.
    """
    if ziel not in ZIELE:
        raise DomainError(f"Unbekanntes Ziel {ziel!r}")
    if art not in ARTEN:
        raise DomainError(f"Unbekanntes Urteil {art!r}")
    if art == WAHL:
        raise DomainError("Eine Wahl geht über waehlen()")
    if art in NACH_DEM_ESSEN + STAPEL + ("will_nicht",) and ziel != "rezept":
        raise DomainError("Geht nur für Rezepte")
    if art in VERGLEICHE:
        if b_id is None or b_id == a_id:
            raise DomainError("Ein Duell braucht zwei verschiedene")
    else:
        b_id = None
    for k in (a_id, b_id):
        if k is None:
            continue
        if ziel == "rezept" and RecipesService(db).get(k) is None:
            raise DomainError("Rezept gibt es nicht", {"recipe_id": k})
        if ziel == "zutat" and db.get(Ingredient, k) is None:
            raise DomainError("Zutat gibt es nicht", {"ingredient_id": k})
    if art in NACH_DEM_ESSEN and slot_id is not None:
        for alt in db.execute(select(VorliebeUrteil).where(
            VorliebeUrteil.slot_id == slot_id, VorliebeUrteil.art.in_(NACH_DEM_ESSEN),
        )).scalars():
            db.delete(alt)
    if art == "will_nicht":
        RecipesService(db).hide(a_id)
    u = VorliebeUrteil(ziel=ziel, art=art, a_id=a_id, b_id=b_id,
                       slot_id=slot_id if art in NACH_DEM_ESSEN else None, kennung=kennung,
                       # Ausdruecklich gesetzt: der server_default der Datenbank
                       # ist UTC, gerechnet wird hier mit der Ortszeit. Auch
                       # datetime.now() ist im Container UTC, deshalb tagestakt.jetzt().
                       am=tagestakt.jetzt())
    db.add(u)
    db.flush()
    return u


def waehlen(db: Session, gewaehlt: list[int], uebrig: list[int],
            kennung: str | None = None) -> str:
    """Eine Runde "Drei aus sechs" ins Protokoll; gibt die Kennung der Runde
    zurueck, ueber die sie als Ganzes zurueckgeht. Committet nicht."""
    gewaehlt, uebrig = list(dict.fromkeys(gewaehlt)), list(dict.fromkeys(uebrig))
    if not gewaehlt or not uebrig or set(gewaehlt) & set(uebrig):
        raise DomainError("Eine Wahl braucht gewählte und übrige, getrennt")
    if len(gewaehlt) + len(uebrig) > WAHL_GROESSE * 2:
        raise DomainError("Zu viele Karten in einer Runde")
    rs = RecipesService(db)
    for k in gewaehlt + uebrig:
        if rs.get(k) is None:
            raise DomainError("Rezept gibt es nicht", {"recipe_id": k})
    kennung = kennung or f"wahl-{uuid.uuid4().hex}"
    if db.execute(select(VorliebeUrteil.id).where(VorliebeUrteil.kennung == kennung)).first():
        raise DomainError("Diese Runde ist schon gezählt")
    jetzt = datetime.now()
    for a in gewaehlt:
        for b in uebrig:
            db.add(VorliebeUrteil(ziel="rezept", art=WAHL, a_id=a, b_id=b,
                                  kennung=kennung, am=jetzt))
    db.flush()
    return kennung


def zuruecknehmen(db: Session, urteil_id: int | None = None, kennung: str | None = None) -> bool:
    """Loescht das Urteil (``False``, wenn es keins gibt). Committet nicht.

    Ueber die Kennung gehen alle Zeilen dazu, bei einer Wahl die ganze Runde."""
    q = select(VorliebeUrteil)
    if urteil_id is not None:
        q = q.where(VorliebeUrteil.id == urteil_id)
    elif kennung:
        q = q.where(VorliebeUrteil.kennung == kennung)
    else:
        return False
    zeilen = list(db.execute(q).scalars())
    if not zeilen:
        return False
    for u in zeilen:
        if u.art == "will_nicht":
            RecipesService(db).unhide(u.a_id)
        db.delete(u)
    db.flush()
    return True


def rueckmeldungen(db: Session, slot_ids: list[int]) -> dict[int, str]:
    """Die Antwort nach dem Essen je Mahlzeit, fuer die Anzeige."""
    if not slot_ids:
        return {}
    return {sid: art for sid, art in db.execute(
        select(VorliebeUrteil.slot_id, VorliebeUrteil.art).where(
            VorliebeUrteil.slot_id.in_(slot_ids), VorliebeUrteil.art.in_(NACH_DEM_ESSEN),
        )
    ).all()}


BEWEGUNG_TAGE = 30


def _reihe(s: dict[int, float], var: dict[int, float], namen: dict[int, str]) -> list[int]:
    return sorted((k for k in s if k in namen),
                  key=lambda k: (-(s[k] - math.sqrt(var.get(k, PRIOR_SIGMA ** 2))), -s[k], namen[k].lower()))


def rangliste(db: Session, ziel: str, jetzt: datetime | None = None) -> dict:
    """Bewertete Eintraege von oben nach unten, Wert 0 bis 100 (50 = neutral).

    Je Eintrag ``bewegung`` (Plaetze nach oben, negativ nach unten) oder ``neu``, sofern
    es vor ``BEWEGUNG_TAGE`` schon bewertete gab; sonst fehlen beide Felder."""
    if ziel not in ZIELE:
        raise DomainError(f"Unbekanntes Ziel {ziel!r}")
    jetzt = jetzt or datetime.now()
    s, menge, var = schaetzung(db, ziel, jetzt)
    rezepte = _rezept_bestand(db)
    if ziel == "rezept":
        namen = {r.id: r.name for r in rezepte}
    else:
        namen = {zid: z.name_canonical for zid, z in _zutat_bestand(db, rezepte).items()}
    damals = jetzt - timedelta(days=BEWEGUNG_TAGE)
    s_alt, _, var_alt = schaetzung(db, ziel, damals, bis=damals)
    alt_platz = {k: i for i, k in enumerate(_reihe(s_alt, var_alt, namen), 1)}
    eintraege = []
    for i, k in enumerate(_reihe(s, var, namen), 1):
        e = {"id": k, "name": namen[k], "wert": round(_sigmoid(s[k]) * 100),
             "urteile": round(menge.get(k, 0.0), 1)}
        if alt_platz:
            e["neu"] = k not in alt_platz
            e["bewegung"] = None if e["neu"] else alt_platz[k] - i
        eintraege.append(e)
    return {"ziel": ziel, "eintraege": eintraege,
            "ohne_urteil": len(set(namen) - set(s)),
            # Eine Wahl sind neun Zeilen, aber eine Antwort.
            "urteile_gesamt": len({u.kennung if u.art == WAHL else u.id
                                   for u in _protokoll(db, ziel)})}


def probierliste(db: Session) -> set[int]:
    """Rezepte, deren juengstes Urteil „kenn ich nicht" ist (Owner 2026-11-06).

    Sobald ein anderes Urteil folgt (gegessen, Duell, will nicht), ist es kein
    Unbekanntes mehr und faellt von der Liste.
    """
    letzte: dict[int, str] = {}
    for a_id, art in db.execute(
        select(VorliebeUrteil.a_id, VorliebeUrteil.art)
        .where(VorliebeUrteil.ziel == "rezept")
        .order_by(VorliebeUrteil.id)
    ).all():
        letzte[a_id] = art
    return {rid for rid, art in letzte.items() if art == "kenne_nicht"}

