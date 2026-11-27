import json
from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.config import settings
from app.db import Base

_OWNER = settings.DEFAULT_OWNER_SUB


def _owner_col() -> Mapped[str]:
    return mapped_column(String(128), nullable=False, index=True, server_default=_OWNER)


def _owner_col_nullable() -> Mapped[str | None]:
    return mapped_column(String(128), nullable=True, index=True)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

class JSONEncodedList(String):
    """Stores a Python list as JSON text."""


class JSONEncodedDict(String):
    """Stores a Python dict as JSON text."""


def _json_default(val):
    if val is None:
        return None
    return json.dumps(val, ensure_ascii=False)


def _json_load(val):
    if val is None:
        return None
    if isinstance(val, (dict, list)):
        return val
    return json.loads(val)


# ---------------------------------------------------------------------------
# Ingredient
# ---------------------------------------------------------------------------

class Ingredient(Base):
    __tablename__ = "ingredient"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name_canonical: Mapped[str] = mapped_column(String(200), unique=True, nullable=False)
    category: Mapped[str | None] = mapped_column(String(100))
    default_unit: Mapped[str] = mapped_column(String(20), default="g")

    # JSON text columns
    nutrition_per_100_json: Mapped[str | None] = mapped_column(Text)
    typical_pack_sizes_json: Mapped[str | None] = mapped_column(Text)
    shelf_life_type: Mapped[str] = mapped_column(String(20), default="MHD")
    synonyms_json: Mapped[str | None] = mapped_column(Text)

    # Stillgelegt (Entscheid 2026-10-24: keine Allergien im Haushalt).
    # Die Spalte bleibt, damit kein Schema-Umbau noetig ist; gelesen und
    # geschrieben wird sie nicht mehr. Stand bei der Stilllegung: 0 von 52 gesetzt.
    allergens_json: Mapped[str | None] = mapped_column(Text)

    # Lager integration: maps this ingredient to a product in the Lager service
    lager_product_id: Mapped[int | None] = mapped_column(Integer)

    # Feste Kennung der Notiz im Rezept-Vault (app/services/rezept_vault.py).
    # NULL heisst: nur in der App angelegt, etwa aus einem Lager-Produkt.
    kennung: Mapped[str | None] = mapped_column(String(100), unique=True)

    # convenience
    @property
    def nutrition_per_100(self) -> dict:
        return _json_load(self.nutrition_per_100_json) or {}

    @nutrition_per_100.setter
    def nutrition_per_100(self, val: dict):
        self.nutrition_per_100_json = _json_default(val)

    @property
    def typical_pack_sizes(self) -> list[int]:
        return _json_load(self.typical_pack_sizes_json) or []

    @typical_pack_sizes.setter
    def typical_pack_sizes(self, val: list[int]):
        self.typical_pack_sizes_json = _json_default(val)

    @property
    def synonyms(self) -> list[str]:
        return _json_load(self.synonyms_json) or []

    @synonyms.setter
    def synonyms(self, val: list[str]):
        self.synonyms_json = _json_default(val)


# ---------------------------------------------------------------------------
# Recipe
# ---------------------------------------------------------------------------

