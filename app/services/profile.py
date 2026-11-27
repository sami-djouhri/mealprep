"""Profile service: BMR/TDEE/macro calculations based on UserProfile."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.models import BodyMetric, GoalPhase, UserProfile
from app.schemas import DailyMacroTargets
from app.services import koerper_zentral
from app.services.fitness_adapter import FitnessAdapter
from app.tenant_context import current_owner_sub

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Activity multipliers (Harris-Benedict / standard TDEE factors)
# ---------------------------------------------------------------------------

ACTIVITY_MULTIPLIERS = {
    "sedentary": 1.2,
    "light": 1.375,
    "moderate": 1.55,
    "active": 1.725,
    "very_active": 1.9,
}


# ---------------------------------------------------------------------------
# Zielrichtung: die Phase fuehrt, das Zielgewicht warnt (Entscheid 24.10.)
# ---------------------------------------------------------------------------

RICHTUNGEN = ("defizit", "aufbau", "halten")

#: Kalorienabstand zum TDEE und Makros in g je kg Koerpergewicht je Richtung.
#: Die Werte sind die bisher hartkodierten, nur an einem Ort.
RICHTUNG_VORGABEN = {
    "defizit": {"kcal_delta": -500, "protein_g_per_kg": 2.2, "fat_g_per_kg": 0.9},
    "aufbau": {"kcal_delta": 300, "protein_g_per_kg": 2.0, "fat_g_per_kg": 0.8},
    "halten": {"kcal_delta": 0, "protein_g_per_kg": 1.8, "fat_g_per_kg": 0.8},
}


@dataclass(frozen=True)
class Zielrichtung:
    richtung: str
    #: ``phase`` oder ``zielgewicht``: woher die Richtung kommt.
    quelle: str
    phase: GoalPhase | None
    #: Satz fuer die Oberflaeche, wenn das Zielgewicht der Phase widerspricht.
    widerspruch: str | None = None


def _richtung_aus_zielgewicht(p: UserProfile) -> str:
    if p.target_weight_kg is not None and p.target_weight_kg < p.weight_kg - 1:
        return "defizit"
    if p.target_weight_kg is not None and p.target_weight_kg > p.weight_kg + 1:
        return "aufbau"
    return "halten"


_WIDERSPRUCH = {
    ("aufbau", "defizit"): "Die Phase steht auf Aufbau, dein Zielgewicht von {z:.0f} kg liegt aber unter deinem Gewicht von {g:.0f} kg.",
    ("defizit", "aufbau"): "Die Phase steht auf Defizit, dein Zielgewicht von {z:.0f} kg liegt aber über deinem Gewicht von {g:.0f} kg.",
    ("halten", "defizit"): "Die Phase steht auf Halten, dein Zielgewicht von {z:.0f} kg liegt aber unter deinem Gewicht von {g:.0f} kg.",
    ("halten", "aufbau"): "Die Phase steht auf Halten, dein Zielgewicht von {z:.0f} kg liegt aber über deinem Gewicht von {g:.0f} kg.",
}


def _aus_vorgabe(makros: dict, schluessel: str, wert: float) -> float:
    """Fester Wert gewinnt, sonst hebt eine Untergrenze an, senkt aber nie."""
    try:
        if makros.get(schluessel) is not None:
            return float(makros[schluessel])
        if makros.get(f"{schluessel}_min") is not None:
            return max(wert, float(makros[f"{schluessel}_min"]))
    except (TypeError, ValueError):
        log.warning("Makrovorgabe %s der Phase ist keine Zahl, bleibt bei %s", schluessel, wert)
    return wert


#: Profilspalte -> Feld am zentralen Ort (shell-api `/api/me/koerper`).
ZENTRAL = {
    "height_cm": "groesse_cm",
    "weight_kg": "gewicht_kg",
    "birth_date": "geburtsdatum",
    "body_fat_pct": "koerperfett_pct",
    "sex": "geschlecht",
}
_GESCHLECHT = {"male": "m", "female": "w"}


def _nach_zentral(spalte: str, wert):
    if wert is None:
        return None
    if spalte == "sex":
        return _GESCHLECHT.get(wert)
    if spalte == "birth_date":
        return wert.isoformat() if isinstance(wert, date) else str(wert)
    return wert


def _von_zentral(spalte: str, wert):
    if spalte == "sex":
        return {v: k for k, v in _GESCHLECHT.items()}[wert]
    if spalte == "birth_date":
        return date.fromisoformat(str(wert)[:10])
    return wert


class ProfileService:
    def __init__(self, db: Session):
        self.db = db

    # ----- CRUD -----

    def get_or_create(self) -> UserProfile:
        # Multi-Tenant: pro sub ein Profil; Query ist owner_sub-gescoped.
        profile = self.db.execute(
            select(UserProfile).order_by(UserProfile.id).limit(1)
        ).scalar_one_or_none()
        if profile is None:
            profile = UserProfile()
            self.db.add(profile)
            self.db.flush()
        self._zentral_abgleichen(profile)
        return profile

    def update(self, data: dict) -> UserProfile:
        profile = self.get_or_create()
        data = dict(data)
        if "fehlende_geraete" in data:
            # Alter Weg ueber die Fehlliste; der Bestand ist seit 2026-11-22 positiv.
            from app.services import kueche
            kueche.setzen_aus_fehlliste(self.db, profile, list(data.pop("fehlende_geraete") or []))
        if "vorhandene_geraete" in data:
            from app.services import kueche
            kueche.setzen(self.db, profile, list(data.pop("vorhandene_geraete") or []))
        for key, val in data.items():
            if hasattr(profile, key) and key != "id":
                setattr(profile, key, val)
        self.db.flush()
        # Sofort an den zentralen Ort: der naechste Lesezugriff zieht von dort
        # und wuerde die Aenderung sonst mit dem alten Stand ueberschreiben.
        zentral = {ZENTRAL[k]: _nach_zentral(k, data[k]) for k in data if k in ZENTRAL}
        koerper_zentral.schreiben(current_owner_sub.get(), zentral)
        return profile

    def _zentral_abgleichen(self, profile: UserProfile) -> None:
        """Koerperdaten vom einen Ort (shell-api) nachziehen; die Spalten hier
        sind seit 2026-11-21 Zwischenspeicher. Berechnungen lesen weiter das
        Profil und merken davon nichts."""
        lokal = {ZENTRAL[k]: _nach_zentral(k, getattr(profile, k)) for k in ZENTRAL}
        aenderung = koerper_zentral.abgleichen(current_owner_sub.get(), lokal)
        if not aenderung:
            return
        for spalte, feld in ZENTRAL.items():
            if feld in aenderung:
                setattr(profile, spalte, _von_zentral(spalte, aenderung[feld]))
        self.db.flush()

    # ----- Body metrics -----
    #
    # Seit 2026-11-21 stillgelegt: Messungen fuehrt Fitness, der aktuelle
    # Wert liegt in shell-api. Die Tabelle `body_metric` bleibt lesbar
    # (Altbestand, Loeschplan), es kommt nichts mehr dazu.

    def get_metrics(self, limit: int = 90) -> list[BodyMetric]:
        return list(
            self.db.execute(
                select(BodyMetric)
                .order_by(BodyMetric.date.desc())
                .limit(limit)
            ).scalars().all()
        )

    # ----- BMR calculation -----

    def calc_bmr(self, profile: UserProfile | None = None) -> float:
        """Calculate Basal Metabolic Rate.

        Uses Katch-McArdle if body_fat_pct is available, otherwise Mifflin-St Jeor.
        """
        p = profile or self.get_or_create()

        if p.body_fat_pct is not None and p.body_fat_pct > 0:
            # Katch-McArdle
            lbm = p.weight_kg * (1 - p.body_fat_pct / 100)
            bmr = 370 + 21.6 * lbm
        else:
            # Mifflin-St Jeor (requires age)
            age = self._calc_age(p.birth_date) if p.birth_date else 30  # default age
            if p.sex == "female":
                bmr = 10 * p.weight_kg + 6.25 * p.height_cm - 5 * age - 161
            else:
                bmr = 10 * p.weight_kg + 6.25 * p.height_cm - 5 * age + 5

        # Never return a negative or unrealistically low BMR
        return max(bmr, 500.0)

    def calc_tdee(self, profile: UserProfile | None = None) -> float:
        """TDEE = BMR * activity multiplier."""
        p = profile or self.get_or_create()
        bmr = self.calc_bmr(p)
        mult = ACTIVITY_MULTIPLIERS.get(p.activity_level, 1.55)
        return bmr * mult

    # ----- Macro targets -----

    def zielrichtung(self, profile: UserProfile | None = None) -> Zielrichtung:
        """Welche Richtung gilt, woher sie kommt und ob das Zielgewicht widerspricht.

        **Die aktive Phase fuehrt.** Nur wenn keine Phase aktiv ist oder ihre
        Richtung NULL ist (vor Migration 0014 angelegt, Name nicht eindeutig),
        gilt das Zielgewicht wie bisher. Ein Widerspruch wird **angezeigt**,
        nicht aufgeloest: wer auf Aufbau schaltet und das Zielgewicht vergisst,
        soll das sehen, statt dass eines von beiden still gewinnt.
        """
        p = profile or self.get_or_create()
        aus_gewicht = _richtung_aus_zielgewicht(p)
        phase = self.db.execute(
            select(GoalPhase).where(GoalPhase.is_active.is_(True))
        ).scalars().first()
        if phase is None or phase.richtung not in RICHTUNGEN:
            return Zielrichtung(aus_gewicht, "zielgewicht", phase)
        widerspruch = None
        vorlage = _WIDERSPRUCH.get((phase.richtung, aus_gewicht))
        if vorlage:
            widerspruch = vorlage.format(z=p.target_weight_kg, g=p.weight_kg)
        return Zielrichtung(phase.richtung, "phase", phase, widerspruch)

    def derive_daily_targets(self, profile: UserProfile | None = None) -> DailyMacroTargets:
        """Compute daily macro targets based on profile, goal, and TDEE.

        Richtung aus ``zielrichtung``. Die Makrovorgaben der Phase wirken so,
        wie sie heissen: ``*_min`` als Untergrenze, ``protein_g_per_kg`` und
        ``fat_g_per_kg`` als fester Wert. ⚠️ Die Phase "Defi" traegt seit dem
        16.02. ``protein_g_per_kg_min: 2.0``; als Zielwert gelesen haette das
        ihr Protein still von 2,2 auf 2,0 gesenkt.
        """
        p = profile or self.get_or_create()
        tdee = self.calc_tdee(p)
        ziel = self.zielrichtung(p)
        vorgabe = RICHTUNG_VORGABEN[ziel.richtung]

        if p.kcal_target_override:
            kcal = float(p.kcal_target_override)
        else:
            kcal = tdee + vorgabe["kcal_delta"]

        protein_per_kg = vorgabe["protein_g_per_kg"]
        fat_per_kg = vorgabe["fat_g_per_kg"]
        makros = ziel.phase.macro_targets if ziel.phase is not None else {}
        protein_per_kg = _aus_vorgabe(makros, "protein_g_per_kg", protein_per_kg)
        fat_per_kg = _aus_vorgabe(makros, "fat_g_per_kg", fat_per_kg)

        protein_g = p.weight_kg * protein_per_kg
        fat_g = p.weight_kg * fat_per_kg

        # Carbs fill remaining kcal
        protein_kcal = protein_g * 4
        fat_kcal = fat_g * 9
        remaining_kcal = max(0, kcal - protein_kcal - fat_kcal)
        carbs_g = remaining_kcal / 4

        fiber_g = 30.0  # general recommendation

        return DailyMacroTargets(
            kcal=round(kcal, 1),
            protein_g=round(protein_g, 1),
            carbs_g=round(carbs_g, 1),
            fat_g=round(fat_g, 1),
            fiber_g=fiber_g,
        )

    # ----- Tagesbezogene Ziele -----

    def tagesziele(
        self,
        tag: date,
        profile: UserProfile | None = None,
        fitness: FitnessAdapter | None = None,
    ) -> tuple[DailyMacroTargets, dict]:
        """Tagesziele fuer einen konkreten Tag, plus Begruendung.

        **Verschoben, nicht draufgerechnet.** Der Aktivitaetsfaktor im
        TDEE (``ACTIVITY_MULTIPLIERS``) bildet das Training bereits ab; er
        kommt seit dem 2026-09-12 aus der echten Trainingshaeufigkeit. Ein
        Aufschlag am Trainingstag wuerde dasselbe Training ein zweites Mal
        zaehlen. Stattdessen wandert ein Anteil ``p`` vom Ruhetag auf den
        Trainingstag, so dass die Wochensumme unveraendert bleibt::

            Trainingstag = Basis x (1 + p)
            Ruhetag      = Basis x (1 - p x t / (7 - t))

        bei ``t`` Trainingstagen je Woche. Protein und Fett haengen am
        Koerpergewicht und bleiben, die Kohlenhydrate tragen den Unterschied
        - das ist auch die Naehrstoffgruppe, um die es am Trainingstag geht.

        ⚠️ **Bei duenner Grundlage passiert nichts.** Verschoben wird nur,
        wenn fitness antwortet, selbst ``belastbar`` meldet und ``t``
        zwischen 1 und 6 liegt. Sonst bleibt es beim statischen Ziel, und der
        Grund steht im zweiten Rueckgabewert, nicht bloss im Protokoll. Ein
        frisch eingerichtetes System darf den Bedarf eines Menschen, der
        weiter trainiert, nicht nach unten schieben.
        """
        p = profile or self.get_or_create()
        basis = self.derive_daily_targets(p)
        grund: dict = {
            "datum": tag.isoformat(),
            "verschoben": False,
            "trainingstag": None,
            "anteil": 0.0,
        }

        anteil = float(settings.TRAININGSTAG_ANTEIL or 0.0)
        if anteil <= 0:
            grund["grund"] = "Tagesunterscheidung ist abgeschaltet (TRAININGSTAG_ANTEIL=0)"
            return basis, grund

        adapter = fitness or FitnessAdapter()
        niveau = adapter.aktivitaetsniveau()
        if niveau is None:
            grund["grund"] = "Fitness antwortet nicht. Es bleibt beim statischen Ziel."
            return basis, grund
        if not niveau.get("belastbar"):
            grund["grund"] = niveau.get("begruendung") or (
                "Fitness meldet die Trainingshäufigkeit noch nicht als belastbar."
            )
            return basis, grund

        try:
            t = float(niveau.get("trainings_pro_woche") or 0.0)
        except (TypeError, ValueError):
            t = 0.0
        if not (1.0 <= t <= 6.0):
            # Bei 0 gibt es keinen Trainingstag, bei 7 keinen Ruhetag, auf den
            # verschoben werden koennte. In beiden Faellen ist die Rechnung
            # nicht definiert, statt sie zu deckeln.
            grund["grund"] = (
                f"{t:.1f} Trainings je Woche. Verschoben wird nur zwischen 1 und 6, "
                "sonst gibt es keine Gegenseite."
            )
            return basis, grund

        tagesinfo = adapter.ist_trainingstag(tag)
        if not tagesinfo.get("erreichbar"):
            grund["grund"] = "Fitness antwortet nicht. Es bleibt beim statischen Ziel."
            return basis, grund

        ist_training = bool(tagesinfo.get("training"))
        faktor = (1 + anteil) if ist_training else (1 - anteil * t / (7.0 - t))
        # Ein Ruhetag darf nie unter den Grundumsatz fallen. Bei sechs
        # Trainingstagen und grossem Anteil waere das sonst rechnerisch
        # moeglich, und ein Ziel unter dem Grundumsatz ist keine Empfehlung.
        untergrenze = self.calc_bmr(p)
        kcal = max(basis.kcal * faktor, untergrenze)

        protein_kcal = basis.protein_g * 4
        fat_kcal = basis.fat_g * 9
        carbs_g = max(0.0, kcal - protein_kcal - fat_kcal) / 4

        grund.update({
            "verschoben": True,
            "trainingstag": ist_training,
            "quelle": tagesinfo.get("quelle"),
            "anteil": anteil,
            "trainings_pro_woche": round(t, 2),
            "faktor": round(faktor, 4),
            "basis_kcal": basis.kcal,
            "grund": (
                "Trainingstag: Kohlenhydrate hoch, dafür an den Ruhetagen "
                "entsprechend niedriger. Die Wochensumme bleibt gleich."
                if ist_training else
                "Ruhetag: Kohlenhydrate niedriger, dafür an den Trainingstagen "
                "höher. Die Wochensumme bleibt gleich."
            ),
        })

        return DailyMacroTargets(
            kcal=round(kcal, 1),
            protein_g=basis.protein_g,
            carbs_g=round(carbs_g, 1),
            fat_g=basis.fat_g,
            fiber_g=basis.fiber_g,
        ), grund

    # ----- helpers -----

    @staticmethod
    def _calc_age(birth_date: date) -> int:
        today = date.today()
        age = today.year - birth_date.year
        if (today.month, today.day) < (birth_date.month, birth_date.day):
            age -= 1
        return age
