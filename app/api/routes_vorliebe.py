"""Essens-Duell und Rueckmeldung nach dem Essen (Web und App).

Rechnung und Regeln stehen in ``app/services/vorliebe.py``. Die App nutzt fuer
Urteile den Abgleich (``routes_app.py``, Art ``vorliebe``), damit sie offline
spielen kann; Paare holt sie hier auf Vorrat.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db import get_db
from app.services import vorliebe
from app.kategorie import einrichten as kategorie_einrichten

router = APIRouter(prefix="/api/vorliebe", tags=["vorliebe"])
html_router = APIRouter(tags=["vorliebe-ui"])
templates = Jinja2Templates(directory="app/templates")
kategorie_einrichten(templates)


class UrteilAn(BaseModel):
    ziel: str = "rezept"
    art: str
    a_id: int
    b_id: int | None = None
    slot_id: int | None = None


class ZuruecknehmenAn(BaseModel):
    id: int | None = None
    kennung: str | None = None


class WahlAn(BaseModel):
    gewaehlt: list[int] = Field(min_length=1, max_length=6)
    uebrig: list[int] = Field(min_length=1, max_length=6)


@router.get("/paare")
def paare(ziel: str = Query("rezept"), anzahl: int = Query(1, ge=1, le=20),
          fest: int | None = Query(None), ohne: str = Query(""), db: Session = Depends(get_db)):
    weg = {int(x) for x in ohne.split(",") if x.strip().isdigit()}
    return {"paare": vorliebe.paare(db, ziel, anzahl=anzahl, fest=fest, ohne=weg)}


@router.post("/urteil")
def urteil(body: UrteilAn, db: Session = Depends(get_db)):
    u = vorliebe.urteilen(db, body.ziel, body.art, body.a_id, body.b_id, body.slot_id)
    db.commit()
    return {"id": u.id, "art": u.art}


@router.post("/zuruecknehmen")
def zuruecknehmen(body: ZuruecknehmenAn, db: Session = Depends(get_db)):
    weg = vorliebe.zuruecknehmen(db, urteil_id=body.id, kennung=body.kennung)
    db.commit()
    return {"zurueckgenommen": weg}


@router.get("/wahl")
def wahl_runden(anzahl: int = Query(1, ge=1, le=10), db: Session = Depends(get_db)):
    return {"runden": vorliebe.wahl_runden(db, anzahl=anzahl)}


@router.post("/wahl")
def wahl(body: WahlAn, db: Session = Depends(get_db)):
    kennung = vorliebe.waehlen(db, body.gewaehlt, body.uebrig)
    db.commit()
    return {"kennung": kennung}


@router.get("/stapel")
def stapel(anzahl: int = Query(1, ge=1, le=30), ohne: str = Query(""), db: Session = Depends(get_db)):
    weg = {int(x) for x in ohne.split(",") if x.strip().isdigit()}
    return {"karten": vorliebe.stapel_karten(db, anzahl=anzahl, ohne=weg)}


@router.get("/rangliste")
def rangliste(ziel: str = Query("rezept"), db: Session = Depends(get_db)):
    return vorliebe.rangliste(db, ziel)


@html_router.get("/duell", response_class=HTMLResponse)
def duell_seite(request: Request):
    return templates.TemplateResponse(request, "duell.html", {"active_nav": "duell"})