class Recipe(Base):
    __tablename__ = "recipe"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_sub: Mapped[str | None] = _owner_col_nullable()
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    portions_default: Mapped[int] = mapped_column(Integer, default=1)
    cook_time_min: Mapped[int] = mapped_column(Integer, default=15)

    tags_json: Mapped[str | None] = mapped_column(Text)
    nutrition_per_portion_json: Mapped[str | None] = mapped_column(Text)
    instructions: Mapped[str | None] = mapped_column(Text)

    # Aus dem Rezept-Vault: Kennung der Notiz, die Techniken und die Geraete,
    # die sie zusammen brauchen. Private Rezepte haben keine Kennung.
    kennung: Mapped[str | None] = mapped_column(String(100), unique=True)
    techniken_json: Mapped[str | None] = mapped_column(Text)
    geraete_json: Mapped[str | None] = mapped_column(Text)
    # Bild aus dem Vault: {"datei", "quelle", "urheber", "lizenz"}, die Datei
    # liegt unter bilder/ im Vault. Ein eigenes Foto steht in RezeptFoto.
    bild_json: Mapped[str | None] = mapped_column(Text)
    # Weitere Namen aus dem Vault (JSON-Liste), die Suche findet das Rezept auch darunter.
    aliases_json: Mapped[str | None] = mapped_column(Text)

    ingredients: Mapped[list["RecipeIngredient"]] = relationship(back_populates="recipe")

    @property
    def tags(self) -> list[str]:
        return _json_load(self.tags_json) or []

    @tags.setter
    def tags(self, val: list[str]):
        self.tags_json = _json_default(val)

    @property
    def techniken(self) -> list[str]:
        return _json_load(self.techniken_json) or []

    @property
    def geraete(self) -> list[str]:
        return _json_load(self.geraete_json) or []

    @property
    def bild(self) -> dict | None:
        return _json_load(self.bild_json) or None

    @property
    def aliases(self) -> list[str]:
        """Weitere Namen desselben Gerichts (Vault-Feld ``aliases``)."""
        return _json_load(self.aliases_json) or []

    @property
    def aus_vault(self) -> bool:
        """Katalogrezept aus dem Rezept-Vault: dort gepflegt, hier nur gelesen."""
        return self.owner_sub is None and self.kennung is not None

    @property
    def nutrition_per_portion(self) -> dict:
        return _json_load(self.nutrition_per_portion_json) or {}

    @nutrition_per_portion.setter
    def nutrition_per_portion(self, val: dict):
        self.nutrition_per_portion_json = _json_default(val)


class RecipeIngredient(Base):
    __tablename__ = "recipe_ingredient"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_sub: Mapped[str | None] = _owner_col_nullable()
    recipe_id: Mapped[int] = mapped_column(ForeignKey("recipe.id"), nullable=False)
    ingredient_id: Mapped[int] = mapped_column(ForeignKey("ingredient.id"), nullable=False)
    amount: Mapped[float] = mapped_column(Float, nullable=False)
    unit: Mapped[str] = mapped_column(String(20), default="g")
    optional_bool: Mapped[bool] = mapped_column(Boolean, default=False)
    substitutes_json: Mapped[str | None] = mapped_column(Text)

    recipe: Mapped["Recipe"] = relationship(back_populates="ingredients")
    ingredient: Mapped["Ingredient"] = relationship()

    @property
    def substitutes(self) -> list[int]:
        return _json_load(self.substitutes_json) or []

    @substitutes.setter
    def substitutes(self, val: list[int]):
        self.substitutes_json = _json_default(val)


# ---------------------------------------------------------------------------
# Goals & Body
# ---------------------------------------------------------------------------

class GoalPhase(Base):
    __tablename__ = "goal_phase"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_sub: Mapped[str] = _owner_col()
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date | None] = mapped_column(Date)
    target_rate_pct_per_week: Mapped[float | None] = mapped_column(Float)
    macro_targets_json: Mapped[str | None] = mapped_column(Text)
    scoring_weights_json: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, default=False)
    #: ``defizit`` | ``aufbau`` | ``halten``. Fuehrt die Zielrichtung
    #: (Entscheid 2026-10-24, Migration 0014). NULL: wie vor der Migration
    #: aus ``target_weight_kg`` gegen ``weight_kg``.
    richtung: Mapped[str | None] = mapped_column(String(20))

    @property
    def macro_targets(self) -> dict:
        return _json_load(self.macro_targets_json) or {}

    @macro_targets.setter
    def macro_targets(self, val: dict):
        self.macro_targets_json = _json_default(val)

    @property
    def scoring_weights(self) -> dict:
        return _json_load(self.scoring_weights_json) or {
            "w_macro": 0.35, "w_mhd": 0.25, "w_eff": 0.15, "w_slot": 0.10, "w_variety": 0.15,
        }

    @scoring_weights.setter
    def scoring_weights(self, val: dict):
        self.scoring_weights_json = _json_default(val)


class BodyMetric(Base):
    __tablename__ = "body_metric"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_sub: Mapped[str] = _owner_col()
    date: Mapped[date] = mapped_column(Date, nullable=False)
    weight_kg: Mapped[float] = mapped_column(Float, nullable=False)
    body_fat_pct: Mapped[float | None] = mapped_column(Float)
    waist_cm: Mapped[float | None] = mapped_column(Float)


# ---------------------------------------------------------------------------
# User Profile (Singleton, id=1)
# ---------------------------------------------------------------------------

