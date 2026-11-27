"""Der Weg der MealPrep-App (saganta-apps, ``feature-mealprep``).

Entscheid 2026-11-02: die App liest offline aus ihrem Zwischenspeicher
und reicht Aenderungen nach. Jede Aenderung kommt deshalb als Operation mit
einer Kennung, die die App vergibt, und wird hier **genau einmal** ausgefuehrt
(Tabelle ``app_operation``). Ein Stapel, der nach einem Abbruch noch einmal
kommt, bucht nichts doppelt. Muster wie ``einkaufsliste/app/liste.py``.

Anders als dort wird hier nicht der ganze Stapel verworfen, wenn eine
Operation nicht passt: jede laeuft fuer sich und wird einzeln committet, die
abgelehnten kommen mit Grund zurueck, und die App laesst genau die fallen.
Einzeln committen muss es ohnehin, weil die Planung selbst committet.

Erreichbar ueber ``mealprep-api.home.arpa`` mit Bearer ``aud=mealprep-api``.
"""

from __future__ import annotations

import logging
from datetime import date

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.domain import DomainError
from app.models import (
    AppOperation,
    Ingredient,
    IntakeItem,
    MealSlot,
    Recipe,
    RecipeIngredient,
    Supplement,
    SupplementLog,
)
from app.schemas import DashboardState, RecipeOut
from app.services import vorliebe
from app.services.essen import slot_essen
from app.services.kalender_adapter import KalenderAdapter
from app.services.lager_adapter import LagerAdapter
from app.services.planning import PlanningService
from app.services.profile import ProfileService
from app.services.recipes import RecipesService
from app.services.tagestakt import heute

router = APIRouter(prefix="/api/app", tags=["app"])
log = logging.getLogger("uvicorn.error")

EINHEITEN = {"g", "ml", "piece"}


class Op(BaseModel):
    """Flach wie auf der Leitung; welche Felder zaehlen, haengt an ``art``."""

    op: str = Field(min_length=1, max_length=64)
    art: str
    slot_id: int | None = None
    recipe_id: int | None = None
    an: bool | None = None
    datum: date | None = None
    label: str | None = None
    kcal: float | None = None
    protein_g: float | None = None
    carbs_g: float | None = None
    fat_g: float | None = None
    intake_id: int | None = None
    supplement_id: int | None = None
    fehlend: list[str] | None = None
    # kueche ab 2026-11-22: Bestand und die gezeigten (damit entschiedenen) Geraete.
    habe: list[str] | None = None
    gezeigt: list[str] | None = None
    ids: list[int] | None = None
    # rezept_anlegen, rezept_aendern (dazu recipe_id), rezept_loeschen (nur recipe_id)
    name: str | None = None
    portionen: int | None = None
    kochzeit_min: int | None = None
    anleitung: str | None = None
    tags: list[str] | None = None
    zutaten: list[dict] | None = None
    # vorliebe / vorliebe_zurueck
    ziel: str | None = None
    urteil: str | None = None
    a_id: int | None = None
    b_id: int | None = None
    bezug: str | None = None
    # vorliebe mit urteil "wahl": drei aus sechs
    gewaehlt: list[int] | None = None
    uebrig: list[int] | None = None
    # Profil (seit 2026-11-14): phase, koerperdaten, haushalt, probieren
    richtung: str | None = None
    koerper: dict | None = None
    haushalt_personen: int | None = None
    regeln: dict[str, str] | None = None
    anzahl: int | None = None


class AbgleichAn(BaseModel):
    ops: list[Op] = Field(default_factory=list, max_length=500)


class Abgelehnt(BaseModel):
    op: str
    grund: str


class Koerper(BaseModel):
    """Die Koerperdaten des Profils. Gesundheitsdaten: nur fuer die App des
    Kontos selbst, die sie offline in ihrem Speicher haelt (Datenmitnahme auf
    Android gesperrt)."""

    height_cm: float | None = None
    weight_kg: float | None = None
    sex: str | None = None
    birth_date: date | None = None
    body_fat_pct: float | None = None
    waist_cm: float | None = None
    activity_level: str | None = None
    target_weight_kg: float | None = None
    kcal_target_override: int | None = None


