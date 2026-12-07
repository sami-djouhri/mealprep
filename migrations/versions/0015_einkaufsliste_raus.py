"""Die gespeicherte Einkaufsliste faellt: sie ist im Dienst einkaufsliste aufgegangen.

Revision ID: 0015_einkaufsliste_raus
Revises: 0014_phase_richtung

Entscheid 2026-11-01 (docker/einkaufsliste/RICHTUNG.md). Gemessen davor:
32 Listen, 621 Zeilen, keine einzige je abgehakt. Vor dem Ausrollen wird die
Datenbank gesichert; ``downgrade`` legt die Tabellen leer wieder an.
"""
from alembic import op
import sqlalchemy as sa

revision = "0015_einkaufsliste_raus"
down_revision = "0014_phase_richtung"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_table("shopping_list_line")
    op.drop_table("shopping_list")


def downgrade() -> None:
    op.create_table(
        "shopping_list",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("owner_sub", sa.String(128), nullable=False, index=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
        sa.Column("status", sa.String(20)),
    )
    op.create_table(
        "shopping_list_line",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("owner_sub", sa.String(128), nullable=False, index=True),
        sa.Column("shopping_list_id", sa.Integer(), sa.ForeignKey("shopping_list.id"),
                  nullable=False),
        sa.Column("ingredient_id", sa.Integer(), sa.ForeignKey("ingredient.id"),
                  nullable=False),
        sa.Column("needed_amount", sa.Float(), nullable=False),
        sa.Column("unit", sa.String(20)),
        sa.Column("suggested_packs_json", sa.Text()),
        sa.Column("reason_codes_json", sa.Text()),
        sa.Column("gekauft_am", sa.DateTime()),
        sa.Column("gekaufte_menge", sa.Float()),
        sa.Column("lager_stock_entry_id", sa.Integer()),
        sa.Column("bedarf_brutto", sa.Float()),
    )
