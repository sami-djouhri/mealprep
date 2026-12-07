"""Fuer wie viele Personen eine Mahlzeit gekocht wird.

Owner 2026-11-03: zwei Personen im Haushalt, die andere nutzt Saganta nicht,
der Owner fuehrt alles allein. Gegessen wird fast alles zu zweit, mittags an
Arbeitstagen allein. Daraus eine Regel je Mahlzeit im Profil:

* ``immer``          fuer den ganzen Haushalt
* ``ohne_mitnahme``  fuer den ganzen Haushalt, ausser an Tagen mit Mitnahme
                     (das ist der Arbeitstag, wie ihn der Kalender schon kennt:
                     ``KalenderAdapter.needs_packed_lunch``, Freitag kurz)
* ``nie``            nur fuer mich

Die Zahl steht am Slot (``MealSlot.personen``). Gesetzt wird sie beim Anlegen
und neu, wenn sich die Regel aendert; von Hand gesetzt (``personen_fest``)
bleibt sie stehen. Lager, Machbarkeit und Einkauf rechnen mit ihr, die Makros
nicht: aufgenommen wird immer die eigene eine Portion.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import MealSlot, UserProfile

REGELN = ("immer", "ohne_mitnahme", "nie")
MAHLZEITEN = ("breakfast", "packed_lunch", "lunch", "dinner", "snack")
# Was gilt, solange fuer eine Mahlzeit nichts eingetragen ist. Mitnahme und
# Snack sind persoenlich, der Rest wird gemeinsam gegessen.
VORGABE = {"breakfast": "immer", "packed_lunch": "nie", "lunch": "ohne_mitnahme",
           "dinner": "immer", "snack": "nie"}
HOECHSTENS = 8


def regel(profil: UserProfile | None, slot_type: str) -> str:
    if profil is None:
        return "nie"
    r = profil.zu_zweit.get(slot_type) or VORGABE.get(slot_type, "nie")
    return r if r in REGELN else "nie"


def personen(profil: UserProfile | None, slot_type: str, mitnahme_tag: bool) -> int:
    """Die Zahl nach der Regel. Ohne Haushalt (1 Person) immer 1."""
    haushalt = max(1, min(HOECHSTENS, (profil.haushalt_personen if profil else 1) or 1))
    if haushalt == 1:
        return 1
    r = regel(profil, slot_type)
    if r == "immer" or (r == "ohne_mitnahme" and not mitnahme_tag):
        return haushalt
    return 1


def faktor(slot: MealSlot | None) -> int:
    """Womit Zutatenmengen eines Slots mal genommen werden."""
    return max(1, (slot.personen if slot is not None else 1) or 1)


def anwenden(db: Session, slots: list[MealSlot], profil: UserProfile | None = None) -> int:
    """Setzt die Zahl an den Slots eines oder mehrerer Tage nach der Regel.

    Gegessene und von Hand gesetzte bleiben, wie sie sind. Ob ein Tag ein
    Mitnahme-Tag ist, liest sich an seinen eigenen Slots ab: so braucht es
    keinen weiteren Abruf beim Kalender. Liefert die Zahl der Aenderungen.
    """
    if profil is None:
        profil = db.execute(select(UserProfile)).scalars().first()
    mitnahme = {s.date for s in slots if s.slot_type == "packed_lunch"}
    geaendert = 0
    for s in slots:
        if s.status == "eaten" or s.personen_fest:
            continue
        neu = personen(profil, s.slot_type, s.date in mitnahme)
        if s.personen != neu:
            s.personen = neu
            geaendert += 1
    return geaendert


def ab_heute_anwenden(db: Session, heute: date) -> int:
    """Nach einer geaenderten Regel: alle kommenden Slots neu einstellen."""
    slots = list(db.execute(select(MealSlot).where(MealSlot.date >= heute)).scalars())
    return anwenden(db, slots)


def setzen(slot: MealSlot, anzahl: int) -> None:
    """Von Hand: diese Mahlzeit fuer ``anzahl`` Personen, fest."""
    slot.personen = max(1, min(HOECHSTENS, int(anzahl)))
    slot.personen_fest = True