class ZielKopf(BaseModel):
    """Kopf der Profilseite, aus ``routes_dashboard.ziel_kopf``."""

    richtung: str = "halten"
    quelle: str = "zielgewicht"
    abzeichen: str = ""
    satz: str = ""
    bilanz: str = ""
    widerspruch: str | None = None
    phase_seit: date | None = None
    protein_pct: int = 0
    carbs_pct: int = 0
    fat_pct: int = 0


class Ziele(BaseModel):
    kcal: float = 0
    protein_g: float = 0
    carbs_g: float = 0
    fat_g: float = 0
    fiber_g: float = 0


class Profil(BaseModel):
    #: Katalog-Geraete, die nicht da sind (ohne Ersatz). Alte Apps lesen nur das.
    fehlende_geraete: list[str] = Field(default_factory=list)
    #: Seit 2026-11-22: der Bestand, und welche Geraete neu sind (nie bestaetigt).
    vorhandene_geraete: list[str] = Field(default_factory=list)
    neue_geraete: list[str] = Field(default_factory=list)
    excluded_ingredient_ids: list[int] = Field(default_factory=list)
    haushalt_personen: int = 1
    # Seit 2026-11-14 das ganze Profil wie auf der Webseite /profil.
    koerper: Koerper | None = None
    bmr: float = 0
    tdee: float = 0
    #: Das Ziel ohne Tagesbezug (wie die Webseite); das des Tages steht im Stand.
    ziele: Ziele | None = None
    ziel: ZielKopf | None = None
    #: Regel je Mahlzeit: immer, ohne_mitnahme, nie (``app/services/haushalt.py``).
    haushalt_regeln: dict[str, str] = Field(default_factory=dict)
    probier_pro_woche: int = 0
    probierliste: list[str] = Field(default_factory=list)


class AbgleichAus(BaseModel):
    stand: DashboardState
    profil: Profil
    angewandt: int = 0
    abgelehnt: list[Abgelehnt] = Field(default_factory=list)


class ZutatKurz(BaseModel):
    id: int
    name: str
    einheit: str
    kategorie: str | None = None


class KatalogRezept(RecipeOut):
    eigen: bool = False


class GeraetAus(BaseModel):
    name: str
    grundausstattung: bool = False
    #: Geraete, mit denen ein Rezept trotzdem geht (app/services/kueche.py).
    ersatz: list[str] = Field(default_factory=list)
    beschreibung: str = ""


class KatalogAus(BaseModel):
    rezepte: list[KatalogRezept] = Field(default_factory=list)
    zutaten: list[ZutatKurz] = Field(default_factory=list)
    geraete: list[str] = Field(default_factory=list)
    geraete_info: list[GeraetAus] = Field(default_factory=list)


# --------------------------------------------------------------------- Arten

def _slot(db: Session, op: Op) -> MealSlot:
    slot = db.get(MealSlot, op.slot_id) if op.slot_id else None
    if slot is None:
        raise DomainError("Mahlzeit gibt es nicht mehr (Tag neu geplant?)")
    return slot


def _gegessen(db: Session, op: Op, lager: LagerAdapter) -> None:
    slot_essen(db, _slot(db, op), lager)


def _tauschen(db: Session, op: Op, _lager) -> None:
    slot = _slot(db, op)
    if slot.status == "eaten":
        raise DomainError("Schon gegessen, tauschen geht nicht mehr")
    if not op.recipe_id or db.get(Recipe, op.recipe_id) is None:
        raise DomainError("Rezept gibt es nicht")
    slot.planned_recipe_id = op.recipe_id
    slot.status = "planned"
    slot.pinned = True  # wie im Web: ein gewaehltes Gericht bleibt


def _anpinnen(db: Session, op: Op, _lager) -> None:
    _slot(db, op).pinned = bool(op.an)


