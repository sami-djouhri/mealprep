"""vorliebe_urteil: Protokoll aus Essens-Duell und Rueckmeldung nach dem Essen.

Revision ID: 0019_vorliebe_urteil
Revises: 0018_app_operation

Entscheid 2026-11-03: die Vorliebe steuert die Planung spuerbar mit,
die Makros fuehren. Gespeichert wird nur das Protokoll, die Wertung rechnet
``app/services/vorliebe.py`` daraus.
"""
from alembic import op
import sqlalchemy as sa

revision = "0019_vorliebe_urteil"
down_revision = "0018_app_operation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "vorliebe_urteil",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("owner_sub", sa.String(128), nullable=False, index=True),
        sa.Column("ziel", sa.String(10), nullable=False),
        sa.Column("art", sa.String(20), nullable=False),
        sa.Column("a_id", sa.Integer(), nullable=False),
        sa.Column("b_id", sa.Integer(), nullable=True),
        sa.Column("slot_id", sa.Integer(), nullable=True, index=True),
        sa.Column("kennung", sa.String(64), nullable=True, index=True),
        sa.Column("am", sa.DateTime(), server_default=sa.func.now()),
    )


def downgrade() -> None:
    op.drop_table("vorliebe_urteil")
