"""Rezeptbilder und statische Dateien zaehlen nicht gegen die Anfragebremse."""

from app import main


def test_bilder_und_statisches_sind_frei():
    for pfad in ("/static/styles.css", "/recipes/12/bild"):
        assert main.RATE_FREI.match(pfad)
    for pfad in ("/recipes/12", "/recipes/12/foto", "/api/vorliebe/paare", "/recipes/12/bild/x"):
        assert not main.RATE_FREI.match(pfad)
