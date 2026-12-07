"""app_operation: Abgleich der App fuehrt jede Operation genau einmal aus.

Revision ID: 0018_app_operation
Revises: 0017_fehlende_geraete

Die MealPrep-App (saganta-apps, Entscheid 2026-11-02) arbeitet offline
und reicht Aenderungen spaeter nach. Ein Stapel kann dabei doppelt ankommen;
diese Tabelle haelt fest, welche Kennung schon lief.
"""
from alembic import op
import sqlalchemy as sa

revision = "0018_app_operation"
down_revision = "0017_fehlende_geraete"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "app_operation",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("owner_sub", sa.String(128), nullable=False, index=True),
        sa.Column("art", sa.String(30), nullable=False),
        sa.Column("angewandt_am", sa.DateTime(), server_default=sa.func.now()),
    )


def downgrade() -> None:
    op.drop_table("app_operation")
