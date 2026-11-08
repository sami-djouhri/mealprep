"""Rezeptbilder: Bild aus dem Vault je Katalogrezept, eigenes Foto je Nutzer.

Revision ID: 0021_rezept_bilder
Revises: 0020_haushalt_personen

Entscheid 2026-11-04: Bilder aus dem Kiwix-Bestand im Haus (Kochwiki,
Wikipedia) mit Urheber und Lizenz im Vault, dazu ein eigenes Foto, das vorgeht.
Ohne beides zeichnet der Dienst ein Sinnbild.
"""
from alembic import op
import sqlalchemy as sa

revision = "0021_rezept_bilder"
down_revision = "0020_haushalt_personen"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("recipe") as b:
        b.add_column(sa.Column("bild_json", sa.Text(), nullable=True))
    op.create_table(
        "rezept_foto",
        sa.Column("owner_sub", sa.String(128), primary_key=True),
        sa.Column("recipe_id", sa.Integer(), primary_key=True),
        sa.Column("daten", sa.LargeBinary(), nullable=False),
        sa.Column("stand", sa.String(16), nullable=False),
        sa.Column("am", sa.DateTime(), server_default=sa.func.now()),
    )


def downgrade() -> None:
    op.drop_table("rezept_foto")
    with op.batch_alter_table("recipe") as b:
        b.drop_column("bild_json")
