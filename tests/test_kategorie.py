"""Dieselben Festwerte wie kategorie.test.ts in saganta/packages/ui."""

from app.kategorie import kategorie, kategorie_stil


def test_rechnet_wie_die_suite():
    assert kategorie("Familie") == 2
    assert kategorie("Arbeit") == 8
    assert kategorie("Küche") == 8
    assert kategorie("  familie ") == 2
    assert kategorie(None) == 1


def test_stil_nutzt_die_hausvariable():
    assert "--saganta-kat-2-rgb" in kategorie_stil("Familie")
