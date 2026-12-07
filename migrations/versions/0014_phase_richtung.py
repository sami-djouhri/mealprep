"""goal_phase: die Richtung als eigene Spalte, damit die Phase der Schalter ist.

Revision ID: 0014_phase_richtung
Revises: 0013_bedarf_brutto

Bis hierher kam die Zielrichtung (Defizit, Aufbau, Halten) allein aus
``target_weight_kg`` gegen ``weight_kg``. Die Phase trug nur einen Namen
("Defi", aktiv seit dem 16.02.) und die Scoring-Gewichte; ihre Makrovorgaben
las niemand, und umschalten ging nur per SQL. Entscheid 2026-10-24:
**die Phase fuehrt, das Zielgewicht warnt**. Dafuer braucht die Phase eine
Richtung, die man lesen kann, statt sie aus einem frei gewaehlten Namen zu raten.

Befuellt wird einmalig aus dem Namen. Was dabei nicht eindeutig ist, bleibt
NULL und heisst: wie bisher aus dem Zielgewicht.
"""
from alembic import op
import sqlalchemy as sa

revision = "0014_phase_richtung"
down_revision = "0013_bedarf_brutto"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("goal_phase") as b:
        b.add_column(sa.Column("richtung", sa.String(20), nullable=True))
    op.execute(
        "UPDATE goal_phase SET richtung = 'defizit' "
        "WHERE lower(name) LIKE 'defi%' OR lower(name) LIKE '%cut%' OR lower(name) LIKE '%diät%'"
    )
    op.execute(
        "UPDATE goal_phase SET richtung = 'aufbau' "
        "WHERE lower(name) LIKE '%masse%' OR lower(name) LIKE '%bulk%' OR lower(name) LIKE '%aufbau%'"
    )
    op.execute(
        "UPDATE goal_phase SET richtung = 'halten' "
        "WHERE lower(name) LIKE '%halten%' OR lower(name) LIKE '%maintain%' OR lower(name) LIKE '%erhalt%'"
    )


def downgrade() -> None:
    with op.batch_alter_table("goal_phase") as b:
        b.drop_column("richtung")
