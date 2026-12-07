"""user_profile: Kuechengeraete, die fehlen (Kuechen-Filter).

Revision ID: 0017_fehlende_geraete
Revises: 0016_rezept_vault

Wunsch 2026-11-02: Rezepte sollen wegfallen, wenn ein Geraet fehlt.
Gespeichert wird, was FEHLT, nicht was da ist: leer heisst "alles da", und so
aendert sich fuer niemanden etwas, der die Liste nie anfasst. Die Namen sind
die der Geraete-Notizen im Rezept-Vault.
"""
from alembic import op
import sqlalchemy as sa

revision = "0017_fehlende_geraete"
down_revision = "0016_rezept_vault"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("user_profile") as b:
        b.add_column(sa.Column("fehlende_geraete_json", sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("user_profile") as b:
        b.drop_column("fehlende_geraete_json")
