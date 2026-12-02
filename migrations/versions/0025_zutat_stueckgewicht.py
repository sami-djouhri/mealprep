"""Stueckgewicht je Zutat (Feld stueck_g im Rezept-Vault).

Revision ID: 0025_zutat_stueckgewicht
Revises: 0024_kuechen_bestand

Eine Zutat in Stueck und ein Lager-Produkt in Gramm liessen sich nicht
verknuepfen (Paprika, 200 g im Vorrat). Mit dem Stueckgewicht rechnet
MealPrep den Bestand um. Der Wert ist derselbe, mit dem die Werkzeuge im
Vault die Naehrwerte der Rezepte rechnen. Gefuellt wird die Spalte beim
naechsten Vault-Abgleich.
"""
from alembic import op
import sqlalchemy as sa

revision = "0025_zutat_stueckgewicht"
down_revision = "0024_kuechen_bestand"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("ingredient") as b:
        b.add_column(sa.Column("stueck_g", sa.Float(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("ingredient") as b:
        b.drop_column("stueck_g")
