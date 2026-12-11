"""Dashboard route: SPA onepager + profile page."""

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import Session

from pydantic import ValidationError

from app.db import get_db
from app.schemas import UserProfileUpdate
from app.models import Ingredient, Recipe
from app.services.profile import ProfileService
from app.services.goals import GoalsService
from app.kategorie import einrichten as kategorie_einrichten

router = APIRouter()
templates = Jinja2Templates(directory="app/templates")
kategorie_einrichten(templates)

@router.get("/", response_class=HTMLResponse)
def dashboard(request: Request):
    """Serve the SPA onepager."""
    return templates.TemplateResponse(request, "index.html", {
        "request": request,
        "active_nav": "dashboard",
    })


# ----- Profile page (HTML) -----


@router.get("/profil", response_class=HTMLResponse)
def profile_page(
    request: Request,
    flash: str = Query("", alias="flash"),
    flash_art: str = Query("", alias="flash_art"),
    db: Session = Depends(get_db),
):
    svc = ProfileService(db)
    p = svc.get_or_create()
    db.commit()

    bmr = svc.calc_bmr(p)
    tdee = svc.calc_tdee(p)
    targets = svc.derive_daily_targets()

    all_ingredients = list(
        db.execute(select(Ingredient).order_by(Ingredient.name_canonical)).scalars().all()
    )
    kueche_seite = _kuechen_seite(db, p)

    kopf = ziel_kopf(svc, p, targets, tdee)

    return templates.TemplateResponse(request, "profile.html", {
        "request": request,
        "profile": p,
        "bmr": round(bmr, 1),
        "tdee": round(tdee, 1),
        "targets": targets,
        "all_ingredients": all_ingredients,
        **kueche_seite,
        "haushalt_mahlzeiten": _haushalt_mahlzeiten(p),
        "probierliste": _probier_namen(db),
        "flash": flash,
        # Art der Meldung, damit ein Fehler nicht gruen wie ein Erfolg aussieht.
        "flash_art": "fehler" if flash_art == "fehler" else "",
        "active_nav": "profile",
        **kopf,
    })


def _kuechen_seite(db: Session, p) -> dict:
    """Geraete fuer "Meine Küche": neu, Grundausstattung, weitere; je Geraet
    Rezeptzahl und was es allein freischaltet."""
    from app.services import kueche

    k = kueche.stand(db, p)
    rezepte = [r.geraete for r in db.execute(select(Recipe)).scalars().all()]
    gewinn = k.gewinn(rezepte)

    def zeile(g: str) -> dict:
        info = k.katalog[g]
        return {"name": g, "hat": g in k.vorhanden, "rezepte": k.bedarf.get(g, 0),
                "gewinn": gewinn.get(g, 0), "beschreibung": info.beschreibung,
                "ersatz": [e for e in info.ersatz if e in k.vorhanden]}

    neu = set(k.neu)
    ordnung = sorted(k.katalog, key=lambda g: (-k.bedarf.get(g, 0), g))
    return {
        "kueche_neu": [zeile(g) for g in ordnung if g in neu],
        "kueche_grund": [zeile(g) for g in ordnung if g not in neu and k.katalog[g].grundausstattung],
        "kueche_weitere": [zeile(g) for g in ordnung if g not in neu and not k.katalog[g].grundausstattung],
        "kueche_machbar": sum(1 for r in rezepte if k.machbar(r)),
        "kueche_rezepte": len(rezepte),
    }


#: Anzeige je Richtung: Abzeichen im Kopf und die CSS-Klasse des Webs.
PHASEN_ANZEIGE = {
    "defizit": ("Definitionsphase", "phase-cut"),
    "aufbau": ("Aufbauphase", "phase-bulk"),
    "halten": ("Gewicht halten", "phase-maintain"),
}


