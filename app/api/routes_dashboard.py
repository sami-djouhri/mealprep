"""Dashboard route: SPA onepager + profile page."""

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Ingredient, Recipe
from app.services.profile import ProfileService
from app.services.goals import GoalsService

router = APIRouter()
templates = Jinja2Templates(directory="app/templates")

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
    # Kuechen-Filter: jedes Geraet, das ein sichtbares Rezept braucht, dazu
    # bereits als fehlend gemerkte, auch wenn sie gerade kein Rezept mehr braucht.
    geraete_bedarf: dict[str, int] = {}
    for r in db.execute(select(Recipe)).scalars().all():
        for g in r.geraete:
            geraete_bedarf[g] = geraete_bedarf.get(g, 0) + 1
    for g in p.fehlende_geraete:
        geraete_bedarf.setdefault(g, 0)
    alle_geraete = sorted(geraete_bedarf.items())

    # Zielrichtung: die Phase fuehrt, das Zielgewicht warnt (Entscheid 24.10.)
    ziel = svc.zielrichtung(p)
    goal_phase_label, goal_phase_class = {
        "defizit": ("Definitionsphase", "phase-cut"),
        "aufbau": ("Aufbauphase", "phase-bulk"),
        "halten": ("Gewicht halten", "phase-maintain"),
    }[ziel.richtung]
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

    return templates.TemplateResponse(request, "profile.html", {
        "request": request,
        "profile": p,
        "bmr": round(bmr, 1),
        "tdee": round(tdee, 1),
        "targets": targets,
        "all_ingredients": all_ingredients,
        "alle_geraete": alle_geraete,
        "haushalt_mahlzeiten": _haushalt_mahlzeiten(p),
        "probierliste": _probier_namen(db),
        "flash": flash,
        "active_nav": "profile",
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
    })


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

    data: dict = {}

    height = _float_or_none("height_cm")
    if height is not None:
        data["height_cm"] = height

    weight = _float_or_none("weight_kg")
    if weight is not None:
        data["weight_kg"] = weight

    sex = form.get("sex")
    if sex:
        data["sex"] = sex

    birth_date_str = form.get("birth_date", "").strip()
    if birth_date_str:
        from datetime import date as date_type
        data["birth_date"] = date_type.fromisoformat(birth_date_str)

    data["body_fat_pct"] = _float_or_none("body_fat_pct")
    data["waist_cm"] = _float_or_none("waist_cm")

    activity = form.get("activity_level")
    if activity:
        data["activity_level"] = activity

    data["target_weight_kg"] = _float_or_none("target_weight_kg")
    data["kcal_target_override"] = _int_or_none("kcal_target_override")

    svc = ProfileService(db)
    svc.update(data)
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
        return RedirectResponse(url="/profil?flash=Unbekannte+Phase", status_code=303)
    db.commit()
    return RedirectResponse(url="/profil?flash=Phase+umgeschaltet", status_code=303)


@router.post("/profil/geraete", response_class=RedirectResponse)
async def profile_update_geraete(
    request: Request,
    db: Session = Depends(get_db),
):
    form = await request.form()
    fehlend = [g for g in form.getlist("fehlt[]") if g]
    ProfileService(db).update({"fehlende_geraete": fehlend})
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
        anzahl = max(0, min(7, int(form.get("probier_pro_woche") or 0)))
    except ValueError:
        return RedirectResponse(url="/profil?flash=Zahl+ung%C3%BCltig", status_code=303)
    profil = ProfileService(db).get_or_create()
    profil.probier_pro_woche = anzahl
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
        anzahl = max(1, min(haushalt.HOECHSTENS, int(form.get("haushalt_personen") or 1)))
    except ValueError:
        return RedirectResponse(url="/profil?flash=Personenzahl+ung%C3%BCltig", status_code=303)
    regeln = {m: form.get(f"zu_zweit_{m}") for m in haushalt.MAHLZEITEN}
    regeln = {m: r for m, r in regeln.items() if r in haushalt.REGELN}
    ProfileService(db).update({"haushalt_personen": anzahl, "zu_zweit": regeln})
    geaendert = haushalt.ab_heute_anwenden(db, heute())
    db.commit()
    if geaendert:
        # Mehr Esser heisst mehr Bedarf: "machbar" muss neu gegen den Bestand.
        from app.services.lager_adapter import LagerAdapter
        from app.services.planning import PlanningService

        PlanningService(db, LagerAdapter()).refresh_all_feasibility()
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