def _nachtragen(db: Session, op: Op, _lager) -> None:
    label = (op.label or "").strip()[:200]
    naehrwerte = {k: float(v) for k, v in (("kcal", op.kcal), ("protein_g", op.protein_g),
                                            ("carbs_g", op.carbs_g), ("fat_g", op.fat_g))
                  if v is not None}
    if op.recipe_id:
        recipe = db.get(Recipe, op.recipe_id)
        if recipe is None:
            raise DomainError("Rezept gibt es nicht")
        label = label or recipe.name
        naehrwerte = naehrwerte or dict(recipe.nutrition_per_portion or {})
    if not label:
        raise DomainError("Was gegessen wurde, fehlt")
    from datetime import datetime

    tag = op.datum or heute()
    item = IntakeItem(source_type="RECIPE_PORTION" if op.recipe_id else "ADHOC",
                      source_id=op.recipe_id, amount=1, unit="portion", label=label,
                      timestamp=datetime.combine(tag, datetime.now().time()))
    item.nutrients = naehrwerte
    db.add(item)


def _nachtrag_loeschen(db: Session, op: Op, _lager) -> None:
    item = db.get(IntakeItem, op.intake_id) if op.intake_id else None
    if item is None:
        return  # schon weg: das Ziel ist erreicht
    if item.meal_slot_id is not None:
        raise DomainError("Eine geplante Mahlzeit lässt sich hier nicht löschen")
    db.delete(item)


def _supplement(db: Session, op: Op, _lager) -> None:
    """Setzt, statt umzuschalten: ein doppelt gesendetes Umschalten hebe sich auf."""
    if not op.supplement_id or db.get(Supplement, op.supplement_id) is None:
        raise DomainError("Supplement gibt es nicht")
    tag = op.datum or heute()
    eintrag = db.execute(select(SupplementLog).where(
        SupplementLog.supplement_id == op.supplement_id, SupplementLog.date == tag,
    )).scalar_one_or_none()
    if op.an and eintrag is None:
        db.add(SupplementLog(supplement_id=op.supplement_id, date=tag, taken=True))
    elif not op.an and eintrag is not None:
        db.delete(eintrag)


def _neu_planen(db: Session, op: Op, lager: LagerAdapter) -> None:
    tag = op.datum or heute()
    if tag < heute():
        raise DomainError("Vergangene Tage werden nicht neu geplant")
    db.flush()
    PlanningService(db, lager, KalenderAdapter()).replan_day(tag)


def _ausblenden(db: Session, op: Op, _lager) -> None:
    svc = RecipesService(db)
    if not op.recipe_id or svc.get(op.recipe_id) is None:
        raise DomainError("Rezept gibt es nicht")
    (svc.hide if op.an else svc.unhide)(op.recipe_id)


def _kueche(db: Session, op: Op, _lager) -> None:
    from app.services import kueche
    p = ProfileService(db).get_or_create()
    if op.habe is not None:
        # App ab 2026-11-22: Bestand plus die Geraete, ueber die entschieden ist.
        kueche.setzen(db, p, [g for g in op.habe if g], [g for g in (op.gezeigt or []) if g])
    else:
        kueche.setzen_aus_fehlliste(db, p, [g for g in (op.fehlend or []) if g])


def _ausschluesse(db: Session, op: Op, _lager) -> None:
    ProfileService(db).update({"excluded_ingredient_ids": list(op.ids or [])})


def _zeilen(db: Session, op: Op) -> list:
    zeilen = []
    for z in op.zutaten or []:
        ing = db.get(Ingredient, int(z.get("ingredient_id") or 0))
        menge = float(z.get("menge") or 0)
        einheit = str(z.get("einheit") or "g")
        if ing is None or menge <= 0 or einheit not in EINHEITEN:
            raise DomainError(f"Zutatenzeile ungueltig: {z}")
        zeilen.append((ing, menge, einheit, bool(z.get("optional"))))
    if not zeilen:
        raise DomainError("Mindestens eine Zutat")
    return zeilen


def _rezept_anlegen(db: Session, op: Op, _lager) -> None:
    name = (op.name or "").strip()[:200]
    if not name:
        raise DomainError("Name fehlt")
    zeilen = _zeilen(db, op)
    r = Recipe(name=name, owner_sub=db.info.get("owner_sub"),
               portions_default=max(1, op.portionen or 1),
               cook_time_min=max(0, op.kochzeit_min or 15),
               instructions=(op.anleitung or "").strip() or None)
    r.tags = [t for t in (op.tags or []) if t][:10]
    r.nutrition_per_portion = _naehrwerte(zeilen, r.portions_default)
    db.add(r)
    db.flush()
    for ing, menge, einheit, optional in zeilen:
        db.add(RecipeIngredient(recipe_id=r.id, ingredient_id=ing.id, amount=menge,
                                unit=einheit, optional_bool=optional, owner_sub=r.owner_sub))


