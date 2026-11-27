"""Koerperdaten am einen Ort (shell-api): MealPrep liest dort und schreibt dorthin."""

from __future__ import annotations

from datetime import date

from app.models import UserProfile
from app.services import koerper_zentral
from app.services.profile import ProfileService
from app.tenant_context import current_owner_sub


def _profil(db):
    p = UserProfile(id=1, height_cm=180, weight_kg=80, sex="male", activity_level="moderate")
    db.add(p)
    db.flush()
    return p


def test_zentraler_stand_gewinnt_und_rechnet_mit(db, monkeypatch):
    _profil(db)
    monkeypatch.setattr(koerper_zentral, "lesen", lambda sub: {
        "geburtsdatum": "1990-05-01", "groesse_cm": 182.0, "gewicht_kg": 78.0,
        "koerperfett_pct": None, "geschlecht": "w"})
    monkeypatch.setattr(koerper_zentral, "schreiben", lambda sub, felder: True)
    token = current_owner_sub.set("A")
    try:
        p = ProfileService(db).get_or_create()
    finally:
        current_owner_sub.reset(token)
    assert (p.height_cm, p.weight_kg, p.sex, p.birth_date) == (182.0, 78.0, "female", date(1990, 5, 1))


def test_formular_schreibt_zentral_in_zentraler_benennung(db, monkeypatch):
    _profil(db)
    geschrieben = []
    monkeypatch.setattr(koerper_zentral, "schreiben", lambda sub, felder: geschrieben.append((sub, felder)) or True)
    token = current_owner_sub.set("A")
    try:
        ProfileService(db).update({"birth_date": date(1990, 5, 1), "sex": "male", "body_fat_pct": None,
                                   "activity_level": "light"})
    finally:
        current_owner_sub.reset(token)
    assert geschrieben[-1] == ("A", {"geburtsdatum": "1990-05-01", "geschlecht": "m", "koerperfett_pct": None})


def test_messung_schreiben_ist_stillgelegt():
    import pytest
    from fastapi import HTTPException

    from app.api.routes_profile import add_metric

    with pytest.raises(HTTPException) as fehler:
        add_metric()
    assert fehler.value.status_code == 410