class KuechenGeraet(Base):
    """Ein Geraet aus dem Rezept-Vault (``geraete/``), Projektion wie Recipe.

    Global wie der Katalog. ``grundausstattung`` heisst: ist das Geraet fuer
    einen Nutzer neu, gilt es als vorhanden statt als fehlend. ``ersatz`` sind
    Geraete, mit denen ein Rezept trotzdem geht (Messer statt Sparschaeler).
    """
    __tablename__ = "kuechen_geraet"

    name: Mapped[str] = mapped_column(String(100), primary_key=True)
    kennung: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    grundausstattung: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False,
                                                   server_default="0")
    ersatz_json: Mapped[str | None] = mapped_column(Text)
    beschreibung: Mapped[str | None] = mapped_column(Text)

    @property
    def ersatz(self) -> list[str]:
        return _json_load(self.ersatz_json) or []


class UserProfile(Base):
    __tablename__ = "user_profile"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_sub: Mapped[str] = _owner_col()
    height_cm: Mapped[float] = mapped_column(Float, nullable=False, default=175.0)
    weight_kg: Mapped[float] = mapped_column(Float, nullable=False, default=75.0)
    birth_date: Mapped[date | None] = mapped_column(Date)
    sex: Mapped[str] = mapped_column(String(10), nullable=False, default="male")
    body_fat_pct: Mapped[float | None] = mapped_column(Float)
    activity_level: Mapped[str] = mapped_column(String(20), nullable=False, default="moderate")
    waist_cm: Mapped[float | None] = mapped_column(Float)
    # Stillgelegt wie ``Ingredient.allergens_json`` (Entscheid
    # 2026-10-24). Stand bei der Stilllegung: in 0 Profilen gesetzt.
    allergies_json: Mapped[str | None] = mapped_column(Text)
    intolerances_json: Mapped[str | None] = mapped_column(Text)
    target_weight_kg: Mapped[float | None] = mapped_column(Float)
    kcal_target_override: Mapped[int | None] = mapped_column(Integer)
    excluded_ingredient_ids_json: Mapped[str | None] = mapped_column(Text)
    # Stillgelegt seit 2026-11-22 (Migration 0024): die Liste "fehlt mir"
    # liess jedes Geraet, das neue Rezepte mitbrachten, still als vorhanden
    # gelten. Wahr ist jetzt der Bestand unten (app/services/kueche.py).
    fehlende_geraete_json: Mapped[str | None] = mapped_column(Text)
    # Kuechen-Bestand: was da ist, und welche Geraete der Nutzer schon einmal
    # entschieden hat. Ein Katalog-Geraet ausserhalb von ``bekannte`` ist neu
    # und gilt als fehlend, bis er es bestaetigt (Grundausstattung ausgenommen).
    vorhandene_geraete_json: Mapped[str | None] = mapped_column(Text)
    bekannte_geraete_json: Mapped[str | None] = mapped_column(Text)

    @property
    def vorhandene_geraete(self) -> list[str]:
        return _json_load(self.vorhandene_geraete_json) or []

    @vorhandene_geraete.setter
    def vorhandene_geraete(self, val: list[str]):
        self.vorhandene_geraete_json = _json_default(sorted(set(val)))

    @property
    def bekannte_geraete(self) -> list[str]:
        return _json_load(self.bekannte_geraete_json) or []

    @bekannte_geraete.setter
    def bekannte_geraete(self, val: list[str]):
        self.bekannte_geraete_json = _json_default(sorted(set(val)))

    # Haushalt (Owner 2026-11-03: zwei Personen, einer bedient). Wie viele
    # essen mit, und welche Mahlzeit gilt fuer alle (app/services/haushalt.py).
    haushalt_personen: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    # Probierliste (Owner 2026-11-06): so viele „kenn ich nicht"-Gerichte streut
    # der Planer je Woche ein, 0 schaltet es ab.
    probier_pro_woche: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    zu_zweit_json: Mapped[str | None] = mapped_column(Text)

    @property
    def zu_zweit(self) -> dict[str, str]:
        return _json_load(self.zu_zweit_json) or {}

    @zu_zweit.setter
    def zu_zweit(self, val: dict[str, str]):
        self.zu_zweit_json = _json_default(val)

    @property
    def excluded_ingredient_ids(self) -> list[int]:
        return _json_load(self.excluded_ingredient_ids_json) or []

    @excluded_ingredient_ids.setter
    def excluded_ingredient_ids(self, val: list[int]):
        self.excluded_ingredient_ids_json = _json_default(val)


