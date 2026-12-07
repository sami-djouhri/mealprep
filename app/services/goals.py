"""Goal phase service."""

from __future__ import annotations

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import GoalPhase

#: Anzeigename einer neu angelegten Phase je Richtung.
PHASEN_NAME = {"defizit": "Defizit", "aufbau": "Aufbau", "halten": "Halten"}


class GoalsService:
    def __init__(self, db: Session):
        self.db = db

    def get_active(self) -> GoalPhase | None:
        return self.db.execute(
            select(GoalPhase).where(GoalPhase.is_active.is_(True))
        ).scalars().first()

    def list_all(self) -> list[GoalPhase]:
        return self.db.execute(select(GoalPhase)).scalars().all()

    def umschalten(self, richtung: str, heute: date | None = None) -> GoalPhase:
        """Schliesst die laufende Phase und beginnt eine neue in ``richtung``.

        Eine neue Zeile statt einer geaenderten: die Phasen sind der Verlauf
        (wann war Defizit, wann Aufbau), und ein Ueberschreiben loeschte ihn.
        Gleiche Richtung wie die laufende ist kein Wechsel und aendert nichts.

        Mitgenommen werden die Scoring-Gewichte, **nicht** die Makrovorgaben:
        die Untergrenzen einer Defizit-Phase (Protein 2,0 g/kg) hoeben in einer
        Halten-Phase das Ziel ueber deren Vorgabe von 1,8 an, ohne dass es
        jemand so gewollt haette.
        """
        from app.services.profile import RICHTUNGEN

        if richtung not in RICHTUNGEN:
            raise ValueError(f"unbekannte Richtung: {richtung}")
        heute = heute or date.today()
        alle_aktiven = self.db.execute(
            select(GoalPhase).where(GoalPhase.is_active.is_(True))
        ).scalars().all()
        laufend = alle_aktiven[0] if alle_aktiven else None
        if laufend is not None and laufend.richtung == richtung and len(alle_aktiven) == 1:
            return laufend
        for alt in alle_aktiven:
            alt.is_active = False
            alt.end_date = heute
        neu = GoalPhase(
            name=PHASEN_NAME[richtung],
            start_date=heute,
            richtung=richtung,
            is_active=True,
        )
        if laufend is not None and laufend.scoring_weights_json:
            neu.scoring_weights_json = laufend.scoring_weights_json
        self.db.add(neu)
        self.db.flush()
        return neu
