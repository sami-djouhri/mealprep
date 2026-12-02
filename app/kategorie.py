"""Farbe einer Kategorie (Zutatengruppe), seit 2026-11-28.

Wortgleich mit `kategorie()` in saganta/packages/ui/src/kategorie.ts und der
Kopie im Lager: dieselbe Rechnung (h*31+z, 32 Bit, Kleinschreibung), damit
eine Gruppe in MealPrep denselben Ton hat wie gleichnamige Kategorien in den
anderen Apps. Die Toene kommen als ``--saganta-kat-1..8`` aus nachtstudie.css.
"""

from __future__ import annotations

from markupsafe import Markup

ANZAHL = 8


def kategorie(name: str | None) -> int:
    h = 0
    for z in (name or "").strip().lower():
        h = (h * 31 + ord(z)) & 0xFFFFFFFF
    return h % ANZAHL + 1


def kategorie_stil(name: str | None) -> Markup:
    """Inline-Stil fuer eine Pille: Text im Ton, Flaeche und Rand mit Alpha."""
    k = kategorie(name)
    return Markup(
        f"color: rgb(var(--saganta-kat-{k}-rgb)); "
        f"background: rgb(var(--saganta-kat-{k}-rgb) / 0.14); "
        f"border-color: rgb(var(--saganta-kat-{k}-rgb) / 0.4)"
    )


def einrichten(templates) -> None:
    """Macht die Helfer in einer Jinja2Templates-Instanz verfuegbar."""
    templates.env.globals["kategorie_stil"] = kategorie_stil