# ---------------------------------------------------------------------------
# Meal Slots
# ---------------------------------------------------------------------------

class MealSlot(Base):
    __tablename__ = "meal_slot"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_sub: Mapped[str] = _owner_col()
    date: Mapped[date] = mapped_column(Date, nullable=False)
    slot_type: Mapped[str] = mapped_column(String(20), nullable=False)
    time_window_start: Mapped[str | None] = mapped_column(String(10))
    time_window_end: Mapped[str | None] = mapped_column(String(10))
    constraints_json: Mapped[str | None] = mapped_column(Text)
    planned_recipe_id: Mapped[int | None] = mapped_column(ForeignKey("recipe.id"))
    status: Mapped[str] = mapped_column(String(20), default="planned")
    pinned: Mapped[bool] = mapped_column(Boolean, default=False)
    feasibility_status: Mapped[str] = mapped_column(String(20), default="unknown")
    missing_ingredients_json: Mapped[str | None] = mapped_column(Text)
    # Fuer wie viele gekocht wird. Lager, Machbarkeit und Einkauf rechnen
    # damit, die Makros nicht (die zaehlen nur die eigene Portion).
    personen: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    # Von Hand gesetzt: eine geaenderte Haushaltsregel laesst sie stehen.
    personen_fest: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="0")

    planned_recipe: Mapped["Recipe | None"] = relationship()

    @property
    def constraints(self) -> dict:
        return _json_load(self.constraints_json) or {}

    @constraints.setter
    def constraints(self, val: dict):
        self.constraints_json = _json_default(val)

    @property
    def missing_ingredients(self) -> list:
        return _json_load(self.missing_ingredients_json) or []

    @missing_ingredients.setter
    def missing_ingredients(self, val: list):
        self.missing_ingredients_json = _json_default(val)


# ---------------------------------------------------------------------------
# Intake
# ---------------------------------------------------------------------------

class IntakeItem(Base):
    __tablename__ = "intake_item"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_sub: Mapped[str] = _owner_col()
    timestamp: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    source_type: Mapped[str] = mapped_column(String(30), default="FOOD")
    source_id: Mapped[int | None] = mapped_column(Integer)
    amount: Mapped[float] = mapped_column(Float, nullable=False)
    unit: Mapped[str] = mapped_column(String(20), default="g")
    nutrients_json: Mapped[str | None] = mapped_column(Text)
    meal_slot_id: Mapped[int | None] = mapped_column(ForeignKey("meal_slot.id"))
    tags_json: Mapped[str | None] = mapped_column(Text)
    label: Mapped[str | None] = mapped_column(String(200))

    @property
    def nutrients(self) -> dict:
        return _json_load(self.nutrients_json) or {}

    @nutrients.setter
    def nutrients(self, val: dict):
        self.nutrients_json = _json_default(val)

    @property
    def tags(self) -> list[str]:
        return _json_load(self.tags_json) or []

    @tags.setter
    def tags(self, val: list[str]):
        self.tags_json = _json_default(val)


# ---------------------------------------------------------------------------
# Shopping
# ---------------------------------------------------------------------------

