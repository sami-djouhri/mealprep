"""Kuechen-Bestand statt Fehlliste, Geraete aus dem Rezept-Vault als Tabelle.

Revision ID: 0024_kuechen_bestand
Revises: 0023_rezept_aliases

Owner 2026-11-22: die Geraeteauswahl soll sich anpassen, wenn Geraete dazu
kommen oder wegfallen. Die alte Liste "fehlt mir" liess jedes Geraet, das
neue Rezepte mitbrachten, still als vorhanden gelten. Jetzt merkt sich das
Profil, was da ist und was schon entschieden wurde; neue Geraete gelten als
fehlend, bis der Nutzer sie bestaetigt.

Der heutige Stand bleibt genau erhalten: bekannt sind alle Geraete, die
ein Rezept braucht, plus die als fehlend gemerkten; vorhanden ist bekannt
ohne die fehlenden. Nach der Migration ist also nichts "neu".
"""
import json

from alembic import op
import sqlalchemy as sa

revision = "0024_kuechen_bestand"
down_revision = "0023_rezept_aliases"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "kuechen_geraet",
        sa.Column("name", sa.String(100), primary_key=True),
        sa.Column("kennung", sa.String(100), nullable=False, unique=True),
        sa.Column("grundausstattung", sa.Boolean(), nullable=False, server_default="0"),
        sa.Column("ersatz_json", sa.Text(), nullable=True),
        sa.Column("beschreibung", sa.Text(), nullable=True),
    )
    with op.batch_alter_table("user_profile") as b:
        b.add_column(sa.Column("vorhandene_geraete_json", sa.Text(), nullable=True))
        b.add_column(sa.Column("bekannte_geraete_json", sa.Text(), nullable=True))

    conn = op.get_bind()
    im_katalog: set[str] = set()
    for (roh,) in conn.execute(sa.text("SELECT geraete_json FROM recipe WHERE geraete_json IS NOT NULL")):
        im_katalog.update(json.loads(roh) or [])
    for pid, roh in conn.execute(sa.text("SELECT id, fehlende_geraete_json FROM user_profile")).fetchall():
        fehlend = set(json.loads(roh) or []) if roh else set()
        bekannt = im_katalog | fehlend
        conn.execute(
            sa.text("UPDATE user_profile SET vorhandene_geraete_json = :v, "
                    "bekannte_geraete_json = :b WHERE id = :id"),
            {"v": json.dumps(sorted(bekannt - fehlend), ensure_ascii=False),
             "b": json.dumps(sorted(bekannt), ensure_ascii=False), "id": pid},
        )


def downgrade() -> None:
    with op.batch_alter_table("user_profile") as b:
        b.drop_column("bekannte_geraete_json")
        b.drop_column("vorhandene_geraete_json")
    op.drop_table("kuechen_geraet")
