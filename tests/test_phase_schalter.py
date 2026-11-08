"""Die Phase ist der Schalter, das Zielgewicht warnt (Entscheid 2026-10-24).

Vorher kam die Richtung allein aus dem Zielgewicht, die Phase trug einen Namen
und Makrovorgaben, die niemand las, und umschalten ging nur per SQL.
"""

from datetime import date

from app.models import GoalPhase, UserProfile
from app.services.goals import GoalsService
from app.services.profile import ProfileService


def _profil(db, ziel=None):
    p = UserProfile(
        id=1, height_cm=180, weight_kg=80, sex="male",
        activity_level="moderate", birth_date=date(1996, 1, 1),
        target_weight_kg=ziel,
    )
    db.add(p)
    db.flush()
    return p


def test_ohne_phase_wie_bisher_aus_zielgewicht(db):
    p = _profil(db, ziel=75)
    svc = ProfileService(db)
    z = svc.zielrichtung(p)
    assert (z.richtung, z.quelle, z.widerspruch) == ("defizit", "zielgewicht", None)
    t = svc.derive_daily_targets(p)
    assert abs(t.kcal - (svc.calc_tdee(p) - 500)) < 0.2
    assert abs(t.protein_g - 80 * 2.2) < 0.1


def test_phase_fuehrt_gegen_das_zielgewicht_und_warnt(db):
    p = _profil(db, ziel=75)
    GoalsService(db).umschalten("aufbau", heute=date(2026, 11, 1))
    svc = ProfileService(db)
    z = svc.zielrichtung(p)
    assert (z.richtung, z.quelle) == ("aufbau", "phase")
    assert z.widerspruch and "unter" in z.widerspruch
    t = svc.derive_daily_targets(p)
    assert abs(t.kcal - (svc.calc_tdee(p) + 300)) < 0.2


def test_passendes_zielgewicht_warnt_nicht(db):
    p = _profil(db, ziel=75)
    GoalsService(db).umschalten("defizit")
    assert ProfileService(db).zielrichtung(p).widerspruch is None


def test_halten_mit_fernem_zielgewicht_warnt(db):
    p = _profil(db, ziel=90)
    GoalsService(db).umschalten("halten")
    z = ProfileService(db).zielrichtung(p)
    assert z.richtung == "halten"
    assert z.widerspruch and "über" in z.widerspruch


def test_untergrenze_hebt_an_senkt_aber_nie(db):
    """Die Live-Phase 'Defi' traegt protein_g_per_kg_min 2.0. Als Zielwert
    gelesen saenke das Protein von 2,2 auf 2,0; als Untergrenze bleibt es."""
    p = _profil(db)
    phase = GoalPhase(name="Defi", start_date=date(2026, 2, 16), is_active=True, richtung="defizit")
    phase.macro_targets = {"protein_g_per_kg_min": 2.0, "fat_g_per_kg_min": 1.2}
    db.add(phase)
    db.flush()
    t = ProfileService(db).derive_daily_targets(p)
    assert abs(t.protein_g - 80 * 2.2) < 0.1  # 2,0 ist unter 2,2: bleibt
    assert abs(t.fat_g - 80 * 1.2) < 0.1      # 1,2 ist ueber 0,9: hebt an


def test_fester_wert_gewinnt(db):
    p = _profil(db)
    phase = GoalPhase(name="x", start_date=date(2026, 2, 16), is_active=True, richtung="halten")
    phase.macro_targets = {"protein_g_per_kg": 1.6}
    db.add(phase)
    db.flush()
    t = ProfileService(db).derive_daily_targets(p)
    assert abs(t.protein_g - 80 * 1.6) < 0.1


def test_umschalten_schliesst_und_behaelt_den_verlauf(db):
    _profil(db)
    alt = GoalPhase(name="Defi", start_date=date(2026, 2, 16), is_active=True, richtung="defizit")
    alt.scoring_weights = {"w_macro": 0.5, "w_mhd": 0.2, "w_eff": 0.1, "w_slot": 0.1, "w_variety": 0.1}
    alt.macro_targets = {"protein_g_per_kg_min": 2.0}
    db.add(alt)
    db.flush()
    neu = GoalsService(db).umschalten("aufbau", heute=date(2026, 11, 1))
    assert alt.is_active is False and alt.end_date == date(2026, 11, 1)
    assert neu.is_active and neu.richtung == "aufbau" and neu.start_date == date(2026, 11, 1)
    assert neu.scoring_weights["w_macro"] == 0.5
    assert neu.macro_targets == {}
    assert len(GoalsService(db).list_all()) == 2


def test_gleiche_richtung_ist_kein_wechsel(db):
    _profil(db)
    a = GoalsService(db).umschalten("defizit")
    b = GoalsService(db).umschalten("defizit")
    assert a.id == b.id
    assert len(GoalsService(db).list_all()) == 1


def test_unbekannte_richtung_wird_abgelehnt(db):
    import pytest

    with pytest.raises(ValueError):
        GoalsService(db).umschalten("masse")


def test_phase_ohne_richtung_faellt_aufs_zielgewicht(db):
    p = _profil(db, ziel=90)
    db.add(GoalPhase(name="irgendwas", start_date=date(2026, 2, 16), is_active=True))
    db.flush()
    z = ProfileService(db).zielrichtung(p)
    assert (z.richtung, z.quelle) == ("aufbau", "zielgewicht")