def ziel_kopf(svc: ProfileService, p, targets, tdee: float) -> dict:
    """Der Kopf der Profilseite: Phase, Zielsatz, Bilanz, Makro-Aufteilung.

    Eine Stelle fuer Web und App (``routes_app._profil``), damit der Satz in
    beiden gleich lautet. Zielrichtung: die Phase fuehrt, das Zielgewicht
    warnt (Entscheid 24.10.).
    """
    ziel = svc.zielrichtung(p)
    goal_phase_label, goal_phase_class = PHASEN_ANZEIGE[ziel.richtung]
    abstand = round(targets.kcal - tdee, 0)
    if ziel.richtung == "defizit":
        goal_statement = f"Du isst {int(targets.kcal)} kcal pro Tag, um Gewicht zu verlieren."
    elif ziel.richtung == "aufbau":
        goal_statement = f"Du isst {int(targets.kcal)} kcal pro Tag, um aufzubauen."
    else:
        goal_statement = f"Du isst {int(targets.kcal)} kcal pro Tag, um dein Gewicht zu halten."
    if p.target_weight_kg is not None and not ziel.widerspruch and ziel.richtung != "halten":
        goal_statement += f" Zielgewicht {p.target_weight_kg:.0f} kg."
    if abstand < 0:
        deficit_or_surplus = f"{int(-abstand)} kcal Defizit pro Tag"
    elif abstand > 0:
        deficit_or_surplus = f"{int(abstand)} kcal Überschuss pro Tag"
    else:
        deficit_or_surplus = "Ausgeglichene Energiebilanz"

    # Macro split percentages for visual bar
    total_kcal = targets.kcal or 1
    protein_pct = round((targets.protein_g * 4 / total_kcal) * 100)
    fat_pct = round((targets.fat_g * 9 / total_kcal) * 100)
    carbs_pct = 100 - protein_pct - fat_pct
    return {
        "goal_phase_label": goal_phase_label,
        "goal_phase_class": goal_phase_class,
        "goal_statement": goal_statement,
        "deficit_or_surplus": deficit_or_surplus,
        "ziel_richtung": ziel.richtung,
        "ziel_quelle": ziel.quelle,
        "ziel_widerspruch": ziel.widerspruch,
        "ziel_phase_seit": ziel.phase.start_date if ziel.phase is not None else None,
        "protein_pct": protein_pct,
        "carbs_pct": carbs_pct,
        "fat_pct": fat_pct,
    }


#: Was das Formular nur setzt, wenn es angegeben ist.
KOERPER_PFLICHT = ("height_cm", "weight_kg", "sex", "birth_date", "activity_level")
#: Was das Formular immer setzt; leer heisst geleert.
KOERPER_FREI = ("body_fat_pct", "waist_cm", "target_weight_kg", "kcal_target_override")


def koerperdaten_setzen(db: Session, werte: dict) -> None:
    """Koerperdaten wie im Formular: die Pflichtfelder nur, wenn angegeben,
    die freien immer (fehlt = leer). Web-Formular und App-Abgleich gehen
    beide hier durch."""
    data = {k: werte[k] for k in KOERPER_PFLICHT if werte.get(k) not in (None, "")}
    data.update({k: werte.get(k) for k in KOERPER_FREI})
    ProfileService(db).update(data)


def probieren_setzen(db: Session, anzahl: int) -> int:
    """Wie viele „kenn ich nicht"-Gerichte der Planer je Woche einstreut (0 bis 7)."""
    anzahl = max(0, min(7, int(anzahl)))
    ProfileService(db).get_or_create().probier_pro_woche = anzahl
    return anzahl


def haushalt_setzen(db: Session, anzahl: int, regeln: dict, heute) -> int:
    """Haushaltsgroesse und Regel je Mahlzeit; kommende Mahlzeiten ab ``heute``
    folgen sofort. Gibt zurueck, wie viele Mahlzeiten sich geaendert haben;
    dann muss die Machbarkeit neu gegen den Bestand ([machbarkeit_auffrischen])."""
    from app.services import haushalt

    anzahl = max(1, min(haushalt.HOECHSTENS, int(anzahl)))
    regeln = {m: r for m, r in (regeln or {}).items() if m in haushalt.MAHLZEITEN and r in haushalt.REGELN}
    ProfileService(db).update({"haushalt_personen": anzahl, "zu_zweit": regeln})
    return haushalt.ab_heute_anwenden(db, heute)


def machbarkeit_auffrischen(db: Session) -> None:
    """Mehr Esser heisst mehr Bedarf: "machbar" muss neu gegen den Bestand."""
    from app.services.lager_adapter import LagerAdapter
    from app.services.planning import PlanningService

    PlanningService(db, LagerAdapter()).refresh_all_feasibility()


def _haushalt_mahlzeiten(p) -> list[tuple[str, str, str]]:
    from app.services import haushalt

    namen = {"breakfast": "Frühstück", "packed_lunch": "Mitnahme", "lunch": "Mittagessen",
             "dinner": "Abendessen", "snack": "Snack"}
    return [(m, namen[m], haushalt.regel(p, m)) for m in haushalt.MAHLZEITEN]


@router.post("/profil/koerperdaten", response_class=RedirectResponse)
async def profile_update_body(
    request: Request,
    db: Session = Depends(get_db),
):
    form = await request.form()
    try:
        return await _koerperdaten_speichern(form, db)
    except (ValueError, ValidationError) as fehler:
        log.info("Koerperdaten abgelehnt: %s", fehler)
        return RedirectResponse(url="/profil?flash=Eingabe+ung%C3%BCltig%2C+nichts+gespeichert", status_code=303)


