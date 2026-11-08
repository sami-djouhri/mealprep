"""Der Planer setzt Fruehstueck zum Fruehstueck (2026-11-05, vorher slot_c = 1.0)."""

from app.models import Recipe
from app.services.meal_decision import passend_zum_slot, slot_passung


def _r(name, tags):
    r = Recipe(name=name, cook_time_min=10)
    r.tags = tags
    return r


def test_fruehstueck_nur_mit_fruehstueckstag():
    porridge, curry = _r("Porridge", ["fruehstueck"]), _r("Curry", ["mittagessen", "abendessen"])
    assert slot_passung(porridge, "breakfast") == 1.0
    assert slot_passung(curry, "breakfast") == 0.0
    assert passend_zum_slot([porridge, curry], "breakfast") == [porridge]


def test_hauptmahlzeit_ohne_reine_fruehstuecke_aber_mit_ungetaggten():
    porridge, curry, eigen = _r("Porridge", ["fruehstueck"]), _r("Curry", ["abendessen"]), _r("Omas", [])
    shakshouka = _r("Shakshouka", ["fruehstueck", "mittagessen"])
    for slot in ("lunch", "dinner", "packed_lunch"):
        assert passend_zum_slot([porridge, curry, eigen, shakshouka], slot) == [curry, eigen, shakshouka]


def test_ohne_passendes_gilt_wieder_alles():
    curry = _r("Curry", ["abendessen"])
    assert passend_zum_slot([curry], "breakfast") == [curry]
