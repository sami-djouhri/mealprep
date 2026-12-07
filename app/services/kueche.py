"""Welche Kuechengeraete jemand hat, und welche Rezepte damit gehen.

Bis 2026-11-22 merkte sich das Profil nur, was fehlt. Jedes Geraet, das eine
neue Rezeptrunde mitbrachte, galt damit still als vorhanden, und der Planer
schlug Gerichte vor, fuer die das Geraet nie da war. Jetzt gilt:

``vorhanden``
    Was der Nutzer angehakt hat.
``bekannt``
    Jedes Geraet, ueber das er schon einmal entschieden hat. Waechst nur.
neu
    Ein Katalog-Geraet ausserhalb von ``bekannt``. Gilt als fehlend, bis der
    Nutzer es bestaetigt (Entscheid 2026-11-22), ausser es steht im
    Vault als ``grundausstattung``: Herd, Topf und Messer fragt niemand ab.

Ersatz: steht ein Ersatz im Bestand (Messer statt Sparschaeler), geht das
Rezept. Die Liste im Vault ist bewusst knapp, nur was beim Kochen wirklich
dasselbe leistet.

Woher der Katalog kommt: die Tabelle ``kuechen_geraet`` (Projektion der
Vault-Notizen ``geraete/``) plus jedes Geraet, das ein Rezept nennt. Das
Zweite deckt den Zustand vor dem ersten Abgleich und eigene Rezepte ab.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import KuechenGeraet, Recipe, UserProfile


@dataclass(frozen=True)
class GeraetInfo:
    name: str
    grundausstattung: bool = False
    ersatz: tuple[str, ...] = ()
    beschreibung: str = ""


@dataclass
class Kueche:
    katalog: dict[str, GeraetInfo]
    vorhanden: frozenset[str]
    bekannt: frozenset[str]
    #: Wie viele Rezepte ein Geraet brauchen (Anzeige, Sortierung).
    bedarf: dict[str, int] = field(default_factory=dict)

    @property
    def neu(self) -> list[str]:
        return sorted(g for g in self.katalog if g not in self.bekannt
                      and not self.katalog[g].grundausstattung)

    @property
    def fehlend(self) -> list[str]:
        """Katalog-Geraete, die nicht da sind (ohne Blick auf Ersatz)."""
        return sorted(g for g in self.katalog if g not in self.vorhanden)

    def ersatz_fuer(self, geraet: str) -> str | None:
        info = self.katalog.get(geraet)
        if info is None:
            return None
        return next((e for e in info.ersatz if e in self.vorhanden), None)

    def luecken(self, geraete: list[str]) -> list[str]:
        """Was einem Rezept fehlt, nachdem Ersatz gilt."""
        return [g for g in geraete if g not in self.vorhanden and self.ersatz_fuer(g) is None]

    def ersetzt(self, geraete: list[str]) -> dict[str, str]:
        """Geraet -> Ersatz, fuer den Hinweis "mit Messer statt Sparschäler"."""
        aus: dict[str, str] = {}
        for g in geraete:
            if g not in self.vorhanden:
                e = self.ersatz_fuer(g)
                if e is not None:
                    aus[g] = e
        return aus

    def machbar(self, geraete: list[str]) -> bool:
        return not self.luecken(geraete)

    def gewinn(self, rezepte_geraete: list[list[str]]) -> dict[str, int]:
        """Je fehlendem Geraet: wie viele Rezepte genau dieses eine Geraet freischaltet."""
        aus: dict[str, int] = {}
        for geraete in rezepte_geraete:
            l = self.luecken(geraete)
            if len(set(l)) == 1:
                aus[l[0]] = aus.get(l[0], 0) + 1
        return aus


def _wirksam(p: UserProfile | None, katalog: dict[str, GeraetInfo]) -> tuple[frozenset[str], frozenset[str]]:
    if p is None:
        bekannt: set[str] = set()
        vorhanden: set[str] = set()
    else:
        bekannt = set(p.bekannte_geraete)
        vorhanden = set(p.vorhandene_geraete)
    # Grundausstattung, die der Nutzer noch nie gesehen hat, ist da.
    vorhanden |= {g for g, i in katalog.items() if i.grundausstattung and g not in bekannt}
    return frozenset(vorhanden), frozenset(bekannt)


def katalog(db: Session) -> tuple[dict[str, GeraetInfo], dict[str, int]]:
    info = {
        g.name: GeraetInfo(g.name, bool(g.grundausstattung), tuple(g.ersatz), g.beschreibung or "")
        for g in db.execute(select(KuechenGeraet)).scalars()
    }
    bedarf: dict[str, int] = {}
    for (roh,) in db.execute(select(Recipe.geraete_json).where(Recipe.geraete_json.is_not(None))):
        for g in json.loads(roh) or []:
            bedarf[g] = bedarf.get(g, 0) + 1
            info.setdefault(g, GeraetInfo(g))
    return info, bedarf


def stand(db: Session, p: UserProfile | None = None) -> Kueche:
    if p is None:
        p = db.execute(select(UserProfile).order_by(UserProfile.id)).scalars().first()
    info, bedarf = katalog(db)
    vorhanden, bekannt = _wirksam(p, info)
    return Kueche(katalog=info, vorhanden=vorhanden, bekannt=bekannt, bedarf=bedarf)


def setzen(db: Session, p: UserProfile, vorhanden: list[str],
           entschieden: list[str] | None = None) -> None:
    """Bestand speichern. ``entschieden`` kommt zu ``bekannt`` dazu, nie weg.

    Ohne ``entschieden`` gilt der ganze heutige Katalog als entschieden: wer
    die volle Liste abschickt, hat jedes Geraet darauf gesehen.
    """
    if entschieden is None:
        entschieden = list(katalog(db)[0])
    p.vorhandene_geraete = [g for g in vorhanden if g]
    p.bekannte_geraete = set(p.bekannte_geraete) | {g for g in entschieden if g} | set(p.vorhandene_geraete)
    db.flush()


def setzen_aus_fehlliste(db: Session, p: UserProfile, fehlend: list[str]) -> None:
    """Alter Weg (App bis 2026-11-22, JSON-Profil): die Liste "fehlt mir".

    Gemeint war immer der ganze angezeigte Katalog; was nicht fehlt, ist da.
    """
    alle = list(katalog(db)[0])
    weg = set(fehlend)
    setzen(db, p, [g for g in alle if g not in weg], alle + list(weg))
