"""Saison je Zutat: was ausserhalb nicht eingekauft wird.

Entscheid 2026-11-29: Spargel und Co. gibt es nicht das ganze Jahr.
Ausserhalb der Saison kommt eine Zutat nicht auf die Einkaufsliste. Liegt sie
trotzdem im Lager, wird sie verplant wie jede andere; die Saison zaehlt nur
beim Einkaufen, nie beim Bestand.

In der Tausch-Auswahl sind Gerichte, denen eine Zutat ausser Saison fehlt,
zunaechst ausgeblendet; ueber Schalter und Suche bleibt jedes Gericht
auffindbar, und wer es trotzdem plant, bekommt eine Warnung.

Massgeblich ist der Tag, an dem gegessen wird, nicht der heutige: Spargel fuer
den 2. Mai darf Ende April auf die Liste.

Die Monate stehen im Rezept-Vault (Feld ``saison`` der Zutat-Notiz). Kein Feld
heisst ganzjaehrig.
"""

from __future__ import annotations

from datetime import date

def in_saison(monate: list[int] | None, tag: date) -> bool:
    return not monate or tag.month in monate


def ausser_saison(zutat, tag: date) -> bool:
    """``zutat``: ein ``Ingredient`` (oder alles mit ``saison``)."""
    return zutat is not None and not in_saison(zutat.saison, tag)
