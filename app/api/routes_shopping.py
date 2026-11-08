"""Fehlende Zutaten fuer die Einkaufsliste, und der Weg dorthin.

Die gespeicherte Einkaufsliste dieses Dienstes ist seit 2026-11-01 im eigenen
Dienst ``einkaufsliste`` aufgegangen (Entscheid). Hier bleibt:

* ``GET /api/einkauf/fehlend``: was den geplanten Gerichten der naechsten Tage
  fehlt, gegen den Lager-Bestand gerechnet, ohne etwas zu speichern. Liest die
  Einkaufsliste im Namen des Mandanten (signierter X-Saganta-Sub).
* ``/shopping/current/view``: alte Adresse aus Navigation und Lesezeichen,
  leitet auf die Einkaufsliste um.
"""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db
from app.models import Ingredient
from app.services.lager_adapter import LagerUnavailable
from app.services.shopping import ShoppingService

router = APIRouter(tags=["shopping"])


@router.get("/api/einkauf/fehlend")
def fehlende_zutaten(tage: int = Query(7, ge=1, le=30),
                     nur_gewaehlt: Annotated[bool, Query()] = False,
                     db: Session = Depends(get_db)):
    """``nur_gewaehlt``: nur festgesteckte Gerichte, nicht der Nachtplan.
    Die Antwort nennt den Schalter, damit der Aufrufer sieht, dass er galt."""
    heute = date.today()
    try:
        zeilen = ShoppingService(db).fehlende_zutaten(heute, tage, nur_gewaehlt)
    except LagerUnavailable as exc:
        # 503 statt einer Liste aus unbekanntem Bestand: die Einkaufsliste
        # behaelt dann ihren letzten Stand, statt alles als fehlend zu zeigen.
        raise HTTPException(503, str(exc)) from exc
    zutaten = []
    for z in zeilen:
        zutat = db.get(Ingredient, z["ingredient_id"])
        zutaten.append({
            "zutat_id": z["ingredient_id"],
            "name": zutat.name_canonical if zutat else f"Zutat {z['ingredient_id']}",
            "menge": z["needed_amount"],
            "einheit": z["unit"],
            "lager_product_id": z.get("lager_product_id"),
            "gerichte": z.get("gerichte", []),
            "gerichte_tage": z.get("gerichte_tage", {}),
            "gruende": z["reason_codes"],
        })
    return {"tage": tage, "von": heute.isoformat(), "nur_gewaehlt": nur_gewaehlt,
            "zutaten": zutaten}


@router.get("/shopping/current/view", include_in_schema=False)
def zur_einkaufsliste():
    return RedirectResponse(settings.EINKAUFSLISTE_URL, status_code=302)
