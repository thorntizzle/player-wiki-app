from __future__ import annotations

import json
import copy
import re
from collections import Counter
from dataclasses import dataclass
from html import escape
from pathlib import Path
from typing import Any

from .repository import normalize_lookup, slugify
from .systems_service import DND_5E_SOURCE_CATALOG, SystemsService
from .systems_store import SystemsReplacementOwnershipError, SystemsStore
from .systems_metadata_repair import add_dnd5e_item_spellcasting_metadata
from .system_policy import (
    DND_5E_SYSTEM_CODE, resolve_systems_library_slug, systems_library_matches_ruleset,
)
from .systems_feature_values import (
    FIELD as FEATURE_VALUES_FIELD, TABLE_FIELD as FEATURE_VALUE_TABLE_FIELD,
    SOURCE_TABLE_FIELD as FEATURE_VALUE_SOURCE_TABLE_FIELD,
    import_class_values, import_feature_values,
)

INLINE_TAG_PATTERN = re.compile(r"\{@([^{}]+)\}")
MAGIC_VARIANT_PLACEHOLDER_PATTERN = re.compile(r"\{=([^{}]+)\}")

SPELL_SCHOOL_LABELS = {
    "A": "Abjuration",
    "C": "Conjuration",
    "D": "Divination",
    "E": "Enchantment",
    "V": "Evocation",
    "I": "Illusion",
    "N": "Necromancy",
    "T": "Transmutation",
}

DAMAGE_TYPE_LABELS = {
    "B": "bludgeoning",
    "P": "piercing",
    "S": "slashing",
}

WEAPON_PROPERTY_LABELS = {
    "A": "Ammunition",
    "F": "Finesse",
    "H": "Heavy",
    "L": "Light",
    "LD": "Loading",
    "R": "Reach",
    "S": "Special",
    "T": "Thrown",
    "2H": "Two-Handed",
    "V": "Versatile",
}

SIZE_LABELS = {
    "T": "Tiny",
    "S": "Small",
    "M": "Medium",
    "L": "Large",
    "H": "Huge",
    "G": "Gargantuan",
}

ABILITY_LABELS = {
    "str": "STR",
    "dex": "DEX",
    "con": "CON",
    "int": "INT",
    "wis": "WIS",
    "cha": "CHA",
}

ABILITY_NAME_LABELS = {
    "str": "Strength",
    "dex": "Dexterity",
    "con": "Constitution",
    "int": "Intelligence",
    "wis": "Wisdom",
    "cha": "Charisma",
}

ATTACK_TAG_LABELS = {
    "mw": "Melee Weapon Attack:",
    "rw": "Ranged Weapon Attack:",
    "mw,rw": "Melee or Ranged Weapon Attack:",
    "ms": "Melee Spell Attack:",
    "rs": "Ranged Spell Attack:",
    "ms,rs": "Melee or Ranged Spell Attack:",
}

ALIGNMENT_LABELS = {
    "L": "Lawful",
    "N": "Neutral",
    "C": "Chaotic",
    "G": "Good",
    "E": "Evil",
    "U": "Unaligned",
    "A": "Any Alignment",
}

SUBRACE_STANDALONE_TITLES = {
    ("drow", "elf"): "Drow",
    ("duergar", "dwarf"): "Duergar",
    ("eladrin", "elf"): "Eladrin",
    ("githyanki", "gith"): "Githyanki",
    ("githzerai", "gith"): "Githzerai",
    ("shadarkai", "elf"): "Shadar-kai",
}

SUBRACE_PREFIX_RACE_NAMES = {
    "aasimar",
    "dragonborn",
    "dwarf",
    "elf",
    "gnome",
    "halfling",
    "human",
    "tiefling",
}

PLAYER_SAFE_SOURCE_IDS = {"PHB", "SCAG", "XGE", "TCE", "EGW"}
PLAYER_SAFE_ENTRY_TYPES = {
    "action",
    "background",
    "class",
    "classfeature",
    "condition",
    "feat",
    "item",
    "optionalfeature",
    "race",
    "sense",
    "skill",
    "spell",
    "status",
    "subclass",
    "subclassfeature",
    "variantrule",
}
SUPPORTED_ENTRY_TYPES = (
    "action",
    "background",
    "book",
    "class",
    "classfeature",
    "condition",
    "disease",
    "feat",
    "item",
    "monster",
    "optionalfeature",
    "race",
    "sense",
    "skill",
    "spell",
    "status",
    "subclass",
    "subclassfeature",
    "variantrule",
)

BOOK_INDEX_RELATIVE_PATH = "data/books.json"
BOOK_SOURCE_RELATIVE_PATH_TEMPLATE = "data/book/book-{source_slug}.json"
RACE_FLUFF_RELATIVE_PATH = "data/fluff-races.json"
BOOK_SECTION_OUTLINE_MAX_DEPTH = 2
BookImportTarget = str | tuple[str, ...]
BOOK_CHAPTER_IMPORT_TARGETS_BY_SOURCE = {
    "PHB": (
        "Introduction",
        "Step-by-Step Characters",
        "Equipment",
        "Customization Options",
        "Using Ability Scores",
        "Adventuring",
        "Combat",
        "Spellcasting",
        "Conditions",
    ),
    "DMG": (
        "Creating a Multiverse",
        ("Adventure Environments", "Traps"),
        ("Between Adventures", "Downtime Activities"),
        "Treasure",
        "Running the Game",
        "Dungeon Master's Workshop",
    ),
    "MM": (
        ("Introduction", "Statistics"),
        ("Introduction", "Legendary Creatures"),
        ("Introduction", "Shadow Dragon Template"),
        ("Introduction", "Half-Dragon Template"),
        ("Introduction", "Spore Servant Template"),
        ("Appendix B: Nonplayer Characters", "Customizing NPCs"),
    ),
    "VGM": (
        ("Monster Lore", "Beholders: Bad Dreams Come True"),
        ("Monster Lore", "Giants: World Shakers"),
        ("Monster Lore", "Gnolls: The Insatiable Hunger"),
        ("Monster Lore", "Goblinoids: The Conquering Host"),
        ("Monster Lore", "Hags: Dark Sisterhood"),
        ("Monster Lore", "Kobolds: Little Dragons"),
        ("Monster Lore", "Mind Flayers: Scourge of Worlds"),
        ("Monster Lore", "Orcs: The Godsworn"),
        ("Monster Lore", "Yuan-ti: Snake People"),
        ("Character Races", "Height and Weight"),
    ),
    # Keep the first SCAG slice focused on player-option wrappers; the heavier
    # setting chapters stay out until a later pass needs them for source
    # navigation.
    "SCAG": (
        ("Races of the Realms", "Dwarves"),
        ("Races of the Realms", "Elves"),
        ("Races of the Realms", "Halflings"),
        ("Races of the Realms", "Humans"),
        ("Races of the Realms", "Dragonborn"),
        ("Races of the Realms", "Gnomes"),
        ("Races of the Realms", "Half-Elves"),
        ("Races of the Realms", "Half-Orcs"),
        ("Races of the Realms", "Tieflings"),
        ("Classes", "Barbarians"),
        ("Classes", "Primal Paths"),
        ("Classes", "Bards"),
        ("Classes", "The Harpers"),
        ("Classes", "Bardic Colleges"),
        ("Classes", "Musical Instruments"),
        ("Classes", "Clerics"),
        ("Classes", "Divine Domain"),
        ("Classes", "Druids"),
        ("Classes", "Druid Circles"),
        ("Classes", "Fighters"),
        ("Classes", "Martial Archetype"),
        ("Classes", "Monks"),
        ("Classes", "Monastic Orders"),
        ("Classes", "Monastic Traditions"),
        ("Classes", "Paladins"),
        ("Classes", "Paladin Orders"),
        ("Classes", "Sacred Oath"),
        ("Classes", "Rangers"),
        ("Classes", "Rogues"),
        ("Classes", "Roguish Archetypes"),
        ("Classes", "Sorcerers"),
        ("Classes", "Sorcerous Origin"),
        ("Classes", "Warlocks"),
        ("Classes", "Otherworldly Patron"),
        ("Classes", "Wizards"),
        ("Classes", "Wizardly Groups"),
        ("Classes", "Arcane Tradition"),
        ("Classes", "Cantrips for Sorcerers, Warlocks, and Wizards"),
        "Backgrounds",
    ),
    # Keep the XGE slice reference-first. Standalone atomic wrappers remain,
    # while the broader Tool Proficiencies, Spellcasting, Encounter Building,
    # Random Encounters, Traps Revisited, Downtime Revisited, Awarding Magic
    # Items, and Shared Campaigns sections now ship as their own source-backed
    # pages.
    "XGE": (
        ("Dungeon Master's Tools", "Simultaneous Effects"),
        ("Dungeon Master's Tools", "Falling"),
        ("Dungeon Master's Tools", "Sleep"),
        ("Dungeon Master's Tools", "Sleep", "Waking Someone"),
        ("Dungeon Master's Tools", "Adamantine Weapons"),
        ("Dungeon Master's Tools", "Tying Knots"),
        ("Dungeon Master's Tools", "Tool Proficiencies"),
        ("Dungeon Master's Tools", "Spellcasting"),
        ("Dungeon Master's Tools", "Spellcasting", "Identifying a Spell"),
        ("Dungeon Master's Tools", "Encounter Building"),
        ("Dungeon Master's Tools", "Random Encounters: A World of Possibilities"),
        ("Dungeon Master's Tools", "Traps Revisited"),
        ("Dungeon Master's Tools", "Downtime Revisited"),
        ("Dungeon Master's Tools", "Awarding Magic Items"),
        "Shared Campaigns",
        ("Shared Campaigns", "Variant Rules"),
    ),
    # TCE now ships the front-matter reference page, the class-option
    # wrapper pages that sit directly on top of already-imported class,
    # subclass, subclass-feature, and optional-feature content, the full
    # Group Patrons wrapper chapter, the current Magical Miscellany wrapper
    # slice, and the current Dungeon Master's Tools reference pages. The
    # remaining broader Character Options and miscellany follow-ups stay
    # queued for later passes.
    "TCE": (
        ("Using This Book", "Ten Rules to Remember"),
        ("Character Options", "Customizing Your Origin"),
        ("Character Options", "Changing a Skill"),
        ("Character Options", "Changing Your Subclass"),
        ("Character Options", "Artificer"),
        ("Character Options", "Barbarian"),
        ("Character Options", "Bard"),
        ("Character Options", "Cleric"),
        ("Character Options", "Druid"),
        ("Character Options", "Fighter"),
        ("Character Options", "Monk"),
        ("Character Options", "Paladin"),
        ("Character Options", "Ranger"),
        ("Character Options", "Rogue"),
        ("Character Options", "Sorcerer"),
        ("Character Options", "Warlock"),
        ("Character Options", "Wizard"),
        "Group Patrons",
        ("Magical Miscellany", "Personalizing Spells"),
        ("Magical Miscellany", "Magic Items", "Magic Tattoos"),
        ("Dungeon Master's Tools", "Session Zero"),
        ("Dungeon Master's Tools", "Sidekicks"),
        ("Dungeon Master's Tools", "Parleying with Monsters"),
        ("Dungeon Master's Tools", "Environmental Hazards"),
        ("Dungeon Master's Tools", "Puzzles"),
    ),
    # Keep the first MTF slice focused on the standout Blood War cult/ancestry
    # wrappers plus Demonic Boons while broader elf/monster follow-up pages
    # stay queued.
    "MTF": (
        ("The Blood War", "Diabolical Cults"),
        ("The Blood War", "Tiefling Subraces"),
        ("The Blood War", "Demonic Boons"),
        ("The Blood War", "Fiendish Cults"),
        ("Elves", "Elf Subraces"),
        ("Dwarves and Duergar", "Duergar Characters"),
        ("Gith and Their Endless War", "Gith Characters"),
        ("Halflings and Gnomes", "Deep Gnome Characters"),
    ),
    # EGW now ships the Character Options wrappers that sit directly on top of
    # already-imported EGW races, subclasses, spells, and backgrounds, plus the
    # previously shipped Hollow One, dunamis, and Heroic Chronicle pages. The
    # first Wildemount Treasures progression pages now ship as well, while the
    # remaining campaign-reference follow-ups stay queued.
    "EGW": (
        ("Character Options", "Elves"),
        ("Character Options", "Halflings"),
        ("Character Options", "Dragonborn"),
        ("Character Options", "Orcs and Half-Orcs"),
        ("Character Options", "Hollow One"),
        ("Character Options", "Subclasses", "Dunamis and Dunamancy"),
        ("Character Options", "Subclasses", "Fighter"),
        ("Character Options", "Subclasses", "Wizard"),
        ("Character Options", "Subclasses", "Dunamancy Spells"),
        ("Character Options", "Subclasses", "Spell Descriptions"),
        ("Character Options", "Subclasses", "Heroic Chronicle"),
        ("Character Options", "Subclasses", "Backgrounds"),
        ("Wildemount Treasures", "Vestiges of Divergence", "Advancement of a Vestige of Divergence"),
        ("Wildemount Treasures", "Arms of the Betrayers", "Betrayer Artifact Properties"),
    ),
}
VGM_CHARACTER_RACE_WRAPPER_DEFINITIONS = (
    {
        "title": "Aasimar",
        "fluff_name": "Aasimar",
        "page_race_names": ("Aasimar",),
        "subrace_fluff_names": ("Aasimar (Protector)", "Aasimar (Scourge)", "Aasimar (Fallen)"),
    },
    {
        "title": "Firbolg",
        "fluff_name": "Firbolg",
        "page_race_names": ("Firbolg",),
    },
    {
        "title": "Goliath",
        "fluff_name": "Goliath",
        "page_race_names": ("Goliath",),
    },
    {
        "title": "Kenku",
        "fluff_name": "Kenku",
        "page_race_names": ("Kenku",),
    },
    {
        "title": "Lizardfolk",
        "fluff_name": "Lizardfolk",
        "page_race_names": ("Lizardfolk",),
    },
    {
        "title": "Tabaxi",
        "fluff_name": "Tabaxi",
        "page_race_names": ("Tabaxi",),
    },
    {
        "title": "Triton",
        "fluff_name": "Triton",
        "page_race_names": ("Triton",),
    },
    {
        "title": "Monstrous Adventurers",
        "top_level_fluff_key": "monstrous",
        "page_race_names": ("Bugbear", "Goblin", "Hobgoblin", "Kobold", "Orc", "Yuan-ti Pureblood"),
        "page_offset": -1,
    },
)

# The supported library catalog currently carries 2014 class sources plus the
# selected player-safe books. Legacy compatibility aliases that point at
# unsupported parent class sources should not import into the shared library.
UNSUPPORTED_CLASS_VARIANT_SOURCE_IDS = {"XPHB", "EFA"}
SUPPORTED_SUBCLASS_SOURCE_IDS = PLAYER_SAFE_SOURCE_IDS | {"DMG", "MM", "MTF", "VGM"}
SAFE_GENERIC_MAGIC_VARIANT_NAMES = {
    normalize_lookup("+1 Armor"),
    normalize_lookup("+2 Armor"),
    normalize_lookup("+3 Armor"),
    normalize_lookup("+1 Shield (*)"),
    normalize_lookup("+2 Shield (*)"),
    normalize_lookup("+3 Shield (*)"),
    normalize_lookup("+1 Weapon"),
    normalize_lookup("+2 Weapon"),
    normalize_lookup("+3 Weapon"),
    normalize_lookup("+1 Ammunition"),
    normalize_lookup("+2 Ammunition"),
    normalize_lookup("+3 Ammunition"),
}
CLASSIC_AMMUNITION_VARIANT_TIERS = {
    normalize_lookup(f"+{tier} Ammunition"): tier for tier in (1, 2, 3)
}
# Exact supported base identities; a selected bundle remains one catalog unit.
CLASSIC_AMMUNITION_BASES = {
    ("Arrow", "PHB"): ("Arrow", 1, "A"),
    ("Arrows (20)", "PHB"): ("Arrow", 20, "A"),
    ("Blowgun Needle", "PHB"): ("Blowgun Needle", 1, "A"),
    ("Blowgun Needles (50)", "PHB"): ("Blowgun Needle", 50, "A"),
    ("Crossbow Bolt", "PHB"): ("Crossbow Bolt", 1, "A"),
    ("Crossbow Bolts (20)", "PHB"): ("Crossbow Bolt", 20, "A"),
    ("Sling Bullet", "PHB"): ("Sling Bullet", 1, "A"),
    ("Sling Bullets (20)", "PHB"): ("Sling Bullet", 20, "A"),
    ("Modern Bullet", "DMG"): ("Modern Bullet", 1, "AF|DMG"),
    ("Modern Bullets (10)", "DMG"): ("Modern Bullet", 10, "AF|DMG"),
    ("Renaissance Bullet", "DMG"): ("Renaissance Bullet", 1, "AF|DMG"),
    ("Renaissance Bullets (10)", "DMG"): ("Renaissance Bullet", 10, "AF|DMG"),
}

EXCLUDED_MEDIA_KEYS = {
    "altArt",
    "foundryImg",
    "hasFluff",
    "hasFluffImages",
    "hasToken",
    "image",
    "images",
    "soundClip",
    "token",
    "tokenHref",
    "tokenUrl",
}


@dataclass(frozen=True, slots=True)
class DatasetDefinition:
    entry_type: str
    relative_path: str
    json_key: str
    split_by_source: bool = False

    def resolve_path(self, data_root: Path, source_id: str) -> Path:
        if self.split_by_source:
            return data_root / self.relative_path.format(source_slug=source_id.lower())
        return data_root / self.relative_path


@dataclass(slots=True)
class Dnd5eImportResult:
    source_id: str
    import_run_id: int
    import_version: str
    imported_count: int
    imported_by_type: dict[str, int]
    source_files: list[str]

    def outcome(self) -> dict[str, Any]:
        return {"source_id": self.source_id, "status": "completed",
                "import_run_id": self.import_run_id, "imported_count": self.imported_count}


class Dnd5eImportSourceError(ValueError):
    def __init__(self, source_id: str, status: str, import_run_id: int | None,
                 reason: str | None = None):
        self.source_id = source_id
        self.status = status
        self.import_run_id = import_run_id
        self.reason = reason
        super().__init__(reason or f"{source_id}: {status}.")

    def outcome(self) -> dict[str, Any]:
        return {"source_id": self.source_id, "status": self.status,
                "import_run_id": self.import_run_id}


