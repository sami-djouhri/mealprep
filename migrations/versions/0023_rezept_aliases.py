"""Weitere Namen eines Katalogrezepts (Vault-Feld aliases).

Revision ID: 0023_rezept_aliases
Revises: 0022_probier_pro_woche

Owner 2026-11-08: ein Gericht kann mehrere Namen haben. Doppelte Rezepte
werden im Vault zu einem zusammengeführt, der andere Name bleibt als Alias,
und die Suche findet das Rezept unter beiden.
"""
from alembic import op
import sqlalchemy as sa

revision = "0023_rezept_aliases"
down_revision = "0022_probier_pro_woche"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("recipe") as b:
        b.add_column(sa.Column("aliases_json", sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("recipe") as b:
        b.drop_column("aliases_json")
