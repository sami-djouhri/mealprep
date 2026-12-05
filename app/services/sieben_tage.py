"""Sieben Tage Essen im Haus: gedeckt bis wann, und was dafuer fehlt.

Entscheid 2026-12-04 (einkaufsliste/RICHTUNG.md, Fragerunde E1 bis E19):
die Einkaufsliste bildet den Idealstand fuer sieben Tage ab. Diese Rechnung
liest den gespeicherten Plan, so wie ihn die Woche zeigt, und haelt ihn Tag
fuer Tag gegen die Lager-Posten. Sie plant nichts und speichert nichts; das
Auffuellen der Mahlzeiten macht der Planer (``PlanningService._einkaufen``).

* **Gedeckt** ist ein Tag (E1, E1b), wenn jede Mahlzeit ein Gericht hat, alle
  Gerichte aus dem Vorrat kochbar sind und der Tag mindestens
  ``TAGESZIEL_ANTEIL`` des Tagesziels an kcal und Protein erreicht.
  ``gedeckt_bis`` ist der letzte Tag der lueckenlosen Folge ab heute.
* **Vorrat zaehlt nur, wenn er am Essenstag noch gut ist** (E4): verbraucht
  wird je Posten, aeltestes MHD zuerst, und ein Posten mit MHD vor dem
  Essenstag zaehlt an dem Tag nicht. Fruehere Tage verbrauchen zuerst.
* **Marken** je Zutat: ``angepinnt`` (gewaehltes Gericht in den sieben
  Tagen), ``automatisch`` (vom Planer gewaehlt) und ``fuer_spaeter`` (E7:
  angepinnte Gerichte nach den sieben Tagen, bis ``SPAETER_TAGE``).
* **Saison** (E19): fehlt eine Zutat am Essenstag ausser Saison, steht sie
  unter ``ausser_saison`` statt unter ``zutaten``; gekauft wird sie nicht.
* Grundvorrat (Gewuerz, Fett) gilt als da, wie im Planer.

Kann das Lager nicht gemessen werden, wirft die Rechnung ``LagerUnavailable``:
eine Liste aus unbekanntem Bestand saehe aus wie „alles fehlt“.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.config import settings
from app.models import Ingredient, MealSlot, Recipe, RecipeIngredient
from app.services import haushalt, saison
from app.services.lager_adapter import LagerAdapter, LagerUnavailable
from app.services.meal_decision import GRUNDVORRAT
from app.services.profile import ProfileService

HAUPTMAHLZEITEN = {"breakfast", "packed_lunch", "lunch", "dinner"}
SLOT_REIHE = {"breakfast": 0, "packed_lunch": 1, "lunch": 2, "dinner": 3, "snack": 4}


class Vorrat:
    """Lager-Posten zum Verbrauchen, aeltestes MHD zuerst (E4)."""

    def __init__(self, posten: dict[tuple[int, str], list[tuple[float, date | None]]]):
        # Ohne MHD ans Ende: haltbar, wird zuletzt angebrochen.
        self._posten = {
            k: sorted(([m, mhd] for m, mhd in v if m > 0),
                      key=lambda p: (p[1] is None, p[1] or date.max))
            for k, v in posten.items()
        }

    def _nehmen(self, schluessel: tuple[int, str], menge: float, tag: date) -> float:
        genommen = 0.0
        for p in self._posten.get(schluessel, []):
            if menge - genommen <= 1e-9:
                break
            if p[1] is not None and p[1] < tag:
                continue  # am Essenstag abgelaufen
            stueck = min(p[0], menge - genommen)
            p[0] -= stueck
            genommen += stueck
        return genommen

    def entnehmen(self, zutat: Ingredient, einheit: str, menge: float, tag: date) -> float:
        """Nimmt bis zu ``menge`` fuer ``tag``; Rueckgabe: was da war.

        Stueck-Zutaten mit Stueckgewicht nehmen auch aus Gramm-Posten, wie
        ``LagerAdapter.verfuegbar``."""
        pid = zutat.lager_product_id
        if not pid:
            return 0.0
        genommen = self._nehmen((pid, einheit), menge, tag)
        if einheit == "piece" and zutat.stueck_g and menge - genommen > 1e-9:
            genommen += self._nehmen((pid, "g"), (menge - genommen) * zutat.stueck_g,
                                     tag) / zutat.stueck_g
        return genommen


@dataclass
class _Fehlt:
    zutat: Ingredient
    einheit: str
    menge: float = 0.0
    marken: set[str] = field(default_factory=set)
    termine: set[tuple[str, date]] = field(default_factory=set)


def rechnen(db: Session, lager: LagerAdapter, heute: date) -> dict:
    posten = lager.bestand_posten()
    if posten is None:
        raise LagerUnavailable(
            "Bestand nicht messbar. Eine Einkaufsliste aus unbekanntem "
            "Bestand wäre eine Behauptung, keine Auskunft."
        )
    vorrat = Vorrat(posten)
    tage = settings.PLAN_HORIZON_DAYS
    ende_woche = heute + timedelta(days=tage)
    ende = heute + timedelta(days=max(tage, settings.SPAETER_TAGE))
    ziel = ProfileService(db).derive_daily_targets()

    slots = list(db.execute(
        select(MealSlot).where(MealSlot.date >= heute, MealSlot.date < ende)
    ).scalars().all())
    slots.sort(key=lambda s: (s.date, SLOT_REIHE.get(s.slot_type, 9), s.id))
    rezepte = _rezepte(db, {s.planned_recipe_id for s in slots if s.planned_recipe_id})

    fehlt: dict[tuple[int, str], _Fehlt] = {}
    ausser: dict[tuple[int, str], _Fehlt] = {}
    tage_info: dict[date, dict] = {
        heute + timedelta(days=i): {"kcal": 0.0, "protein_g": 0.0, "aus_vorrat": True, "offen": 0}
        for i in range(tage)
    }

    for s in slots:
        in_woche = s.date < ende_woche
        r = rezepte.get(s.planned_recipe_id)
        if not in_woche and not (s.pinned and r is not None):
            continue  # nach der Woche zaehlt nur Angepinntes (E7)
        if in_woche:
            info = tage_info[s.date]
            if r is None:
                if s.slot_type in HAUPTMAHLZEITEN and s.status != "eaten":
                    info["offen"] += 1
                continue
            n = r.nutrition_per_portion or {}
            info["kcal"] += n.get("kcal", 0) or 0
            info["protein_g"] += n.get("protein_g", 0) or 0
        if s.status == "eaten" or r is None:
            continue  # gegessen ist im Lager schon ausgebucht
        marke = ("angepinnt" if s.pinned else "automatisch") if in_woche else "fuer_spaeter"
        faktor = haushalt.faktor(s)
        for ri in r.ingredients:
            z = ri.ingredient
            if ri.optional_bool or z is None or (z.category or "") in GRUNDVORRAT:
                continue
            bedarf = ri.amount * faktor
            rest = bedarf - vorrat.entnehmen(z, ri.unit, bedarf, s.date)
            if rest <= 0.001:
                continue
            if in_woche:
                tage_info[s.date]["aus_vorrat"] = False
            ziel_liste = ausser if saison.ausser_saison(z, s.date) else fehlt
            eintrag = ziel_liste.setdefault((z.id, ri.unit), _Fehlt(z, ri.unit))
            eintrag.menge += rest
            eintrag.marken.add(marke)
            eintrag.termine.add((r.name, s.date))

    tage_aus = []
    gedeckt_bis = None
    luecke = False
    for d, info in sorted(tage_info.items()):
        kcal_anteil = info["kcal"] / ziel.kcal if ziel.kcal else 1.0
        protein_anteil = info["protein_g"] / ziel.protein_g if ziel.protein_g else 1.0
        ziel_erreicht = min(kcal_anteil, protein_anteil) >= settings.TAGESZIEL_ANTEIL - 1e-9
        gedeckt = info["aus_vorrat"] and not info["offen"] and ziel_erreicht
        if gedeckt and not luecke:
            gedeckt_bis = d
        luecke = luecke or not gedeckt
        tage_aus.append({
            "datum": d.isoformat(), "gedeckt": gedeckt, "aus_vorrat": info["aus_vorrat"],
            "ziel_erreicht": ziel_erreicht, "offene_mahlzeiten": info["offen"],
            "kcal_anteil": round(kcal_anteil, 2), "protein_anteil": round(protein_anteil, 2),
        })

    return {
        "von": heute.isoformat(),
        "bis": (ende_woche - timedelta(days=1)).isoformat(),
        "gedeckt_bis": gedeckt_bis.isoformat() if gedeckt_bis else None,
        "tagesziel_anteil": settings.TAGESZIEL_ANTEIL,
        "tage": tage_aus,
        "zutaten": [_zeile(e) for e in _sortiert(fehlt)],
        "ausser_saison": [_zeile(e) | {"saison": e.zutat.saison} for e in _sortiert(ausser)],
    }


def _rezepte(db: Session, ids: set[int]) -> dict[int, Recipe]:
    if not ids:
        return {}
    return {r.id: r for r in db.execute(
        select(Recipe).where(Recipe.id.in_(ids)).options(
            joinedload(Recipe.ingredients).joinedload(RecipeIngredient.ingredient))
    ).unique().scalars().all()}


def _sortiert(eintraege: dict) -> list[_Fehlt]:
    return sorted(eintraege.values(), key=lambda e: (min(t for _, t in e.termine), e.zutat.name_canonical))


def _zeile(e: _Fehlt) -> dict:
    tage: dict[str, set[date]] = {}
    for name, tag in e.termine:
        tage.setdefault(name, set()).add(tag)
    return {
        "zutat_id": e.zutat.id,
        "name": e.zutat.name_canonical,
        "menge": round(e.menge, 1),
        "einheit": e.einheit,
        "lager_product_id": e.zutat.lager_product_id,
        "marken": sorted(e.marken),
        "ab": min(t for _, t in e.termine).isoformat(),
        "gerichte_tage": {n: [t.isoformat() for t in sorted(ts)] for n, ts in sorted(tage.items())},
    }