def _eigenes_rezept(db: Session, op: Op) -> Recipe:
    """Das Rezept einer Aenderung aus der App. Katalogrezepte sperrt dieselbe
    Regel wie im Web (``_katalog_sperre``); ausblenden geht weiter ueber
    ``ausblenden``."""
    from app.api.routes_recipes import _katalog_sperre

    r = RecipesService(db).get(op.recipe_id or 0)
    if r is None:
        raise DomainError("Rezept nicht gefunden")
    _katalog_sperre(r)
    return r


def _rezept_aendern(db: Session, op: Op, _lager) -> None:
    """Wie ``rezept_anlegen``, nur auf ein bestehendes Rezept: alle Felder
    neu, die Zutaten ersetzt, die Naehrwerte aus ihnen neu gerechnet (seit
    2026-11-08, Gleichstand-Luecke 8 der App)."""
    r = _eigenes_rezept(db, op)
    name = (op.name or "").strip()[:200]
    if not name:
        raise DomainError("Name fehlt")
    zeilen = _zeilen(db, op)
    r.name = name
    r.portions_default = max(1, op.portionen or 1)
    r.cook_time_min = max(0, op.kochzeit_min or 15)
    r.instructions = (op.anleitung or "").strip() or None
    if op.tags is not None:
        r.tags = [t for t in op.tags if t][:10]
    r.nutrition_per_portion = _naehrwerte(zeilen, r.portions_default)
    for ri in list(r.ingredients):
        db.delete(ri)
    db.flush()
    for ing, menge, einheit, optional in zeilen:
        db.add(RecipeIngredient(recipe_id=r.id, ingredient_id=ing.id, amount=menge,
                                unit=einheit, optional_bool=optional, owner_sub=r.owner_sub))


def _rezept_loeschen(db: Session, op: Op, _lager) -> None:
    r = _eigenes_rezept(db, op)
    RecipesService(db).delete(r.id)


def _personen(db: Session, op: Op, _lager) -> None:
    """Eine Mahlzeit fuer ``portionen`` Personen, von Hand und damit fest."""
    from app.services import haushalt

    slot = _slot(db, op)
    if slot.status == "eaten":
        raise DomainError("Schon gegessen, die Menge ist abgebucht")
    haushalt.setzen(slot, op.portionen or 1)


def _vorliebe(db: Session, op: Op, _lager) -> None:
    if op.urteil == vorliebe.WAHL:
        # Die Op-Kennung ist die Kennung der Runde: ein zweites Abschicken
        # faengt schon die Tabelle app_operation ab, das Zurueck ueber
        # vorliebe_zurueck nimmt alle neun Zeilen.
        vorliebe.waehlen(db, op.gewaehlt or [], op.uebrig or [], kennung=op.op)
        return
    if not op.urteil or op.a_id is None:
        raise DomainError("Urteil unvollständig")
    vorliebe.urteilen(db, op.ziel or "rezept", op.urteil, op.a_id, op.b_id,
                      slot_id=op.slot_id, kennung=op.op)


def _vorliebe_zurueck(db: Session, op: Op, _lager) -> None:
    """Nimmt das Urteil aus der Operation ``bezug`` zurueck. Gibt es keins
    (schon zurueckgenommen, nie angekommen), ist das Ziel ebenso erreicht."""
    vorliebe.zuruecknehmen(db, kennung=op.bezug)


def _phase(db: Session, op: Op, _lager) -> None:
    """Phase umschalten wie das Formular ``/profil/phase``."""
    from app.services.goals import GoalsService

    try:
        GoalsService(db).umschalten(op.richtung or "")
    except ValueError:
        raise DomainError("Unbekannte Phase")


