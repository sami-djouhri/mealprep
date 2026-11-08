"""Haushalt: Personen je Mahlzeit und die Regel dafuer im Profil.

Revision ID: 0020_haushalt_personen
Revises: 0019_vorliebe_urteil

Owner 2026-11-03: zwei Personen im Haushalt, nur einer bedient Saganta. Bis
hierhin rechnete jede Mahlzeit mit einer Portion, Lager und Einkauf lagen
beim gemeinsamen Essen also um die Haelfte daneben. Vorgabe 1: am Bestand
aendert sich nichts, bis die Regel im Profil gesetzt ist.
"""
from alembic import op
import sqlalchemy as sa

revision = "0020_haushalt_personen"
down_revision = "0019_vorliebe_urteil"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("user_profile") as b:
        b.add_column(sa.Column("haushalt_personen", sa.Integer(), nullable=False, server_default="1"))
        b.add_column(sa.Column("zu_zweit_json", sa.Text(), nullable=True))
    with op.batch_alter_table("meal_slot") as b:
        b.add_column(sa.Column("personen", sa.Integer(), nullable=False, server_default="1"))
        b.add_column(sa.Column("personen_fest", sa.Boolean(), nullable=False, server_default="0"))


def downgrade() -> None:
    with op.batch_alter_table("meal_slot") as b:
        b.drop_column("personen_fest")
        b.drop_column("personen")
    with op.batch_alter_table("user_profile") as b:
        b.drop_column("zu_zweit_json")
        b.drop_column("haushalt_personen")
