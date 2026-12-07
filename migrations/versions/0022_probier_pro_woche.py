"""Probierliste: wie viele unbekannte Gerichte je Woche der Planer einstreut.

Revision ID: 0022_probier_pro_woche
Revises: 0021_rezept_bilder

Owner 2026-11-06: was im Duell bekam, kommt auf die
Probierliste, und der Planer streut davon 1 bis 2 je Woche ein (Regler).
Vorgabe 1.
"""
from alembic import op
import sqlalchemy as sa

revision = "0022_probier_pro_woche"
down_revision = "0021_rezept_bilder"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("user_profile") as b:
        b.add_column(sa.Column("probier_pro_woche", sa.Integer(), nullable=False, server_default="1"))


def downgrade() -> None:
    with op.batch_alter_table("user_profile") as b:
        b.drop_column("probier_pro_woche")