def _koerperdaten(db: Session, op: Op, _lager) -> None:
    """Koerperdaten wie das Formular ``/profil/koerperdaten``: die Grenzen
    prueft ``UserProfileUpdate``, gesetzt wird ueber dieselbe Funktion."""
    from app.api.routes_dashboard import KOERPER_FREI, KOERPER_PFLICHT, koerperdaten_setzen
    from app.schemas import UserProfileUpdate
    from app.services.profile import ACTIVITY_MULTIPLIERS

    from pydantic import ValidationError

    roh = {k: v for k, v in (op.koerper or {}).items() if k in KOERPER_PFLICHT + KOERPER_FREI}
    try:
        werte = UserProfileUpdate(**roh).model_dump(include=set(roh))
    except ValidationError as e:
        felder = ", ".join(sorted({str(f["loc"][0]) for f in e.errors() if f.get("loc")}))
        raise DomainError(f"Körperdaten außerhalb der Grenzen: {felder}")
    if werte.get("sex") not in (None, "male", "female"):
        raise DomainError("Geschlecht unbekannt")
    if werte.get("activity_level") not in (None, *ACTIVITY_MULTIPLIERS):
        raise DomainError("Aktivitätslevel unbekannt")
    koerperdaten_setzen(db, werte)


def _haushalt(db: Session, op: Op, _lager) -> None:
    """Haushalt wie das Formular ``/profil/haushalt``, ab heute angewandt."""
    from app.api.routes_dashboard import haushalt_setzen, machbarkeit_auffrischen

    if op.haushalt_personen is None:
        raise DomainError("Personenzahl fehlt")
    if haushalt_setzen(db, op.haushalt_personen, op.regeln or {}, heute()):
        db.flush()
        machbarkeit_auffrischen(db)


def _probieren(db: Session, op: Op, _lager) -> None:
    from app.api.routes_dashboard import probieren_setzen

    if op.anzahl is None:
        raise DomainError("Anzahl fehlt")
    probieren_setzen(db, op.anzahl)


def _naehrwerte(zeilen, portionen: int) -> dict:
    """Aus den Zutaten je 100 g/ml gerechnet. Stueck-Zutaten zaehlen nicht mit:
    ohne Gewicht je Stueck gaebe es nur eine geratene Zahl."""
    summe: dict[str, float] = {}
    for ing, menge, einheit, optional in zeilen:
        if optional or einheit == "piece":
            continue
        for k, v in (ing.nutrition_per_100 or {}).items():
            if isinstance(v, (int, float)):
                summe[k] = summe.get(k, 0.0) + v * menge / 100.0
    return {k: round(v / portionen, 1) for k, v in summe.items()}


ARTEN = {
    "gegessen": _gegessen, "tauschen": _tauschen, "anpinnen": _anpinnen,
    "nachtragen": _nachtragen, "nachtrag_loeschen": _nachtrag_loeschen,
    "supplement": _supplement, "neu_planen": _neu_planen, "ausblenden": _ausblenden,
    "kueche": _kueche, "ausschluesse": _ausschluesse, "rezept_anlegen": _rezept_anlegen,
    "vorliebe": _vorliebe, "vorliebe_zurueck": _vorliebe_zurueck, "personen": _personen,
    "rezept_aendern": _rezept_aendern, "rezept_loeschen": _rezept_loeschen,
    "phase": _phase, "koerperdaten": _koerperdaten, "haushalt": _haushalt, "probieren": _probieren,
}


# --------------------------------------------------------------------- Wege

def _profil(db: Session) -> Profil:
    from app.api.routes_dashboard import _probier_namen, ziel_kopf
    from app.services import haushalt

    svc = ProfileService(db)
    p = svc.get_or_create()
    ziele = svc.derive_daily_targets(p)
    tdee = svc.calc_tdee(p)
    kopf = ziel_kopf(svc, p, ziele, tdee)
    from app.services import kueche
    k = kueche.stand(db, p)
    return Profil(
        fehlende_geraete=k.fehlend,
        vorhandene_geraete=sorted(k.vorhanden),
        neue_geraete=k.neu,
        excluded_ingredient_ids=p.excluded_ingredient_ids,
        haushalt_personen=p.haushalt_personen or 1,
        koerper=Koerper(
            height_cm=p.height_cm, weight_kg=p.weight_kg, sex=p.sex, birth_date=p.birth_date,
            body_fat_pct=p.body_fat_pct, waist_cm=p.waist_cm, activity_level=p.activity_level,
            target_weight_kg=p.target_weight_kg, kcal_target_override=p.kcal_target_override,
        ),
        bmr=round(svc.calc_bmr(p), 1),
        tdee=round(tdee, 1),
        ziele=Ziele(**ziele.model_dump()),
        ziel=ZielKopf(
            richtung=kopf["ziel_richtung"], quelle=kopf["ziel_quelle"],
            abzeichen=kopf["goal_phase_label"], satz=kopf["goal_statement"],
            bilanz=kopf["deficit_or_surplus"], widerspruch=kopf["ziel_widerspruch"],
            phase_seit=kopf["ziel_phase_seit"], protein_pct=kopf["protein_pct"],
            carbs_pct=kopf["carbs_pct"], fat_pct=kopf["fat_pct"],
        ),
        haushalt_regeln={m: haushalt.regel(p, m) for m in haushalt.MAHLZEITEN},
        probier_pro_woche=p.probier_pro_woche or 0,
        probierliste=_probier_namen(db),
    )


