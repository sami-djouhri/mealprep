"""Rezept-Vault: Kennung, Techniken und Geraete fuer Katalogrezepte und Zutaten.

Revision ID: 0016_rezept_vault
Revises: 0015_einkaufsliste_raus

Entscheid 2026-11-02: der gemeinsame Rezeptkatalog lebt als Markdown im
Rezept-Vault (docker/wissen-rezepte), MealPrep liest ihn ein. Zugeordnet wird
ueber eine feste Kennung, nicht ueber den Namen, damit ein Umbenennen (etwa
"Haehnchen" zu "Hähnchen") keine Rezept-ID und damit keinen Plan bricht.

Die Kennung wird hier einmalig aus dem heutigen Namen befuellt, mit derselben
Umschrift, mit der der Vault erzeugt wurde. Private Rezepte bleiben ohne.
"""
import re

from alembic import op
import sqlalchemy as sa

revision = "0016_rezept_vault"
down_revision = "0015_einkaufsliste_raus"
branch_labels = None
depends_on = None


def _kennung(name: str) -> str:
    # Eingefroren: darf sich nicht mit dem Dienstcode mitaendern.
    s = name.lower()
    for alt, neu in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        s = s.replace(alt, neu)
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


def upgrade() -> None:
    with op.batch_alter_table("ingredient") as b:
        b.add_column(sa.Column("kennung", sa.String(100), nullable=True))
        b.create_unique_constraint("uq_ingredient_kennung", ["kennung"])
    with op.batch_alter_table("recipe") as b:
        b.add_column(sa.Column("kennung", sa.String(100), nullable=True))
        b.add_column(sa.Column("techniken_json", sa.Text(), nullable=True))
        b.add_column(sa.Column("geraete_json", sa.Text(), nullable=True))
        b.create_unique_constraint("uq_recipe_kennung", ["kennung"])

    bind = op.get_bind()
    for tabelle, spalte, bedingung in (
        ("ingredient", "name_canonical", ""),
        ("recipe", "name", " WHERE owner_sub IS NULL"),
    ):
        vergeben: set[str] = set()
        for rid, name in bind.execute(
            sa.text(f"SELECT id, {spalte} FROM {tabelle}{bedingung} ORDER BY id")
        ):
            k = _kennung(name or "")
            if not k or k in vergeben:
                continue  # bleibt NULL, der Abgleich meldet es
            vergeben.add(k)
            bind.execute(
                sa.text(f"UPDATE {tabelle} SET kennung = :k WHERE id = :i"),
                {"k": k, "i": rid},
            )


def downgrade() -> None:
    with op.batch_alter_table("recipe") as b:
        b.drop_constraint("uq_recipe_kennung", type_="unique")
        b.drop_column("geraete_json")
        b.drop_column("techniken_json")
        b.drop_column("kennung")
    with op.batch_alter_table("ingredient") as b:
        b.drop_constraint("uq_ingredient_kennung", type_="unique")
        b.drop_column("kennung")