class Dnd5eImportBatchError(ValueError):
    def __init__(self, completed: list[Dnd5eImportResult], failed: Dnd5eImportSourceError,
                 pending: list[str]):
        self.outcomes = [
            *(result.outcome() for result in completed),
            failed.outcome(),
            *({"source_id": source_id, "status": "not_attempted", "import_run_id": None}
              for source_id in pending),
        ]
        self.status_code = 503 if failed.status == "unconfirmed" else 409 if completed else 400
        details = ". ".join(
            f"{outcome['source_id']}: {outcome['status'].replace('_', ' ')}"
            + (f" (import run {outcome['import_run_id']})" if outcome["import_run_id"] else "")
            for outcome in self.outcomes
        )
        if failed.reason:
            details += f". {failed.reason.rstrip('.')}"
        super().__init__(f"Systems import stopped. {details}. Inspect Import-Run History before starting another import.")


DATASETS = (
    DatasetDefinition("spell", "data/spells/spells-{source_slug}.json", "spell", split_by_source=True),
    DatasetDefinition("monster", "data/bestiary/bestiary-{source_slug}.json", "monster", split_by_source=True),
    DatasetDefinition("action", "data/actions.json", "action"),
    DatasetDefinition("condition", "data/conditionsdiseases.json", "condition"),
    DatasetDefinition("disease", "data/conditionsdiseases.json", "disease"),
    DatasetDefinition("status", "data/conditionsdiseases.json", "status"),
    DatasetDefinition("background", "data/backgrounds.json", "background"),
    DatasetDefinition("feat", "data/feats.json", "feat"),
    DatasetDefinition("item", "data/items-base.json", "baseitem"),
    DatasetDefinition("item", "data/items.json", "item"),
    DatasetDefinition("item", "data/magicvariants.json", "magicvariant"),
    DatasetDefinition("optionalfeature", "data/optionalfeatures.json", "optionalfeature"),
    DatasetDefinition("race", "data/races.json", "race"),
    DatasetDefinition("sense", "data/senses.json", "sense"),
    DatasetDefinition("skill", "data/skills.json", "skill"),
    DatasetDefinition("variantrule", "data/variantrules.json", "variantrule"),
)

CLASS_DATASET_KEYS = {
    "class": "class",
    "classfeature": "classFeature",
    "subclass": "subclass",
    "subclassfeature": "subclassFeature",
}