async def _koerperdaten_speichern(form, db: Session) -> RedirectResponse:
    def _float_or_none(key: str) -> float | None:
        val = form.get(key)
        if val is None or val == "":
            return None
        return float(val)

    def _int_or_none(key: str) -> int | None:
        val = form.get(key)
        if val is None or val == "":
            return None
        return int(val)

    werte: dict = {
        "height_cm": _float_or_none("height_cm"),
        "weight_kg": _float_or_none("weight_kg"),
        "sex": form.get("sex") or None,
        "activity_level": form.get("activity_level") or None,
        "body_fat_pct": _float_or_none("body_fat_pct"),
        "waist_cm": _float_or_none("waist_cm"),
        "target_weight_kg": _float_or_none("target_weight_kg"),
        "kcal_target_override": _int_or_none("kcal_target_override"),
    }
    birth_date_str = form.get("birth_date", "").strip()
    if birth_date_str:
        from datetime import date as date_type
        werte["birth_date"] = date_type.fromisoformat(birth_date_str)

    # Dieselben Grenzen wie der App-Pfad (UserProfileUpdate): weight_kg=0
    # ergab vorher Protein-/Fettziel 0, und der Planer plante danach damit.
    werte = UserProfileUpdate(**werte).model_dump(exclude_unset=True)
    koerperdaten_setzen(db, werte)
    db.commit()
    return RedirectResponse(
        url="/profil?flash=Profil+gespeichert",
        status_code=303,
    )


@router.post("/profil/phase", response_class=RedirectResponse)
async def profile_switch_phase(
    request: Request,
    db: Session = Depends(get_db),
):
    form = await request.form()
    richtung = str(form.get("richtung") or "")
    try:
        GoalsService(db).umschalten(richtung)
    except ValueError:
        return RedirectResponse(url="/profil?flash=Unbekannte+Phase&flash_art=fehler", status_code=303)
    db.commit()
    return RedirectResponse(url="/profil?flash=Phase+umgeschaltet", status_code=303)


@router.post("/profil/geraete", response_class=RedirectResponse)
async def profile_update_geraete(
    request: Request,
    db: Session = Depends(get_db),
):
    from app.services import kueche
    form = await request.form()
    svc = ProfileService(db)
    # ``gezeigt[]`` sind alle Geraete auf der Seite: wer speichert, hat ueber
    # jedes davon entschieden. Ein Geraet, das erst danach in den Katalog
    # kommt, bleibt neu.
    kueche.setzen(db, svc.get_or_create(), [g for g in form.getlist("habe[]") if g],
                  [g for g in form.getlist("gezeigt[]") if g])
    db.commit()
    return RedirectResponse(url="/profil?flash=K%C3%BCche+gespeichert", status_code=303)


def _probier_namen(db: Session) -> list[str]:
    """Namen der Gerichte auf der Probierliste, alphabetisch."""
    from app.models import Recipe
    from app.services import vorliebe
    ids = vorliebe.probierliste(db)
    if not ids:
        return []
    return sorted(r.name for r in db.query(Recipe).filter(Recipe.id.in_(ids)).all())


@router.post("/profil/probieren", response_class=RedirectResponse)
async def profile_update_probieren(request: Request, db: Session = Depends(get_db)):
    """Wie viele „kenn ich nicht"-Gerichte der Planer je Woche einstreut (0 bis 7)."""
    form = await request.form()
    try:
        probieren_setzen(db, int(form.get("probier_pro_woche") or 0))
    except ValueError:
        return RedirectResponse(url="/profil?flash=Zahl+ung%C3%BCltig&flash_art=fehler", status_code=303)
    db.commit()
    return RedirectResponse(url="/profil?flash=Gespeichert", status_code=303)


@router.post("/profil/haushalt", response_class=RedirectResponse)
async def profile_update_haushalt(
    request: Request,
    db: Session = Depends(get_db),
):
    """Haushaltsgroesse und Regel je Mahlzeit; kommende Mahlzeiten folgen sofort."""
    from app.services import haushalt
    from app.services.tagestakt import heute

    form = await request.form()
    try:
        anzahl = int(form.get("haushalt_personen") or 1)
    except ValueError:
        return RedirectResponse(url="/profil?flash=Personenzahl+ung%C3%BCltig&flash_art=fehler", status_code=303)
    regeln = {m: form.get(f"zu_zweit_{m}") for m in haushalt.MAHLZEITEN}
    geaendert = haushalt_setzen(db, anzahl, regeln, heute())
    db.commit()
    if geaendert:
        machbarkeit_auffrischen(db)
    return RedirectResponse(
        url=f"/profil?flash=Haushalt+gespeichert%2C+{geaendert}+Mahlzeiten+angepasst", status_code=303,
    )


@router.post("/profil/ausschluesse", response_class=RedirectResponse)
async def profile_update_exclusions(
    request: Request,
    db: Session = Depends(get_db),
):
    form = await request.form()
    excluded_ids = [int(x) for x in form.getlist("excluded_ids[]") if x]
    svc = ProfileService(db)
    svc.update({"excluded_ingredient_ids": excluded_ids})
    db.commit()
    return RedirectResponse(
        url="/profil?flash=Ausschl%C3%BCsse+gespeichert",
        status_code=303,
    )