class ShoppingRule(Base):
    __tablename__ = "shopping_rule"
    __table_args__ = (
        UniqueConstraint("owner_sub", "ingredient_id", name="uq_shopping_rule_owner_ingredient"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_sub: Mapped[str] = _owner_col()
    ingredient_id: Mapped[int] = mapped_column(ForeignKey("ingredient.id"))
    min_stock: Mapped[float] = mapped_column(Float, nullable=False)
    unit: Mapped[str] = mapped_column(String(20), default="g")
    target_stock: Mapped[float | None] = mapped_column(Float)
    priority: Mapped[str] = mapped_column(String(20), default="NORMAL")

    ingredient: Mapped["Ingredient"] = relationship()


class Supplement(Base):
    __tablename__ = "supplement"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_sub: Mapped[str] = _owner_col()
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    dose: Mapped[str] = mapped_column(String(50), nullable=False)
    timing: Mapped[str] = mapped_column(String(20), nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    category: Mapped[str] = mapped_column(String(20), default="daily")
    condition_tag: Mapped[str | None] = mapped_column(String(50))
    nutrition_json: Mapped[str | None] = mapped_column(Text)

    @property
    def nutrition(self) -> dict:
        return _json_load(self.nutrition_json) or {}

    @nutrition.setter
    def nutrition(self, val: dict):
        self.nutrition_json = _json_default(val)


class SupplementLog(Base):
    __tablename__ = "supplement_log"
    __table_args__ = (
        UniqueConstraint("supplement_id", "date", name="uq_supplement_log_day"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_sub: Mapped[str] = _owner_col()
    supplement_id: Mapped[int] = mapped_column(ForeignKey("supplement.id"), nullable=False)
    date: Mapped[date] = mapped_column(Date, nullable=False)
    taken: Mapped[bool] = mapped_column(Boolean, default=True)


# ---------------------------------------------------------------------------
# RecipeHidden: per-Nutzer ausgeblendete (globale) Rezepte ("nicht vorschlagen")
# ---------------------------------------------------------------------------

class RecipeHidden(Base):
    __tablename__ = "recipe_hidden"

    # Composite-PK: ein Ausblende-Eintrag pro (Nutzer, Rezept). owner_sub wird
    # vom Tenant-Scoping gestempelt (STRICT_MODELS in app/tenant.py).
    owner_sub: Mapped[str] = mapped_column(String(128), primary_key=True, server_default=_OWNER)
    recipe_id: Mapped[int] = mapped_column(ForeignKey("recipe.id"), primary_key=True)


class RezeptFoto(Base):
    """Eigenes Foto eines Nutzers zu einem Rezept, geht vor dem Vault-Bild.

    Als WebP in der Zeile, nicht als Datei: so faellt es mit dem Konto
    (``app/konto.py``) und liegt im selben Backup wie der Rest. Verkleinert und
    ohne Metadaten (``app/services/bilder.py``), ein Handyfoto traegt sonst den
    Aufnahmeort mit. Ein Foto je Nutzer und Rezept, ein neues ersetzt das alte.
    """

    __tablename__ = "rezept_foto"

    owner_sub: Mapped[str] = mapped_column(String(128), primary_key=True, server_default=_OWNER)
    recipe_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    daten: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    # Kurzer Fingerabdruck fuer die Bildadresse (?v=), damit ein neues Foto
    # keinen alten Zwischenspeicher trifft.
    stand: Mapped[str] = mapped_column(String(16), nullable=False)
    am: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


# ---------------------------------------------------------------------------
# Abgleich der App
# ---------------------------------------------------------------------------

class AppOperation(Base):
    """Jede Operation aus dem Abgleich der App, einmal ausgefuehrt.

    Ohne diese Tabelle bucht ein "gegessen" zweimal im Lager ab, sobald die
    App nach einem Abbruch denselben Stapel noch einmal schickt. Muster wie
    ``einkaufsliste/app/models.py`` (Operation).
    """

    __tablename__ = "app_operation"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner_sub: Mapped[str] = _owner_col()
    art: Mapped[str] = mapped_column(String(30), nullable=False)
    angewandt_am: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


# ---------------------------------------------------------------------------
# Vorlieben: Duell und Rueckmeldung nach dem Essen
# ---------------------------------------------------------------------------

class VorliebeUrteil(Base):
    """Ein Urteil ueber ein Rezept oder eine Zutat, je Mandant.

    Entscheid 2026-11-03: Duell wie in medien (Rezepte UND Zutaten) und
    nach dem Essen "oefter/passt/seltener". Gespeichert wird nur das Protokoll;
    die Wertung rechnet ``app/services/vorliebe.py`` daraus jedes Mal neu, damit
    ein Rueckgaengig und das Verblassen alter Urteile ohne Nachfuehren stimmen.

    ``a_id``/``b_id`` tragen bewusst keinen Fremdschluessel: ein geloeschtes
    eigenes Rezept soll an seinen alten Urteilen nicht scheitern, die Rechnung
    laesst unbekannte Kennungen einfach aus.
    """

    __tablename__ = "vorliebe_urteil"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    owner_sub: Mapped[str] = _owner_col()
    ziel: Mapped[str] = mapped_column(String(10), nullable=False)  # rezept | zutat
    art: Mapped[str] = mapped_column(String(20), nullable=False)
    a_id: Mapped[int] = mapped_column(Integer, nullable=False)
    b_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    slot_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    # Kennung der App-Operation: so nimmt die App ein Urteil auch offline
    # zurueck, ohne die Zeilennummer des Dienstes zu kennen.
    kennung: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    am: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