@router.post("/abgleich", response_model=AbgleichAus)
def abgleich(body: AbgleichAn, db: Session = Depends(get_db)):
    """Wartendes ausfuehren, dann den ganzen Stand: heute, die Woche, das Profil.

    Eine Operation, die schon lief, wird uebersprungen. Eine, die inhaltlich
    nicht passt, kommt unter ``abgelehnt`` zurueck. Scheitert etwas anderes
    (Datenbank, Programmfehler), bricht der Abgleich mit 500 ab; die App
    behaelt dann alles und schickt es wieder, was dank der Kennung harmlos ist.
    """
    from app.api.routes_api import _build_dashboard_state

    lager = LagerAdapter()
    angewandt, abgelehnt = 0, []
    for op in body.ops:
        if db.get(AppOperation, op.op) is not None:
            continue
        handler = ARTEN.get(op.art)
        try:
            if handler is None:
                raise DomainError(f"Unbekannte Art {op.art!r}")
            handler(db, op, lager)
            db.add(AppOperation(id=op.op, art=op.art))
            db.commit()
            angewandt += 1
        except (DomainError, ValueError) as e:
            db.rollback()
            grund = e.message if isinstance(e, DomainError) else str(e)
            abgelehnt.append(Abgelehnt(op=op.op, grund=grund))
            # Auch die Ablehnung merken: dieselbe Operation noch einmal
            # bekaeme dieselbe Antwort, sie soll nicht ewig wiederkommen.
            db.add(AppOperation(id=op.op, art=f"abgelehnt:{op.art}"[:30]))
            db.commit()
    if angewandt:
        log.info("App-Abgleich: %d angewandt, %d abgelehnt", angewandt, len(abgelehnt))
    stand = _build_dashboard_state(heute(), db, planen=True)
    return AbgleichAus(stand=stand, profil=_profil(db), angewandt=angewandt,
                       abgelehnt=abgelehnt)


@router.get("/katalog", response_model=KatalogAus)
def katalog(db: Session = Depends(get_db)):
    """Alle sichtbaren Rezepte samt ausgeblendeten, die Zutaten fuer eigene
    Rezepte und die Geraete fuer die Kueche. Fuer den Zwischenspeicher der App."""
    from app.api.routes_recipes import _ingredient_categories, _recipe_to_out

    svc = RecipesService(db)
    versteckt = svc.hidden_recipe_ids()
    rezepte = []
    for r in sorted(svc.list_all(include_hidden=True), key=lambda r: r.name.lower()):
        out = _recipe_to_out(r)
        rezepte.append(KatalogRezept(
            **out.model_dump(exclude={"ingredient_categories", "hidden"}),
            ingredient_categories=_ingredient_categories(r),
            hidden=r.id in versteckt, eigen=r.owner_sub is not None,
        ))
    zutaten = [ZutatKurz(id=z.id, name=z.name_canonical, einheit=z.default_unit,
                         kategorie=z.category)
               for z in db.execute(select(Ingredient).order_by(Ingredient.name_canonical)).scalars()]
    from app.services import kueche
    info, _ = kueche.katalog(db)
    geraete = sorted(info)
    return KatalogAus(rezepte=rezepte, zutaten=zutaten, geraete=geraete, geraete_info=[
        GeraetAus(name=g, grundausstattung=info[g].grundausstattung,
                  ersatz=list(info[g].ersatz), beschreibung=info[g].beschreibung)
        for g in geraete])
