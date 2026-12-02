"""Saison-Monate je Zutat (Feld saison im Rezept-Vault).

Revision ID: 0026_zutat_saison
Revises: 0025_zutat_stueckgewicht

Spargel gibt es nicht das ganze Jahr. Ausserhalb der Saison soll eine Zutat
nicht auf die Einkaufsliste, was im Lager liegt, wird trotzdem verplant
(app/services/saison.py). NULL heisst ganzjaehrig. Gefuellt wird die Spalte
beim naechsten Vault-Abgleich.
"""
from alembic import op
import sqlalchemy as sa

revision = "0026_zutat_saison"
down_revision = "0025_zutat_stueckgewicht"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("ingredient") as b:
        b.add_column(sa.Column("saison_json", sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("ingredient") as b:
        b.drop_column("saison_json")
