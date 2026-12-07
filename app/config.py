from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    DATABASE_URL: str = "sqlite:///./app.db"

    DEFAULT_OWNER_SUB: str = ""

    # Native Apps: HS256-Backend-JWT (aud=mealprep-api) vom saganta-auth-service.
    # Muss == SAGANTA_BACKEND_SECRET des auth-service sein (Wert NUR in der .env des Wirts).
    # Leer => Bearer-Auth deaktiviert (nur Header/Default-Pfad, bisheriges Verhalten).
    SAGANTA_BACKEND_SECRET: str = ""

    # Lager integration
    LAGER_BASE_URL: str = ""
    EINKAUFSLISTE_URL: str = "https://einkaufsliste.home.arpa"
    LAGER_TIMEOUT_SEC: int = 5

    # Decision engine defaults
    DEFAULT_MAX_COOK_TIME_MIN: int = 30
    EXPIRY_THRESHOLD_DAYS: int = 7

    # Stock forecast
    MIN_DAYS_FOOD: int = 3

    TAGESZIEL_ANTEIL: float = 0.9
    MAX_SNACKS_PER_DAY: int = 2

    # Shopping: min stock runway after planned meals
    MIN_STOCK_RUNWAY_DAYS: int = 3

    # Kalender integration
    KALENDER_BASE_URL: str = ""
    KALENDER_FEED_TOKEN: str = ""
    KALENDER_TIMEOUT_SEC: int = 5
    PLAN_HORIZON_DAYS: int = 7
    ABSTIMM_MARGE: float = 0.1
    # Auffuellen mit Einkauf (E5): Abzug vom Gesamtwert je Anteil fehlender
    # Zutaten. Was der Vorrat zum Teil deckt, gewinnt.
    EINKAUF_STRAFE: float = 0.5
    # Angepinnte Gerichte nach den sieben Tagen: so weit voraus kommen ihre
    # Zutaten als „für später“ auf die Liste (E7).
    SPAETER_TAGE: int = 30
    # Einmal taeglich selbst planen (app/services/tagestakt.py). Aus nur fuer
    # Probelaeufe; im Betrieb plant sonst niemand, wenn die App zu bleibt.
    TAGESTAKT: bool = True

    # Rezept-Vault (app/services/rezept_vault.py): read-only eingehaengt aus
    # docker/wissen-rezepte/bestand. Fehlt der Ordner, bleibt der Katalog, wie er ist.
    REZEPT_VAULT_PFAD: str = "/app/rezepte"
    REZEPT_VAULT_ABSTAND_SEK: int = 300
    REZEPT_VAULT_MAX_ENTFERNEN: int = 3

    # Fitness integration
    FITNESS_BASE_URL: str = "http://fitness:8000"
    FITNESS_TIMEOUT_SEC: int = 5

    # Tagesbezogener Bedarf: Anteil, der vom Ruhetag auf den Trainingstag
    # wandert. NICHT ein Aufschlag obendrauf - der Aktivitaetsfaktor im TDEE
    # enthaelt das Training bereits, und ein Aufschlag wuerde es doppelt
    # zaehlen. Verschoben wird so, dass die Wochensumme gleich bleibt.
    # 0 schaltet die Tagesunterscheidung ab.
    TRAININGSTAG_ANTEIL: float = 0.10

    # Echtheitsnachweis fuer den X-Saganta-Sub-Header (app/tenant_auth.py).
    # Eigenes Geheimnis je Dienst. Leer => bisheriges Verhalten, Header gilt
    # ungeprueft. TENANT_HEADER_ENFORCE: 0 = beobachten, 1 = 401 erzwingen.
    # Erst scharf schalten, wenn die Protokolle ueber Tage still bleiben.
    MEALPREP_TENANT_SECRET: str = ""
    # Geheimnis DES LAGERS, um ausgehende Aufrufe dorthin zu signieren
    # (app/services/lager_adapter.py). Nicht das eigene: signiert wird
    # immer fuer den Empfaenger. Leer => wie bisher, ohne Signatur.
    LAGER_TENANT_SECRET: str = ""
    # Dasselbe fuer ausgehende Aufrufe nach fitness
    # (app/services/fitness_adapter.py).
    FITNESS_TENANT_SECRET: str = ""
    TENANT_HEADER_ENFORCE: int = 0

    model_config = {"env_file": ".env", "env_file_encoding": "utf-8", "extra": "ignore"}


settings = Settings()