class Dnd5eSystemsImporter:
    def __init__(
        self,
        *,
        store: SystemsStore,
        systems_service: SystemsService,
        data_root: Path,
        library_slug: str = DND_5E_SYSTEM_CODE,
    ) -> None:
        self.store = store
        self.systems_service = systems_service
        self.data_root = Path(data_root)
        self.library_slug = library_slug
        self._spell_source_lookup_cache: dict[str, Any] | None = None
        self._base_item_rows_cache: list[dict[str, Any]] | None = None

    def import_sources(
        self,
        source_ids: list[str],
        *,
        entry_types: list[str] | None = None,
        started_by_user_id: int | None = None,
        import_version: str | None = None,
        source_path_label: str | None = None,
        replacement_confirmation: str | None = None,
    ) -> list[Dnd5eImportResult]:
        if replacement_confirmation is not None:
            if not isinstance(replacement_confirmation, str) or not re.fullmatch(r"[0-9a-f]{64}", replacement_confirmation):
                raise ValueError("Use the confirmation from a Systems replacement preview.")
            self._require_explicit_replacement_scope(source_ids, entry_types)
        selected, family_scope = self._prepare_import(source_ids, entry_types, seed=replacement_confirmation is None)
        if replacement_confirmation is not None:
            self._require_replaceable_source(selected[0])
        results: list[Dnd5eImportResult] = []
        for index, source_id in enumerate(selected):
            try:
                result = self._import_prepared_source(
                    source_id, family_scope, started_by_user_id=started_by_user_id,
                    import_version=import_version, source_path_label=source_path_label,
                    replacement_confirmation=replacement_confirmation,
                )
            except Dnd5eImportSourceError as exc:
                raise Dnd5eImportBatchError(results, exc, selected[index + 1:]) from exc
            results.append(result)
        return results

    def import_source(
        self,
        source_id: str,
        *,
        entry_types: list[str] | None = None,
        started_by_user_id: int | None = None,
        import_version: str | None = None,
        source_path_label: str | None = None,
    ) -> Dnd5eImportResult:
        selected, family_scope = self._prepare_import([source_id], entry_types)
        return self._import_prepared_source(
            selected[0], family_scope, started_by_user_id=started_by_user_id,
            import_version=import_version, source_path_label=source_path_label,
        )

    def _prepare_import(self, source_ids, entry_types, *, seed=True):
        # Admission cannot seed or record over a caller transaction or savepoint.
        self.store.assert_import_ownership()
        selected = [source_id.strip().upper() for source_id in source_ids]
        if not selected or "" in selected:
            raise ValueError("Choose a source ID to import.")
        if not self.data_root.exists():
            raise FileNotFoundError("DND-5E source data root is unavailable.")
        families = self._normalize_entry_types(entry_types)
        library = self.store.get_library(self.library_slug)
        if (resolve_systems_library_slug(DND_5E_SYSTEM_CODE, self.library_slug) != self.library_slug
                or library is None and (self.library_slug != DND_5E_SYSTEM_CODE or not seed)
                or library is not None and (
                    library.status != "active"
                    or not systems_library_matches_ruleset(DND_5E_SYSTEM_CODE, library.system_code)
                )):
            raise ValueError("DND-5E import requires an active DND-5E library.")
        builtin_ids = {row["source_id"] for row in DND_5E_SOURCE_CATALOG}
        for source_id in dict.fromkeys(selected):
            if source_id not in builtin_ids and self.store.get_source(self.library_slug, source_id) is None:
                raise ValueError(f"Unsupported DND 5E source ID: {source_id}")
        if seed:
            self.systems_service.ensure_builtin_library_seeded(self.library_slug)
        for source_id in dict.fromkeys(selected):
            if self.store.get_source(self.library_slug, source_id) is None:
                raise ValueError(f"Unsupported DND 5E source ID: {source_id}")
        return selected, families

    @staticmethod
    def _require_explicit_replacement_scope(source_ids, entry_types):
        if len(source_ids) != 1 or not entry_types:
            raise ValueError("Systems replacement requires one source and explicit entry families.")

    def _require_replaceable_source(self, source_id):
        source = self.store.get_source(self.library_slug, source_id)
        if source is None or source_id == "RULES" or source.license_class == "custom_campaign":
            raise ValueError("Systems replacement requires a shared imported source.")

    def _import_labels(self, import_version, source_path_label):
        version = str(import_version or self.data_root.name).strip() or self.data_root.name
        path_label = str(source_path_label or self.data_root).strip() or str(self.data_root)
        return version, path_label

    def preview_replacement(
        self, source_ids: list[str], *, entry_types: list[str] | None = None,
        started_by_user_id: int | None = None, import_version: str | None = None,
        source_path_label: str | None = None,
    ) -> dict[str, Any]:
        self._require_explicit_replacement_scope(source_ids, entry_types)
        [source_id], family_scope = self._prepare_import(source_ids, entry_types, seed=False)
        self._require_replaceable_source(source_id)
        source_files: list[str] = []
        entries = self.enumerate_source_entries(
            source_id, entry_types=family_scope, source_files=source_files, imported_by_type=Counter(),
        )
        if not entries:
            raise ValueError(f"No importable entries for {source_id} in the selected entry types.")
        version, path_label = self._import_labels(import_version, source_path_label)
        return self.store.preview_source_replacement(
            self.library_slug, source_id, entries=entries, entry_types=family_scope, source_files=source_files,
            import_version=version, source_path=path_label, actor_user_id=started_by_user_id,
        )

    def _import_prepared_source(self, source_id, selected_entry_types, *, started_by_user_id,
                                import_version, source_path_label, replacement_confirmation=None):
        version, path_label = self._import_labels(import_version, source_path_label)
        try:
            import_run = self.store.create_import_run(
                library_slug=self.library_slug, source_id=source_id,
                import_version=version, source_path=path_label,
                summary={"entry_types": selected_entry_types}, started_by_user_id=started_by_user_id,
            )
        except SystemsReplacementOwnershipError:
            raise
        except Exception as exc:
            raise Dnd5eImportSourceError(source_id, "unconfirmed", None) from exc

        try:
            return self._run_started_import(import_run, selected_entry_types, replacement_confirmation)
        except (KeyboardInterrupt, SystemExit):
            try:
                self.store.record_interrupted_import_run(import_run.id)
            except BaseException:
                # Preserve the original interruption. A remaining started
                # receipt can be reconciled with the runtime stopped.
                pass
            raise

    def _run_started_import(self, import_run, selected_entry_types, replacement_confirmation):
        source_id = import_run.source_id
        imported_by_type: Counter[str] = Counter()
        source_files: list[str] = []
        expected_summary = None
        try:
            entries = self.enumerate_source_entries(
                source_id, entry_types=selected_entry_types, source_files=source_files,
                imported_by_type=imported_by_type,
            )
            covered_entry_types = [kind for kind in selected_entry_types if imported_by_type[kind]]
            if not covered_entry_types:
                raise ValueError(f"No importable entries for {source_id} in the selected entry types.")
            review = None
            write_scope = covered_entry_types
            if replacement_confirmation is not None:
                write_scope = selected_entry_types
                review = self.store.preview_source_replacement(
                    self.library_slug, source_id, entries=entries, entry_types=write_scope,
                    source_files=source_files, import_version=import_run.import_version,
                    source_path=import_run.source_path, actor_user_id=import_run.started_by_user_id,
                )
                if review["confirmation"] != replacement_confirmation:
                    raise ValueError("The source or catalog changed after review. Preview the replacement again.")
            summary = {
                "entry_types": selected_entry_types,
                "updated_entry_types": covered_entry_types,
                "replaced_entry_types": write_scope if review is not None else [],
                "mode": "replace" if review is not None else "update",
                "imported_by_type": dict(imported_by_type),
                "source_files": source_files,
                "removed_entry_count": len(review["removed_entries"]) if review is not None else 0,
                "removed_link_count": len(review["removed_links"]) if review is not None else 0,
            }
            if review is not None:
                summary["replacement_history"] = review
            expected_summary = {**summary, "imported_count": len(entries)}
            self.store.replace_entries_for_source(
                self.library_slug, source_id, entries=entries, entry_types=write_scope,
                preserve_dnd5e_item_choices="item" in write_scope,
                preserve_imported_identities=True, import_run_id=import_run.id, import_summary=summary,
            )
        except SystemsReplacementOwnershipError:
            raise
        except Exception as exc:
            if isinstance(exc, json.JSONDecodeError):
                reason = f"The source dataset contains invalid JSON at line {exc.lineno}, column {exc.colno}."
            elif isinstance(exc, UnicodeDecodeError):
                reason = "The source dataset is not valid UTF-8."
            else:
                reason = str(exc) if type(exc) is ValueError else None
            try:
                # The completed receipt and entries either both committed or
                # both rolled back. Never replace a completed receipt with failure.
                if self._confirmed_import(import_run, expected_summary):
                    return self._import_result(import_run, expected_summary)
                latest = self.store.get_import_run(import_run.id)
                if latest is None or latest.status != "started":
                    raise RuntimeError("The source replacement outcome is unavailable.")
                failure_summary = {
                    "entry_types": selected_entry_types,
                    "imported_by_type": dict(imported_by_type),
                    "source_files": source_files,
                    "error": reason or "Source import failed.",
                }
                try:
                    self.store.fail_import_run(import_run.id, summary=failure_summary)
                except SystemsReplacementOwnershipError:
                    raise
                except Exception:
                    # The failure write may have committed before acknowledgment.
                    # Only its exact durable receipt can establish that outcome.
                    pass
                failed = self.store.get_import_run(import_run.id)
                if (not self._terminal_run_matches(import_run, failed, "failed")
                        or self._canonical_summary(failed.summary) != self._canonical_summary(failure_summary)):
                    raise RuntimeError("The source failure outcome is unavailable.")
            except SystemsReplacementOwnershipError:
                raise
            except Exception as readback_error:
                raise Dnd5eImportSourceError(source_id, "unconfirmed", import_run.id) from readback_error
            raise Dnd5eImportSourceError(source_id, "failed", import_run.id, reason) from exc
        try:
            if self._confirmed_import(import_run, expected_summary):
                return self._import_result(import_run, expected_summary)
        except Exception as exc:
            raise Dnd5eImportSourceError(source_id, "unconfirmed", import_run.id) from exc
        raise Dnd5eImportSourceError(source_id, "unconfirmed", import_run.id)

    def _confirmed_import(self, original_run, expected_summary):
        if expected_summary is None:
            return False
        run = self.store.get_import_run(original_run.id)
        if not self._terminal_run_matches(original_run, run, "completed"):
            return False
        saved_summary = dict(run.summary)
        revision = saved_summary.pop("systems_revision", None)
        return (type(revision) is str and bool(revision)
                and self._canonical_summary(saved_summary) == self._canonical_summary(expected_summary))

    @staticmethod
    def _canonical_summary(summary):
        return json.dumps(summary, sort_keys=True, allow_nan=False)

    @staticmethod
    def _terminal_run_matches(original, latest, status):
        return (latest is not None and latest.status == status and latest.id == original.id
                and latest.source_id == original.source_id and latest.library_slug == original.library_slug
                and latest.import_version == original.import_version
                and latest.started_by_user_id == original.started_by_user_id
                and latest.source_path == original.source_path and latest.completed_at is not None)

    @staticmethod
    def _import_result(run, summary):
        return Dnd5eImportResult(
            source_id=run.source_id, import_run_id=run.id, import_version=run.import_version,
            imported_count=summary["imported_count"], imported_by_type=summary["imported_by_type"],
            source_files=summary["source_files"],
        )

    def _source_json_exists(self, path: Path) -> bool:
        return path.exists()

    def _read_source_json(self, path: Path) -> Any:
        with path.open(encoding="utf-8") as handle:
            return json.load(handle)

    def _source_candidate_array(self, payload: dict[str, Any], key: str) -> Any:
        return payload.get(key, [])

    def enumerate_source_entries(
        self,
        source_id: str,
        *,
        entry_types: list[str],
        source_files: list[str],
        imported_by_type: Counter[str],
    ) -> list[dict[str, Any]]:
        """Enumerate replacement candidates with the production importer. This reads source files only."""
        entries: list[dict[str, Any]] = []
        used_entry_keys: set[str] = set()
        used_slugs: set[str] = set()
        seen_source_files: set[str] = set()
        for dataset in DATASETS:
            if dataset.entry_type not in entry_types:
                continue
            path = dataset.resolve_path(self.data_root, source_id)
            if not self._source_json_exists(path):
                continue
            payload = self._read_source_json(path)
            raw_entries = self._load_dataset_raw_entries(payload, dataset=dataset, source_id=source_id)
            if not isinstance(raw_entries, list):
                continue
            matching_entries = [
                raw_entry
                for raw_entry in raw_entries
                if isinstance(raw_entry, dict) and str(raw_entry.get("source", "")).upper() == source_id
            ]
            if not matching_entries:
                continue
            relative_source_path = str(path.relative_to(self.data_root)).replace("\\", "/")
            self._append_source_file(relative_source_path, source_files=source_files, seen_source_files=seen_source_files)
            for raw_entry in matching_entries:
                built_entry = self._build_entry(
                    dataset.entry_type,
                    raw_entry,
                    source_path=relative_source_path,
                    used_entry_keys=used_entry_keys,
                    used_slugs=used_slugs,
                )
                if built_entry is None:
                    continue
                entries.append(built_entry)
                imported_by_type[built_entry["entry_type"]] += 1
        self._load_class_folder_entries_for_source(
            source_id,
            entry_types=entry_types,
            source_files=source_files,
            seen_source_files=seen_source_files,
            used_entry_keys=used_entry_keys,
            used_slugs=used_slugs,
            entries=entries,
            imported_by_type=imported_by_type,
        )
        if "book" in entry_types:
            self._load_book_entries_for_source(
                source_id,
                source_files=source_files,
                seen_source_files=seen_source_files,
                used_entry_keys=used_entry_keys,
                used_slugs=used_slugs,
                entries=entries,
                imported_by_type=imported_by_type,
            )
            self._load_race_wrapper_book_entries_for_source(
                source_id,
                source_files=source_files,
                seen_source_files=seen_source_files,
                used_entry_keys=used_entry_keys,
                used_slugs=used_slugs,
                entries=entries,
                imported_by_type=imported_by_type,
            )
        return entries

    def _load_dataset_raw_entries(
        self,
        payload: dict[str, Any],
        *,
        dataset: DatasetDefinition,
        source_id: str,
    ) -> list[dict[str, Any]]:
        if dataset.entry_type == "item" and dataset.json_key == "magicvariant":
            raw_entries = self._source_candidate_array(payload, dataset.json_key)
            if not isinstance(raw_entries, list):
                return []
            return self._build_magicvariant_raw_entries(raw_entries, source_id)
        if dataset.entry_type == "background":
            rows = self._source_candidate_array(payload, dataset.json_key)
            return self._build_background_raw_entries(rows if isinstance(rows, list) else [], source_id)
        if dataset.entry_type != "race":
            raw_entries = self._source_candidate_array(payload, dataset.json_key)
            return raw_entries if isinstance(raw_entries, list) else []
        return self._build_race_raw_entries(payload, source_id)

    def _build_background_raw_entries(self, rows: list[dict[str, Any]], source_id: str) -> list[dict[str, Any]]:
        """Resolve only exact background inheritance and bounded entries edits."""
        lookup: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for row in rows:
            if isinstance(row, dict):
                identity = (str(row.get("name") or "").strip().casefold(), str(row.get("source") or "").strip().upper())
                if all(identity):
                    lookup.setdefault(identity, []).append(row)
        resolved: dict[tuple[str, str], dict[str, Any]] = {}

        def resolve(identity: tuple[str, str], trail: tuple[tuple[str, str], ...]) -> dict[str, Any]:
            if identity in trail or len(trail) >= 16:
                raise ValueError("Background copy inheritance is cyclic or exceeds the supported depth.")
            if identity in resolved:
                return copy.deepcopy(resolved[identity])
            matches = lookup.get(identity, [])
            if len(matches) != 1:
                raise ValueError("Background copy parent identity is missing or ambiguous.")
            child = matches[0]
            reference = child.get("_copy")
            if reference is None:
                result = copy.deepcopy(child)
            else:
                if (not isinstance(reference, dict) or set(reference) - {"name", "source", "_mod"}
                        or not str(reference.get("name") or "").strip()
                        or not str(reference.get("source") or "").strip()):
                    raise ValueError("Background copy requires an exact parent name/source and supported controls.")
                parent_id = (str(reference["name"]).strip().casefold(), str(reference["source"]).strip().upper())
                result = resolve(parent_id, (*trail, identity))
                parent_entries = copy.deepcopy(result.get("entries") or [])
                modifiers = reference.get("_mod", {})
                if not isinstance(modifiers, dict) or set(modifiers) - {"entries"}:
                    raise ValueError("Unsupported background copy modification property.")
                operations = modifiers.get("entries", [])
                if isinstance(operations, dict):
                    operations = [operations]
                if not isinstance(operations, list) or len(operations) > 32:
                    raise ValueError("Background copy entries modifications exceed the supported shape.")
                entries = copy.deepcopy(result.get("entries") or [])
                if not isinstance(entries, list):
                    raise ValueError("Background copy parent entries must be a list.")
                for operation in operations:
                    if not isinstance(operation, dict):
                        raise ValueError("Background copy modification must be structured.")
                    mode = operation.get("mode")
                    if mode in {"appendArr", "prependArr"} and set(operation) <= {"mode", "items"}:
                        items = operation.get("items")
                        items = copy.deepcopy(items if isinstance(items, list) else [items])
                        if not items or any(item is None for item in items):
                            raise ValueError("Background copy modification needs entries.")
                        entries = entries + items if mode == "appendArr" else items + entries
                    elif mode == "insertArr" and set(operation) == {"mode", "index", "items"}:
                        index = operation["index"]
                        items = operation["items"]
                        items = copy.deepcopy(items if isinstance(items, list) else [items])
                        if type(index) is not int or not 0 <= index <= len(entries) or not items or any(item is None for item in items):
                            raise ValueError("Background copy insertion needs a valid index and entries.")
                        entries[index:index] = items
                    elif (mode == "replaceArr" and set(operation) <= {"mode", "replace", "items"}
                          or mode == "removeArr" and set(operation) <= {"mode", "names"}):
                        target = operation.get("replace") if mode == "replaceArr" else operation.get("names")
                        if isinstance(target, dict):
                            if (mode != "replaceArr" or set(target) != {"index"}
                                    or type(target["index"]) is not int or not 0 <= target["index"] < len(entries)):
                                raise ValueError("Background copy replacement index is invalid.")
                            items = operation.get("items")
                            items = copy.deepcopy(items if isinstance(items, list) else [items])
                            if not items or any(item is None for item in items):
                                raise ValueError("Background copy replacement needs entries.")
                            entries[target["index"]:target["index"] + 1] = items
                            continue
                        names = [target] if isinstance(target, str) else target
                        if not isinstance(names, list) or not names or any(not isinstance(name, str) or not name for name in names):
                            raise ValueError("Background copy replacement needs exact named entries.")
                        for name in names:
                            positions = [index for index, entry in enumerate(entries)
                                         if isinstance(entry, dict) and entry.get("name") == name]
                            if len(positions) != 1:
                                raise ValueError("Background copy modification target is missing or ambiguous.")
                            index = positions[0]
                            items = operation.get("items") if mode == "replaceArr" else []
                            items = copy.deepcopy(items if isinstance(items, list) else [items])
                            if mode == "replaceArr" and (not items or any(item is None for item in items)):
                                raise ValueError("Background copy replacement needs entries.")
                            entries[index:index + 1] = items
                    else:
                        raise ValueError("Unsupported background copy modification mode or controls.")
                result["entries"] = entries
                result.update(copy.deepcopy({key: value for key, value in child.items() if key != "_copy"}))
                result["_background_copy"] = {"schema_version": 1, "name": reference["name"], "source": reference["source"]}
                # A child can replace its Equipment rules while omitting a
                # machine-readable grant. Do not inherit contradictory parent
                # equipment or invent a grant by parsing prose.
                def equipment_rules(value: Any) -> list[Any]:
                    if isinstance(value, list):
                        return [rule for item in value for rule in equipment_rules(item)]
                    if isinstance(value, dict):
                        if str(value.get("name") or "").strip().casefold().rstrip(":") == "equipment":
                            return [value]
                        return [rule for item in value.values() for rule in equipment_rules(item)]
                    return []

                if ("startingEquipment" not in child
                        and equipment_rules(parent_entries) != equipment_rules(result.get("entries"))):
                    result.pop("startingEquipment", None)
                    result["_background_copy"]["equipment_note"] = (
                        "The child overrides its equipment rules without structured starting grants. "
                        "Review the source equipment text and use a supported selection or inventory operation."
                    )
            result.pop("_copy", None)
            resolved[identity] = copy.deepcopy(result)
            return result

        return [resolve(identity, ()) for identity in lookup if identity[1] == str(source_id).strip().upper()]

    def _build_magicvariant_raw_entries(
        self,
        raw_entries: list[dict[str, Any]],
        source_id: str,
    ) -> list[dict[str, Any]]:
        base_items = self._load_base_item_rows()
        if not base_items:
            return []

        expanded_entries: list[dict[str, Any]] = []
        for raw_entry in raw_entries:
            if not isinstance(raw_entry, dict):
                continue
            if not self._should_expand_magicvariant(raw_entry, source_id):
                continue
            for base_item in base_items:
                if not self._magicvariant_matches_base_item(raw_entry, base_item):
                    continue
                expanded = self._expand_magicvariant_entry(
                    raw_entry,
                    base_item=base_item,
                    source_id=source_id,
                )
                if expanded is not None:
                    expanded_entries.append(expanded)
        return expanded_entries

    def _load_base_item_rows(self) -> list[dict[str, Any]]:
        if self._base_item_rows_cache is not None:
            return self._base_item_rows_cache
        path = self.data_root / "data/items-base.json"
        if not self._source_json_exists(path):
            self._base_item_rows_cache = []
            return self._base_item_rows_cache
        payload = self._read_source_json(path)
        raw_entries = payload.get("baseitem", [])
        if not isinstance(raw_entries, list):
            self._base_item_rows_cache = []
            return self._base_item_rows_cache
        self._base_item_rows_cache = [
            copy.deepcopy(row)
            for row in raw_entries
            if isinstance(row, dict) and str(row.get("name", "") or "").strip()
        ]
        return self._base_item_rows_cache

    def _should_expand_magicvariant(self, raw_entry: dict[str, Any], source_id: str) -> bool:
        variant_name = normalize_lookup(str(raw_entry.get("name", "") or ""))
        if variant_name not in SAFE_GENERIC_MAGIC_VARIANT_NAMES:
            return False
        edition = str(raw_entry.get("edition", "") or "").strip().lower()
        if edition and edition != "classic":
            return False
        ammunition_tier = CLASSIC_AMMUNITION_VARIANT_TIERS.get(variant_name)
        if ammunition_tier is not None and not isinstance(raw_entry.get("inherits"), dict):
            return False
        inherits = dict(raw_entry.get("inherits") or {})
        variant_source = str(inherits.get("source") or raw_entry.get("source") or "").strip().upper()
        if ammunition_tier is not None:
            return (
                source_id == variant_source == "DMG"
                and str(raw_entry.get("source") or "").strip().upper() in {"", "DMG"}
                and str(raw_entry.get("name") or "").strip() == f"+{ammunition_tier} Ammunition"
                and self._ammunition_bonus(inherits.get("bonusWeapon")) == ammunition_tier
                and str(inherits.get("edition") or "").strip().lower() in {"", "classic"}
            )
        return bool(variant_source) and variant_source == source_id

    def _magicvariant_matches_base_item(
        self,
        raw_entry: dict[str, Any],
        base_item: dict[str, Any],
    ) -> bool:
        edition = str(base_item.get("edition", "") or "").strip().lower()
        if edition and edition != "classic":
            return False
        if normalize_lookup(str(raw_entry.get("name") or "")) in CLASSIC_AMMUNITION_VARIANT_TIERS:
            if self._classic_ammunition_base_metadata(base_item) is None:
                return False

        requires = raw_entry.get("requires")
        if isinstance(requires, list) and requires:
            if not any(self._magicvariant_rule_matches_base_item(base_item, rule) for rule in requires):
                return False

        excludes = raw_entry.get("excludes")
        if isinstance(excludes, list) and excludes:
            if any(self._magicvariant_rule_matches_base_item(base_item, rule) for rule in excludes):
                return False

        return True

    def _magicvariant_rule_matches_base_item(
        self,
        base_item: dict[str, Any],
        rule: Any,
    ) -> bool:
        if not isinstance(rule, dict):
            return False
        supported_keys = {"armor", "weapon", "ammo", "type"}
        if any(key not in supported_keys for key in rule.keys()):
            return False

        if "armor" in rule and bool(base_item.get("armor")) != bool(rule.get("armor")):
            return False
        if "weapon" in rule and bool(base_item.get("weapon")) != bool(rule.get("weapon")):
            return False
        if "ammo" in rule:
            base_is_ammo = bool(base_item.get("ammo")) or self._item_type_matches(base_item.get("type"), "A") or self._item_type_matches(base_item.get("type"), "AF")
            if base_is_ammo != bool(rule.get("ammo")):
                return False
        if "type" in rule and not self._item_type_matches(base_item.get("type"), rule.get("type")):
            return False
        return True

    def _item_type_matches(self, value: Any, expected: Any) -> bool:
        normalized_value = str(value or "").split("|", 1)[0].strip().upper()
        normalized_expected = str(expected or "").split("|", 1)[0].strip().upper()
        return bool(normalized_value) and bool(normalized_expected) and normalized_value == normalized_expected

    def _expand_magicvariant_entry(
        self,
        raw_entry: dict[str, Any],
        *,
        base_item: dict[str, Any],
        source_id: str,
    ) -> dict[str, Any] | None:
        base_name = str(base_item.get("name", "") or "").strip()
        if not base_name:
            return None

        inherits = dict(raw_entry.get("inherits") or {})
        expanded_entry = copy.deepcopy(base_item)
        for key, value in inherits.items():
            if key in {"namePrefix", "nameRemove", "nameSuffix"}:
                continue
            expanded_entry[key] = copy.deepcopy(value)

        expanded_entry["name"] = self._build_magicvariant_item_name(base_name, inherits=inherits)
        expanded_entry["source"] = source_id
        expanded_entry["page"] = inherits.get("page") or raw_entry.get("page") or base_item.get("page")
        expanded_entry["baseItem"] = f"{base_name}|{str(base_item.get('source') or '').strip().upper()}"
        expanded_entry["entries"] = self._build_magicvariant_entries(
            base_item=base_item,
            inherits=inherits,
            expanded_entry=expanded_entry,
        )
        if normalize_lookup(str(raw_entry.get("name") or "")) in CLASSIC_AMMUNITION_VARIANT_TIERS:
            if (
                expanded_entry.get("weight") != base_item.get("weight")
                or self._ammunition_metadata_for_entry(expanded_entry) is None
            ):
                return None
        return expanded_entry

    @staticmethod
    def _ammunition_bonus(value: Any) -> int | None:
        if isinstance(value, bool):
            return None
        if isinstance(value, int) and value in (1, 2, 3):
            return value
        if isinstance(value, str) and value.strip() in {"1", "2", "3", "+1", "+2", "+3"}:
            return int(value)
        return None

    def _classic_ammunition_base_metadata(self, base_item: dict[str, Any]) -> dict[str, Any] | None:
        name = str(base_item.get("name") or "").strip()
        source = str(base_item.get("source") or "").strip().upper()
        approved = CLASSIC_AMMUNITION_BASES.get((name, source))
        if approved is None or str(base_item.get("edition") or "").strip().lower() not in {"", "classic"}:
            return None
        projectile, count, item_type = approved
        if str(base_item.get("type") or "").strip().upper() != item_type:
            return None
        weight = base_item.get("weight")
        if isinstance(weight, bool) or not isinstance(weight, (int, float)) or not 0 < weight < float("inf"):
            return None
        contents = base_item.get("packContents")
        if count == 1:
            if contents is not None and contents != []:
                return None
        else:
            if not isinstance(contents, list) or len(contents) != 1 or not isinstance(contents[0], dict):
                return None
            member = contents[0]
            if set(member) != {"item", "quantity"} or type(member["quantity"]) is not int or member["quantity"] != count:
                return None
            parts = str(member["item"] or "").split("|")
            # Source-less firearm members belong to the enclosing approved DMG base.
            if len(parts) not in (1, 2) or parts[0].strip().lower() != projectile.lower():
                return None
            if len(parts) == 2 and parts[1].strip().upper() != source:
                return None
        return {
            "unit_kind": "single" if count == 1 else "bundle",
            "unit_label": name,
            "projectiles_per_unit": count,
            "projectile_name": projectile,
            "projectile_source": source,
        }

    def _ammunition_metadata_for_entry(self, raw_entry: dict[str, Any]) -> dict[str, Any] | None:
        if str(raw_entry.get("source") or "").strip().upper() != "DMG":
            return None
        tier = self._ammunition_bonus(raw_entry.get("bonusWeapon"))
        base_parts = str(raw_entry.get("baseItem") or "").split("|")
        if tier is None or len(base_parts) != 2:
            return None
        name, source = (part.strip() for part in base_parts)
        if str(raw_entry.get("name") or "").strip() != f"+{tier} {name}":
            return None
        base = {**raw_entry, "name": name, "source": source}
        unit_metadata = self._classic_ammunition_base_metadata(base)
        if unit_metadata is None:
            return None
        return {"family": "ammunition", "tier": tier, **unit_metadata}

    def _build_magicvariant_item_name(self, base_name: str, *, inherits: dict[str, Any]) -> str:
        resolved_name = str(base_name or "").strip()
        remove_text = str(inherits.get("nameRemove", "") or "").strip()
        if remove_text:
            resolved_name = resolved_name.replace(remove_text, "").strip()
        prefix = str(inherits.get("namePrefix", "") or "")
        suffix = str(inherits.get("nameSuffix", "") or "")
        return re.sub(r"\s+", " ", f"{prefix}{resolved_name}{suffix}").strip()

    def _build_magicvariant_entries(
        self,
        *,
        base_item: dict[str, Any],
        inherits: dict[str, Any],
        expanded_entry: dict[str, Any],
    ) -> list[Any]:
        variant_entries = self._apply_magicvariant_placeholders(
            copy.deepcopy(inherits.get("entries") or []),
            context=expanded_entry,
        )
        base_entries = copy.deepcopy(base_item.get("entries") or [])

        resolved_entries: list[Any] = []
        if isinstance(variant_entries, list):
            resolved_entries.extend(variant_entries)
        elif variant_entries not in (None, "", []):
            resolved_entries.append(variant_entries)

        if isinstance(base_entries, list):
            resolved_entries.extend(base_entries)
        elif base_entries not in (None, "", []):
            resolved_entries.append(base_entries)
        return resolved_entries

    def _apply_magicvariant_placeholders(self, value: Any, *, context: dict[str, Any]) -> Any:
        if isinstance(value, str):
            return MAGIC_VARIANT_PLACEHOLDER_PATTERN.sub(
                lambda match: str(context.get(match.group(1), match.group(0))),
                value,
            )
        if isinstance(value, list):
            return [self._apply_magicvariant_placeholders(item, context=context) for item in value]
        if isinstance(value, dict):
            return {
                key: self._apply_magicvariant_placeholders(item, context=context)
                for key, item in value.items()
            }
        return copy.deepcopy(value)

    def _build_race_raw_entries(self, payload: dict[str, Any], source_id: str) -> list[dict[str, Any]]:
        race_rows = self._source_candidate_array(payload, "race")
        subrace_rows = self._source_candidate_array(payload, "subrace")
        if not isinstance(race_rows, list):
            race_rows = []
        if not isinstance(subrace_rows, list):
            subrace_rows = []

        raw_entries: list[dict[str, Any]] = [
            row
            for row in race_rows
            if isinstance(row, dict) and str(row.get("source", "")).upper() == source_id
        ]

        base_race_lookup = {
            (
                normalize_lookup(str(row.get("name", "") or "")),
                str(row.get("source", "")).upper(),
            ): row
            for row in race_rows
            if isinstance(row, dict) and str(row.get("name", "")).strip() and str(row.get("source", "")).strip()
        }
        for row in subrace_rows:
            if not isinstance(row, dict) or str(row.get("source", "")).upper() != source_id:
                continue
            built = self._build_subrace_as_race_entry(row, base_race_lookup)
            if built is not None:
                raw_entries.append(built)
        return raw_entries

    def _build_subrace_as_race_entry(
        self,
        raw_subrace: dict[str, Any],
        base_race_lookup: dict[tuple[str, str], dict[str, Any]],
    ) -> dict[str, Any] | None:
        subrace_name = str(raw_subrace.get("name", "") or "").strip()
        race_name = str(raw_subrace.get("raceName", "") or "").strip()
        race_source = str(raw_subrace.get("raceSource", "") or raw_subrace.get("source", "")).upper()
        if not subrace_name or not race_name:
            return None

        title = self._build_subrace_race_title(subrace_name=subrace_name, race_name=race_name)
        if not title:
            return None

        base_race = base_race_lookup.get((normalize_lookup(race_name), race_source))
        if base_race is None:
            return None

        merged = copy.deepcopy(base_race)
        merged.update(copy.deepcopy(raw_subrace))
        merged["name"] = title
        merged["raceName"] = race_name
        merged["raceSource"] = race_source
        merged["subraceName"] = subrace_name
        merged["entries"] = self._merge_race_entries(base_race.get("entries"), raw_subrace.get("entries"))
        return merged

    def _build_subrace_race_title(self, *, subrace_name: str, race_name: str) -> str:
        normalized_subrace_name = normalize_lookup(subrace_name)
        normalized_race_name = normalize_lookup(race_name)
        if not normalized_subrace_name:
            return ""
        if normalized_subrace_name == "variant":
            return f"Variant {race_name}"
        if normalized_subrace_name == normalized_race_name:
            return race_name

        standalone_title = SUBRACE_STANDALONE_TITLES.get((normalized_subrace_name, normalized_race_name))
        if standalone_title:
            return standalone_title
        if normalized_race_name in SUBRACE_PREFIX_RACE_NAMES:
            return f"{subrace_name} {race_name}"
        return f"{race_name} ({subrace_name})"

    def _merge_race_entries(self, base_entries: Any, subrace_entries: Any) -> list[Any]:
        merged: list[Any] = copy.deepcopy(base_entries) if isinstance(base_entries, list) else []
        if not isinstance(subrace_entries, list):
            return merged
        for entry in subrace_entries:
            copied_entry = copy.deepcopy(entry)
            overwrite_target = ""
            if isinstance(copied_entry, dict):
                data = copied_entry.get("data")
                if isinstance(data, dict):
                    overwrite_target = str(data.get("overwrite", "") or "").strip()
            if overwrite_target:
                replaced = False
                for index, base_entry in enumerate(merged):
                    if isinstance(base_entry, dict) and str(base_entry.get("name", "") or "").strip() == overwrite_target:
                        merged[index] = copied_entry
                        replaced = True
                        break
                if replaced:
                    continue
            merged.append(copied_entry)
        return merged

    def _load_class_folder_entries_for_source(
        self,
        source_id: str,
        *,
        entry_types: list[str],
        source_files: list[str],
        seen_source_files: set[str],
        used_entry_keys: set[str],
        used_slugs: set[str],
        entries: list[dict[str, Any]],
        imported_by_type: Counter[str],
    ) -> None:
        requested_class_types = {
            entry_type: CLASS_DATASET_KEYS[entry_type]
            for entry_type in entry_types
            if entry_type in CLASS_DATASET_KEYS
        }
        if not requested_class_types:
            return

        class_dir = self.data_root / "data/class"
        index_path = class_dir / "index.json"
        if not self._source_json_exists(index_path):
            return
        index_payload = self._read_source_json(index_path)
        if not isinstance(index_payload, dict):
            return

        loaded_any_file = False
        for relative_name in sorted(index_payload.values()):
            path = class_dir / str(relative_name)
            if not self._source_json_exists(path):
                continue
            payload = self._read_source_json(path)
            if not isinstance(payload, dict):
                continue
            relative_source_path = str(path.relative_to(self.data_root)).replace("\\", "/")
            file_loaded = False
            for entry_type, json_key in requested_class_types.items():
                raw_entries = self._source_candidate_array(payload, json_key)
                if not isinstance(raw_entries, list):
                    continue
                matching_entries = [
                    raw_entry
                    for raw_entry in raw_entries
                    if isinstance(raw_entry, dict) and str(raw_entry.get("source", "")).upper() == source_id
                ]
                if not matching_entries:
                    continue
                if not file_loaded:
                    self._append_source_file(
                        relative_source_path,
                        source_files=source_files,
                        seen_source_files=seen_source_files,
                    )
                    file_loaded = True
                    loaded_any_file = True
                for raw_entry in matching_entries:
                    built_entry = self._build_entry(
                        entry_type,
                        raw_entry,
                        source_path=relative_source_path,
                        used_entry_keys=used_entry_keys,
                        used_slugs=used_slugs,
                    )
                    if built_entry is None:
                        continue
                    entries.append(built_entry)
                    imported_by_type[built_entry["entry_type"]] += 1

        if loaded_any_file:
            self._append_source_file(
                str(index_path.relative_to(self.data_root)).replace("\\", "/"),
                source_files=source_files,
                seen_source_files=seen_source_files,
            )

    def _append_source_file(
        self,
        relative_source_path: str,
        *,
        source_files: list[str],
        seen_source_files: set[str],
    ) -> None:
        if relative_source_path in seen_source_files:
            return
        seen_source_files.add(relative_source_path)
        source_files.append(relative_source_path)

    def _load_book_entries_for_source(
        self,
        source_id: str,
        *,
        source_files: list[str],
        seen_source_files: set[str],
        used_entry_keys: set[str],
        used_slugs: set[str],
        entries: list[dict[str, Any]],
        imported_by_type: Counter[str],
    ) -> None:
        target_definitions = BOOK_CHAPTER_IMPORT_TARGETS_BY_SOURCE.get(source_id)
        if not target_definitions:
            return
        target_paths = [
            target_path
            for target_path in (self._normalize_book_import_target_path(target) for target in target_definitions)
            if target_path
        ]
        if not target_paths:
            return

        book_path = self.data_root / BOOK_SOURCE_RELATIVE_PATH_TEMPLATE.format(source_slug=source_id.lower())
        if not self._source_json_exists(book_path):
            return

        book_index_path = self.data_root / BOOK_INDEX_RELATIVE_PATH
        chapter_contents_by_name: dict[str, dict[str, Any]] = {}
        if self._source_json_exists(book_index_path):
            book_index_payload = self._read_source_json(book_index_path)
            chapter_contents_by_name = self._build_book_contents_lookup(book_index_payload, source_id)
            self._append_source_file(
                str(book_index_path.relative_to(self.data_root)).replace("\\", "/"),
                source_files=source_files,
                seen_source_files=seen_source_files,
            )

        book_payload = self._read_source_json(book_path)
        raw_chapters = self._source_candidate_array(book_payload, "data")
        if not isinstance(raw_chapters, list):
            return

        relative_source_path = str(book_path.relative_to(self.data_root)).replace("\\", "/")
        self._append_source_file(
            relative_source_path,
            source_files=source_files,
            seen_source_files=seen_source_files,
        )
        chapter_records_by_name: dict[str, tuple[int, dict[str, Any]]] = {}
        for chapter_index, raw_chapter in enumerate(raw_chapters):
            if not isinstance(raw_chapter, dict):
                continue
            chapter_name = self._clean_text(str(raw_chapter.get("name", "") or ""))
            if chapter_name:
                chapter_records_by_name[chapter_name] = (chapter_index, raw_chapter)

        for target_order, target_path in enumerate(target_paths):
            chapter_name = target_path[0]
            chapter_record = chapter_records_by_name.get(chapter_name)
            if chapter_record is None:
                continue
            chapter_index, raw_chapter = chapter_record
            target_entry = self._resolve_book_import_target(raw_chapter, target_path=target_path)
            if target_entry is None:
                continue
            chapter_entry = {
                **copy.deepcopy(target_entry),
                "source": source_id,
                "_book_chapter_index": chapter_index,
                "_book_chapter_name": chapter_name,
                "_book_contents": chapter_contents_by_name.get(chapter_name, {}),
                "_book_target_path": list(target_path),
                "_book_is_full_chapter": len(target_path) == 1,
                "_book_target_order": target_order,
            }
            built_entry = self._build_entry(
                "book",
                chapter_entry,
                source_path=relative_source_path,
                used_entry_keys=used_entry_keys,
                used_slugs=used_slugs,
            )
            if built_entry is None:
                continue
            entries.append(built_entry)
            imported_by_type[built_entry["entry_type"]] += 1

    def _load_race_wrapper_book_entries_for_source(
        self,
        source_id: str,
        *,
        source_files: list[str],
        seen_source_files: set[str],
        used_entry_keys: set[str],
        used_slugs: set[str],
        entries: list[dict[str, Any]],
        imported_by_type: Counter[str],
    ) -> None:
        if source_id != "VGM":
            return

        book_path = self.data_root / BOOK_SOURCE_RELATIVE_PATH_TEMPLATE.format(source_slug=source_id.lower())
        fluff_path = self.data_root / RACE_FLUFF_RELATIVE_PATH
        if not self._source_json_exists(book_path) or not self._source_json_exists(fluff_path):
            return

        book_index_path = self.data_root / BOOK_INDEX_RELATIVE_PATH
        chapter_contents_by_name: dict[str, dict[str, Any]] = {}
        if self._source_json_exists(book_index_path):
            book_index_payload = self._read_source_json(book_index_path)
            chapter_contents_by_name = self._build_book_contents_lookup(book_index_payload, source_id)
            self._append_source_file(
                str(book_index_path.relative_to(self.data_root)).replace("\\", "/"),
                source_files=source_files,
                seen_source_files=seen_source_files,
            )

        book_payload = self._read_source_json(book_path)
        raw_chapters = self._source_candidate_array(book_payload, "data")
        if not isinstance(raw_chapters, list):
            return
        self._append_source_file(
            str(book_path.relative_to(self.data_root)).replace("\\", "/"),
            source_files=source_files,
            seen_source_files=seen_source_files,
        )

        chapter_name = "Character Races"
        chapter_index: int | None = None
        for index, raw_chapter in enumerate(raw_chapters):
            if not isinstance(raw_chapter, dict):
                continue
            if self._clean_text(str(raw_chapter.get("name", "") or "")) == chapter_name:
                chapter_index = index
                break
        if chapter_index is None:
            return

        fluff_payload = self._read_source_json(fluff_path)
        relative_fluff_path = str(fluff_path.relative_to(self.data_root)).replace("\\", "/")
        self._append_source_file(
            relative_fluff_path,
            source_files=source_files,
            seen_source_files=seen_source_files,
        )

        race_page_lookup = self._build_source_race_page_lookup(
            source_id,
            source_files=source_files,
            seen_source_files=seen_source_files,
        )
        race_fluff_lookup = self._build_source_race_fluff_lookup(fluff_payload, source_id)
        chapter_contents = chapter_contents_by_name.get(chapter_name, {})
        for target_order, wrapper_definition in enumerate(VGM_CHARACTER_RACE_WRAPPER_DEFINITIONS):
            raw_entry = self._build_vgm_character_race_wrapper_book_entry(
                source_id,
                chapter_index=chapter_index,
                chapter_name=chapter_name,
                chapter_contents=chapter_contents,
                fluff_payload=fluff_payload,
                race_fluff_lookup=race_fluff_lookup,
                race_page_lookup=race_page_lookup,
                target_order=target_order,
                wrapper_definition=wrapper_definition,
            )
            if raw_entry is None:
                continue
            built_entry = self._build_entry(
                "book",
                raw_entry,
                source_path=relative_fluff_path,
                used_entry_keys=used_entry_keys,
                used_slugs=used_slugs,
            )
            if built_entry is None:
                continue
            entries.append(built_entry)
            imported_by_type[built_entry["entry_type"]] += 1

    def _build_source_race_page_lookup(
        self,
        source_id: str,
        *,
        source_files: list[str],
        seen_source_files: set[str],
    ) -> dict[str, int]:
        path = self.data_root / "data/races.json"
        if not self._source_json_exists(path):
            return {}

        payload = self._read_source_json(path)
        self._append_source_file(
            str(path.relative_to(self.data_root)).replace("\\", "/"),
            source_files=source_files,
            seen_source_files=seen_source_files,
        )

        page_lookup: dict[str, int] = {}
        race_rows = payload.get("race", [])
        if isinstance(race_rows, list):
            for raw_race in race_rows:
                if not isinstance(raw_race, dict) or str(raw_race.get("source", "")).upper() != source_id:
                    continue
                title = self._clean_text(str(raw_race.get("name", "") or ""))
                page = self._coerce_page_number(raw_race.get("page"))
                if title and page is not None:
                    page_lookup[title] = page

        subrace_rows = payload.get("subrace", [])
        if isinstance(subrace_rows, list):
            for raw_subrace in subrace_rows:
                if not isinstance(raw_subrace, dict) or str(raw_subrace.get("source", "")).upper() != source_id:
                    continue
                title = self._build_subrace_race_title(
                    subrace_name=str(raw_subrace.get("name", "") or "").strip(),
                    race_name=str(raw_subrace.get("raceName", "") or "").strip(),
                )
                page = self._coerce_page_number(raw_subrace.get("page"))
                if title and page is not None:
                    page_lookup[title] = page
        return page_lookup

    def _coerce_page_number(self, value: Any) -> int | None:
        raw_value = str(value or "").strip()
        if not raw_value:
            return None
        try:
            return int(raw_value)
        except (TypeError, ValueError):
            return None

    def _build_source_race_fluff_lookup(
        self,
        payload: dict[str, Any],
        source_id: str,
    ) -> dict[str, dict[str, Any]]:
        race_fluff_rows = payload.get("raceFluff", [])
        if not isinstance(race_fluff_rows, list):
            return {}
        return {
            str(row.get("name", "") or "").strip(): row
            for row in race_fluff_rows
            if isinstance(row, dict)
            and str(row.get("source", "")).upper() == source_id
            and str(row.get("name", "")).strip()
        }

    def _build_vgm_character_race_wrapper_book_entry(
        self,
        source_id: str,
        *,
        chapter_index: int,
        chapter_name: str,
        chapter_contents: dict[str, Any],
        fluff_payload: dict[str, Any],
        race_fluff_lookup: dict[str, dict[str, Any]],
        race_page_lookup: dict[str, int],
        target_order: int,
        wrapper_definition: dict[str, Any],
    ) -> dict[str, Any] | None:
        title = self._clean_text(str(wrapper_definition.get("title", "") or ""))
        if not title:
            return None

        entries_value: Any = None
        top_level_fluff_key = str(wrapper_definition.get("top_level_fluff_key", "") or "").strip()
        if top_level_fluff_key:
            top_level_value = fluff_payload.get(top_level_fluff_key)
            if isinstance(top_level_value, dict):
                entries_value = copy.deepcopy(top_level_value.get("entries"))
        else:
            fluff_name = str(wrapper_definition.get("fluff_name", "") or "").strip()
            base_fluff_entry = race_fluff_lookup.get(fluff_name)
            if not isinstance(base_fluff_entry, dict):
                return None
            entries_value = self._append_fluff_copy_sections(
                copy.deepcopy(base_fluff_entry.get("entries")),
                subrace_fluff_names=tuple(wrapper_definition.get("subrace_fluff_names") or ()),
                race_fluff_lookup=race_fluff_lookup,
                race_page_lookup=race_page_lookup,
            )

        cleaned_entries = self._clean_data(entries_value)
        if cleaned_entries in (None, "", [], {}):
            return None

        page_number = self._resolve_wrapper_page_number(
            race_page_lookup=race_page_lookup,
            page_race_names=tuple(wrapper_definition.get("page_race_names") or ()),
            page_offset=wrapper_definition.get("page_offset"),
        )

        raw_entry: dict[str, Any] = {
            "name": title,
            "source": source_id,
            "entries": cleaned_entries,
            "_book_chapter_index": chapter_index,
            "_book_chapter_name": chapter_name,
            "_book_contents": chapter_contents,
            "_book_target_path": [chapter_name, title],
            "_book_is_full_chapter": False,
            "_book_target_order": target_order,
        }
        if page_number is not None:
            raw_entry["page"] = page_number
        return raw_entry

    def _append_fluff_copy_sections(
        self,
        entries_value: Any,
        *,
        subrace_fluff_names: tuple[str, ...],
        race_fluff_lookup: dict[str, dict[str, Any]],
        race_page_lookup: dict[str, int],
    ) -> list[Any]:
        if isinstance(entries_value, list):
            combined_entries = copy.deepcopy(entries_value)
        elif entries_value in (None, "", [], {}):
            combined_entries = []
        else:
            combined_entries = [copy.deepcopy(entries_value)]

        for fluff_name in subrace_fluff_names:
            raw_fluff_entry = race_fluff_lookup.get(fluff_name)
            section_entries = self._extract_fluff_copy_section_entries(raw_fluff_entry)
            if not section_entries:
                continue
            section_name = self._format_fluff_copy_section_name(fluff_name)
            if not section_name:
                continue
            section: dict[str, Any] = {
                "type": "entries",
                "name": section_name,
                "entries": section_entries,
            }
            page_number = self._resolve_fluff_copy_section_page(fluff_name, race_page_lookup)
            if page_number is not None:
                section["page"] = page_number
            combined_entries.append(section)
        return combined_entries

    def _extract_fluff_copy_section_entries(self, raw_fluff_entry: dict[str, Any] | None) -> list[Any]:
        if not isinstance(raw_fluff_entry, dict):
            return []
        copy_block = raw_fluff_entry.get("_copy")
        if not isinstance(copy_block, dict):
            return []
        mod_block = copy_block.get("_mod")
        if not isinstance(mod_block, dict):
            return []
        entries_mod = mod_block.get("entries")
        if not isinstance(entries_mod, dict):
            return []
        if str(entries_mod.get("mode", "") or "").strip().lower() != "prependarr":
            return []

        items = copy.deepcopy(entries_mod.get("items"))
        if isinstance(items, dict) and items.get("entries") is not None:
            cleaned = self._clean_data(items.get("entries"))
        else:
            cleaned = self._clean_data(items)
        if isinstance(cleaned, list):
            return cleaned
        if cleaned in (None, "", [], {}):
            return []
        return [cleaned]

    def _format_fluff_copy_section_name(self, raw_name: str) -> str:
        match = re.match(r"^(.*?)\s*\((.*?)\)\s*$", str(raw_name or "").strip())
        if match and match.group(2).strip():
            return self._clean_text(match.group(2))
        return self._clean_text(str(raw_name or "").strip())

    def _resolve_fluff_copy_section_page(self, raw_name: str, race_page_lookup: dict[str, int]) -> int | None:
        match = re.match(r"^(.*?)\s*\((.*?)\)\s*$", str(raw_name or "").strip())
        if not match:
            return race_page_lookup.get(str(raw_name or "").strip())
        race_name = self._clean_text(match.group(1))
        subrace_name = self._clean_text(match.group(2))
        if not race_name or not subrace_name:
            return None
        return race_page_lookup.get(
            self._build_subrace_race_title(subrace_name=subrace_name, race_name=race_name)
        )

    def _resolve_wrapper_page_number(
        self,
        *,
        race_page_lookup: dict[str, int],
        page_race_names: tuple[str, ...],
        page_offset: Any,
    ) -> int | None:
        page_numbers = [
            race_page_lookup.get(str(name or "").strip())
            for name in page_race_names
            if str(name or "").strip()
        ]
        page_numbers = [page for page in page_numbers if isinstance(page, int)]
        if not page_numbers:
            return None
        resolved_page = min(page_numbers)
        if isinstance(page_offset, int) and resolved_page + page_offset > 0:
            resolved_page += page_offset
        return resolved_page

    def _normalize_book_import_target_path(self, target: BookImportTarget) -> tuple[str, ...]:
        if isinstance(target, tuple):
            raw_parts = target
        else:
            raw_parts = (target,)
        return tuple(
            cleaned
            for cleaned in (self._clean_text(str(part or "")) for part in raw_parts)
            if cleaned
        )

    def _resolve_book_import_target(
        self,
        raw_chapter: dict[str, Any],
        *,
        target_path: tuple[str, ...],
    ) -> dict[str, Any] | None:
        chapter_name = self._clean_text(str(raw_chapter.get("name", "") or ""))
        if not target_path or chapter_name != target_path[0]:
            return None
        current = raw_chapter
        for section_name in target_path[1:]:
            current = self._find_named_book_section_child(current, section_name)
            if current is None:
                return None
        return current

    def _find_named_book_section_child(self, value: Any, target_name: str) -> dict[str, Any] | None:
        if not isinstance(value, dict):
            return None
        entries = value.get("entries")
        if not isinstance(entries, list):
            return None
        for item in entries:
            if not isinstance(item, dict):
                continue
            item_name = self._clean_text(str(item.get("name", "") or ""))
            if item_name and item_name == target_name:
                return item
        return None

    def _build_book_contents_lookup(
        self,
        payload: dict[str, Any],
        source_id: str,
    ) -> dict[str, dict[str, Any]]:
        books = payload.get("book", [])
        if not isinstance(books, list):
            return {}
        for raw_book in books:
            if not isinstance(raw_book, dict):
                continue
            if str(raw_book.get("id", "") or "").strip().upper() != source_id:
                continue
            contents = raw_book.get("contents", [])
            if not isinstance(contents, list):
                return {}
            lookup: dict[str, dict[str, Any]] = {}
            for item in contents:
                if not isinstance(item, dict):
                    continue
                for chapter_name in self._book_contents_lookup_keys(item):
                    lookup[chapter_name] = item
            return lookup
        return {}

    def _book_contents_lookup_keys(self, item: dict[str, Any]) -> tuple[str, ...]:
        chapter_name = self._clean_text(str(item.get("name", "") or ""))
        if not chapter_name:
            return ()
        keys = [chapter_name]
        section_label = self._format_book_section_label(item.get("ordinal"))
        if section_label and not chapter_name.startswith(f"{section_label}:"):
            keys.append(f"{section_label}: {chapter_name}")
        return tuple(dict.fromkeys(keys))

    def _build_entry(
        self,
        entry_type: str,
        raw_entry: dict[str, Any],
        *,
        source_path: str,
        used_entry_keys: set[str],
        used_slugs: set[str],
    ) -> dict[str, Any] | None:
        title = str(raw_entry.get("name", "")).strip()
        source_id = str(raw_entry.get("source", "")).upper()
        if not title or not source_id:
            return None
        if self._should_skip_entry(entry_type, raw_entry):
            return None

        metadata, body, rendered_html = self._build_entry_content(entry_type, raw_entry)
        identity_seed = self._build_entry_identity_seed(entry_type, raw_entry)
        key_base = f"{self.library_slug.lower()}|{entry_type}|{source_id.lower()}|{identity_seed}"
        slug_base = f"{source_id.lower()}-{entry_type}-{identity_seed}"
        entry_key = self._make_unique_identifier(key_base, used=used_entry_keys, page=raw_entry.get("page"))
        slug = self._make_unique_identifier(slug_base, used=used_slugs, page=raw_entry.get("page"))
        search_chunks = [
            title,
            entry_type,
            source_id,
            self._extract_text(metadata),
            self._extract_text(body),
        ]
        return {
            "entry_key": entry_key,
            "entry_type": entry_type,
            "slug": slug,
            "_import_identity": (key_base, slug_base),
            "title": title,
            "source_page": str(raw_entry.get("page", "") or ""),
            "source_path": source_path,
            "search_text": " ".join(chunk for chunk in search_chunks if chunk).strip().lower(),
            "player_safe_default": self._is_player_safe_default(source_id, entry_type),
            "dm_heavy": self._is_dm_heavy(source_id, entry_type),
            "metadata": metadata,
            "body": body,
            "rendered_html": rendered_html,
        }

    def _should_skip_entry(self, entry_type: str, raw_entry: dict[str, Any]) -> bool:
        if entry_type in {"subclass", "subclassfeature"}:
            class_source = str(raw_entry.get("classSource", "") or "").upper()
            if class_source in UNSUPPORTED_CLASS_VARIANT_SOURCE_IDS:
                return True
        if entry_type == "subclassfeature":
            subclass_source = str(raw_entry.get("subclassSource", "") or "").upper()
            if subclass_source and subclass_source not in SUPPORTED_SUBCLASS_SOURCE_IDS:
                return True
        return False

    def _build_entry_content(
        self,
        entry_type: str,
        raw_entry: dict[str, Any],
    ) -> tuple[dict[str, Any], dict[str, Any], str]:
        if entry_type == "book":
            return self._build_book_content(raw_entry)
        if entry_type == "class":
            return self._build_class_content(raw_entry)
        if entry_type == "subclass":
            return self._build_subclass_content(raw_entry)
        if entry_type == "spell":
            return self._build_spell_content(raw_entry)
        if entry_type == "monster":
            return self._build_monster_content(raw_entry)
        return self._build_generic_content(entry_type, raw_entry)

    def _build_book_content(self, raw_entry: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], str]:
        raw_contents = raw_entry.get("_book_contents")
        contents = raw_contents if isinstance(raw_contents, dict) else {}
        ordinal = contents.get("ordinal")
        section_label = self._format_book_section_label(ordinal)
        title = self._clean_text(str(raw_entry.get("name", "") or ""))
        chapter_title = self._clean_text(str(raw_entry.get("_book_chapter_name", "") or "")) or title
        raw_section_path = raw_entry.get("_book_target_path")
        section_path = []
        if isinstance(raw_section_path, list):
            section_path = [self._clean_text(str(item or "")) for item in raw_section_path if self._clean_text(str(item or ""))]
        is_full_chapter = bool(raw_entry.get("_book_is_full_chapter"))
        body = {"entries": self._clean_data(raw_entry.get("entries"))}
        metadata = {
            "chapter_index": raw_entry.get("_book_chapter_index"),
            "section_label": section_label,
            "section_type": self._clean_data(ordinal.get("type")) if isinstance(ordinal, dict) else "",
            "section_identifier": self._clean_data(ordinal.get("identifier")) if isinstance(ordinal, dict) else "",
            "chapter_title": chapter_title,
            "section_path": section_path,
            "target_order": raw_entry.get("_book_target_order"),
            "headers": self._extract_book_headers(contents.get("headers")) if is_full_chapter else [],
            "section_outline": self._build_book_section_outline(body["entries"]),
            "reference_terms": section_path[:-1] if len(section_path) > 1 else [],
        }
        metadata_pairs = [("Book Section", section_label)]
        if chapter_title and chapter_title != title:
            metadata_pairs.append(("Chapter", chapter_title))
        rendered_html = self._render_entry_html(
            metadata_pairs=metadata_pairs,
            sections=[("Book Text", body["entries"])],
            section_anchor_path=(),
        )
        return metadata, body, rendered_html

    def _build_class_content(self, raw_entry: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], str]:
        spellcasting_progression = self._extract_class_spellcasting_progression(raw_entry)
        value_tables, value_sources = import_class_values(raw_entry)
        from .systems_feature_capacities import import_class_capacities, TABLE_FIELD as CAPACITY_TABLES, SOURCE_FIELD as CAPACITY_SOURCES
        capacity_tables, capacity_sources = import_class_capacities(raw_entry)
        metadata = {
            "hit_die": self._clean_data(raw_entry.get("hd")),
            "proficiency": self._clean_data(raw_entry.get("proficiency")),
            "starting_proficiencies": self._clean_data(raw_entry.get("startingProficiencies")),
            "starting_equipment": self._clean_data(raw_entry.get("startingEquipment")),
            "multiclassing": self._clean_data(raw_entry.get("multiclassing")),
            "subclass_title": self._clean_data(raw_entry.get("subclassTitle")),
            "optionalfeature_progression": self._clean_data(raw_entry.get("optionalfeatureProgression")),
            "additional_spells": self._clean_data(raw_entry.get("additionalSpells")),
            **spellcasting_progression,
        }
        feature_progression = self._build_feature_progression_sections(raw_entry.get("classFeatures"))
        body = {
            "feature_progression": feature_progression,
            "starting_proficiencies": self._build_class_starting_proficiencies_section(raw_entry.get("startingProficiencies")),
            "starting_equipment": self._build_class_starting_equipment_section(raw_entry.get("startingEquipment")),
            "optionalfeature_progression": self._build_optionalfeature_progression_section(
                raw_entry.get("optionalfeatureProgression")
            ),
            "multiclassing": self._build_multiclassing_section(raw_entry.get("multiclassing")),
        }
        if value_tables:
            metadata[FEATURE_VALUE_TABLE_FIELD] = value_tables
            body[FEATURE_VALUE_SOURCE_TABLE_FIELD] = value_sources
        if capacity_tables:
            metadata[CAPACITY_TABLES] = capacity_tables
            body[CAPACITY_SOURCES] = capacity_sources
        metadata_pairs = [
            ("Hit Die", self._format_hit_die(raw_entry.get("hd"))),
            ("Saving Throw Proficiencies", self._format_ability_code_list(raw_entry.get("proficiency"))),
            ("Subclass Type", self._format_compact_value(raw_entry.get("subclassTitle"))),
        ]
        body["rendered"] = {
            "summary_html": self._render_entry_html(metadata_pairs=metadata_pairs, sections=[]),
            "starting_proficiencies_html": self._render_entry_html(
                metadata_pairs=[],
                sections=[("Starting Proficiencies", body["starting_proficiencies"])],
            ),
            "starting_equipment_html": self._render_entry_html(
                metadata_pairs=[],
                sections=[("Starting Equipment", body["starting_equipment"])],
            ),
            "feature_progression_html": self._render_entry_html(
                metadata_pairs=[],
                sections=[("Class Features By Level", body["feature_progression"])],
            ),
            "optionalfeature_progression_html": self._render_entry_html(
                metadata_pairs=[],
                sections=[("Optional Feature Progression", body["optionalfeature_progression"])],
            ),
            "multiclassing_html": self._render_entry_html(
                metadata_pairs=[],
                sections=[("Multiclassing", body["multiclassing"])],
            ),
        }
        rendered_html = "\n".join(
            part
            for part in (
                body["rendered"]["summary_html"],
                body["rendered"]["starting_proficiencies_html"],
                body["rendered"]["starting_equipment_html"],
                body["rendered"]["feature_progression_html"],
                body["rendered"]["optionalfeature_progression_html"],
                body["rendered"]["multiclassing_html"],
            )
            if part
        )
        return metadata, body, rendered_html

    def _build_subclass_content(self, raw_entry: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], str]:
        metadata = {
            "class_name": self._clean_data(raw_entry.get("className")),
            "class_source": self._clean_data(raw_entry.get("classSource")),
            **self._extract_subclass_spellcasting_progression(raw_entry),
            "optionalfeature_progression": self._clean_data(raw_entry.get("optionalfeatureProgression")),
            "additional_spells": self._clean_data(raw_entry.get("additionalSpells")),
        }
        body = {
            "feature_progression": self._build_feature_progression_sections(raw_entry.get("subclassFeatures")),
            "optionalfeature_progression": self._build_optionalfeature_progression_section(
                raw_entry.get("optionalfeatureProgression")
            ),
        }
        metadata_pairs = [
            ("Class", self._format_compact_value(raw_entry.get("className"))),
            ("Class Source", self._format_compact_value(raw_entry.get("classSource"))),
        ]
        sections = [
            ("Subclass Features By Level", body["feature_progression"]),
            ("Optional Feature Progression", body["optionalfeature_progression"]),
        ]
        rendered_html = self._render_entry_html(metadata_pairs=metadata_pairs, sections=sections)
        return metadata, body, rendered_html

    def _build_spell_content(self, raw_entry: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], str]:
        metadata = {
            "level": raw_entry.get("level"),
            "school": raw_entry.get("school"),
            "ritual": bool(dict(raw_entry.get("meta") or {}).get("ritual")),
            "casting_time": self._clean_data(raw_entry.get("time")),
            "range": self._clean_data(raw_entry.get("range")),
            "components": self._clean_data(raw_entry.get("components")),
            "duration": self._clean_data(raw_entry.get("duration")),
            "classes": self._clean_data(raw_entry.get("classes")),
            "class_lists": self._build_spell_class_lists(raw_entry),
        }
        # Preserve declarations exactly, including present empty/malformed values.
        # Missing fields stay missing; generic cleaning cannot establish no roll.
        for field in ("savingThrow", "spellAttack"):
            if field in raw_entry:
                metadata[field] = copy.deepcopy(raw_entry[field])
        body = {
            "entries": self._clean_data(raw_entry.get("entries")),
            "entries_higher_level": self._clean_data(raw_entry.get("entriesHigherLevel")),
        }
        metadata_pairs = [
            ("Level", self._format_spell_level_school(raw_entry.get("level"), raw_entry.get("school"))),
            ("Casting Time", self._format_spell_time(raw_entry.get("time"))),
            ("Range", self._format_spell_range(raw_entry.get("range"))),
            ("Components", self._format_spell_components(raw_entry.get("components"))),
            ("Duration", self._format_spell_duration(raw_entry.get("duration"))),
            ("Classes", self._format_spell_classes(raw_entry.get("classes"))),
        ]
        sections = [("Spell Description", body["entries"])]
        if body["entries_higher_level"]:
            sections.append(("At Higher Levels", body["entries_higher_level"]))
        rendered_html = self._render_entry_html(metadata_pairs=metadata_pairs, sections=sections)
        return metadata, body, rendered_html

    def _extract_class_spellcasting_progression(self, raw_entry: dict[str, Any]) -> dict[str, Any]:
        slot_progression = self._extract_spell_slot_progression(raw_entry, "classTableGroups")
        return {
            "caster_progression": self._clean_data(raw_entry.get("casterProgression")),
            "spellcasting_ability": self._clean_data(raw_entry.get("spellcastingAbility")),
            "prepared_spells": self._clean_data(raw_entry.get("preparedSpells")),
            "prepared_spells_change": self._clean_data(raw_entry.get("preparedSpellsChange")),
            "prepared_spells_progression": self._clean_data(raw_entry.get("preparedSpellsProgression")),
            "cantrip_progression": self._clean_data(raw_entry.get("cantripProgression")),
            "spells_known_progression": self._clean_data(raw_entry.get("spellsKnownProgression")),
            "spells_known_progression_fixed": self._clean_data(raw_entry.get("spellsKnownProgressionFixed")),
            **({"slot_progression": slot_progression, "slot_progression_declared": True}
               if slot_progression is not None else {}),
            **({"edition": self._clean_data(raw_entry["edition"])} if "edition" in raw_entry else {}),
        }

    def _extract_subclass_spellcasting_progression(self, raw_entry: dict[str, Any]) -> dict[str, Any]:
        slot_progression = self._extract_spell_slot_progression(raw_entry, "subclassTableGroups", "classTableGroups")
        spell_list_class_name = next(
            (
                str(raw_entry.get(key) or "").strip()
                for key in ("spellListClassName", "spellcastingClassName", "spellcastingClass")
                if str(raw_entry.get(key) or "").strip()
            ),
            "",
        )
        return {
            "caster_progression": self._clean_data(raw_entry.get("casterProgression")),
            "spellcasting_ability": self._clean_data(raw_entry.get("spellcastingAbility")),
            "spell_list_class_name": spell_list_class_name,
            "prepared_spells": self._clean_data(raw_entry.get("preparedSpells")),
            "prepared_spells_change": self._clean_data(raw_entry.get("preparedSpellsChange")),
            "prepared_spells_progression": self._clean_data(raw_entry.get("preparedSpellsProgression")),
            "cantrip_progression": self._clean_data(raw_entry.get("cantripProgression")),
            "spells_known_progression": self._clean_data(raw_entry.get("spellsKnownProgression")),
            "spells_known_progression_fixed": self._clean_data(raw_entry.get("spellsKnownProgressionFixed")),
            **({"slot_progression": slot_progression, "slot_progression_declared": True}
               if slot_progression is not None else {}),
            **({"edition": self._clean_data(raw_entry["edition"])} if "edition" in raw_entry else {}),
        }

    def _extract_spell_slot_progression(
        self,
        raw_entry: dict[str, Any],
        *table_group_keys: str,
    ) -> list[list[dict[str, int]]] | None:
        table_groups: list[Any] = []
        for key in table_group_keys or ("classTableGroups",):
            table_groups = list(raw_entry.get(key) or [])
            if table_groups:
                break
        spell_progression_group = next(
            (
                group
                for group in table_groups
                if isinstance(group, dict) and isinstance(group.get("rowsSpellProgression"), list)
            ),
            None,
        )
        if isinstance(spell_progression_group, dict):
            rows = list(spell_progression_group.get("rowsSpellProgression") or [])
            normalized_rows: list[list[dict[str, int]]] = []
            for row in rows:
                if not isinstance(row, list):
                    normalized_rows.append([])
                    continue
                normalized_rows.append(
                    [
                        {"level": index + 1, "max_slots": int(value or 0)}
                        for index, value in enumerate(row)
                        if isinstance(value, (int, float)) and int(value or 0) > 0
                    ]
                )
            return normalized_rows

        for group in table_groups:
            if not isinstance(group, dict):
                continue
            col_labels = list(group.get("colLabels") or [])
            rows = group.get("rows")
            if not col_labels or not isinstance(rows, list):
                continue
            normalized_labels = [normalize_lookup(label) for label in col_labels]
            try:
                spell_slots_index = normalized_labels.index(normalize_lookup("spell slots"))
                slot_level_index = normalized_labels.index(normalize_lookup("slot level"))
            except ValueError:
                continue
            normalized_rows = []
            for row in rows:
                if not isinstance(row, list):
                    normalized_rows.append([])
                    continue
                raw_slots = row[spell_slots_index] if spell_slots_index < len(row) else 0
                raw_slot_level = row[slot_level_index] if slot_level_index < len(row) else 0
                slot_count = int(raw_slots or 0) if isinstance(raw_slots, (int, float)) else 0
                slot_level = self._extract_spell_slot_level(raw_slot_level)
                if slot_count > 0 and slot_level > 0:
                    normalized_rows.append([{"level": slot_level, "max_slots": slot_count}])
                else:
                    normalized_rows.append([])
            return normalized_rows
        return None

    def _extract_spell_slot_level(self, raw_value: Any) -> int:
        if isinstance(raw_value, (int, float)):
            return int(raw_value or 0)
        match = re.search(r"(\d+)(?:st|nd|rd|th)", str(raw_value or ""))
        if match is not None:
            return int(match.group(1))
        return 0

    def _build_spell_class_lists(self, raw_entry: dict[str, Any]) -> dict[str, list[str]]:
        class_lists: dict[str, list[str]] = {}
        generated_lookup = self._load_generated_spell_source_lookup()
        source_key = str(raw_entry.get("source") or "").strip().lower()
        normalized_source_key = source_key.upper()
        source_spells = dict(generated_lookup.get(source_key) or {})
        generated_spell_lookup: dict[str, Any] = {}
        for spell_lookup_key in self._build_spell_lookup_keys(raw_entry):
            lookup_value = source_spells.get(spell_lookup_key)
            if (
                isinstance(lookup_value, dict)
                and (lookup_value.get("class") or lookup_value.get("classVariant"))
            ):
                generated_spell_lookup = lookup_value
                break

        generated_class_lookup = dict(generated_spell_lookup.get("class") or {})
        for class_source_id, class_names in generated_class_lookup.items():
            normalized_class_source_id = str(class_source_id).strip().upper()
            if normalized_class_source_id in UNSUPPORTED_CLASS_VARIANT_SOURCE_IDS:
                continue
            if isinstance(class_names, dict):
                normalized_names = [
                    str(class_name).strip()
                    for class_name, is_present in class_names.items()
                    if is_present and str(class_name).strip()
                ]
                if normalized_names:
                    class_lists[normalized_class_source_id] = normalized_names

        generated_class_variant_lookup = dict(generated_spell_lookup.get("classVariant") or {})
        for class_source_id, class_names in generated_class_variant_lookup.items():
            normalized_class_source_id = str(class_source_id).strip().upper()
            if normalized_class_source_id in UNSUPPORTED_CLASS_VARIANT_SOURCE_IDS:
                continue
            if not isinstance(class_names, dict):
                continue
            normalized_source_class_names: list[str] = []
            for class_name, class_data in class_names.items():
                if not isinstance(class_name, str):
                    continue
                name = class_name.strip()
                if not name:
                    continue
                if isinstance(class_data, dict):
                    defined_in_sources = class_data.get("definedInSources")
                    if isinstance(defined_in_sources, list):
                        normalized_defined_in_sources = {
                            str(defined_source).strip().upper() for defined_source in defined_in_sources
                        }
                        if normalized_source_key and normalized_source_key not in normalized_defined_in_sources:
                            continue
                elif isinstance(class_data, bool):
                    if not class_data:
                        continue
                else:
                    continue
                normalized_source_class_names.append(name)
            if normalized_source_class_names:
                bucket = class_lists.setdefault(normalized_class_source_id, [])
                for class_name in normalized_source_class_names:
                    if class_name not in bucket:
                        bucket.append(class_name)

        raw_classes = self._clean_data(raw_entry.get("classes"))
        if isinstance(raw_classes, dict):
            from_class_list = list(raw_classes.get("fromClassList") or [])
            for entry in from_class_list:
                if not isinstance(entry, dict):
                    continue
                class_name = str(entry.get("name") or "").strip()
                class_source_id = str(entry.get("source") or "PHB").strip().upper()
                if not class_name:
                    continue
                bucket = class_lists.setdefault(class_source_id, [])
                if class_name not in bucket:
                    bucket.append(class_name)

        return class_lists

    def _build_spell_lookup_keys(self, raw_entry: dict[str, Any]) -> list[str]:
        raw_name = str(raw_entry.get("name") or "").strip()
        lower_name = raw_name.lower().strip()
        candidate_keys: list[str] = [
            normalize_lookup(raw_name),
            lower_name,
            " ".join(lower_name.split()),
        ]
        seen = set()
        deduped_keys: list[str] = []
        for key in candidate_keys:
            if not key or key in seen:
                continue
            seen.add(key)
            deduped_keys.append(key)
        return deduped_keys

    def _load_generated_spell_source_lookup(self) -> dict[str, Any]:
        if self._spell_source_lookup_cache is not None:
            return self._spell_source_lookup_cache
        lookup_path = self.data_root / "data" / "generated" / "gendata-spell-source-lookup.json"
        if not self._source_json_exists(lookup_path):
            self._spell_source_lookup_cache = {}
            return self._spell_source_lookup_cache
        payload = self._read_source_json(lookup_path)
        self._spell_source_lookup_cache = payload if isinstance(payload, dict) else {}
        return self._spell_source_lookup_cache

    def _build_monster_content(self, raw_entry: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], str]:
        metadata = {
            "size": self._clean_data(raw_entry.get("size")),
            "type": self._clean_data(raw_entry.get("type")),
            "group": self._clean_data(raw_entry.get("group")),
            "alignment": self._clean_data(raw_entry.get("alignment")),
            "ac": self._clean_data(raw_entry.get("ac")),
            "hp": self._clean_data(raw_entry.get("hp")),
            "speed": self._clean_data(raw_entry.get("speed")),
            "abilities": {
                "str": raw_entry.get("str"),
                "dex": raw_entry.get("dex"),
                "con": raw_entry.get("con"),
                "int": raw_entry.get("int"),
                "wis": raw_entry.get("wis"),
                "cha": raw_entry.get("cha"),
            },
            "saving_throws": self._clean_data(raw_entry.get("save")),
            "skills": self._clean_data(raw_entry.get("skill")),
            "vulnerable": self._clean_data(raw_entry.get("vulnerable")),
            "resist": self._clean_data(raw_entry.get("resist")),
            "immune": self._clean_data(raw_entry.get("immune")),
            "condition_immune": self._clean_data(raw_entry.get("conditionImmune")),
            "senses": self._clean_data(raw_entry.get("senses")),
            "passive": raw_entry.get("passive"),
            "languages": self._clean_data(raw_entry.get("languages")),
            "cr": self._clean_data(raw_entry.get("cr")),
        }
        body = {
            "traits": self._clean_data(raw_entry.get("trait")),
            "actions": self._clean_data(raw_entry.get("action")),
            "bonus_actions": self._clean_data(raw_entry.get("bonus")),
            "reactions": self._clean_data(raw_entry.get("reaction")),
            "legendary_actions": self._clean_data(raw_entry.get("legendary")),
            "mythic_actions": self._clean_data(raw_entry.get("mythic")),
        }
        import_facts = {**raw_entry, "saving_throws": raw_entry.get("save"), "skills": raw_entry.get("skill")}
        metadata_pairs = self._monster_reference_facts(import_facts)
        sections = self._monster_reference_sections(metadata, body)
        rendered_html = self._render_entry_html(metadata_pairs=metadata_pairs, sections=sections)
        return metadata, body, rendered_html

    def _monster_reference_facts(self, metadata: dict[str, Any], *, complete: bool = False) -> list[tuple[str, str]]:
        facts = [
            ("Size", self._format_size_list(metadata.get("size"))),
            ("Creature Type", self._format_creature_type(metadata.get("type"))),
            ("Alignment", self._format_alignment(metadata.get("alignment"))),
            ("Armor Class", self._format_monster_ac(metadata.get("ac"), complete=complete)),
            ("Hit Points", self._format_monster_hp(metadata.get("hp"), complete=complete)),
            ("Speed", self._format_monster_speed(metadata.get("speed"), complete=complete)),
            ("Saving Throws", self._format_dict_bonus_list(metadata.get("saving_throws"))),
            ("Skills", self._format_dict_bonus_list(metadata.get("skills"))),
            ("Senses", self._format_monster_senses(metadata.get("senses"), metadata.get("passive"))),
            ("Languages", self._format_compact_value(metadata.get("languages"))),
            ("Challenge", self._format_monster_cr(metadata.get("cr"))),
        ]
        if complete:
            facts.extend((label, self._format_compact_value(metadata.get(key))) for key, label in (
                ("group", "Group"), ("initiative", "Initiative"),
            ))
            for key, label in (("vulnerable", "Damage Vulnerabilities"), ("resist", "Damage Resistances"),
                               ("immune", "Damage Immunities"), ("condition_immune", "Condition Immunities")):
                facts.append((label, self._format_monster_defense(metadata.get(key), key)))
        return facts

    def _monster_reference_sections(self, metadata, body, *, complete=False):
        sections = [("Ability Scores", metadata.get("abilities"))]
        sections.extend((label, body.get(key)) for key, label in (
            ("traits", "Traits"), ("actions", "Actions"), ("bonus_actions", "Bonus Actions"),
            ("reactions", "Reactions"), ("legendary_actions", "Legendary Actions"), ("mythic_actions", "Mythic Actions"),
        ))
        if complete:
            sections.extend((label, body.get(key) or metadata.get(key)) for key, label in (
                ("lair_actions", "Lair Actions"), ("regional_effects", "Regional Effects"),
            ))
        return sections

    def render_stored_monster_reference(self, entry) -> str:
        """Render the saved D&D monster fields and preserve any distinct source text."""
        from .rich_text import sanitize_rich_html

        metadata, body = entry.metadata, entry.body
        normalized = self._render_entry_html(
            metadata_pairs=self._monster_reference_facts(metadata, complete=True),
            sections=self._monster_reference_sections(metadata, body, complete=True),
        )
        stored = entry.rendered_html
        if not stored or not normalized:
            return normalized or stored
        generated = self._render_entry_html(metadata_pairs=self._monster_reference_facts(metadata),
                                            sections=self._monster_reference_sections(metadata, body))
        # JSON storage sorts object keys, while the importer preserves the input
        # order of saving throws and skills. Compare their displayed values as
        # sets of entries without obscuring any other authored changes.
        unordered_facts = r"(<p><strong>(?:Saving Throws|Skills):</strong> <span>)([^<]*)(</span></p>)"

        def compare_html(html: str) -> str:
            def order_fact_values(match: re.Match[str]) -> str:
                return match[1] + ", ".join(sorted(match[2].split(", "))) + match[3]

            return re.sub(unordered_facts, order_fact_values, html)

        canonical = compare_html(stored)
        if any(canonical == compare_html(sanitize_rich_html(html)) for html in (generated, normalized)):
            return normalized
        return normalized + '\n<section><h2>Saved source text</h2>' + stored + '</section>'

    def _build_generic_content(
        self,
        entry_type: str,
        raw_entry: dict[str, Any],
    ) -> tuple[dict[str, Any], dict[str, Any], str]:
        metadata: dict[str, Any]
        metadata_pairs: list[tuple[str, str]]
        if entry_type == "item":
            item_damage = self._format_item_damage(raw_entry)
            item_properties = self._format_weapon_properties(raw_entry.get("property"))
            metadata = {
                "type": self._clean_data(raw_entry.get("type")),
                "rarity": self._clean_data(raw_entry.get("rarity")),
                "attunement": self._clean_data(raw_entry.get("reqAttune")),
                "weight": raw_entry.get("weight"),
                "base_item": self._clean_data(raw_entry.get("baseItem")),
                "weapon_category": self._clean_data(raw_entry.get("weaponCategory")),
                "damage": item_damage,
                "dmg1": self._clean_data(raw_entry.get("dmg1")),
                "versatile_damage": self._clean_data(raw_entry.get("dmg2")),
                "damage_type": self._clean_data(raw_entry.get("dmgType")),
                "range": self._clean_data(raw_entry.get("range")),
                "properties": self._clean_data(raw_entry.get("property")),
                "ac": raw_entry.get("ac"),
                "armor": bool(raw_entry.get("armor")),
                "strength": self._clean_data(raw_entry.get("strength")),
                "stealth_disadvantage": bool(raw_entry.get("stealth")) if raw_entry.get("stealth") is not None else False,
                "bonus_ac": self._clean_data(raw_entry.get("bonusAc")),
            }
            # Retain present source fields exactly, including unsupported values:
            # a later repair must not lose contradictory evidence and infer a bonus.
            for field in ("bonusSpellAttack", "bonusSpellSaveDc"):
                if field in raw_entry:
                    metadata[field] = copy.deepcopy(raw_entry[field])
            if "native_spellcasting_modifiers" in raw_entry:
                metadata["native_spellcasting_modifiers"] = copy.deepcopy(raw_entry["native_spellcasting_modifiers"])
            if "spellcasting_modifiers" in raw_entry:
                # Raw source extensions are evidence, not already reviewed typed
                # mechanics. Keep them inert, including explicit empty values.
                if ("native_spellcasting_modifiers" in metadata
                        and json.dumps(metadata["native_spellcasting_modifiers"], sort_keys=True, allow_nan=False)
                        != json.dumps(raw_entry["spellcasting_modifiers"], sort_keys=True, allow_nan=False)):
                    raise ValueError("Native spellcasting modifier extensions conflict; reconcile them before import.")
                metadata["native_spellcasting_modifiers"] = copy.deepcopy(raw_entry["spellcasting_modifiers"])
            inert_properties = "native_spell_property_modifiers"
            for property_field in (inert_properties, "spell_property_modifiers"):
                if property_field not in raw_entry:
                    continue
                if (inert_properties in metadata and json.dumps(metadata[inert_properties], sort_keys=True, allow_nan=False)
                        != json.dumps(raw_entry[property_field], sort_keys=True, allow_nan=False)):
                    raise ValueError("Native spell property extensions conflict; reconcile them before import.")
                metadata[inert_properties] = copy.deepcopy(raw_entry[property_field])
            metadata, _ = add_dnd5e_item_spellcasting_metadata(
                metadata, entries=raw_entry.get("entries"), native_fields=raw_entry,
            )
            ammunition = self._ammunition_metadata_for_entry(raw_entry)
            if ammunition is not None:
                metadata["ammunition"] = ammunition
                metadata["bonus_weapon"] = ammunition["tier"]
                metadata["pack_contents"] = (
                    [{
                        "item": f"{ammunition['projectile_name']}|{ammunition['projectile_source']}",
                        "quantity": ammunition["projectiles_per_unit"],
                    }]
                    if ammunition["unit_kind"] == "bundle"
                    else []
                )
            metadata_pairs = [
                ("Item Type", self._format_compact_value(raw_entry.get("type"))),
                ("Rarity", self._format_compact_value(raw_entry.get("rarity"))),
                ("Attunement", self._format_compact_value(raw_entry.get("reqAttune"))),
                ("Weight", self._format_weight(raw_entry.get("weight"))),
                ("Base Item", self._format_compact_value(raw_entry.get("baseItem"))),
                ("Weapon Category", self._format_compact_value(raw_entry.get("weaponCategory"))),
                ("Damage", item_damage),
                ("Versatile Damage", self._format_compact_value(raw_entry.get("dmg2"))),
                ("Range", self._format_compact_value(raw_entry.get("range"))),
                ("Weapon Properties", item_properties),
            ]
        elif entry_type == "background":
            if raw_entry.get("_copy") is not None:
                raise ValueError("Resolve background copy inheritance against its source dataset before import.")
            metadata = {
                "skill_proficiencies": self._clean_data(raw_entry.get("skillProficiencies")),
                "tool_proficiencies": self._clean_data(raw_entry.get("toolProficiencies")),
                "language_proficiencies": self._clean_data(raw_entry.get("languageProficiencies")),
                "starting_equipment": self._clean_data(raw_entry.get("startingEquipment")),
            }
            if raw_entry.get("_background_copy"):
                metadata["background_copy"] = self._clean_data(raw_entry["_background_copy"])
            metadata_pairs = [
                ("Skill Proficiencies", self._format_compact_value(raw_entry.get("skillProficiencies"))),
                ("Tool Proficiencies", self._format_compact_value(raw_entry.get("toolProficiencies"))),
                ("Languages", self._format_compact_value(raw_entry.get("languageProficiencies"))),
                ("Equipment Support", str(dict(raw_entry.get("_background_copy") or {}).get("equipment_note") or "")),
            ]
        elif entry_type == "classfeature":
            metadata = {
                "class_name": self._clean_data(raw_entry.get("className")),
                "class_source": self._clean_data(raw_entry.get("classSource")),
                "level": raw_entry.get("level"),
                "additional_spells": self._clean_data(raw_entry.get("additionalSpells")),
            }
            metadata_pairs = [
                ("Class", self._format_compact_value(raw_entry.get("className"))),
                ("Class Source", self._format_compact_value(raw_entry.get("classSource"))),
                ("Level", self._format_compact_value(raw_entry.get("level"))),
            ]
        elif entry_type == "feat":
            from .character_feat_mechanics import FEAT_STAT_EFFECTS

            metadata = {
                "prerequisite": self._clean_data(raw_entry.get("prerequisite")),
                "category": self._clean_data(raw_entry.get("category")),
                "ability": self._clean_data(raw_entry.get("ability")),
                "skill_proficiencies": self._clean_data(raw_entry.get("skillProficiencies")),
                "tool_proficiencies": self._clean_data(raw_entry.get("toolProficiencies")),
                "language_proficiencies": self._clean_data(raw_entry.get("languageProficiencies")),
                "skill_tool_language_proficiencies": self._clean_data(raw_entry.get("skillToolLanguageProficiencies")),
                "armor_proficiencies": self._clean_data(raw_entry.get("armorProficiencies")),
                "weapon_proficiencies": self._clean_data(raw_entry.get("weaponProficiencies")),
                "saving_throw_proficiencies": self._clean_data(raw_entry.get("savingThrowProficiencies")),
                "expertise": self._clean_data(raw_entry.get("expertise")),
                "senses": self._clean_data(raw_entry.get("senses")),
                "resist": self._clean_data(raw_entry.get("resist")),
                "condition_immune": self._clean_data(raw_entry.get("conditionImmune")),
                "additional_spells": self._clean_data(raw_entry.get("additionalSpells")),
            }
            if "featStatEffects" in raw_entry:
                metadata[FEAT_STAT_EFFECTS] = self._clean_data(raw_entry["featStatEffects"])
            metadata_pairs = [
                ("Prerequisite", self._format_compact_value(raw_entry.get("prerequisite"))),
                ("Category", self._format_compact_value(raw_entry.get("category"))),
                ("Ability Increase", self._format_compact_value(raw_entry.get("ability"))),
            ]
        elif entry_type == "optionalfeature":
            metadata = {
                "feature_type": self._clean_data(raw_entry.get("featureType")),
                "prerequisite": self._clean_data(raw_entry.get("prerequisite")),
                "consumes": self._clean_data(raw_entry.get("consumes")),
            }
            metadata_pairs = [
                ("Feature Type", self._format_compact_value(raw_entry.get("featureType"))),
                ("Prerequisite", self._format_compact_value(raw_entry.get("prerequisite"))),
                ("Consumes", self._format_compact_value(raw_entry.get("consumes"))),
            ]
        elif entry_type == "race":
            metadata = {
                "base_race_name": self._clean_data(raw_entry.get("raceName")),
                "subrace_name": self._clean_data(raw_entry.get("subraceName")),
                "size": self._clean_data(raw_entry.get("size")),
                "speed": self._clean_data(raw_entry.get("speed")),
                "ability": self._clean_data(raw_entry.get("ability")),
                "languages": self._clean_data(raw_entry.get("languageProficiencies")),
                "skill_proficiencies": self._clean_data(raw_entry.get("skillProficiencies")),
                "feats": self._clean_data(raw_entry.get("feats")),
            }
            metadata_pairs = [
                ("Base Race", self._format_compact_value(raw_entry.get("raceName"))),
                ("Subrace", self._format_compact_value(raw_entry.get("subraceName"))),
                ("Size", self._format_size_list(raw_entry.get("size"))),
                ("Speed", self._format_monster_speed(raw_entry.get("speed"))),
                ("Ability Scores", self._format_compact_value(raw_entry.get("ability"))),
                ("Languages", self._format_compact_value(raw_entry.get("languageProficiencies"))),
                ("Skills", self._format_compact_value(raw_entry.get("skillProficiencies"))),
                ("Feats", self._format_compact_value(raw_entry.get("feats"))),
            ]
        elif entry_type == "skill":
            metadata = {"ability": self._clean_data(raw_entry.get("ability"))}
            metadata_pairs = [("Ability", self._format_ability_code(raw_entry.get("ability")))]
        elif entry_type == "sense":
            metadata = {}
            metadata_pairs = []
        elif entry_type == "subclassfeature":
            metadata = {
                "class_name": self._clean_data(raw_entry.get("className")),
                "class_source": self._clean_data(raw_entry.get("classSource")),
                "subclass_name": self._clean_data(raw_entry.get("subclassShortName")),
                "subclass_source": self._clean_data(raw_entry.get("subclassSource")),
                "level": raw_entry.get("level"),
                "additional_spells": self._clean_data(raw_entry.get("additionalSpells")),
            }
            metadata_pairs = [
                ("Class", self._format_compact_value(raw_entry.get("className"))),
                ("Subclass", self._format_compact_value(raw_entry.get("subclassShortName"))),
                ("Level", self._format_compact_value(raw_entry.get("level"))),
            ]
        elif entry_type == "action":
            metadata = {"time": self._clean_data(raw_entry.get("time"))}
            metadata_pairs = [("Time", self._format_spell_time(raw_entry.get("time")))]
        elif entry_type == "variantrule":
            metadata = {"rule_type": self._clean_data(raw_entry.get("ruleType"))}
            metadata_pairs = [("Rule Type", self._format_compact_value(raw_entry.get("ruleType")))]
        else:
            metadata = {}
            metadata_pairs = []

        if entry_type in {"classfeature", "subclassfeature"}:
            from .character_feature_proficiency_grants import normalize_metadata
            for native, imported in {
                    "skill_proficiencies": "skillProficiencies", "tool_proficiencies": "toolProficiencies",
                    "armor_proficiencies": "armorProficiencies", "weapon_proficiencies": "weaponProficiencies",
                    "language_proficiencies": "languageProficiencies", "expertise": "expertise"}.items():
                if imported in raw_entry:
                    metadata[native] = self._clean_data(raw_entry[imported])
            metadata = normalize_metadata(metadata)
        if entry_type == "classfeature":
            feature_values = import_feature_values(raw_entry)
            if feature_values is not None:
                metadata[FEATURE_VALUES_FIELD] = feature_values
            from .systems_feature_capacities import import_feature_capacity, FIELD as CAPACITY_FIELD
            capacity = import_feature_capacity(raw_entry)
            if capacity is not None:
                metadata[CAPACITY_FIELD] = capacity
        body = {"entries": self._clean_data(raw_entry.get("entries"))}
        rendered_html = self._render_entry_html(
            metadata_pairs=metadata_pairs,
            sections=[("Rules Text", body["entries"])],
        )
        return metadata, body, rendered_html

    def _build_entry_identity_seed(self, entry_type: str, raw_entry: dict[str, Any]) -> str:
        title = str(raw_entry.get("name", "")).strip()
        parts = [normalize_lookup(title) or slugify(title) or "entry"]
        if entry_type == "subclass":
            parts.extend(
                (
                    normalize_lookup(str(raw_entry.get("className", "") or "")),
                    normalize_lookup(str(raw_entry.get("classSource", "") or "")),
                )
            )
        elif entry_type == "classfeature":
            parts.extend(
                (
                    normalize_lookup(str(raw_entry.get("className", "") or "")),
                    normalize_lookup(str(raw_entry.get("classSource", "") or "")),
                    normalize_lookup(str(raw_entry.get("level", "") or "")),
                )
            )
        elif entry_type == "subclassfeature":
            parts.extend(
                (
                    normalize_lookup(str(raw_entry.get("className", "") or "")),
                    normalize_lookup(str(raw_entry.get("classSource", "") or "")),
                    normalize_lookup(str(raw_entry.get("subclassShortName", "") or "")),
                    normalize_lookup(str(raw_entry.get("subclassSource", "") or "")),
                    normalize_lookup(str(raw_entry.get("level", "") or "")),
                )
            )
        return "-".join(part for part in parts if part)

    def _build_feature_progression_sections(self, feature_refs: Any) -> list[dict[str, Any]]:
        if not isinstance(feature_refs, list):
            return []
        grouped: dict[str, list[str]] = {}
        for value in feature_refs:
            label = self._format_feature_reference(value)
            if not label:
                continue
            level = self._extract_feature_reference_level(value) or "Other"
            grouped.setdefault(level, []).append(label)
        rows: list[dict[str, Any]] = []
        for level in sorted(grouped.keys(), key=self._feature_level_sort_key):
            rows.append({"name": f"Level {level}" if level != "Other" else "Other", "entries": grouped[level]})
        return rows

    def _build_class_starting_proficiencies_section(self, value: Any) -> list[dict[str, Any]]:
        if not isinstance(value, dict):
            return []
        rows = [
            ("Armor", value.get("armor")),
            ("Weapons", value.get("weapons")),
            ("Tools", value.get("tools")),
            ("Skills", value.get("skills")),
        ]
        return self._build_named_entry_items(rows, collapse_simple_lists=True)

    def _build_class_starting_equipment_section(self, value: Any) -> list[dict[str, Any]]:
        if not isinstance(value, dict):
            return []
        rows = [
            ("Default Equipment", value.get("default")),
            ("Gold Alternative", value.get("goldAlternative")),
        ]
        return self._build_named_entry_items(rows)

    def _build_optionalfeature_progression_section(self, value: Any) -> list[dict[str, Any]]:
        if not isinstance(value, list):
            return []
        rows: list[dict[str, Any]] = []
        for item in value:
            if not isinstance(item, dict):
                continue
            label = self._clean_text(str(item.get("name", "") or "")) or "Optional Feature Progression"
            detail_lines: list[str] = []
            feature_type = self._format_compact_value(item.get("featureType"))
            if feature_type:
                detail_lines.append(f"Feature Type: {feature_type}")
            progression = item.get("progression")
            if isinstance(progression, dict) and progression:
                progression_parts = [
                    f"Level {level}: {self._format_compact_value(count)}"
                    for level, count in sorted(progression.items(), key=lambda pair: self._feature_level_sort_key(pair[0]))
                ]
                if progression_parts:
                    detail_lines.append("Progression: " + ", ".join(progression_parts))
            rows.append({"name": label, "entries": detail_lines})
        return rows

    def _build_multiclassing_section(self, value: Any) -> list[dict[str, Any]]:
        if not isinstance(value, dict):
            return []
        rows = [
            ("Requirements", value.get("requirements")),
            ("Proficiencies Gained", value.get("proficienciesGained")),
        ]
        return self._build_named_entry_items(rows)

    def _build_named_entry_items(
        self,
        rows: list[tuple[str, Any]],
        *,
        collapse_simple_lists: bool = False,
    ) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for name, entry_value in rows:
            cleaned_value = self._clean_data(entry_value)
            if cleaned_value in (None, "", [], {}):
                continue
            if collapse_simple_lists:
                cleaned_value = self._collapse_simple_scalar_list(cleaned_value)
            items.append({"name": name, "entries": cleaned_value})
        return items

    def _collapse_simple_scalar_list(self, value: Any) -> Any:
        if not isinstance(value, list):
            return value
        if not value:
            return value
        if any(isinstance(item, (dict, list)) for item in value):
            return value
        rendered_items = [self._format_compact_value(item) for item in value]
        rendered_items = [item for item in rendered_items if item]
        return ", ".join(rendered_items) if rendered_items else value

    def _format_feature_reference(self, value: Any) -> str:
        if isinstance(value, str):
            parts = [part.strip() for part in value.split("|")]
            return self._clean_text(parts[0]) if parts and parts[0].strip() else self._clean_text(value)
        if isinstance(value, dict):
            raw_reference = (
                value.get("classFeature")
                or value.get("subclassFeature")
                or value.get("optionalfeature")
            )
            label = self._format_feature_reference(raw_reference)
            if not label:
                label = self._clean_text(self._format_compact_value(value))
            if value.get("gainSubclassFeature"):
                return f"{label} (choose subclass feature)"
            return label
        return self._clean_text(self._format_compact_value(value))

    def _extract_feature_reference_level(self, value: Any) -> str | None:
        raw_reference = ""
        if isinstance(value, str):
            raw_reference = value
        elif isinstance(value, dict):
            raw_reference = (
                str(value.get("classFeature", "") or "")
                or str(value.get("subclassFeature", "") or "")
                or str(value.get("optionalfeature", "") or "")
            )
        if not raw_reference:
            return None
        for part in reversed([segment.strip() for segment in raw_reference.split("|")]):
            if part.isdigit():
                return part
        return None

    def _feature_level_sort_key(self, value: Any) -> tuple[int, str]:
        text = str(value or "").strip()
        if text.isdigit():
            return (0, f"{int(text):03d}")
        return (1, text.lower())

    def _render_entry_html(
        self,
        *,
        metadata_pairs: list[tuple[str, str]],
        sections: list[tuple[str, Any]],
        section_anchor_path: tuple[str, ...] | None = None,
    ) -> str:
        parts: list[str] = []
        filtered_pairs = [(label, value) for label, value in metadata_pairs if value]
        if filtered_pairs:
            parts.append('<section class="systems-entry-summary">')
            for label, value in filtered_pairs:
                parts.append(
                    f'<p><strong>{escape(label)}:</strong> <span>{escape(value)}</span></p>'
                )
            parts.append("</section>")

        for section_title, section_value in sections:
            if not section_value:
                continue
            parts.append("<section>")
            parts.append(f"<h2>{escape(section_title)}</h2>")
            parts.append(
                self._render_content_block(
                    section_value,
                    heading_level=3,
                    section_anchor_path=section_anchor_path,
                )
            )
            parts.append("</section>")
        return "\n".join(parts)

    def _render_content_block(
        self,
        value: Any,
        *,
        heading_level: int,
        section_anchor_path: tuple[str, ...] | None = None,
    ) -> str:
        if value is None:
            return ""
        if isinstance(value, str):
            cleaned = self._clean_text(value)
            return f"<p>{escape(cleaned)}</p>" if cleaned else ""
        if isinstance(value, (int, float)):
            return f"<p>{escape(str(value))}</p>"
        if isinstance(value, list):
            return "\n".join(
                block
                for item in value
                for block in [
                    self._render_content_block(
                        item,
                        heading_level=heading_level,
                        section_anchor_path=section_anchor_path,
                    )
                ]
                if block
            )
        if isinstance(value, dict):
            value_type = str(value.get("type", "") or "")
            if self._looks_like_ability_block(value):
                return self._render_ability_scores(value)
            if value_type == "list":
                items = value.get("items", [])
                if not isinstance(items, list):
                    return ""
                list_items = [
                    self._render_list_item(
                        item,
                        heading_level=heading_level,
                        section_anchor_path=section_anchor_path,
                    )
                    for item in items
                ]
                list_items = [item for item in list_items if item]
                if not list_items:
                    return ""
                return "<ul>" + "".join(f"<li>{item}</li>" for item in list_items) + "</ul>"
            if value_type == "options":
                option_items = value.get("entries", [])
                if not isinstance(option_items, list):
                    return ""
                intro_parts: list[str] = []
                count = value.get("count")
                if count not in (None, ""):
                    intro_parts.append(
                        f"<p>Choose {escape(str(count))} option{'s' if str(count) != '1' else ''}:</p>"
                    )
                list_items = [
                    self._render_list_item(
                        item,
                        heading_level=heading_level,
                        section_anchor_path=section_anchor_path,
                    )
                    for item in option_items
                ]
                list_items = [item for item in list_items if item]
                if list_items:
                    intro_parts.append("<ul>" + "".join(f"<li>{item}</li>" for item in list_items) + "</ul>")
                return "".join(intro_parts)
            if value_type == "table":
                return self._render_table(value)
            if value_type.lower() == "abilitygeneric":
                text = self._clean_text(str(value.get("text", "") or ""))
                return f"<p>{escape(text)}</p>" if text else ""
            if value_type.lower() in {"abilitydc", "abilityattackmod"}:
                return self._render_ability_formula(value)
            if value_type.lower() in {"refclassfeature", "refoptionalfeature", "refsubclassfeature"}:
                reference_label = self._render_reference_label(value)
                return f"<p>{escape(reference_label)}</p>" if reference_label else ""
            name = self._clean_text(str(value.get("name", "") or ""))
            entries = value.get("entries")
            entry_value = entries if entries is not None else value.get("entry")
            current_anchor_path = section_anchor_path
            is_book_navigation_section = bool(section_anchor_path is not None and self._is_book_navigation_section(value) and name)
            if is_book_navigation_section:
                current_anchor_path = (*section_anchor_path, name)
            rendered_entries = self._render_content_block(
                entry_value,
                heading_level=min(heading_level + 1, 6),
                section_anchor_path=current_anchor_path,
            )
            if name and rendered_entries:
                heading_tag = f"h{heading_level}"
                if is_book_navigation_section and current_anchor_path:
                    section_anchor = self._build_book_section_anchor(current_anchor_path)
                    return (
                        f'<section id="{escape(section_anchor)}" class="systems-book-section">'
                        f"<{heading_tag}>{escape(name)}</{heading_tag}>"
                        f"{rendered_entries}</section>"
                    )
                return f"<section><{heading_tag}>{escape(name)}</{heading_tag}>{rendered_entries}</section>"
            if name:
                return f"<p><strong>{escape(name)}.</strong></p>"
            if rendered_entries:
                return rendered_entries
        return f"<p>{escape(self._clean_text(self._format_compact_value(value)))}</p>"

    def _render_list_item(
        self,
        item: Any,
        *,
        heading_level: int,
        section_anchor_path: tuple[str, ...] | None = None,
    ) -> str:
        if isinstance(item, dict) and str(item.get("type", "") or "") == "item":
            name = self._clean_text(str(item.get("name", "") or ""))
            entry_value = item.get("entry", item.get("entries"))
            entry_text = self._strip_outer_paragraph(
                self._render_content_block(
                    entry_value,
                    heading_level=heading_level,
                    section_anchor_path=section_anchor_path,
                )
            )
            if name and entry_text:
                return f"<strong>{escape(name)}</strong> {entry_text}"
            if name:
                return f"<strong>{escape(name)}</strong>"
            return entry_text
        return self._strip_outer_paragraph(
            self._render_content_block(
                item,
                heading_level=heading_level,
                section_anchor_path=section_anchor_path,
            )
        )

    def _render_reference_label(self, value: dict[str, Any]) -> str:
        for key in ("optionalfeature", "classFeature", "subclassFeature"):
            raw_reference = value.get(key)
            if raw_reference:
                return self._format_feature_reference(raw_reference)
        return ""

    def _render_table(self, value: dict[str, Any]) -> str:
        headers = value.get("colLabels", [])
        rows = value.get("rows", [])
        if not isinstance(rows, list):
            return ""
        parts = ['<div class="table-scroll"><table>']
        caption = self._clean_text(str(value.get("caption", "") or ""))
        if caption:
            parts.append(f"<caption>{escape(caption)}</caption>")
        if isinstance(headers, list) and headers:
            parts.append("<thead><tr>")
            for header in headers:
                parts.append(f"<th>{escape(self._clean_text(self._format_compact_value(header)))}</th>")
            parts.append("</tr></thead>")
        parts.append("<tbody>")
        for row in rows:
            if not isinstance(row, list):
                continue
            parts.append("<tr>")
            for cell in row:
                parts.append(f"<td>{escape(self._clean_text(self._format_compact_value(cell)))}</td>")
            parts.append("</tr>")
        parts.append("</tbody></table></div>")
        return "".join(parts)

    def _render_ability_scores(self, value: dict[str, Any]) -> str:
        headers = []
        cells = []
        for ability in ("str", "dex", "con", "int", "wis", "cha"):
            score = value.get(ability)
            if score is None:
                continue
            headers.append(f"<th>{ABILITY_LABELS[ability]}</th>")
            cells.append(f"<td>{escape(str(score))}</td>")
        if not headers:
            return ""
        return (
            '<div class="table-scroll"><table>'
            + "<thead><tr>"
            + "".join(headers)
            + "</tr></thead><tbody><tr>"
            + "".join(cells)
            + "</tr></tbody></table></div>"
        )

    def _render_ability_formula(self, value: dict[str, Any]) -> str:
        value_type = str(value.get("type", "") or "").strip().lower()
        name = self._clean_text(str(value.get("name", "") or "")) or "Spell"
        ability_phrase = self._format_ability_attribute_phrase(value.get("attributes"))
        if value_type == "abilitydc":
            formula = (
                f"8 + your proficiency bonus + your {ability_phrase} modifier"
                if ability_phrase
                else "8 + your proficiency bonus + your spellcasting ability modifier"
            )
            return f"<p><strong>{escape(name)} save DC:</strong> {escape(formula)}</p>"
        if value_type == "abilityattackmod":
            formula = (
                f"your proficiency bonus + your {ability_phrase} modifier"
                if ability_phrase
                else "your proficiency bonus + your spellcasting ability modifier"
            )
            return f"<p><strong>{escape(name)} attack modifier:</strong> {escape(formula)}</p>"
        return ""

    def _format_ability_attribute_phrase(self, value: Any) -> str:
        if isinstance(value, list):
            labels = [
                ABILITY_NAME_LABELS.get(str(item or "").strip().lower(), str(item or "").strip())
                for item in value
                if str(item or "").strip()
            ]
        elif value is None:
            labels = []
        else:
            raw_value = str(value or "").strip()
            labels = [ABILITY_NAME_LABELS.get(raw_value.lower(), raw_value)] if raw_value else []
        if not labels:
            return ""
        if len(labels) == 1:
            return labels[0]
        if len(labels) == 2:
            return f"{labels[0]} or {labels[1]}"
        return ", ".join(labels[:-1]) + f", or {labels[-1]}"

    def _looks_like_ability_block(self, value: dict[str, Any]) -> bool:
        return any(key in value for key in ("str", "dex", "con", "int", "wis", "cha"))

    def _strip_outer_paragraph(self, html: str) -> str:
        cleaned = html.strip()
        if cleaned.startswith("<p>") and cleaned.endswith("</p>"):
            return cleaned[3:-4].strip()
        return cleaned

    def _clean_data(self, value: Any) -> Any:
        if isinstance(value, dict):
            if str(value.get("type", "") or "").strip().lower() == "image":
                return None
            cleaned: dict[str, Any] = {}
            for key, nested_value in value.items():
                if key in EXCLUDED_MEDIA_KEYS:
                    continue
                rendered_value = self._clean_data(nested_value)
                if rendered_value in (None, "", [], {}):
                    continue
                cleaned[key] = rendered_value
            return cleaned
        if isinstance(value, list):
            cleaned_list = []
            for item in value:
                rendered_item = self._clean_data(item)
                if rendered_item in (None, "", [], {}):
                    continue
                cleaned_list.append(rendered_item)
            return cleaned_list
        return value

    def _extract_book_headers(self, value: Any) -> list[str]:
        if not isinstance(value, list):
            return []
        headers: list[str] = []
        for item in value:
            if isinstance(item, str):
                header = self._clean_text(item)
            elif isinstance(item, dict):
                header = self._clean_text(str(item.get("header", "") or ""))
            else:
                header = ""
            if header:
                headers.append(header)
        return headers

    def _build_book_section_outline(self, value: Any) -> list[dict[str, Any]]:
        outline: list[dict[str, Any]] = []
        self._collect_book_section_outline(value, outline=outline, parent_path=())
        return outline

    def _collect_book_section_outline(
        self,
        value: Any,
        *,
        outline: list[dict[str, Any]],
        parent_path: tuple[str, ...],
    ) -> None:
        if value is None:
            return
        if isinstance(value, list):
            for item in value:
                self._collect_book_section_outline(item, outline=outline, parent_path=parent_path)
            return
        if not isinstance(value, dict):
            return

        current_path = parent_path
        if self._is_book_navigation_section(value):
            name = self._clean_text(str(value.get("name", "") or ""))
            current_path = (*parent_path, name)
            depth = len(current_path)
            if depth <= BOOK_SECTION_OUTLINE_MAX_DEPTH:
                outline_item: dict[str, Any] = {
                    "title": name,
                    "anchor": self._build_book_section_anchor(current_path),
                    "depth": depth,
                }
                page = value.get("page")
                if page not in (None, ""):
                    outline_item["page"] = page
                outline.append(outline_item)

        value_type = str(value.get("type", "") or "").strip().lower()
        nested_values: list[Any] = []
        if value_type == "list":
            nested_values.append(value.get("items"))
        elif value_type == "options":
            nested_values.append(value.get("entries"))
        else:
            if value.get("entries") is not None:
                nested_values.append(value.get("entries"))
            elif value.get("entry") is not None:
                nested_values.append(value.get("entry"))
        for nested_value in nested_values:
            self._collect_book_section_outline(nested_value, outline=outline, parent_path=current_path)

    def _is_book_navigation_section(self, value: Any) -> bool:
        if not isinstance(value, dict):
            return False
        value_type = str(value.get("type", "") or "").strip().lower()
        if value_type not in {"", "section", "entries"}:
            return False
        if not self._clean_text(str(value.get("name", "") or "")):
            return False
        return value.get("entries") is not None or value.get("entry") is not None

    def _build_book_section_anchor(self, path: tuple[str, ...]) -> str:
        parts: list[str] = []
        for item in path:
            cleaned_item = self._clean_text(str(item or ""))
            if not cleaned_item:
                continue
            anchor_part = slugify(cleaned_item).replace("/", "-") or normalize_lookup(cleaned_item)
            if anchor_part:
                parts.append(anchor_part)
        return "--".join(parts) or "book-section"

    def _format_book_section_label(self, value: Any) -> str:
        if not isinstance(value, dict):
            return ""
        section_type = str(value.get("type", "") or "").strip().lower()
        identifier = str(value.get("identifier", "") or "").strip()
        if not identifier:
            return ""
        if section_type == "chapter":
            return f"Chapter {identifier}"
        if section_type == "appendix":
            return f"Appendix {identifier}"
        return self._clean_text(identifier)

    def _extract_text(self, value: Any) -> str:
        if value is None:
            return ""
        if isinstance(value, str):
            return self._clean_text(value)
        if isinstance(value, list):
            return " ".join(filter(None, (self._extract_text(item) for item in value))).strip()
        if isinstance(value, dict):
            parts = []
            for key, nested_value in value.items():
                if key in {"type", "style", "data"}:
                    continue
                extracted = self._extract_text(nested_value)
                if extracted:
                    parts.append(extracted)
            return " ".join(parts).strip()
        return str(value)

    def _clean_text(self, value: str) -> str:
        stripped = self._strip_inline_tags(value)
        return re.sub(r"\s+", " ", stripped).strip()

    def _strip_inline_tags(self, value: str) -> str:
        rendered = str(value or "")
        while True:
            updated = INLINE_TAG_PATTERN.sub(self._replace_inline_tag, rendered)
            if updated == rendered:
                return updated
            rendered = updated

    def _replace_inline_tag(self, match: re.Match[str]) -> str:
        body = match.group(1).strip()
        tag, _, remainder = body.partition(" ")
        normalized_tag = tag.lower()
        raw_text = remainder.strip()
        primary_text = raw_text.split("|", 1)[0].strip()
        if normalized_tag == "atk":
            return ATTACK_TAG_LABELS.get(raw_text.lower(), primary_text or raw_text)
        if normalized_tag == "hit":
            if not primary_text:
                return ""
            if primary_text.startswith(("+", "-")):
                return primary_text
            return f"+{primary_text}"
        if normalized_tag == "h":
            return "Hit:"
        if normalized_tag == "dc":
            return f"DC {primary_text}"
        if normalized_tag in {"damage", "dice", "chance", "recharge", "skill", "condition", "status", "disease"}:
            return primary_text
        if normalized_tag in {
            "action",
            "background",
            "book",
            "class",
            "classfeature",
            "creature",
            "deity",
            "feat",
            "filter",
            "item",
            "language",
            "object",
            "optfeature",
            "race",
            "sense",
            "spell",
            "table",
            "trap",
            "variantrule",
            "vehicle",
        }:
            return primary_text
        return primary_text or raw_text or normalized_tag

    def _normalize_entry_types(self, entry_types: list[str] | None) -> list[str]:
        if not entry_types:
            return list(SUPPORTED_ENTRY_TYPES)
        normalized: list[str] = []
        seen: set[str] = set()
        for entry_type in entry_types:
            normalized_type = str(entry_type).strip().lower()
            if normalized_type not in SUPPORTED_ENTRY_TYPES:
                raise ValueError(f"Unsupported entry type: {entry_type}")
            if normalized_type in seen:
                continue
            seen.add(normalized_type)
            normalized.append(normalized_type)
        return normalized

    def _make_unique_identifier(self, base: str, *, used: set[str], page: Any) -> str:
        candidate = base
        if candidate not in used:
            used.add(candidate)
            return candidate
        if page not in (None, ""):
            candidate = f"{base}-p{page}"
            if candidate not in used:
                used.add(candidate)
                return candidate
        suffix = 2
        while True:
            candidate = f"{base}-{suffix}"
            if candidate not in used:
                used.add(candidate)
                return candidate
            suffix += 1

    def _is_player_safe_default(self, source_id: str, entry_type: str) -> bool:
        return source_id in PLAYER_SAFE_SOURCE_IDS and entry_type in PLAYER_SAFE_ENTRY_TYPES

    def _is_dm_heavy(self, source_id: str, entry_type: str) -> bool:
        return entry_type == "monster" or source_id not in PLAYER_SAFE_SOURCE_IDS

    def _format_hit_die(self, value: Any) -> str:
        if not isinstance(value, dict):
            return self._format_compact_value(value)
        number = value.get("number")
        faces = value.get("faces")
        if number in (None, "") or faces in (None, ""):
            return self._format_compact_value(value)
        return f"{number}d{faces}"

    def _format_ability_code(self, value: Any) -> str:
        code = str(value or "").strip().lower()
        return ABILITY_LABELS.get(code, code.upper())

    def _format_ability_code_list(self, value: Any) -> str:
        if isinstance(value, list):
            return ", ".join(
                rendered
                for rendered in (self._format_ability_code(item) for item in value)
                if rendered
            )
        return self._format_ability_code(value)

    def _format_spell_level_school(self, level: Any, school: Any) -> str:
        school_label = SPELL_SCHOOL_LABELS.get(str(school or "").upper(), str(school or "").upper())
        try:
            normalized_level = int(level)
        except (TypeError, ValueError):
            normalized_level = None
        if normalized_level is None:
            return school_label or ""
        if normalized_level == 0:
            return f"Cantrip ({school_label})"
        suffix = "th"
        if normalized_level == 1:
            suffix = "st"
        elif normalized_level == 2:
            suffix = "nd"
        elif normalized_level == 3:
            suffix = "rd"
        return f"{normalized_level}{suffix}-level {school_label}".strip()

    def _format_spell_time(self, value: Any) -> str:
        if not isinstance(value, list):
            return self._format_compact_value(value)
        parts: list[str] = []
        for item in value:
            if not isinstance(item, dict):
                continue
            number = item.get("number")
            unit = str(item.get("unit", "") or "")
            rendered = " ".join(part for part in (str(number) if number is not None else "", unit.replace("_", " ")) if part).strip()
            condition = item.get("condition")
            if condition:
                rendered = f"{rendered}, {self._format_compact_value(condition)}" if rendered else self._format_compact_value(condition)
            if rendered:
                parts.append(rendered)
        return ", ".join(parts)

    def _format_spell_range(self, value: Any) -> str:
        if not isinstance(value, dict):
            return self._format_compact_value(value)
        range_type = str(value.get("type", "") or "").replace("_", " ")
        distance = value.get("distance")
        if not isinstance(distance, dict):
            return range_type.title() if range_type else ""
        amount = distance.get("amount")
        distance_type = str(distance.get("type", "") or "").replace("_", " ")
        if amount is None:
            return distance_type.title() if distance_type else range_type.title()
        return f"{amount} {distance_type}".strip()

    def _format_spell_components(self, value: Any) -> str:
        if not isinstance(value, dict):
            return self._format_compact_value(value)
        parts: list[str] = []
        if value.get("v"):
            parts.append("V")
        if value.get("s"):
            parts.append("S")
        material = value.get("m")
        if isinstance(material, dict):
            material_text = self._format_compact_value(material.get("text"))
            parts.append(f"M ({material_text})" if material_text else "M")
        elif material:
            parts.append(f"M ({self._format_compact_value(material)})")
        return ", ".join(parts)

    def _format_spell_duration(self, value: Any) -> str:
        if not isinstance(value, list):
            return self._format_compact_value(value)
        parts: list[str] = []
        for item in value:
            if not isinstance(item, dict):
                continue
            duration_type = str(item.get("type", "") or "").replace("_", " ")
            if duration_type == "timed":
                duration = item.get("duration", {})
                if isinstance(duration, dict):
                    amount = duration.get("amount")
                    unit = str(duration.get("type", "") or "").replace("_", " ")
                    rendered = " ".join(part for part in (str(amount) if amount is not None else "", unit) if part).strip()
                else:
                    rendered = ""
                if item.get("concentration"):
                    rendered = f"Concentration, up to {rendered}" if rendered else "Concentration"
                parts.append(rendered or duration_type.title())
            else:
                parts.append(duration_type.title())
        return ", ".join(part for part in parts if part)

    def _format_spell_classes(self, value: Any) -> str:
        if not isinstance(value, dict):
            return self._format_compact_value(value)
        class_list = value.get("fromClassList")
        if not isinstance(class_list, list):
            return self._format_compact_value(value)
        names = []
        for item in class_list:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name", "") or "").strip()
            if name:
                names.append(name)
        return ", ".join(names)

    def _format_size_list(self, value: Any) -> str:
        if not isinstance(value, list):
            return self._format_compact_value(value)
        labels = [SIZE_LABELS.get(str(item), str(item)) for item in value]
        return ", ".join(label for label in labels if label)

    def _format_creature_type(self, value: Any) -> str:
        if isinstance(value, str):
            return value.title()
        if isinstance(value, dict):
            creature_type = str(value.get("type", "") or "")
            tags = value.get("tags", [])
            rendered_tags = self._format_compact_value(tags)
            if creature_type and rendered_tags:
                return f"{creature_type.title()} ({rendered_tags})"
            return creature_type.title() or rendered_tags
        return self._format_compact_value(value)

    def _format_alignment(self, value: Any) -> str:
        if isinstance(value, list):
            labels = [ALIGNMENT_LABELS.get(str(item), str(item)) for item in value]
            return " ".join(label for label in labels if label).strip()
        return self._format_compact_value(value)

    def _format_monster_ac(self, value: Any, *, complete: bool = False) -> str:
        if not isinstance(value, list):
            return self._format_compact_value(value)
        parts: list[str] = []
        for item in value:
            if isinstance(item, (int, float)):
                parts.append(str(item))
                continue
            if not isinstance(item, dict):
                continue
            ac_value = item.get("ac")
            from_text = self._format_compact_value(item.get("from"))
            if ac_value is not None and from_text:
                parts.append(f"{ac_value} ({from_text})")
            elif ac_value is not None:
                parts.append(str(ac_value))
            elif complete:
                special = self._format_compact_value(item.get("special"))
                if special:
                    parts.append(special)
            if complete and ac_value is not None:
                qualifiers = [self._format_compact_value(item.get(key)) for key in ("condition", "note")]
                parts[-1] = " ".join((parts[-1], *(text for text in qualifiers if text)))
        return ", ".join(parts)

    def _format_monster_hp(self, value: Any, *, complete: bool = False) -> str:
        if not isinstance(value, dict):
            return self._format_compact_value(value)
        average = value.get("average")
        formula = str(value.get("formula", "") or "").strip()
        if complete and value.get("special"):
            return self._format_compact_value(value["special"])
        if average is not None and formula:
            return f"{average} ({formula})"
        if average is not None:
            return str(average)
        return formula

    def _format_monster_speed(self, value: Any, *, complete: bool = False) -> str:
        if isinstance(value, (int, float)):
            return f"{value} ft."
        if not isinstance(value, dict):
            return self._format_compact_value(value)
        parts: list[str] = []
        for movement_type in ("walk", "burrow", "climb", "fly", "swim"):
            if movement_type not in value:
                continue
            amount = value[movement_type]
            if complete and isinstance(amount, dict) and "number" in amount:
                condition = self._format_compact_value(amount.get("condition"))
                parts.append(f"{movement_type.title()} {amount['number']} ft. {condition}".strip())
                continue
            amount_text = self._format_compact_value(amount)
            if amount_text == "True":
                amount_text = "equal to walking speed"
            elif amount_text and amount_text != "equal to walking speed":
                amount_text = f"{amount_text} ft."
            parts.append(f"{movement_type.title()} {amount_text}".strip())
        if complete:
            if value.get("canHover"):
                parts.append("Can hover")
            if value.get("alternate"):
                parts.append(self._format_compact_value(value["alternate"]))
            if value.get("choose"):
                parts.append(self._format_compact_value(value["choose"]))
        return ", ".join(parts)

    def _format_monster_defense(self, value: Any, key: str) -> str:
        if isinstance(value, list):
            separator = "; " if any(isinstance(item, dict) for item in value) else ", "
            return separator.join(part for item in value if (part := self._format_monster_defense(item, key)))
        if isinstance(value, dict):
            nested_key = "conditionImmune" if key == "condition_immune" and "conditionImmune" in value else key
            if nested_key in value:
                effects = self._format_monster_defense(value[nested_key], key)
                parts = [self._format_compact_value(value.get("preNote")), effects,
                         self._format_compact_value(value.get("note"))]
                return " ".join(part for part in parts if part)
            if value.get("special"):
                return self._format_compact_value(value["special"])
        return self._format_compact_value(value)

    def _format_monster_senses(self, senses: Any, passive: Any) -> str:
        parts = []
        senses_text = self._format_compact_value(senses)
        if senses_text:
            parts.append(senses_text)
        if passive not in (None, ""):
            parts.append(f"passive Perception {passive}")
        return ", ".join(parts)

    def _format_monster_cr(self, value: Any) -> str:
        if isinstance(value, dict):
            cr = value.get("cr")
            xp = value.get("xp")
            if cr is not None and xp is not None:
                return f"{cr} ({xp} XP)"
            if cr is not None:
                return str(cr)
        return self._format_compact_value(value)

    def _format_dict_bonus_list(self, value: Any) -> str:
        if not isinstance(value, dict):
            return self._format_compact_value(value)
        parts = []
        for key, bonus in value.items():
            label = ABILITY_LABELS.get(str(key), str(key).replace("_", " ").title())
            rendered_bonus = str(bonus)
            if rendered_bonus and not rendered_bonus.startswith(("+", "-")) and rendered_bonus.lstrip("0123456789") == "":
                rendered_bonus = f"+{rendered_bonus}"
            parts.append(f"{label} {rendered_bonus}")
        return ", ".join(parts)

    def _format_weight(self, value: Any) -> str:
        if value in (None, ""):
            return ""
        return f"{value} lb."

    def _format_item_damage(self, value: dict[str, Any]) -> str:
        damage = self._format_compact_value(value.get("dmg1"))
        if not damage:
            return ""
        damage_type = str(value.get("dmgType") or "").strip().upper()
        damage_type_label = DAMAGE_TYPE_LABELS.get(damage_type, self._format_compact_value(value.get("dmgType")))
        return " ".join(part for part in (damage, damage_type_label) if part)

    def _format_weapon_properties(self, value: Any) -> str:
        raw_values = value if isinstance(value, list) else [value]
        labels = []
        for raw_value in raw_values:
            clean_value = str(raw_value or "").strip()
            if not clean_value:
                continue
            labels.append(WEAPON_PROPERTY_LABELS.get(clean_value.upper(), clean_value))
        return ", ".join(labels)

    def _format_compact_value(self, value: Any) -> str:
        if value is None:
            return ""
        if isinstance(value, str):
            return self._clean_text(value)
        if isinstance(value, bool):
            return "Yes" if value else "No"
        if isinstance(value, (int, float)):
            return str(value)
        if isinstance(value, list):
            parts = [self._format_compact_value(item) for item in value]
            return ", ".join(part for part in parts if part)
        if isinstance(value, dict):
            parts = []
            for key, nested_value in value.items():
                if key in {"type", "style", "data"}:
                    continue
                rendered_value = self._format_compact_value(nested_value)
                if not rendered_value:
                    continue
                label = str(key).replace("_", " ").title()
                parts.append(f"{label}: {rendered_value}")
            return "; ".join(parts)
        return str(value)
