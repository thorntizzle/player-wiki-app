from __future__ import annotations

from ._native_read_policy import (
    _capture_function_bindings, _capture_function_recipe, _function_binding_groups_match,
    _function_recipe_matches, _function_recipe_group_matches, _group_function_bindings,
    _group_function_recipes,
)
from .character_source_reads import source_active
from .systems_feature_semantics import FeatureSemantics, enabled_source_ids, feature_entries_by_identity

from html import escape
from hashlib import sha256
import json
import logging
import re
import sqlite3
from collections import defaultdict
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import asdict, dataclass, replace
from functools import lru_cache
from pathlib import Path
from types import FunctionType
from typing import Callable, Literal, TypeVar

from flask import current_app, g, has_request_context, request
import markdown

from .auth_store import isoformat, utcnow
from .campaign_page_refresh import CampaignPageReferenceError
from .committed_publication import read_snapshot
from .db import _InstrumentedConnection, get_db
from .campaign_item_mechanics import (
    build_campaign_item_mechanics_metadata,
    campaign_item_character_metadata,
    campaign_item_review_for_metadata,
    interpret_campaign_item_mechanics,
    normalize_explicit_campaign_item_mechanics,
    retained_curated_campaign_item_mechanics,
    normalize_campaign_item_review_status,
    _extract_supported_page_metadata,
)
from .item_spell_support import parse_item_spell_support
from .combat_npc_resources import build_npc_resource_seeds_from_systems_entry
from .mechanics_impact import (
    MechanicsImpactIdentity,
    mechanics_impact_statuses,
    validate_mechanics_impact_statuses,
)
from .character_campaign_options import (
    build_campaign_page_character_option,
    normalize_campaign_base_rule_refs,
    normalize_campaign_overlay_support,
)
from .character_campaign_progression import build_campaign_page_progression_entries
from .character_page_records import list_visible_character_page_records
from .campaign_visibility import (
    VISIBILITY_DM,
    VISIBILITY_PLAYERS,
    VISIBILITY_PRIVATE,
    VISIBILITY_PUBLIC,
    is_valid_visibility,
    most_private_visibility,
    normalize_visibility_choice,
)
from .rich_text import sanitize_nested_html_fields, sanitize_rich_html, sanitize_rich_markdown
from .dnd5e_rules_reference import (
    DND5E_RULES_REFERENCE_SENTINEL_ENTRY_KEY,
    DND5E_RULES_REFERENCE_SOURCE_ID,
    DND5E_RULES_REFERENCE_SOURCE_TITLE,
    DND5E_RULES_REFERENCE_VERSION,
    build_dnd5e_rules_reference_entries,
)
from .repository import normalize_lookup, render_page_content, slugify
from .repository_store import RepositoryStore, play_linked_repository_active
from .source_health import (
    SourceHealthAccessContext,
    SourceHealthReference,
    SourceHealthResolution,
)
from .systems_models import (
    CampaignEntryOverrideRecord,
    CampaignSystemsPolicyRecord,
    RulesReferenceEntry,
    SystemsEntryRecord,
    SystemsLibraryRecord,
    SystemsSearchEntry,
    SystemsSourceRecord,
)
from .systems_store import SystemsStore, reference_catalog_identity, entry_replacement_fields
from .systems_custom_entry_writes import (
    CustomEntryReceipt,
    ItemRefreshTarget, checked_custom_item_page, custom_item_page_refs,
    index_custom_items_by_page, is_custom_campaign_source, is_selectable_campaign_source,
    normalize_custom_entry_type, require_custom_entry_write,
    require_idle_custom_entry_preparation, save_custom_campaign_entry,
    unambiguous_campaign_custom_source_id,
)
from .systems_mutations import (
    PreparedSystemsMutation, SystemsSourcePolicyUpdate, require_source_policy_manager,
    prepare_systems_mutation, resolve_systems_mutation, systems_transaction,
)
from .system_policy import (
    DND_5E_SYSTEM_CODE,
    XIANXIA_SYSTEM_CODE,
    default_systems_library_slug,
    is_dnd_5e_systems_library,
    normalize_system_code,
    character_mechanics_paused,
    resolve_systems_library_slug,
    systems_library_matches_ruleset,
)
from .xianxia_systems_seed import (
    XIANXIA_HOMEBREW_SOURCE_ID,
    XIANXIA_SYSTEMS_SEED_DATA_RELATIVE_PATH,
    XIANXIA_SYSTEMS_SEED_SOURCE_TITLE,
    XIANXIA_SYSTEMS_SEED_STORAGE_STRATEGY,
    XIANXIA_SYSTEMS_SEED_VERSION,
    build_xianxia_systems_seed_entries,
    get_xianxia_entry_facet_definition,
)


logger = logging.getLogger(__name__)


@lru_cache(maxsize=2)
def _packaged_reference_entries(builder):
    return builder()


@lru_cache(maxsize=2)
def _packaged_reference_identity(source_id, builder):
    return reference_catalog_identity(source_id, (
        entry_replacement_fields(entry) for entry in _packaged_reference_entries(builder)
    ))


LICENSE_CLASS_LABELS = {
    "app_reference": "App-authored reference",
    "proprietary_private": "Proprietary - private campaign use",
    "srd_cc": "SRD - Creative Commons",
    "open_license": "Open license",
    "custom_campaign": "Custom campaign",
}

INLINE_TAG_PATTERN = re.compile(r"\{@([^{}]+)\}")

ATTACK_TAG_LABELS = {
    "mw": "Melee Weapon Attack:",
    "rw": "Ranged Weapon Attack:",
    "mw,rw": "Melee or Ranged Weapon Attack:",
    "ms": "Melee Spell Attack:",
    "rs": "Ranged Spell Attack:",
    "ms,rs": "Melee or Ranged Spell Attack:",
}

ARMOR_ITEM_TYPE_CODES = {"LA", "MA", "HA", "S"}
WEAPON_ITEM_TYPE_CODES = {"M", "R"}
PASSIVE_CHECK_SKILL_KEYS = {"insight", "investigation", "perception"}
RULES_REFERENCE_ENTRY_TYPES = ("book", "rule")
RULES_REFERENCE_SEARCH_SCOPE_GLOBAL = "global"
RULES_REFERENCE_SEARCH_SCOPE_SOURCE_ONLY = "source_only"
MECHANICS_IMPACT_CHARACTER_ENTRY_TYPES = frozenset(
    {
        "background",
        "class",
        "classfeature",
        "feat",
        "item",
        "optionalfeature",
        "race",
        "spell",
        "subclass",
        "subclassfeature",
    }
)
MECHANICS_IMPACT_COMBAT_ENTRY_TYPES = frozenset({"action", "condition", "monster", "status"})
MECHANICS_IMPACT_ENTRY_TYPE_LABELS = {
    "action": "Action",
    "background": "Background",
    "class": "Class",
    "classfeature": "Class Feature",
    "condition": "Condition",
    "feat": "Feat",
    "item": "Item",
    "monster": "Monster",
    "optionalfeature": "Optional Feature",
    "race": "Race",
    "spell": "Spell",
    "status": "Status",
    "subclass": "Subclass",
    "subclassfeature": "Subclass Feature",
}
MECHANICS_IMPACT_RULE_METADATA_KEYS = {
    "formula": "formula",
    "formulas": "formulas",
    "rulefacets": "rule_facets",
    "rulekey": "rule_key",
    "sourceprovenance": "source_provenance",
}
MECHANICS_IMPACT_CHARACTER_METADATA_KEYS = {
    "baserulerefs": "base_rule_refs",
    "characteroption": "character_option",
    "characterprogression": "character_progression",
    "derivedstat": "derived_stat",
    "derivedstats": "derived_stats",
    "managedresource": "managed_resource",
    "managedresources": "managed_resources",
    "mechaniceffects": "mechanic_effects",
    "modeledeffects": "modeled_effects",
    "spellmanager": "spell_manager",
    "spellsupport": "spell_support",
}
MECHANICS_IMPACT_COMBAT_METADATA_KEYS = {
    "abilities": "abilities",
    "ac": "ac",
    "action": "action",
    "actions": "actions",
    "bonus": "bonus_action",
    "bonusaction": "bonus_action",
    "bonusactions": "bonus_actions",
    "conditionimmune": "condition_immune",
    "hp": "hp",
    "initiative": "initiative",
    "initiativebonus": "initiative_bonus",
    "lairaction": "lair_action",
    "lairactions": "lair_actions",
    "legendary": "legendary_actions",
    "legendaryaction": "legendary_action",
    "legendaryactions": "legendary_actions",
    "mythic": "mythic_actions",
    "mythicaction": "mythic_action",
    "mythicactions": "mythic_actions",
    "reaction": "reaction",
    "reactions": "reactions",
    "speed": "speed",
    "trait": "trait",
    "traits": "traits",
}
PHB_BOOK_SECTION_RULE_KEY_MAP = {
    # Only link section anchors whose rule identity already exists as a stable RULES entry.
    "2-choose-a-class--hit-points-and-hit-dice": ("hit-points-and-hit-dice",),
    "2-choose-a-class--proficiency-bonus": ("proficiency-bonus",),
    "5-choose-equipment--armor-class": ("armor-class",),
    "ability-scores-and-modifiers": ("ability-scores-and-ability-modifiers",),
    "proficiency-bonus": ("proficiency-bonus",),
    "ability-checks--skills": ("skill-bonuses-and-proficiency",),
    "ability-checks--passive-checks": ("passive-checks",),
    "saving-throws": ("saving-throw-bonuses",),
    "movement--resting": ("hit-points-and-hit-dice",),
    "the-order-of-combat--initiative": ("initiative",),
    "making-an-attack": ("attack-rolls-and-attack-bonus",),
    "making-an-attack--attack-rolls": ("attack-rolls-and-attack-bonus",),
    "damage-and-healing--hit-points": ("hit-points-and-hit-dice",),
    "damage-and-healing--damage-rolls": ("damage-rolls",),
    "damage-and-healing--dropping-to-0-hit-points": ("hit-points-and-hit-dice",),
    "damage-and-healing--temporary-hit-points": ("hit-points-and-hit-dice",),
    "casting-a-spell--saving-throws": ("spell-attacks-and-save-dcs",),
    "casting-a-spell--attack-rolls": ("spell-attacks-and-save-dcs",),
}
BOOK_SECTION_ENTITY_TAG_ENTRY_TYPES = {
    "action": "action",
    "background": "background",
    "class": "class",
    "classfeature": "classfeature",
    "condition": "condition",
    "creature": "monster",
    "disease": "disease",
    "feat": "feat",
    "status": "status",
    "skill": "skill",
    "sense": "sense",
    "spell": "spell",
    "item": "item",
    "monster": "monster",
    "optfeature": "optionalfeature",
    "optionalfeature": "optionalfeature",
    "race": "race",
    "subclass": "subclass",
    "subclassfeature": "subclassfeature",
    "variantrule": "variantrule",
}
BOOK_SECTION_ENTITY_TYPE_ORDER = (
    "condition",
    "disease",
    "status",
    "action",
    "skill",
    "sense",
    "spell",
    "variantrule",
    "feat",
    "item",
    "background",
    "race",
    "class",
    "classfeature",
    "subclass",
    "subclassfeature",
    "monster",
    "optionalfeature",
)
BOOK_SECTION_ENTITY_GROUP_LABELS = {
    "condition": "Conditions",
    "disease": "Diseases",
    "status": "Statuses",
    "action": "Actions",
    "skill": "Skills",
    "sense": "Senses",
    "spell": "Spells",
    "variantrule": "Variant Rules",
    "feat": "Feats",
    "item": "Equipment",
    "background": "Backgrounds",
    "race": "Races",
    "class": "Classes",
    "classfeature": "Class Features",
    "subclass": "Subclasses",
    "subclassfeature": "Subclass Features",
    "monster": "Monsters",
    "optionalfeature": "Optional Features",
}
BOOK_SECTION_ENTITY_SOURCE_FALLBACKS = {
    "MM": {
        "action": ("PHB",),
        "condition": ("PHB",),
        "sense": ("PHB",),
        "skill": ("PHB",),
        "status": ("PHB",),
    },
}


def _normalized_nonempty_tuple(*values: str) -> tuple[str, ...]:
    normalized_values: list[str] = []
    for value in values:
        normalized_value = normalize_lookup(value)
        if normalized_value:
            normalized_values.append(normalized_value)
    return tuple(normalized_values)


VGM_MONSTER_LORE_WRAPPER_MONSTER_MATCHERS = {
    normalize_lookup("Beholders: Bad Dreams Come True"): {
        "group_keys": _normalized_nonempty_tuple("Beholders"),
        "type_keys": (),
        "tag_keys": (),
        "title_keys": _normalized_nonempty_tuple(
            "Beholder",
            "Death Tyrant",
            "Death Kiss",
            "Gauth",
            "Gazer",
            "Spectator",
        ),
        "title_prefix_keys": (),
        "title_suffix_keys": (),
    },
    normalize_lookup("Giants: World Shakers"): {
        "group_keys": (),
        "type_keys": (),
        "tag_keys": _normalized_nonempty_tuple(
            "cloud giant",
            "fire giant",
            "frost giant",
            "hill giant",
            "stone giant",
            "storm giant",
        ),
        "title_keys": _normalized_nonempty_tuple(
            "Cloud Giant",
            "Fire Giant",
            "Frost Giant",
            "Hill Giant",
            "Stone Giant",
            "Storm Giant",
            "Mouth of Grolantor",
        ),
        "title_prefix_keys": _normalized_nonempty_tuple(
            "Cloud Giant",
            "Fire Giant",
            "Frost Giant",
            "Hill Giant",
            "Stone Giant",
            "Storm Giant",
        ),
        "title_suffix_keys": (),
    },
    normalize_lookup("Gnolls: The Insatiable Hunger"): {
        "group_keys": (),
        "type_keys": (),
        "tag_keys": _normalized_nonempty_tuple("gnoll"),
        "title_keys": _normalized_nonempty_tuple("Flind"),
        "title_prefix_keys": _normalized_nonempty_tuple("Gnoll"),
        "title_suffix_keys": (),
    },
    normalize_lookup("Goblinoids: The Conquering Host"): {
        "group_keys": (),
        "type_keys": (),
        "tag_keys": _normalized_nonempty_tuple("goblinoid"),
        "title_keys": (),
        "title_prefix_keys": (),
        "title_suffix_keys": (),
    },
    normalize_lookup("Hags: Dark Sisterhood"): {
        "group_keys": (),
        "type_keys": (),
        "tag_keys": (),
        "title_keys": (),
        "title_prefix_keys": (),
        "title_suffix_keys": _normalized_nonempty_tuple("Hag"),
    },
    normalize_lookup("Kobolds: Little Dragons"): {
        "group_keys": (),
        "type_keys": (),
        "tag_keys": _normalized_nonempty_tuple("kobold"),
        "title_keys": (),
        "title_prefix_keys": _normalized_nonempty_tuple("Kobold"),
        "title_suffix_keys": (),
    },
    normalize_lookup("Mind Flayers: Scourge of Worlds"): {
        "group_keys": (),
        "type_keys": (),
        "tag_keys": (),
        "title_keys": _normalized_nonempty_tuple(
            "Alhoon",
            "Elder Brain",
            "Intellect Devourer",
            "Mind Flayer",
            "Mindwitness",
            "Neothelid",
            "Ulitharid",
        ),
        "title_prefix_keys": _normalized_nonempty_tuple("Mind Flayer"),
        "title_suffix_keys": (),
    },
    normalize_lookup("Orcs: The Godsworn"): {
        "group_keys": (),
        "type_keys": (),
        "tag_keys": _normalized_nonempty_tuple("orc"),
        "title_keys": _normalized_nonempty_tuple("Orc"),
        "title_prefix_keys": (),
        "title_suffix_keys": (),
    },
    normalize_lookup("Yuan-ti: Snake People"): {
        "group_keys": (),
        "type_keys": (),
        "tag_keys": _normalized_nonempty_tuple("yuan-ti"),
        "title_keys": (),
        "title_prefix_keys": _normalized_nonempty_tuple("Yuan-ti"),
        "title_suffix_keys": (),
    },
}
VGM_CHARACTER_RACE_WRAPPER_RACE_MATCHERS = {
    normalize_lookup("Aasimar"): {
        "title_keys": _normalized_nonempty_tuple("Aasimar"),
        "base_race_keys": _normalized_nonempty_tuple("Aasimar"),
    },
    normalize_lookup("Firbolg"): {
        "title_keys": _normalized_nonempty_tuple("Firbolg"),
        "base_race_keys": (),
    },
    normalize_lookup("Goliath"): {
        "title_keys": _normalized_nonempty_tuple("Goliath"),
        "base_race_keys": (),
    },
    normalize_lookup("Kenku"): {
        "title_keys": _normalized_nonempty_tuple("Kenku"),
        "base_race_keys": (),
    },
    normalize_lookup("Lizardfolk"): {
        "title_keys": _normalized_nonempty_tuple("Lizardfolk"),
        "base_race_keys": (),
    },
    normalize_lookup("Tabaxi"): {
        "title_keys": _normalized_nonempty_tuple("Tabaxi"),
        "base_race_keys": (),
    },
    normalize_lookup("Triton"): {
        "title_keys": _normalized_nonempty_tuple("Triton"),
        "base_race_keys": (),
    },
    normalize_lookup("Monstrous Adventurers"): {
        "title_keys": _normalized_nonempty_tuple(
            "Bugbear",
            "Goblin",
            "Hobgoblin",
            "Kobold",
            "Orc",
            "Yuan-ti Pureblood",
        ),
        "base_race_keys": (),
    },
    normalize_lookup("Height and Weight"): {
        "title_keys": _normalized_nonempty_tuple(
            "Aasimar",
            "Firbolg",
            "Triton",
            "Bugbear",
            "Yuan-ti Pureblood",
        ),
        "base_race_keys": (),
    },
}
MTF_ANCESTRY_WRAPPER_RACE_MATCHERS = {
    normalize_lookup("Tiefling Subraces"): {
        "title_keys": (),
        "base_race_keys": _normalized_nonempty_tuple("Tiefling"),
    },
    normalize_lookup("Elf Subraces"): {
        "title_keys": (),
        "base_race_keys": _normalized_nonempty_tuple("Elf"),
    },
    normalize_lookup("Duergar Characters"): {
        "title_keys": _normalized_nonempty_tuple("Dwarf (Duergar)"),
        "base_race_keys": _normalized_nonempty_tuple("Dwarf"),
    },
    normalize_lookup("Gith Characters"): {
        "title_keys": _normalized_nonempty_tuple("Gith"),
        "base_race_keys": _normalized_nonempty_tuple("Gith"),
    },
    normalize_lookup("Deep Gnome Characters"): {
        "title_keys": _normalized_nonempty_tuple("Gnome (Deep)"),
        "base_race_keys": _normalized_nonempty_tuple("Gnome"),
    },
}
MTF_BOOK_WRAPPER_MONSTER_TITLE_KEYS = {
    normalize_lookup("Diabolical Cults"): _normalized_nonempty_tuple("Geryon", "Zariel"),
    normalize_lookup("Demonic Boons"): _normalized_nonempty_tuple(
        "Baphomet",
        "Demogorgon",
        "Fraz-Urb'luu",
        "Graz'zt",
        "Juiblex",
        "Orcus",
        "Yeenoghu",
        "Zuggtmoy",
    ),
    normalize_lookup("Elf Subraces"): _normalized_nonempty_tuple(
        "Autumn Eladrin",
        "Spring Eladrin",
        "Summer Eladrin",
        "Winter Eladrin",
    ),
    normalize_lookup("Duergar Characters"): _normalized_nonempty_tuple(
        "Duergar Despot",
        "Duergar Hammerer",
        "Duergar Kavalrachni",
        "Duergar Mind Master",
        "Duergar Screamer",
        "Duergar Soulblade",
        "Duergar Stone Guard",
        "Duergar Warlord",
        "Duergar Xarrorn",
    ),
    normalize_lookup("Gith Characters"): _normalized_nonempty_tuple(
        "Githyanki Gish",
        "Githyanki Kith'rak",
        "Githyanki Supreme Commander",
        "Githzerai Anarch",
        "Githzerai Enlightened",
    ),
}
MTF_BOOK_WRAPPER_FEAT_TITLE_KEYS = {
    normalize_lookup("Deep Gnome Characters"): _normalized_nonempty_tuple("Svirfneblin Magic"),
}
MTF_BOOK_WRAPPER_ITEM_TITLE_KEYS = {
    normalize_lookup("Elf Subraces"): _normalized_nonempty_tuple("Elven Trinket"),
    normalize_lookup("Gith Characters"): _normalized_nonempty_tuple("Greater Silver Sword", "Silver Sword"),
}
EGW_RACE_WRAPPER_RACE_MATCHERS = {
    normalize_lookup("Elves"): {
        "title_keys": (),
        "base_race_keys": _normalized_nonempty_tuple("Elf"),
    },
    normalize_lookup("Halflings"): {
        "title_keys": (),
        "base_race_keys": _normalized_nonempty_tuple("Halfling"),
    },
    normalize_lookup("Dragonborn"): {
        "title_keys": (),
        "base_race_keys": _normalized_nonempty_tuple("Dragonborn"),
    },
    normalize_lookup("Orcs and Half-Orcs"): {
        "title_keys": _normalized_nonempty_tuple("Orc"),
        "base_race_keys": (),
    },
}

SCAG_RACE_WRAPPER_TITLE_BY_KEY = {
    normalize_lookup("Dwarf"): "Dwarves",
    normalize_lookup("Dragonborn"): "Dragonborn",
    normalize_lookup("Elf"): "Elves",
    normalize_lookup("Gnome"): "Gnomes",
    normalize_lookup("Halfling"): "Halflings",
    normalize_lookup("Half-Elf"): "Half-Elves",
    normalize_lookup("Half-Orc"): "Half-Orcs",
    normalize_lookup("Human"): "Humans",
    normalize_lookup("Tiefling"): "Tieflings",
}
SCAG_RACE_WRAPPER_MATCH_ORDER = (
    normalize_lookup("Half-Elf"),
    normalize_lookup("Half-Orc"),
    normalize_lookup("Dragonborn"),
    normalize_lookup("Halfling"),
    normalize_lookup("Tiefling"),
    normalize_lookup("Dwarf"),
    normalize_lookup("Gnome"),
    normalize_lookup("Human"),
    normalize_lookup("Elf"),
)
SCAG_SUBCLASS_WRAPPER_TITLE_BY_CLASS_KEY = {
    normalize_lookup("Barbarian"): "Primal Paths",
    normalize_lookup("Bard"): "Bardic Colleges",
    normalize_lookup("Cleric"): "Divine Domain",
    normalize_lookup("Druid"): "Druid Circles",
    normalize_lookup("Fighter"): "Martial Archetype",
    normalize_lookup("Monk"): "Monastic Traditions",
    normalize_lookup("Paladin"): "Sacred Oath",
    normalize_lookup("Rogue"): "Roguish Archetypes",
    normalize_lookup("Sorcerer"): "Sorcerous Origin",
    normalize_lookup("Warlock"): "Otherworldly Patron",
    normalize_lookup("Wizard"): "Arcane Tradition",
}
SCAG_ITEM_WRAPPER_TITLE_BY_PAGE = {
    "121": "Primal Paths",
    "124": "Musical Instruments",
}
EGW_RACE_WRAPPER_TITLE_BY_KEY = {
    normalize_lookup("Dragonborn"): "Dragonborn",
    normalize_lookup("Elf"): "Elves",
    normalize_lookup("Halfling"): "Halflings",
    normalize_lookup("Orc"): "Orcs and Half-Orcs",
}
EGW_SUBCLASS_WRAPPER_TITLE_BY_CLASS_KEY = {
    normalize_lookup("Fighter"): "Fighter",
    normalize_lookup("Wizard"): "Wizard",
}
EGW_SPELL_WRAPPER_TITLES = (
    "Dunamancy Spells",
    "Spell Descriptions",
)
EGW_VESTIGE_ITEM_TITLE_KEYS = {
    normalize_lookup("Danoth's Visor"),
    normalize_lookup("Grimoire Infinitus"),
    normalize_lookup("Hide of the Feral Guardian"),
    normalize_lookup("Infiltrator's Key"),
    normalize_lookup("Stormgirdle"),
    normalize_lookup("Verminshroud"),
    normalize_lookup("Wreath of the Prism"),
}
EGW_BETRAYER_ITEM_TITLE_KEYS = {
    normalize_lookup("Blade of Broken Mirrors"),
    normalize_lookup("Grovelthrash"),
    normalize_lookup("Lash of Shadows"),
    normalize_lookup("Mace of the Black Crown"),
    normalize_lookup("Ruin's Wake"),
    normalize_lookup("Silken Spite"),
    normalize_lookup("The Bloody End"),
    normalize_lookup("Will of the Talon"),
}


_OPERATOR_SYSTEMS_CACHE = ContextVar("operator_systems_cache", default=None)


@contextmanager
def operator_systems_read_cache(service):
    """Share the ordinary Systems cache for one local export's source reads."""
    if has_request_context() or not ordinary_level_up_readback_service(service):
        yield
        return
    token = _OPERATOR_SYSTEMS_CACHE.set((service, get_db(), {}))
    try:
        yield
    finally:
        _OPERATOR_SYSTEMS_CACHE.reset(token)


def _systems_service_read_cache(service) -> dict[tuple[object, ...], object] | None:
    if not has_request_context():
        scoped = _OPERATOR_SYSTEMS_CACHE.get()
        if (scoped is not None and scoped[0] is service and scoped[1] is get_db()
                and ordinary_level_up_readback_service(service)):
            return scoped[2]
        return None
    cache = getattr(g, "_systems_service_request_cache", None)
    if isinstance(cache, dict):
        return cache
    cache = {}
    g._systems_service_request_cache = cache
    return cache


def _systems_snapshot_cache_identity(service, campaign_slug, entry_types):
    from .campaign_rules_settings import _bound
    from .committed_publication import combat_snapshot_systems_cache, reconstruction_snapshot_systems_identities
    caches = combat_snapshot_systems_cache()
    memo = caches[0] if caches is not None else reconstruction_snapshot_systems_identities(campaign_slug)
    if (memo is None or type(service) is not SystemsService
            or any(name in vars(service) or vars(SystemsService).get(name) is not provider
                   for name, provider in _COMBAT_SYSTEMS_CONTEXT_PROVIDERS)
            or type(service.store) is not SystemsStore
            or "get_durable_revision" in vars(service.store)
            or SystemsStore.get_durable_revision is not _COMBAT_SYSTEMS_STORE_REVISION):
        return None
    if ((campaign_slug is not None and type(campaign_slug) is not str)
            or type(entry_types) is not tuple or any(type(kind) is not str for kind in entry_types)):
        return None
    key = (id(service), id(service.store), _bound.get(), campaign_slug, entry_types)
    if key not in memo:
        revision = service.get_durable_revision()
        context = service.get_cache_context(campaign_slug, entry_types=entry_types) if campaign_slug is not None else None
        if revision is None or len(memo) >= 64:
            return None
        memo[key] = (revision, context)
    return memo[key]


_LEVEL_UP_SYSTEMS_FACTS = ContextVar("level_up_systems_facts", default=None)
_LEVEL_UP_FACTS_STAMP_SQL = """
    SELECT version.data_version, schema.schema_version, total_changes()
    FROM pragma_data_version() AS version CROSS JOIN pragma_schema_version() AS schema
    WHERE NOT EXISTS (SELECT 1 FROM sqlite_temp_schema)
      AND NOT EXISTS (SELECT 1 FROM pragma_database_list() WHERE name NOT IN ('main', 'temp'))
"""


@dataclass(slots=True)
class _LevelUpSystemsFacts:
    service: SystemsService
    campaign_slug: str
    request_owner: object
    connection: object
    store: SystemsStore
    phase: _LevelUpSystemsPhase | None = None


class _LevelUpSystemsPhase:
    def __init__(self, *, reserved):
        self.reserved = reserved
        self.stamp = None
        self.values = {}
        self.declined = False

    def observe(self, owner):
        from . import committed_publication
        from .campaign_rules_settings import _bound

        connection = owner.connection
        if (self.declined or type(connection) is not _InstrumentedConnection
                or request._get_current_object() is not owner.request_owner
                or g.get("db_connection") is not connection
                or g.get("_source_read_fatal_connection") is not None
                or not _stock_level_up_systems_providers(owner.service, owner.store)
                or _bound.get() is not None
                or not committed_publication._snapshot_connection_supported(connection)):
            return False
        if connection.in_transaction != self.reserved:
            if self.reserved:
                self.declined = True
                self.values.clear()
            return False
        try:
            row = connection.execute(_LEVEL_UP_FACTS_STAMP_SQL).fetchone()
        except sqlite3.Error:
            # An optional observation must leave errors to the original read.
            row = None
        stamp = tuple(row) if row is not None else None
        if stamp is None or (self.stamp is not None and stamp[1:] != self.stamp[1:]):
            # Local writes and schema edits end reuse for this phase, including
            # writes later rolled back to a savepoint.
            self.declined = True
            self.values.clear()
            return False
        if stamp != self.stamp:
            # An external commit invalidates every fact together.
            self.values.clear()
            self.stamp = stamp
        return True


@contextmanager
def level_up_systems_facts(campaign_slug, service):
    """Enrol the native browser POST without opening a SQLite transaction."""
    from .committed_publication import character_authoring_post_request

    if (not character_authoring_post_request(campaign_slug)
            or request.endpoint != "character_level_up_view"
            or not _function_recipe_matches(_LEVEL_UP_GET_DB_RECIPE, get_db)
            or not ordinary_reconstruction_systems_service(service)):
        yield
        return
    connection = get_db()
    owner = _LevelUpSystemsFacts(service, campaign_slug, request._get_current_object(),
                                connection, service.store)
    token = _LEVEL_UP_SYSTEMS_FACTS.set(owner)
    try:
        reset_level_up_systems_facts(campaign_slug)
        yield
    finally:
        owner.phase = None
        _LEVEL_UP_SYSTEMS_FACTS.reset(token)


def reset_level_up_systems_facts(campaign_slug, *, reserved=False, suspend=False):
    owner = _LEVEL_UP_SYSTEMS_FACTS.get()
    if (owner is not None and type(campaign_slug) is str and owner.campaign_slug == campaign_slug
            and has_request_context()
            and request._get_current_object() is owner.request_owner):
        owner.phase = None
        if not suspend:
            # Record the start before any source or callback can perform local
            # writes, even when the first lookup follows a savepoint write.
            phase = _LevelUpSystemsPhase(reserved=reserved)
            if phase.observe(owner):
                owner.phase = phase


def level_up_systems_facts_enrolled():
    return _LEVEL_UP_SYSTEMS_FACTS.get() is not None


def _level_up_systems_fact_phase(service, campaign_slug=None):
    owner = _LEVEL_UP_SYSTEMS_FACTS.get()
    if (owner is None or owner.service is not service or owner.phase is None
            or not has_request_context()
            or (campaign_slug is not None
                and (type(campaign_slug) is not str or owner.campaign_slug != campaign_slug))):
        return None
    phase = owner.phase
    return (owner, phase) if phase.observe(owner) else None


def _retain_level_up_systems_fact(receipt, stamp, key, value):
    owner, phase = receipt
    if owner.phase is phase and phase.observe(owner) and phase.stamp == stamp:
        phase.values[key] = value


def _copy_level_up_policy(value):
    system, library, defaults, source = value
    return system, library, deepcopy(defaults), source.copy()


def _level_up_cached_revision(service, loader):
    receipt = _level_up_systems_fact_phase(service)
    if receipt is None:
        return loader()
    phase = receipt[1]
    if "revision" in phase.values:
        return phase.values["revision"]
    stamp = phase.stamp
    value = loader()
    if type(value) is str:
        _retain_level_up_systems_fact(receipt, stamp, "revision", value)
    return value


def _level_up_cache_identity(service, campaign_slug, entry_types, *, populate):
    if _LEVEL_UP_SYSTEMS_FACTS.get() is None or type(entry_types) is not tuple:
        return None
    if any(type(kind) is not str for kind in entry_types):
        return None
    receipt = _level_up_systems_fact_phase(service, campaign_slug)
    if receipt is None:
        return None
    phase = receipt[1]
    # The stock cache context is independent of entry types. Configured
    # context providers are excluded by the phase's admission checks.
    key = ("identity", campaign_slug)
    if key in phase.values or not populate:
        return phase.values.get(key)
    stamp = phase.stamp
    revision = service.get_durable_revision()
    context = (service.get_cache_context(campaign_slug, entry_types=entry_types)
               if campaign_slug is not None else None)
    value = (revision, context)
    if revision is not None and (campaign_slug is None or "policy" in phase.values):
        _retain_level_up_systems_fact(receipt, stamp, key, value)
    return value


def _systems_combat_entry(service, campaign_slug, identifier, *, by_slug):
    """Return the input slot only for ordinary SQLite-backed rule entry reads."""
    from .campaign_rules_settings import _bound
    from .committed_publication import combat_snapshot_systems_cache
    caches = combat_snapshot_systems_cache()
    if (caches is None or type(service) is not SystemsService
            or type(campaign_slug) is not str or type(identifier) is not str
            or any(name in vars(service) or vars(SystemsService).get(name) is not provider
                   for name, provider in _COMBAT_SYSTEMS_ENTRY_PROVIDERS)
            or type(service.store) is not SystemsStore
            or any(name in vars(service.store) or vars(SystemsStore).get(name) is not provider
                   for name, provider in _COMBAT_SYSTEMS_STORE_ENTRIES)):
        return None
    _, memo = caches
    key = (id(service), id(service.store), _bound.get(), campaign_slug, by_slug, identifier)
    if key not in memo and len(memo) >= 512:
        return None
    return memo, key


def _systems_service_cache_get(
    cache_key: tuple[object, ...], build_value, *, systems_service, campaign_slug=None,
    entry_types: tuple[str, ...] = (),
):
    phase = getattr(systems_service, "source_read_phase", None)
    if phase is not None:
        # No HTTP cache or live revision/policy probe precedes phase dispatch.
        phase.require_open()
        context = (systems_service.get_cache_context(campaign_slug, entry_types=entry_types)
                   if campaign_slug is not None else None)
        return phase.resolve("systems-service", (cache_key, context), build_value)
    scoped_receipt = _systems_snapshot_cache_identity(systems_service, campaign_slug, entry_types)
    observed_identity = None
    if scoped_receipt is not None:
        revision, context = scoped_receipt
    elif (observed_identity := _level_up_cache_identity(
            systems_service, campaign_slug, entry_types, populate=True)) is not None:
        revision, context = observed_identity
    else:
        revision = systems_service.get_durable_revision()
        context = systems_service.get_cache_context(campaign_slug, entry_types=entry_types) if campaign_slug is not None else None
    cache = _systems_service_read_cache(systems_service)
    if cache is None or revision is None:
        return build_value()
    # The uncached token catches writes through other stores/raw connections in
    # this request as well as commits made by another worker.
    identity = (id(systems_service), context, revision)
    revision_key = ("revision", id(systems_service))
    if revision_key in cache and cache[revision_key] != revision:
        cache.clear()
    cache[revision_key] = revision
    key = (identity, cache_key)
    if key in cache:
        return cache[key]
    value = build_value()
    closing_identity = (_level_up_cache_identity(systems_service, campaign_slug, entry_types, populate=False)
                        if observed_identity is not None else None)
    if scoped_receipt is not None:
        confirmed = True
    elif closing_identity is not None:
        confirmed = closing_identity == observed_identity
    else:
        confirmed = (systems_service.get_durable_revision() == revision
                     and (campaign_slug is None or
                          systems_service.get_cache_context(campaign_slug, entry_types=entry_types) == context))
    if confirmed:
        cache[key] = value
    return value


def _systems_service_cache_bucket(
    cache_key: tuple[object, ...], identity: tuple[str, ...], build_value, *,
    systems_service, campaign_slug: str, entry_types: tuple[str, ...],
):
    """Detach only a selected bucket while retaining the complete producer."""
    return _systems_service_cache_selection(
        cache_key, identity, build_value, missing=[], namespace="systems-service-bucket",
        systems_service=systems_service, campaign_slug=campaign_slug, entry_types=entry_types,
    )


def _systems_service_cache_record(
    cache_key: tuple[object, ...], identity: str, build_value, *,
    systems_service, campaign_slug: str,
):
    """Detach one optional record; absence is distinct from a disabled record."""
    return _systems_service_cache_selection(
        cache_key, identity, build_value, missing=None, namespace="systems-service-record",
        systems_service=systems_service, campaign_slug=campaign_slug, entry_types=(),
    )


def _systems_service_cache_selection(
    cache_key, identity, build_value, *, missing, namespace,
    systems_service, campaign_slug, entry_types,
):
    def load_selection():
        lookup = _systems_service_cache_get(
            cache_key, build_value, systems_service=systems_service,
            campaign_slug=campaign_slug, entry_types=entry_types,
        )
        return (lookup or {}).get(identity, missing)

    phase = getattr(systems_service, "source_read_phase", None)
    if phase is None:
        return load_selection()
    phase.require_open()
    context = systems_service.get_cache_context(campaign_slug, entry_types=entry_types)
    return phase.resolve(namespace, (cache_key, context, identity), load_selection)


def _systems_service_cache_clear() -> None:
    if not has_request_context():
        return
    cache = getattr(g, "_systems_service_request_cache", None)
    if isinstance(cache, dict):
        cache.clear()
    g._systems_service_cache_generation = getattr(g, "_systems_service_cache_generation", 0) + 1


_CUSTOM_ENTRY_RECEIPT = TypeVar("_CUSTOM_ENTRY_RECEIPT")


ABILITY_NAME_LABELS = {
    "str": "Strength",
    "dex": "Dexterity",
    "con": "Constitution",
    "int": "Intelligence",
    "wis": "Wisdom",
    "cha": "Charisma",
}

DND_5E_SOURCE_CATALOG = (
    {
        "source_id": DND5E_RULES_REFERENCE_SOURCE_ID,
        "title": DND5E_RULES_REFERENCE_SOURCE_TITLE,
        "license_class": "open_license",
        "public_visibility_allowed": True,
        "requires_unofficial_notice": False,
        "default_visibility": VISIBILITY_PLAYERS,
        "enabled_by_default": True,
    },
    {
        "source_id": "PHB",
        "title": "Player's Handbook (2014)",
        "license_class": "proprietary_private",
        "public_visibility_allowed": False,
        "requires_unofficial_notice": True,
        "default_visibility": VISIBILITY_PLAYERS,
    },
    {
        "source_id": "DMG",
        "title": "Dungeon Master's Guide (2014)",
        "license_class": "proprietary_private",
        "public_visibility_allowed": False,
        "requires_unofficial_notice": True,
        "default_visibility": VISIBILITY_DM,
        "book_entry_default_visibility": VISIBILITY_DM,
        "book_entry_policy_note": (
            "DMG chapter-backed rules pages default to DM visibility even if a campaign lowers "
            "the broader DMG source to surface specific player-facing DMG rows. Use entry "
            "overrides only when a chapter page should be intentionally exposed more broadly."
        ),
        "rules_reference_search_scope": RULES_REFERENCE_SEARCH_SCOPE_SOURCE_ONLY,
    },
    {
        "source_id": "MM",
        "title": "Monster Manual (2014)",
        "license_class": "proprietary_private",
        "public_visibility_allowed": False,
        "requires_unofficial_notice": True,
        "default_visibility": VISIBILITY_DM,
    },
    {
        "source_id": "VGM",
        "title": "Volo's Guide to Monsters",
        "license_class": "proprietary_private",
        "public_visibility_allowed": False,
        "requires_unofficial_notice": True,
        "default_visibility": VISIBILITY_DM,
        "book_entry_default_visibility": VISIBILITY_DM,
        "book_entry_policy_note": (
            "VGM wrapper pages default to DM visibility even if a campaign lowers the broader "
            "VGM source to surface specific player-facing VGM rows. Use entry overrides only "
            "when a wrapper page should be intentionally exposed more broadly."
        ),
    },
    {
        "source_id": "SCAG",
        "title": "Sword Coast Adventurer's Guide",
        "license_class": "proprietary_private",
        "public_visibility_allowed": False,
        "requires_unofficial_notice": True,
        "default_visibility": VISIBILITY_PLAYERS,
    },
    {
        "source_id": "XGE",
        "title": "Xanathar's Guide to Everything",
        "license_class": "proprietary_private",
        "public_visibility_allowed": False,
        "requires_unofficial_notice": True,
        "default_visibility": VISIBILITY_PLAYERS,
    },
    {
        "source_id": "TCE",
        "title": "Tasha's Cauldron of Everything",
        "license_class": "proprietary_private",
        "public_visibility_allowed": False,
        "requires_unofficial_notice": True,
        "default_visibility": VISIBILITY_PLAYERS,
    },
    {
        "source_id": "MTF",
        "title": "Mordenkainen's Tome of Foes",
        "license_class": "proprietary_private",
        "public_visibility_allowed": False,
        "requires_unofficial_notice": True,
        "default_visibility": VISIBILITY_DM,
        "book_entry_default_visibility": VISIBILITY_DM,
        "book_entry_policy_note": (
            "MTF wrapper pages default to DM visibility even if a campaign lowers the broader "
            "MTF source to surface specific player-facing MTF rows. Use entry overrides only "
            "when a wrapper page should be intentionally exposed more broadly."
        ),
    },
    {
        "source_id": "EGW",
        "title": "Explorer's Guide to Wildemount",
        "license_class": "proprietary_private",
        "public_visibility_allowed": False,
        "requires_unofficial_notice": True,
        "default_visibility": VISIBILITY_PLAYERS,
    },
)

XIANXIA_SOURCE_CATALOG = (
    {
        "source_id": XIANXIA_HOMEBREW_SOURCE_ID,
        "title": XIANXIA_SYSTEMS_SEED_SOURCE_TITLE,
        "license_class": "open_license",
        "public_visibility_allowed": False,
        "requires_unofficial_notice": False,
        "default_visibility": VISIBILITY_DM,
        "seed_storage_strategy": XIANXIA_SYSTEMS_SEED_STORAGE_STRATEGY,
        "seed_data_path": XIANXIA_SYSTEMS_SEED_DATA_RELATIVE_PATH,
        "seed_version": XIANXIA_SYSTEMS_SEED_VERSION,
    },
)

BUILTIN_LIBRARY_CATALOG = {
    DND_5E_SYSTEM_CODE: {
        "title": "DND 5E",
        "system_code": DND_5E_SYSTEM_CODE,
        "sources": DND_5E_SOURCE_CATALOG,
    },
    XIANXIA_SYSTEM_CODE: {
        "title": XIANXIA_SYSTEM_CODE,
        "system_code": XIANXIA_SYSTEM_CODE,
        "sources": XIANXIA_SOURCE_CATALOG,
    }
}

class SystemsPolicyValidationError(ValueError):
    pass


class SystemsSetupConflict(ValueError):
    """A built-in reference source cannot be seeded without replacing retained data."""


@dataclass(slots=True)
class CampaignSourceState:
    source: SystemsSourceRecord
    is_enabled: bool
    default_visibility: str
    is_configured: bool


@dataclass(slots=True)
class SystemsMonsterCombatSeed:
    entry_key: str
    title: str
    source_id: str
    max_hp: int
    movement_total: int
    speed_label: str
    initiative_bonus: int
    dexterity_modifier: int


@dataclass(slots=True)
class SystemsMechanicsImpactSignal:
    label: str
    detail: str
    surface: str


@dataclass(slots=True)
class SystemsMechanicsImpactWarning:
    summary: str
    surfaces: tuple[str, ...]
    signals: tuple[SystemsMechanicsImpactSignal, ...]


def _find_structured_key_paths(
    value: object,
    target_keys: dict[str, str],
    *,
    prefix: str = "",
    limit: int = 6,
) -> list[str]:
    if limit <= 0:
        return []
    matches: list[str] = []
    if isinstance(value, dict):
        for raw_key, child in value.items():
            key_name = str(raw_key)
            key_path = f"{prefix}.{key_name}" if prefix else key_name
            display_key = target_keys.get(normalize_lookup(key_name))
            if display_key:
                matches.append(key_path if key_path == display_key else f"{key_path} ({display_key})")
                if len(matches) >= limit:
                    return matches
            matches.extend(
                _find_structured_key_paths(
                    child,
                    target_keys,
                    prefix=key_path,
                    limit=limit - len(matches),
                )
            )
            if len(matches) >= limit:
                return matches
    elif isinstance(value, list):
        child_prefix = f"{prefix}[]" if prefix else "[]"
        for child in value:
            matches.extend(
                _find_structured_key_paths(
                    child,
                    target_keys,
                    prefix=child_prefix,
                    limit=limit - len(matches),
                )
            )
            if len(matches) >= limit:
                return matches
    return matches


def _format_structured_key_paths(paths: list[str]) -> str:
    return ", ".join(paths[:6])


def _normalize_mechanics_impact_entry_type(value: object) -> str:
    return normalize_lookup(str(value or "").strip())


def ordinary_systems_catalog_selection():
    from .systems_feature_read_model import ordinary_feature_catalog_selectors
    return ordinary_feature_catalog_selectors(enabled_source_ids, feature_entries_by_identity)


class SystemsService(FeatureSemantics):
    def __init__(self, store: SystemsStore, repository_store: RepositoryStore) -> None:
        self.store = store
        self.repository_store = repository_store
        self._character_read_view = CharacterReadSystemsService(self)
        self._combat_detail_scope = ContextVar("combat_detail_preparation", default=None)

    def character_read_view(self) -> CharacterReadSystemsService:
        return self._character_read_view

    def get_durable_revision(self) -> str | None:
        loader = getattr(self.store, "get_durable_revision", None)
        return _level_up_cached_revision(self, loader) if callable(loader) else None

    @contextmanager
    def combat_detail_read(self, campaign_slug: str, page_store):
        prepared = _CombatDetailPreparation(self, campaign_slug, page_store)
        token = self._combat_detail_scope.set(prepared)
        try:
            yield prepared
        finally:
            self._combat_detail_scope.reset(token)
            prepared.active = False
            prepared.prepared_library = None
            prepared.raw_pages = None
            prepared.generation = None
            prepared._identity_objects = ()

    def _combat_detail_preparation(self, campaign_slug):
        scope = getattr(self, "_combat_detail_scope", None)
        prepared = scope.get() if scope is not None else None
        return prepared if prepared is not None and prepared.campaign_slug == campaign_slug else None

    def _policy_read_cache_namespace(self) -> str:
        return "public-systems-read"

    def get_campaign_custom_source_id(self, campaign_slug: str) -> str:
        normalized_campaign_slug = slugify(str(campaign_slug or "")).replace("/", "-").upper()
        if not normalized_campaign_slug:
            normalized_campaign_slug = "CAMPAIGN"
        return f"CUSTOM-{normalized_campaign_slug}"

    def get_unambiguous_campaign_custom_source_id(self, campaign_slug: str) -> str | None:
        return unambiguous_campaign_custom_source_id(
            get_db(), campaign_slug, self.repository_store.get().campaigns, self.get_campaign_custom_source_id,
        )

    def ensure_builtin_library_seeded(self, library_slug: str, *, connection=None) -> SystemsLibraryRecord | None:
        catalog = BUILTIN_LIBRARY_CATALOG.get(library_slug)
        transaction = {} if connection is None else {"connection": connection}
        existing_library = self.store.get_library(library_slug, **transaction)
        if catalog is None:
            return existing_library

        # A built-in slug is reserved for its catalog's ruleset.
        if existing_library is not None and not systems_library_matches_ruleset(
            catalog["system_code"], existing_library.system_code,
        ):
            return None
        # Runtime reads of a paused ruleset use existing catalog rows. Setup
        # may seed the historical corpus inside its reserved transaction.
        if (connection is None and character_mechanics_paused(catalog["system_code"])
                and source_active(self)):
            return existing_library
        # Normal page loads should not rewrite the Systems catalog on every read.
        library = existing_library
        if library is None:
            if play_linked_repository_active():
                from .character_source_reads import SourceReadConflict
                raise SourceReadConflict("Linked Character cannot provision a Systems library.")
            library = self.store.upsert_library(
                library_slug,
                title=str(catalog["title"]),
                system_code=str(catalog["system_code"]),
                **transaction,
            )
        existing_source_ids = {
            source.source_id
            for source in self.store.list_sources(library_slug, **transaction)
        }
        for source in catalog["sources"]:
            source_id = str(source["source_id"])
            if source_id in existing_source_ids:
                continue
            if play_linked_repository_active():
                from .character_source_reads import SourceReadConflict
                raise SourceReadConflict("Linked Character cannot provision a Systems source.")
            self.store.upsert_source(
                library_slug,
                source_id,
                title=str(source["title"]),
                license_class=str(source["license_class"]),
                public_visibility_allowed=bool(source.get("public_visibility_allowed", False)),
                requires_unofficial_notice=bool(source.get("requires_unofficial_notice", True)),
                **transaction,
            )
        self._ensure_builtin_reference_entries_seeded(library.library_slug, **transaction)
        self._ensure_xianxia_systems_entries_seeded(library.library_slug, **transaction)
        return library

    def _campaign_policy_inputs(self, campaign_slug: str):
        """Read policy and its receipt together without loading campaign pages."""
        from .campaign_rules_settings import policy
        prepared_policy = policy(campaign_slug)
        if prepared_policy is not None:
            return prepared_policy
        from .committed_publication import CommittedSourceConflict, config
        receipt = _level_up_systems_fact_phase(self, campaign_slug) if type(campaign_slug) is str else None
        stamp = None
        if receipt is not None:
            phase = receipt[1]
            if "policy" in phase.values:
                return _copy_level_up_policy(phase.values["policy"])
            stamp = phase.stamp
        if source_active(self):
            try:
                source, settings = config(campaign_slug)
            except CommittedSourceConflict:
                # RepositoryStore's committed config loader skips these invalid
                # campaigns. Preserve its absent-policy result, never stale data.
                return None
            value = (
                normalize_system_code(settings.get("system", "")),
                default_systems_library_slug(settings.get("systems_library", "")),
                list(settings.get("systems_sources") or []),
                source,
            )
            if receipt is not None and len(source["primary_bytes"]) <= 64 * 1024:
                try:
                    detached = _copy_level_up_policy(value)
                except RecursionError:
                    pass
                else:
                    _retain_level_up_systems_fact(receipt, stamp, "policy", detached)
            return value
        campaign = self._get_campaign(campaign_slug)
        if campaign is None:
            return None
        return (campaign.system, campaign.systems_library_slug, campaign.systems_source_defaults, None)

    def get_cache_context(self, campaign_slug: str, *, entry_types: tuple[str, ...] | None = None) -> tuple[object, ...]:
        """Current config policy and durable tokens used by Systems read caches."""
        policy = self._campaign_policy_inputs(campaign_slug)
        if policy is None:
            return ("", ())
        system, library_slug, source_defaults, source = policy
        # Match the last-wins source seed map. Database overrides are already
        # covered by the durable token; retaining overridden defaults is a safe
        # conservative invalidation without another policy query.
        defaults = {}
        for item in source_defaults:
            if not isinstance(item, dict):
                continue
            source_id = str(item.get("source_id", "") or "").strip()
            if source_id:
                defaults[source_id] = (
                    bool(item["enabled"]) if "enabled" in item else None,
                    self._normalize_or_default_visibility(item.get("default_visibility"), fallback=""),
                )
        context = (
            resolve_systems_library_slug(system, library_slug),
            tuple(sorted((source_id, *values) for source_id, values in defaults.items())),
        )
        if source is not None:
            revision = _level_up_cached_revision(self, self.store.get_durable_revision)
            return (*context, source["revision"], source["primary_sha256"], revision)
        return context

    def get_campaign_library_slug(self, campaign_slug: str) -> str:
        policy = self._campaign_policy_inputs(campaign_slug)
        if policy is None:
            return ""
        system, configured_library, _, _ = policy
        library_slug = resolve_systems_library_slug(system, configured_library)
        if not library_slug:
            return ""
        library = self.store.get_library(library_slug)
        if library is None:
            if not configured_library and library_slug in BUILTIN_LIBRARY_CATALOG:
                return library_slug
            return ""
        if library.status != "active" or not systems_library_matches_ruleset(system, library.system_code):
            return ""
        return library_slug

    def build_source_health_access_context(
        self,
        campaign_slug: str,
        *,
        system_code: str,
        systems_library_slug: str = "",
        source_policy_defaults: tuple[tuple[str, bool, str], ...] = (),
        can_view_private: bool,
    ) -> SourceHealthAccessContext | None:
        """Project the already-authorized campaign without repository/cache reads."""

        normalized_campaign_slug = str(campaign_slug or "").strip()
        normalized_system_code = normalize_system_code(system_code)
        library_slug = resolve_systems_library_slug(normalized_system_code, systems_library_slug)
        if not normalized_campaign_slug or not normalized_system_code or not library_slug:
            return None
        return SourceHealthAccessContext(
            campaign_slug=normalized_campaign_slug,
            system_code=normalized_system_code,
            library_slug=library_slug,
            can_view_private=bool(can_view_private),
            source_policy_defaults=tuple(source_policy_defaults),
        )

    def resolve_source_health_targets(
        self,
        context: SourceHealthAccessContext,
        references: tuple[SourceHealthReference, ...],
    ) -> dict[SourceHealthReference, SourceHealthResolution]:
        """Resolve current Systems metadata without seeding or request/process caches."""

        system_code = normalize_system_code(context.system_code)
        library_slug = resolve_systems_library_slug(system_code, context.library_slug)
        if not context.campaign_slug or not system_code or not library_slug:
            raise ValueError("Source Health campaign context is incomplete.")

        default_policy: dict[str, tuple[bool, str]] = {}
        catalog = BUILTIN_LIBRARY_CATALOG.get(library_slug, {})
        for source in catalog.get("sources", ()):
            source_id = str(source.get("source_id") or "").strip()
            if not source_id:
                continue
            default_policy[source_id] = (
                bool(source.get("enabled_by_default", False)),
                str(source.get("default_visibility") or VISIBILITY_DM).strip(),
            )
        for source in context.source_policy_defaults:
            if not isinstance(source, tuple) or len(source) != 3:
                continue
            raw_source_id, raw_enabled, raw_visibility = source
            source_id = str(raw_source_id or "").strip()
            if not source_id:
                continue
            current_enabled, current_visibility = default_policy.get(
                source_id,
                (False, VISIBILITY_DM),
            )
            default_policy[source_id] = (
                bool(raw_enabled) if raw_enabled is not None else current_enabled,
                str(raw_visibility or current_visibility).strip(),
            )
        return self.store.resolve_source_health_targets(
            context.campaign_slug,
            campaign_library_slug=library_slug,
            campaign_system_code=system_code,
            references=references,
            default_source_policy=default_policy,
            can_view_private=context.can_view_private,
        )

    def get_campaign_library(self, campaign_slug: str) -> SystemsLibraryRecord | None:
        library_slug = self.get_campaign_library_slug(campaign_slug)
        if not library_slug:
            return None
        if not has_request_context() or getattr(self, "source_read_phase", None) is not None:
            return self.ensure_builtin_library_seeded(library_slug)
        # Selection remains a fresh config read. Preparation depends only on
        # this library and the uncached durable Systems revision, not a user
        # permission. A seed that changes the revision cannot populate reuse.
        library = _systems_service_cache_get(
            ("prepared-campaign-library", id(self.store), library_slug),
            lambda: self.ensure_builtin_library_seeded(library_slug),
            systems_service=self,
        )
        return deepcopy(library)

    def get_campaign_library_for_character_read(
        self,
        campaign_slug: str,
    ) -> SystemsLibraryRecord | None:
        library_slug = self.get_campaign_library_slug(campaign_slug)
        if not library_slug:
            return None

        def _load_library() -> SystemsLibraryRecord | None:
            library = self.store.get_library(library_slug)
            if library is not None:
                return library
            return self.ensure_builtin_library_seeded(library_slug)

        return _systems_service_cache_get(
            (
                "character-read-campaign-library",
                id(self.store),
                campaign_slug,
                library_slug,
            ),
            _load_library,
            systems_service=self,
            campaign_slug=campaign_slug,
        )

    def _require_writable_campaign_systems(self, campaign_slug: str) -> None:
        policy = self._campaign_policy_inputs(campaign_slug)
        if policy is not None and character_mechanics_paused(policy[0]):
            raise SystemsPolicyValidationError("Xianxia Systems entries are read-only while mechanics are paused.")

    def ensure_campaign_custom_source(
        self,
        campaign_slug: str,
        *,
        actor_user_id: int | None = None,
        connection=None,
    ) -> SystemsSourceRecord:
        self._require_writable_campaign_systems(campaign_slug)
        library = (
            self.get_campaign_library(campaign_slug)
            if connection is None else self.store.get_library(self.get_campaign_library_slug(campaign_slug))
        )
        if library is None:
            raise SystemsPolicyValidationError("That campaign does not have a systems library configured.")
        if connection is not None and source_active(self):
            from .committed_publication import config
            _, settings = config(campaign_slug, connection=connection)
            campaign_title = settings["title"]
        else:
            campaign = self._get_campaign(campaign_slug)
            campaign_title = campaign.title if campaign is not None else ""
        source_id = self.get_campaign_custom_source_id(campaign_slug)
        source_label = campaign_title if str(campaign_title or "").strip() else campaign_slug
        source_title = f"{source_label} Custom Systems"
        source = self.store.upsert_source(
            library.library_slug,
            source_id,
            title=source_title,
            license_class="custom_campaign",
            public_visibility_allowed=True,
            requires_unofficial_notice=False,
            connection=connection,
        )
        self.store.upsert_campaign_policy(
            campaign_slug,
            library_slug=library.library_slug,
            updated_by_user_id=actor_user_id, commit=connection is None,
        )
        if self.store.get_campaign_enabled_source(campaign_slug, source.source_id) is None:
            self.store.upsert_campaign_enabled_source(
                campaign_slug,
                library_slug=library.library_slug,
                source_id=source.source_id,
                is_enabled=True,
                default_visibility=VISIBILITY_DM if library.library_slug.lower() == XIANXIA_SYSTEM_CODE.lower()
                else VISIBILITY_PLAYERS,
                updated_by_user_id=actor_user_id, commit=connection is None,
            )
        if connection is None:
            _systems_service_cache_clear()
        return source

    def get_custom_campaign_entry_default_visibility(self, campaign_slug: str) -> str:
        library = self.get_campaign_library(campaign_slug)
        if library is not None and library.library_slug.lower() == XIANXIA_SYSTEM_CODE.lower():
            return VISIBILITY_DM
        campaign = self._get_campaign(campaign_slug)
        if (
            campaign is not None
            and str(getattr(campaign, "system", "") or "").strip().lower()
            == XIANXIA_SYSTEM_CODE.lower()
        ):
            return VISIBILITY_DM
        return VISIBILITY_PLAYERS

    @read_snapshot
    def get_custom_campaign_entry_by_slug(
        self,
        campaign_slug: str,
        entry_slug: str,
    ) -> SystemsEntryRecord | None:
        library_slug = self.get_campaign_library_slug(campaign_slug)
        if not library_slug:
            return None
        rows = self.store.list_owned_campaign_custom_entries(
            campaign_slug, library_slug, self.get_unambiguous_campaign_custom_source_id(campaign_slug),
            entry_slug=str(entry_slug or "").strip(),
        )
        return next((entry for entries in rows.values() for entry in entries), None)

    @read_snapshot
    def classify_management_entry(
        self, campaign_slug: str, entry: SystemsEntryRecord,
    ) -> Literal["shared", "custom"] | None:
        if self.get_campaign_library_slug(campaign_slug) != entry.library_slug:
            return None
        shared = self.store.get_shared_management_entry(entry.library_slug, entry.entry_key)
        if shared is not None and (shared.id, shared.slug, shared.source_id) == (entry.id, entry.slug, entry.source_id):
            return "shared"
        owned = self.get_custom_campaign_entry_by_slug(campaign_slug, entry.slug)
        if owned is not None and (owned.id, owned.entry_key, owned.source_id) == (entry.id, entry.entry_key, entry.source_id):
            return "custom"
        return None

    @read_snapshot
    def get_management_entry_for_campaign(
        self, campaign_slug: str, entry_key: str,
    ) -> tuple[SystemsEntryRecord, CampaignSourceState, int] | None:
        library_slug = self.get_campaign_library_slug(campaign_slug)
        entry = self._read_management_entry(campaign_slug, library_slug, entry_key) if library_slug else None
        if entry is None:
            return None
        states = {state.source.source_id: state for state in self.list_existing_campaign_source_states(campaign_slug)}
        selected = states.get(entry.source_id.strip())
        if selected is None or not selected.is_enabled:
            return None
        override = self.store.get_campaign_entry_override(campaign_slug, entry.entry_key)
        if override is not None and override.library_slug == library_slug and override.is_enabled_override is False:
            return None
        raw_state = states[entry.source_id]
        if is_custom_campaign_source(raw_state.source):
            canonical = self.get_unambiguous_campaign_custom_source_id(campaign_slug)
            count = self.store.count_owned_campaign_custom_entries(
                campaign_slug, library_slug, canonical, entry.source_id,
            )
            if raw_state.source.source_id != canonical:
                raw_state = replace(raw_state, source=replace(raw_state.source, title="Custom Systems"))
        else:
            count = self.store.count_shared_management_entries(campaign_slug, library_slug, raw_state.source.source_id)
        return entry, raw_state, count

    def _read_management_entry(self, campaign_slug, library_slug, entry_key):
        entry_key = entry_key.strip()
        shared = self.store.get_shared_management_entry(library_slug, entry_key)
        if shared is not None:
            return shared
        owned = self.store.list_owned_campaign_custom_entries(
            campaign_slug, library_slug, self.get_unambiguous_campaign_custom_source_id(campaign_slug),
            entry_key=entry_key,
        )
        return next((entry for entries in owned.values() for entry in entries), None)

    def list_campaign_item_page_rows(
        self, campaign_slug: str, *, entries_by_page: dict[str, SystemsEntryRecord] | None = None,
    ) -> list[dict[str, object]]:
        if entries_by_page is None:
            entries_by_page = self._custom_campaign_item_entries_by_linked_page(campaign_slug)
        rows: list[dict[str, object]] = []
        for record in self._list_campaign_item_page_records(campaign_slug):
            page = getattr(record, "page", None)
            page_ref = str(getattr(record, "page_ref", "") or "").strip()
            if not page_ref or page is None:
                continue
            entry = entries_by_page.get(page_ref)
            item_mechanics_review = campaign_item_review_for_metadata(dict(getattr(entry, "metadata", {}) or {})) if entry else None
            rows.append(
                {
                    "page_ref": page_ref,
                    "title": str(getattr(page, "title", "") or "").strip() or page_ref,
                    "source_ref": str(getattr(page, "source_ref", "") or "").strip(),
                    "route_slug": str(getattr(page, "route_slug", "") or "").strip(),
                    "has_structured_item": entry is not None,
                    "entry_slug": str(getattr(entry, "slug", "") or "").strip() if entry else "",
                    "entry_title": str(getattr(entry, "title", "") or "").strip() if entry else "",
                    "item_mechanics": item_mechanics_review,
                }
            )
        return rows

    def get_campaign_item_entry_by_page_ref(
        self,
        campaign_slug: str,
        page_ref: str,
    ) -> SystemsEntryRecord | None:
        normalized_page_ref = str(page_ref or "").strip()
        if not normalized_page_ref:
            return None
        entries_by_page = self._custom_campaign_item_entries_by_linked_page(campaign_slug)
        return entries_by_page.get(normalized_page_ref)

    def upsert_campaign_item_mechanics_entry_from_page(
        self,
        campaign_slug: str,
        page_ref: str,
        *,
        visibility: str = "",
        item_mechanics_review_status: object = "",
        item_mechanics: dict[str, object] | None = None,
        actor_user_id: int,
        can_set_private: bool,
    ) -> SystemsEntryRecord:
        require_idle_custom_entry_preparation()
        page_record = self._get_campaign_item_page_record(campaign_slug, page_ref)
        if page_record is None:
            raise SystemsPolicyValidationError("Choose a valid published item page before importing item mechanics.")
        page = getattr(page_record, "page", None)
        title = str(getattr(page, "title", "") or "").strip() or str(getattr(page_record, "page_ref", "") or "").strip()
        if not title:
            raise SystemsPolicyValidationError("Published item pages need a title before they can be imported.")
        body_markdown = str(getattr(page_record, "body_markdown", "") or "").strip()
        if not body_markdown:
            raise SystemsPolicyValidationError("Published item pages need a body before they can be imported.")

        normalized_page_ref = str(getattr(page_record, "page_ref", "") or page_ref or "").strip()
        slug_leaf = slugify(title).replace("/", "-").strip("-")
        source_id = self.get_campaign_custom_source_id(campaign_slug)
        title_slug = f"{source_id.lower()}-{slug_leaf}"
        previous = self._custom_campaign_item_entries_by_linked_page(campaign_slug).get(normalized_page_ref)
        expected_library = self.get_campaign_library_slug(campaign_slug)
        existing = previous or self.store.get_entry_by_slug(expected_library, title_slug)
        if (previous is None and existing is not None
                and self.get_custom_campaign_entry_by_slug(campaign_slug, title_slug) is None):
            raise SystemsPolicyValidationError("That imported item Systems slug is already in use.")
        target = ItemRefreshTarget(
            normalized_page_ref, title_slug, previous is not None,
            custom_item_page_refs(existing) if existing is not None else (),
        )
        self._validate_new_item_spell_support(
            title=title, body_markdown=sanitize_rich_markdown(body_markdown).strip(),
            explicit_mechanics=item_mechanics,
            source_page_metadata=dict(getattr(page_record, "metadata", {}) or {}), previous=previous,
            review_status=item_mechanics_review_status,
        )

        source = self.ensure_campaign_custom_source(
            campaign_slug,
            actor_user_id=actor_user_id,
        )
        library = self.get_campaign_library(campaign_slug)
        if library is None:
            raise SystemsPolicyValidationError("That campaign does not have a systems library configured.")
        if not slug_leaf:
            raise SystemsPolicyValidationError("Published item pages need a usable title before they can be imported.")
        if library.library_slug != expected_library or source.source_id != source_id:
            raise SystemsPolicyValidationError("That campaign Systems library changed before saving.")
        entry_key = (
            existing.entry_key
            if existing is not None
            else f"{library.library_slug.lower()}|custom|{campaign_slug}|{slug_leaf}"
        )
        normalized_visibility = str(visibility or "").strip()
        if existing is None and not normalized_visibility:
            normalized_visibility = self.get_custom_campaign_entry_default_visibility(campaign_slug)
        provenance = str(getattr(page, "source_ref", "") or "").strip()
        if not provenance:
            provenance = f"Published item page: {title}"
        return save_custom_campaign_entry(
            self, campaign_slug,
            expected_library=library.library_slug,
            source_id=existing.source_id if existing is not None else source.source_id,
            expected_entry=existing, prepared_item_page=page_record, item_refresh=target,
            entry_key=entry_key,
            slug=existing.slug if existing is not None else title_slug,
            title=title,
            entry_type="item",
            provenance=provenance,
            visibility=normalized_visibility,
            search_metadata=normalized_page_ref,
            body_markdown=body_markdown,
            source_page_ref=normalized_page_ref,
            item_mechanics_review_status=item_mechanics_review_status,
            item_mechanics=item_mechanics,
            actor_user_id=actor_user_id,
            can_set_private=can_set_private,
        )

    def create_custom_campaign_entry(
        self,
        campaign_slug: str,
        *,
        title: str,
        entry_type: str,
        slug_leaf: str = "",
        provenance: str = "",
        visibility: str = VISIBILITY_PLAYERS,
        search_metadata: str = "",
        body_markdown: str = "",
        source_page_ref: str = "",
        item_mechanics_review_status: object = "",
        item_mechanics: dict[str, object] | None = None,
        spell_profile: dict[str, object] | None = None,
        spell_higher_level_markdown: str | None = None,
        actor_user_id: int,
        can_set_private: bool,
        audit_source: str | None = None,
        prepare_receipt: Callable[[CustomEntryReceipt], _CUSTOM_ENTRY_RECEIPT] | None = None,
    ) -> SystemsEntryRecord | _CUSTOM_ENTRY_RECEIPT:
        require_idle_custom_entry_preparation()
        from .systems_spell_authoring import normalize_spell_profile
        normalize_spell_profile(spell_profile)
        target_type = normalize_custom_entry_type(entry_type)
        if spell_profile is not None and (target_type != "spell" or self.get_campaign_library_slug(campaign_slug).lower() != "dnd-5e"):
            raise SystemsPolicyValidationError("Spell details require a DND-5E spell entry.")
        if spell_higher_level_markdown is not None and (
                type(spell_higher_level_markdown) is not str or len(spell_higher_level_markdown) > 30000
                or spell_higher_level_markdown and target_type != "spell"):
            raise SystemsPolicyValidationError("Higher-level rules require bounded spell text.")
        if target_type == "item":
            page = self._get_campaign_item_page_record(campaign_slug, source_page_ref) if source_page_ref else None
            preflight_body = str(body_markdown or "").strip()
            if not preflight_body and page is not None:
                preflight_body = str(getattr(page, "body_markdown", "") or "").strip()
            self._validate_new_item_spell_support(
                title=title, body_markdown=sanitize_rich_markdown(preflight_body).strip(),
                explicit_mechanics=item_mechanics,
                source_page_metadata=dict(getattr(page, "metadata", {}) or {}) if page else {},
                review_status=item_mechanics_review_status,
            )
        self._require_writable_campaign_systems(campaign_slug)
        source_id = self.get_campaign_custom_source_id(campaign_slug)
        normalized_slug_leaf = slugify(slug_leaf or title).replace("/", "-").strip("-")
        if not normalized_slug_leaf:
            raise SystemsPolicyValidationError("Choose a URL slug or title before saving a custom Systems entry.")
        slug = f"{source_id.lower()}-{normalized_slug_leaf}"
        library_slug = self.get_campaign_library_slug(campaign_slug)
        library = self.store.get_library(library_slug) if library_slug else None
        if library is None and library_slug:
            library = self.ensure_builtin_library_seeded(library_slug)
        if library is None:
            raise SystemsPolicyValidationError("That campaign does not have a systems library configured.")
        existing = self.store.get_entry_by_slug(library.library_slug, slug)
        if existing is not None:
            raise SystemsPolicyValidationError("That custom Systems entry slug is already in use.")
        entry_key = f"{library.library_slug.lower()}|custom|{campaign_slug}|{normalized_slug_leaf}"
        return save_custom_campaign_entry(
            self, campaign_slug,
            expected_library=library.library_slug, source_id=source_id,
            ensure_custom_source=True, audit_source=audit_source, prepare_receipt=prepare_receipt,
            entry_key=entry_key,
            slug=slug,
            title=title,
            entry_type=entry_type,
            provenance=provenance,
            visibility=visibility,
            search_metadata=search_metadata,
            body_markdown=body_markdown,
            source_page_ref=source_page_ref,
            item_mechanics_review_status=item_mechanics_review_status,
            item_mechanics=item_mechanics,
            spell_profile=spell_profile, spell_higher_level_markdown=spell_higher_level_markdown,
            actor_user_id=actor_user_id,
            can_set_private=can_set_private,
        )

    def update_custom_campaign_entry(
        self,
        campaign_slug: str,
        entry_slug: str,
        *,
        title: str,
        entry_type: str,
        provenance: str = "",
        visibility: str = "",
        search_metadata: str = "",
        body_markdown: str = "",
        source_page_ref: str = "",
        item_mechanics_review_status: object = "",
        item_mechanics: dict[str, object] | None = None,
        spell_profile: dict[str, object] | None = None,
        spell_higher_level_markdown: str | None = None,
        actor_user_id: int,
        can_set_private: bool,
        audit_source: str | None = None,
        prepare_receipt: Callable[[CustomEntryReceipt], _CUSTOM_ENTRY_RECEIPT] | None = None,
        expected_editor_basis: str | None = None,
    ) -> SystemsEntryRecord | _CUSTOM_ENTRY_RECEIPT:
        require_idle_custom_entry_preparation()
        self._require_writable_campaign_systems(campaign_slug)
        existing = self.get_custom_campaign_entry_by_slug(campaign_slug, entry_slug)
        if existing is None:
            raise SystemsPolicyValidationError("Choose a valid custom Systems entry before saving.")
        from .systems_spell_authoring import normalize_spell_profile
        normalize_spell_profile(spell_profile)
        target_type = normalize_custom_entry_type(entry_type)
        if spell_profile is not None and (target_type != "spell" or existing.library_slug.lower() != "dnd-5e"):
            raise SystemsPolicyValidationError("Spell details require a DND-5E spell entry.")
        if spell_higher_level_markdown is not None and (
                type(spell_higher_level_markdown) is not str or len(spell_higher_level_markdown) > 30000
                or spell_higher_level_markdown and target_type != "spell"):
            raise SystemsPolicyValidationError("Higher-level rules require bounded spell text.")
        if existing.entry_type == "feature" and target_type != "feature":
            from .systems_feature_authoring import structured_feature_metadata

            if structured_feature_metadata(dict(existing.metadata or {})):
                raise SystemsPolicyValidationError(
                    "Structured feature mechanics cannot be moved to another entry type by editing prose.")
        return save_custom_campaign_entry(
            self, campaign_slug,
            expected_library=existing.library_slug, source_id=existing.source_id,
            expected_entry=existing, audit_source=audit_source, prepare_receipt=prepare_receipt,
            expected_editor_basis=expected_editor_basis,
            entry_key=existing.entry_key,
            slug=existing.slug,
            title=title,
            entry_type=entry_type,
            provenance=provenance,
            visibility=visibility,
            search_metadata=search_metadata,
            body_markdown=body_markdown,
            source_page_ref=source_page_ref,
            item_mechanics_review_status=item_mechanics_review_status,
            item_mechanics=item_mechanics,
            spell_profile=spell_profile, spell_higher_level_markdown=spell_higher_level_markdown,
            actor_user_id=actor_user_id,
            can_set_private=can_set_private,
        )

    def archive_custom_campaign_entry(
        self,
        campaign_slug: str,
        entry_slug: str,
        *,
        actor_user_id: int,
    ) -> SystemsEntryRecord:
        return self._set_custom_entry_archived(campaign_slug, entry_slug, actor_user_id, archived=True)

    def restore_custom_campaign_entry(
        self,
        campaign_slug: str,
        entry_slug: str,
        *,
        actor_user_id: int,
    ) -> SystemsEntryRecord:
        return self._set_custom_entry_archived(campaign_slug, entry_slug, actor_user_id, archived=False)

    def _set_custom_entry_archived(self, campaign_slug, entry_slug, actor_user_id, *, archived):
        action = "archiving" if archived else "restoring"
        invalid = f"Choose a valid custom Systems entry before {action}."
        if self.get_custom_campaign_entry_by_slug(campaign_slug, entry_slug) is None:
            raise SystemsPolicyValidationError(invalid)
        prepared = prepare_systems_mutation(self, campaign_slug)
        with systems_transaction():
            entry = self.get_custom_campaign_entry_by_slug(campaign_slug, entry_slug)
            if entry is None:
                raise SystemsPolicyValidationError(invalid)
            override = self.store.get_campaign_entry_override(campaign_slug, entry.entry_key)
            self.update_campaign_entry_override(
                campaign_slug, entry_key=entry.entry_key,
                visibility_override=override.visibility_override if override is not None else None,
                is_enabled_override=False if archived else None,
                actor_user_id=actor_user_id, can_set_private=True,
                commit=False, prepared=prepared,
            )
        _systems_service_cache_clear()
        return entry

    def build_shared_core_entry_mechanics_impact_warning(
        self,
        entry: SystemsEntryRecord,
    ) -> SystemsMechanicsImpactWarning | None:
        raw_entry_type = str(entry.entry_type or "").strip()
        entry_type = _normalize_mechanics_impact_entry_type(raw_entry_type)
        metadata = dict(entry.metadata or {})
        body = dict(entry.body or {})
        signals: list[SystemsMechanicsImpactSignal] = []
        surfaces: set[str] = set()

        def add_signal(label: str, detail: str, surface: str) -> None:
            surfaces.add(surface)
            signals.append(
                SystemsMechanicsImpactSignal(
                    label=label,
                    detail=detail,
                    surface=surface,
                )
            )

        if entry_type in MECHANICS_IMPACT_CHARACTER_ENTRY_TYPES:
            entry_type_label = MECHANICS_IMPACT_ENTRY_TYPE_LABELS.get(
                entry_type,
                raw_entry_type.replace("_", " ").replace("-", " ").title(),
            )
            add_signal(
                "Character-facing entry type",
                (
                    f"{entry_type_label} entries can feed native "
                    "character creation, level-up, sheet links, spell or equipment catalogs, "
                    "or campaign option overlays when this source is enabled."
                ),
                "Character tools",
            )

        if entry_type in MECHANICS_IMPACT_COMBAT_ENTRY_TYPES:
            entry_type_label = MECHANICS_IMPACT_ENTRY_TYPE_LABELS.get(
                entry_type,
                raw_entry_type.replace("_", " ").replace("-", " ").title(),
            )
            if entry_type == "monster":
                detail = (
                    "Monster entries can seed combat NPCs; HP, speed, Dexterity-derived "
                    "initiative, traits, and action sections can appear in combat and session "
                    "reference surfaces when this source is enabled."
                )
                surface = "Combat seeding"
            else:
                detail = (
                    f"{entry_type_label} entries can appear in combat or session tactical "
                    "reference surfaces when this source is enabled."
                )
                surface = "Combat/session reference"
            add_signal(
                "Combat/session-facing entry type",
                detail,
                surface,
            )

        rules_key_paths = _find_structured_key_paths(metadata, MECHANICS_IMPACT_RULE_METADATA_KEYS)
        rules_body_key_paths = _find_structured_key_paths(body, MECHANICS_IMPACT_RULE_METADATA_KEYS)
        if entry.source_id == DND5E_RULES_REFERENCE_SOURCE_ID or rules_key_paths or rules_body_key_paths:
            details = []
            if entry.source_id == DND5E_RULES_REFERENCE_SOURCE_ID:
                details.append("the shared RULES source")
            if rules_key_paths:
                details.append(f"metadata keys {_format_structured_key_paths(rules_key_paths)}")
            if rules_body_key_paths:
                details.append(f"body keys {_format_structured_key_paths(rules_body_key_paths)}")
            add_signal(
                "Rules reference identity and provenance",
                (
                    "This row carries stable rules-reference identity and source provenance used by related-rule "
                    f"links and character-math reference pages ({'; '.join(details)})."
                ),
                "Rules references",
            )

        character_key_paths = _find_structured_key_paths(metadata, MECHANICS_IMPACT_CHARACTER_METADATA_KEYS)
        character_body_key_paths = _find_structured_key_paths(body, MECHANICS_IMPACT_CHARACTER_METADATA_KEYS)
        if character_key_paths or character_body_key_paths:
            details = []
            if character_key_paths:
                details.append(f"metadata keys {_format_structured_key_paths(character_key_paths)}")
            if character_body_key_paths:
                details.append(f"body keys {_format_structured_key_paths(character_body_key_paths)}")
            add_signal(
                "Structured character mechanics",
                (
                    "Structured hooks on this row can be read by character option, progression, "
                    f"spell, resource, or derived-stat behavior ({'; '.join(details)})."
                ),
                "Character tools",
            )

        combat_key_paths = _find_structured_key_paths(metadata, MECHANICS_IMPACT_COMBAT_METADATA_KEYS)
        combat_body_key_paths = _find_structured_key_paths(body, MECHANICS_IMPACT_COMBAT_METADATA_KEYS)
        if combat_key_paths or combat_body_key_paths:
            details = []
            if combat_key_paths:
                details.append(f"metadata keys {_format_structured_key_paths(combat_key_paths)}")
            if combat_body_key_paths:
                details.append(f"body keys {_format_structured_key_paths(combat_body_key_paths)}")
            add_signal(
                "Structured combat mechanics",
                (
                    "Structured tactical fields on this row can affect combat seeding or "
                    f"encounter/session reference surfaces ({'; '.join(details)})."
                ),
                "Combat seeding",
            )

        if entry_type in MECHANICS_IMPACT_COMBAT_ENTRY_TYPES and str(entry.rendered_html or "").strip():
            add_signal(
                "Rendered tactical reference",
                (
                    "Rendered entry text can be shown in combat or session reference panels for "
                    "source-backed monsters, conditions, statuses, or actions."
                ),
                "Combat/session reference",
            )

        if not signals:
            return None
        return SystemsMechanicsImpactWarning(
            summary=(
                "This shared/core Systems row participates in app-modeled behavior. "
                "Review the impacted surfaces before saving shared-library edits."
            ),
            surfaces=tuple(sorted(surfaces)),
            signals=tuple(signals),
        )

    def update_shared_core_entry(
        self,
        campaign_slug: str,
        entry_slug: str,
        *,
        title: str,
        source_page: str = "",
        source_path: str = "",
        search_text: str = "",
        player_safe_default: bool = False,
        dm_heavy: bool = False,
        metadata: dict[str, object] | None = None,
        body: dict[str, object] | None = None,
        rendered_html: str = "",
        commit: bool = True,
        prepared: PreparedSystemsMutation | None = None,
    ) -> SystemsEntryRecord:
        context = resolve_systems_mutation(
            self, campaign_slug, commit=commit, prepared=prepared,
        )
        existing, _ = self.store.get_shared_editor_entry(context.library.library_slug, entry_slug)
        if existing is None:
            raise SystemsPolicyValidationError("Choose a valid shared/core Systems entry before saving.")
        source_state = next((state for state in context.source_states if state.source.source_id == existing.source_id), None)
        if source_state is None:
            raise SystemsPolicyValidationError("The shared/core Systems source is no longer available.")
        if "custom_campaign_slug" in (metadata or {}):
            raise SystemsPolicyValidationError("Shared/core Systems entries cannot declare a campaign owner.")
        if str(existing.entry_type or "").strip().casefold() == "item":
            self._validate_saved_item_spell_support(
                dict(metadata or {}).get("spell_support"),
                previous=dict(existing.metadata or {}).get("spell_support"),
                origin="shared_metadata",
            )
            self._validate_saved_item_spell_support(
                dict(body or {}).get("spell_support"),
                previous=dict(existing.body or {}).get("spell_support"),
                origin="shared_body",
            )

        from .prepared_counter_capability import validate_optional_counter_capability
        try:
            validate_optional_counter_capability(dict(metadata or {}))
        except (ValueError, TypeError) as exc:
            raise SystemsPolicyValidationError(str(exc)) from exc

        if existing.entry_type in {"classfeature", "subclassfeature"}:
            from .character_feature_proficiency_grants import normalize_metadata
            try:
                metadata = normalize_metadata(dict(metadata or {}))
            except (ValueError, TypeError) as exc:
                raise SystemsPolicyValidationError(str(exc)) from exc

        normalized_title = str(title or "").strip()
        if not normalized_title:
            raise SystemsPolicyValidationError("Shared/core Systems entries need a title.")
        if len(normalized_title) > 200:
            raise SystemsPolicyValidationError("Shared/core Systems entry titles must stay under 200 characters.")

        normalized_source_page = str(source_page or "").strip()
        if len(normalized_source_page) > 80:
            raise SystemsPolicyValidationError("Shared/core Systems source pages must stay under 80 characters.")
        normalized_source_path = str(source_path or "").strip()
        if len(normalized_source_path) > 1000:
            raise SystemsPolicyValidationError("Shared/core Systems source paths must stay under 1000 characters.")
        normalized_search_text = str(search_text or "").strip()
        if len(normalized_search_text) > 40_000:
            raise SystemsPolicyValidationError("Shared/core Systems search text must stay under 40,000 characters.")
        normalized_rendered_html = sanitize_rich_html(rendered_html).strip()
        if len(normalized_rendered_html) > 500_000:
            raise SystemsPolicyValidationError("Shared/core Systems rendered HTML must stay under 500,000 characters.")

        with systems_transaction(commit=commit):
            current, _ = self.store.get_shared_editor_entry(existing.library_slug, entry_slug)
            if (current is None or self.get_campaign_library_slug(campaign_slug) != existing.library_slug
                    or (current.id, current.entry_key, current.source_id, current.entry_type)
                    != (existing.id, existing.entry_key, existing.source_id, existing.entry_type)):
                raise SystemsPolicyValidationError("That shared/core Systems entry changed. Open the editor again.")
            entry = self.store.upsert_entry(
                existing.library_slug,
                existing.source_id,
                entry_key=existing.entry_key,
                entry_type=existing.entry_type,
                slug=existing.slug,
                title=normalized_title,
                source_page=normalized_source_page,
                source_path=normalized_source_path,
                search_text=normalized_search_text,
                player_safe_default=bool(player_safe_default),
                dm_heavy=bool(dm_heavy),
                metadata=dict(metadata or {}),
                body=sanitize_nested_html_fields(body or {}),
                rendered_html=normalized_rendered_html,
                commit=False,
            )
        if commit:
            _systems_service_cache_clear()
        return entry

    def _save_custom_campaign_entry(
        self,
        campaign_slug: str,
        *,
        _write,
        title: str,
        entry_type: str,
        provenance: str,
        visibility: str,
        search_metadata: str,
        body_markdown: str,
        source_page_ref: str = "",
        item_mechanics_review_status: object = "",
        item_mechanics: dict[str, object] | None = None,
        spell_profile: dict[str, object] | None = None,
        spell_higher_level_markdown: str | None = None,
        actor_user_id: int,
        can_set_private: bool,
    ) -> SystemsEntryRecord:
        require_custom_entry_write(_write, self, campaign_slug)
        library, source = _write.library, _write.source
        entry_key, slug = _write.entry_key, _write.slug
        previous_entry = _write.previous
        normalized_title = str(title or "").strip()
        if not normalized_title:
            raise SystemsPolicyValidationError("Custom Systems entries need a title.")
        if len(normalized_title) > 200:
            raise SystemsPolicyValidationError("Custom Systems entry titles must stay under 200 characters.")
        normalized_entry_type = normalize_custom_entry_type(entry_type)
        if not normalized_entry_type:
            raise SystemsPolicyValidationError("Choose an entry type before saving this custom Systems entry.")
        from .systems_spell_authoring import normalize_spell_profile, spell_narrative, render_spell_summary, PROFILE_FIELDS
        normalized_profile = normalize_spell_profile(spell_profile)
        if normalized_profile is not None and (normalized_entry_type != "spell" or library.library_slug.lower() != "dnd-5e"):
            raise SystemsPolicyValidationError("Structured spell details require a DND-5E spell entry.")
        if spell_higher_level_markdown not in (None, "") and normalized_entry_type != "spell":
            raise SystemsPolicyValidationError("Higher-level spell rules require entry type spell.")
        normalized_visibility = self._normalize_or_default_visibility(
            visibility,
            fallback=VISIBILITY_PLAYERS,
        )
        if normalized_visibility == VISIBILITY_PRIVATE and not can_set_private:
            raise SystemsPolicyValidationError("Private visibility is reserved for app admins.")
        if normalized_visibility == VISIBILITY_PUBLIC and not source.public_visibility_allowed:
            raise SystemsPolicyValidationError(
                f"{source.title} cannot be made public because that source is marked as non-public."
            )
        normalized_provenance = str(provenance or "").strip()
        if len(normalized_provenance) > 500:
            raise SystemsPolicyValidationError("Custom Systems provenance must stay under 500 characters.")
        normalized_search_metadata = str(search_metadata or "").strip()
        if len(normalized_search_metadata) > 4000:
            raise SystemsPolicyValidationError("Custom Systems searchable metadata must stay under 4000 characters.")
        normalized_body_markdown = str(body_markdown or "").strip()
        linked_item_page = None
        normalized_source_page_ref = str(source_page_ref or "").strip()
        if normalized_source_page_ref:
            if len(normalized_source_page_ref) > 500:
                raise SystemsPolicyValidationError("Linked item page references must stay under 500 characters.")
            if normalized_entry_type != "item":
                raise SystemsPolicyValidationError("Only item custom Systems entries can link item mechanics pages.")
            linked_item_page = checked_custom_item_page(_write, normalized_source_page_ref)
            if linked_item_page is None:
                raise SystemsPolicyValidationError("Choose a valid published item page before saving item mechanics.")
            normalized_source_page_ref = str(getattr(linked_item_page, "page_ref", "") or "").strip()
            if not normalized_body_markdown:
                normalized_body_markdown = str(getattr(linked_item_page, "body_markdown", "") or "").strip()
            if not normalized_provenance:
                linked_page = getattr(linked_item_page, "page", None)
                linked_title = str(getattr(linked_page, "title", "") or "").strip()
                normalized_provenance = f"Published item page: {linked_title or normalized_source_page_ref}"
        normalized_body_markdown = sanitize_rich_markdown(normalized_body_markdown).strip()
        if not normalized_body_markdown:
            raise SystemsPolicyValidationError("Custom Systems entries need a rendered body.")
        if len(normalized_body_markdown) > 100_000:
            raise SystemsPolicyValidationError("Custom Systems entry bodies must stay under 100,000 characters.")
        rendered_html = sanitize_rich_html(
            markdown.Markdown(extensions=["fenced_code", "tables", "sane_lists"]).convert(
                normalized_body_markdown
            )
        )
        search_text = " ".join(
            part
            for part in (
                normalized_title,
                normalized_entry_type,
                source.source_id,
                normalized_provenance,
                normalized_search_metadata,
            )
            if part
        ).lower()
        # Preserve server-owned feature/spell metadata from the same locked identity.
        # Omitting a profile never normalizes or invents mechanical fields.
        preserve_structure = (previous_entry is not None
                              and previous_entry.entry_type == normalized_entry_type
                              and normalized_entry_type in {"feature", "spell"})
        metadata = deepcopy(dict(previous_entry.metadata or {})) if preserve_structure else {}
        metadata.update({
            "custom_campaign_slug": campaign_slug,
            "provenance": normalized_provenance,
            "search_metadata": normalized_search_metadata,
            "body_format": "markdown",
            "body_markdown": normalized_body_markdown,
            "updated_by_user_id": actor_user_id,
        })
        if _write.effects is not None:
            if normalized_entry_type != "feature" or previous_entry is not None:
                raise SystemsPolicyValidationError("Registered grants are create-only.")
            metadata["mechanic_effects"] = deepcopy(_write.effects)
        body = deepcopy(dict(previous_entry.body or {})) if preserve_structure else {}
        body["markdown"] = normalized_body_markdown
        if normalized_entry_type == "item":
            source_page_metadata = (
                dict(getattr(linked_item_page, "metadata", {}) or {})
                if linked_item_page is not None
                else {}
            )
            previous = previous_entry
            old_metadata = dict(getattr(previous, "metadata", {}) or {})
            retained_mechanics = None
            if item_mechanics is None:
                item_mechanics = retained_curated_campaign_item_mechanics(old_metadata)
                retained_mechanics = item_mechanics
                if not str(item_mechanics_review_status or "").strip():
                    item_mechanics_review_status = old_metadata.get("campaign_item_mechanics_review_status", "draft")
            self._validate_new_item_spell_support(
                title=normalized_title, body_markdown=normalized_body_markdown,
                explicit_mechanics=item_mechanics, source_page_metadata=source_page_metadata,
                previous=previous, review_status=item_mechanics_review_status,
            )
            old_rule = old_metadata.get("spell_support")
            draft_metadata = build_campaign_item_mechanics_metadata(
                title=normalized_title, body_markdown=normalized_body_markdown,
                explicit_mechanics=item_mechanics, source_page_ref=normalized_source_page_ref,
                source_page_metadata=source_page_metadata, review_status="draft",
                intake_mode="published_page" if normalized_source_page_ref else "direct",
            )
            old_invalid = bool(old_rule not in (None, "", [], {}) and
                               parse_item_spell_support(old_rule).diagnostics)
            if old_invalid and self._same_saved_item_spell_support(draft_metadata.get("spell_support"), old_rule):
                item_mechanics_metadata = draft_metadata
                item_mechanics_metadata["campaign_item_mechanics_review_status"] = (
                    normalize_campaign_item_review_status(item_mechanics_review_status)
                )
                for key in ("campaign_item_mechanics_review_status",
                            "campaign_item_mechanics_support_state"):
                    if key in old_metadata:
                        item_mechanics_metadata[key] = old_metadata[key]
                review = dict(item_mechanics_metadata.get("campaign_item_mechanics") or {})
                review["review_status"] = normalize_campaign_item_review_status(item_mechanics_review_status)
                review["support_state"] = item_mechanics_metadata.get(
                    "campaign_item_mechanics_support_state", review.get("support_state")
                )
                item_mechanics_metadata["campaign_item_mechanics"] = review
            else:
                item_mechanics_metadata = build_campaign_item_mechanics_metadata(
                    title=normalized_title, body_markdown=normalized_body_markdown,
                    explicit_mechanics=item_mechanics, source_page_ref=normalized_source_page_ref,
                    source_page_metadata=source_page_metadata,
                    review_status=item_mechanics_review_status,
                    intake_mode="published_page" if normalized_source_page_ref else "direct",
                )
            if retained_mechanics:
                old_provenance = {
                    **dict(dict(old_metadata.get("campaign_item_mechanics") or {}).get("field_provenance") or {}),
                    **dict(old_metadata.get("campaign_item_mechanics_field_provenance") or {}),
                }
                current_provenance = dict(item_mechanics_metadata.get("campaign_item_mechanics_field_provenance") or {})
                for key in retained_mechanics:
                    if key in old_provenance:
                        current_provenance[key] = deepcopy(old_provenance[key])
                item_mechanics_metadata["campaign_item_mechanics_field_provenance"] = current_provenance
                item_mechanics_metadata["campaign_item_mechanics"]["field_provenance"] = deepcopy(current_provenance)
            self._validate_saved_item_spell_support(
                item_mechanics_metadata.get("spell_support"),
                previous=old_rule, origin="saved",
            )
            metadata.update(item_mechanics_metadata)
            body["item_mechanics"] = dict(item_mechanics_metadata.get("campaign_item_mechanics") or {})
        has_spell_profile = normalized_profile is not None or any(key in metadata for key in PROFILE_FIELDS)
        if spell_higher_level_markdown not in (None, "") and not (
                normalized_entry_type == "spell" and library.library_slug.lower() == "dnd-5e" and has_spell_profile):
            raise SystemsPolicyValidationError("Add structured spell details before saving separate higher-level rules.")
        if normalized_entry_type == "spell" and library.library_slug.lower() == "dnd-5e" and has_spell_profile:
            if normalized_profile is not None:
                metadata.update(normalized_profile)
                metadata["custom_spell_profile_version"] = 1
            current_rules = spell_narrative(metadata, body, normalized_body_markdown, spell_higher_level_markdown)
            rendered_html = sanitize_rich_html(render_spell_summary(metadata) + markdown.Markdown(
                extensions=["fenced_code", "tables", "sane_lists"]).convert(current_rules))
        if library.library_slug.lower() == XIANXIA_SYSTEM_CODE.lower():
            self._stamp_xianxia_custom_entry_metadata(
                metadata=metadata,
                body=body,
                entry_type=normalized_entry_type,
                slug=slug,
                title=normalized_title,
            )
        entry = self.store.upsert_entry(
            library.library_slug,
            source.source_id,
            entry_key=entry_key,
            entry_type=normalized_entry_type,
            slug=slug,
            title=normalized_title,
            source_path=normalized_provenance,
            search_text=search_text,
            player_safe_default=(previous_entry.player_safe_default
                if _write.retain_visibility
                else normalized_visibility in {VISIBILITY_PUBLIC, VISIBILITY_PLAYERS}),
            dm_heavy=(previous_entry.dm_heavy
                if _write.retain_visibility
                else normalized_visibility in {VISIBILITY_DM, VISIBILITY_PRIVATE}),
            metadata=metadata,
            body=body,
            source_page=(previous_entry.source_page if previous_entry is not None else ""),
            rendered_html=rendered_html,
            commit=False,
        )
        if _write.refresh_policy:
            self.store.upsert_campaign_policy(
                campaign_slug, library_slug=library.library_slug,
                updated_by_user_id=actor_user_id, commit=False,
            )
        previous_override = _write.previous_override
        if not _write.retain_visibility or previous_override is not None:
            self.store.upsert_campaign_entry_override(
                campaign_slug, library_slug=library.library_slug,
                entry_key=entry.entry_key,
                visibility_override=(previous_override.visibility_override
                    if _write.retain_visibility else normalized_visibility),
                is_enabled_override=(previous_override.is_enabled_override
                    if previous_override is not None else None),
                updated_by_user_id=actor_user_id, commit=False,
            )
        refreshed_entry = self.store.get_entry(library.library_slug, entry.entry_key)
        if refreshed_entry is None:
            raise RuntimeError("Failed to reload custom Systems entry.")
        return refreshed_entry

    @staticmethod
    def _same_saved_item_spell_support(left: object, right: object) -> bool:
        # Match stored JSON types, including nonfinite historical values
        # accepted by the existing Systems JSON encoder.
        try:
            return json.dumps(left, sort_keys=True) == json.dumps(right, sort_keys=True)
        except (TypeError, ValueError):
            return False

    @classmethod
    def _validate_saved_item_spell_support(cls, rule: object, *, previous: object = None,
                                           origin: str) -> None:
        if rule in (None, "", [], {}) or cls._same_saved_item_spell_support(rule, previous):
            return
        parsed = parse_item_spell_support(rule, origin=origin)
        if parsed.diagnostics or any(record.invalid for record in parsed.records):
            first = parsed.diagnostics[0] if parsed.diagnostics else None
            location = f"{first.origin}.{first.field_path}" if first else origin
            raise SystemsPolicyValidationError(
                f"Item spell support needs repair at {location[:180]}."
            )

    @classmethod
    def _validate_new_item_spell_support(
        cls, *, title: str, body_markdown: str,
        explicit_mechanics: dict[str, object] | None,
        source_page_metadata: dict[str, object] | None,
        previous: SystemsEntryRecord | None = None,
        final_rule: object = None,
        review_status: object = "draft",
    ) -> None:
        old = dict(getattr(previous, "metadata", {}) or {}).get("spell_support")
        inferred, _, _ = interpret_campaign_item_mechanics(title=title, body_markdown=body_markdown)
        page = _extract_supported_page_metadata(source_page_metadata)
        manual = normalize_explicit_campaign_item_mechanics(explicit_mechanics)
        for origin, contribution in (("body", inferred), ("published_page_metadata", page),
                                     ("manual_review", manual)):
            if "spell_support" in contribution:
                cls._validate_saved_item_spell_support(
                    contribution["spell_support"], previous=old, origin=origin,
                )
        preview = build_campaign_item_mechanics_metadata(
            title=title, body_markdown=body_markdown,
            explicit_mechanics=explicit_mechanics,
            source_page_metadata=source_page_metadata, review_status="draft",
        )
        preview_rule = preview.get("spell_support")
        old_invalid = bool(old not in (None, "", [], {}) and
                           parse_item_spell_support(old).diagnostics)
        old_status = str(dict(getattr(previous, "metadata", {}) or {}).get(
            "campaign_item_mechanics_review_status") or "").strip()
        retained_invalid = old_invalid and cls._same_saved_item_spell_support(preview_rule, old)
        if (retained_invalid and old_status
                and normalize_campaign_item_review_status(review_status) != old_status):
            raise SystemsPolicyValidationError(
                "Repair the saved item spell rule before changing its review status."
            )
        if not retained_invalid:
            # The approved build checks cross-contribution behavior and
            # duplicate claims even when the entry is being saved as draft.
            final_preview = build_campaign_item_mechanics_metadata(
                title=title, body_markdown=body_markdown,
                explicit_mechanics=explicit_mechanics,
                source_page_metadata=source_page_metadata, review_status="approved",
            )
            cls._validate_saved_item_spell_support(
                final_preview.get("spell_support"), previous=old,
                origin="assembled_preview",
            )
        cls._validate_saved_item_spell_support(
            preview_rule, previous=old, origin="saved_preview",
        )
        if final_rule is not None:
            cls._validate_saved_item_spell_support(final_rule, previous=old, origin="saved")

    def _stamp_xianxia_custom_entry_metadata(
        self,
        *,
        metadata: dict[str, object],
        body: dict[str, object],
        entry_type: str,
        slug: str,
        title: str,
    ) -> None:
        facet = get_xianxia_entry_facet_definition(entry_type)
        if facet is None:
            return

        facet_key = str(facet["key"])
        metadata["xianxia_custom_entry"] = True
        metadata["xianxia_entry_facets"] = [facet_key]
        metadata["xianxia_entry_facet_labels"] = [str(facet["label"])]
        body["xianxia_custom_entry"] = True
        body["xianxia_entry_facets"] = [facet_key]

        support_state = str(facet.get("support_state") or "").strip()
        if support_state:
            metadata["support_state"] = support_state
            metadata["xianxia_support_state"] = support_state
            body["support_state"] = support_state
            body["xianxia_support_state"] = support_state

        if facet_key != "martial_art":
            return

        martial_art_key = re.sub(r"[^a-z0-9_]+", "_", slug.lower()).strip("_")
        if not martial_art_key:
            martial_art_key = re.sub(r"[^a-z0-9_]+", "_", title.lower()).strip("_")
        metadata.update(
            {
                "catalog_role": "parent",
                "xianxia_catalog_role": "parent",
                "custom_martial_art": True,
                "xianxia_custom_martial_art": True,
                "martial_art_key": martial_art_key,
                "xianxia_martial_art_key": martial_art_key,
                "martial_art_slug": slug,
                "xianxia_martial_art_slug": slug,
                "rank_records_seeded": False,
                "rank_records_status": "gm_authored_custom_markdown",
                "rank_completion_status": "gm_authored_custom_markdown",
                "xianxia_rank_completion_status": "gm_authored_custom_markdown",
            }
        )
        body["xianxia_martial_art"] = {
            "catalog_role": "parent",
            "custom_martial_art": True,
            "xianxia_custom_martial_art": True,
            "martial_art_key": martial_art_key,
            "xianxia_martial_art_key": martial_art_key,
            "martial_art_slug": slug,
            "xianxia_martial_art_slug": slug,
            "rank_records_seeded": False,
            "rank_records_status": "gm_authored_custom_markdown",
            "rank_completion_status": "gm_authored_custom_markdown",
            "rank_records": [],
            "xianxia_martial_art_rank_records": [],
            "missing_rank_records": [],
            "xianxia_martial_art_missing_rank_records": [],
            "parent_note": (
                "GM-created custom Martial Art authored through the campaign custom "
                "Systems entry path."
            ),
        }

    def get_campaign_policy(self, campaign_slug: str) -> CampaignSystemsPolicyRecord | None:
        library = self.get_campaign_library(campaign_slug)
        if library is None:
            return None
        policy = self.store.get_campaign_policy(campaign_slug)
        if policy is not None:
            return policy if policy.library_slug == library.library_slug else None
        now = utcnow()
        return CampaignSystemsPolicyRecord(
            campaign_slug=campaign_slug,
            library_slug=library.library_slug,
            status="active",
            allow_dm_shared_core_entry_edits=False,
            proprietary_acknowledged_at=None,
            proprietary_acknowledged_by_user_id=None,
            created_at=now,
            updated_at=now,
            updated_by_user_id=None,
        )

    def update_campaign_shared_core_entry_edit_permission(
        self,
        campaign_slug: str,
        *,
        allow_dm_shared_core_entry_edits: bool,
        actor_user_id: int | None,
        commit: bool = True,
        prepared: PreparedSystemsMutation | None = None,
    ) -> CampaignSystemsPolicyRecord:
        context = resolve_systems_mutation(
            self, campaign_slug, commit=commit, prepared=prepared,
        )
        library = context.library
        with systems_transaction(commit=commit):
            policy = self.store.upsert_campaign_policy(
                campaign_slug,
                library_slug=library.library_slug,
                status="active",
                allow_dm_shared_core_entry_edits=allow_dm_shared_core_entry_edits,
                updated_by_user_id=actor_user_id,
                commit=False,
            )
        return policy

    def list_campaign_source_states(self, campaign_slug: str) -> list[CampaignSourceState]:
        prepared = self._combat_detail_preparation(campaign_slug)
        if prepared is not None:
            return prepared.sources()
        def _load_source_states() -> list[CampaignSourceState]:
            library = self.get_campaign_library(campaign_slug)
            if library is None:
                return []
            return self._build_campaign_source_states(campaign_slug, library)

        return list(
            _systems_service_cache_get(
                ("campaign-source-states", campaign_slug),
                _load_source_states,
                systems_service=self,
                campaign_slug=campaign_slug,
            )
            or []
        )

    def list_existing_campaign_source_states(self, campaign_slug: str) -> list[CampaignSourceState]:
        """Resolve the campaign's current ruleset and read a seeded catalog without provisioning."""
        library_slug = self.get_campaign_library_slug(campaign_slug)
        library = self.store.get_library(library_slug) if library_slug else None
        return self._build_campaign_source_states(campaign_slug, library) if library is not None else []

    def count_management_sources(self, campaign_slug: str) -> int:
        self.get_campaign_library(campaign_slug)
        return len(self.list_management_source_states(campaign_slug))

    @read_snapshot
    def list_management_source_states(self, campaign_slug: str) -> list[CampaignSourceState]:
        source_id = self.get_unambiguous_campaign_custom_source_id(campaign_slug)
        return [
            state for state in self.list_existing_campaign_source_states(campaign_slug)
            if is_selectable_campaign_source(state.source, source_id)
        ]

    def list_campaign_source_states_for_character_read(
        self,
        campaign_slug: str,
    ) -> list[CampaignSourceState]:
        library = self.get_campaign_library_for_character_read(campaign_slug)
        if library is None:
            return []
        return list(
            _systems_service_cache_get(
                (
                    "character-read-campaign-source-states",
                    id(self.store),
                    campaign_slug,
                    library.library_slug,
                ),
                lambda: self._build_campaign_source_states(campaign_slug, library),
                systems_service=self,
                campaign_slug=campaign_slug,
            )
            or []
        )

    def _build_campaign_source_states(
        self,
        campaign_slug: str,
        library: SystemsLibraryRecord,
    ) -> list[CampaignSourceState]:
        configured_by_id = {
            item.source_id: item
            for item in self.store.list_campaign_enabled_sources(campaign_slug)
            if item.library_slug == library.library_slug
        }
        seed_by_id = self._campaign_source_seed_map(campaign_slug)
        return [
            self._resolve_campaign_source_state(source, configured_by_id.get(source.source_id),
                                                seed_by_id.get(source.source_id, {}))
            for source in self.store.list_sources(library.library_slug)
        ]

    def _resolve_campaign_source_state(self, source, configured, seed) -> CampaignSourceState:
        if configured is not None:
            is_enabled = configured.is_enabled
            default_visibility = configured.default_visibility
        else:
            is_enabled = bool(seed["enabled"]) if "enabled" in seed else self._default_enabled_for_source(source)
            default_visibility = self._normalize_or_default_visibility(
                seed.get("default_visibility"), fallback=self._default_visibility_for_source(source),
            )
        return CampaignSourceState(
            source=source,
            is_enabled=is_enabled,
            default_visibility=self.clamp_visibility_for_source(source, default_visibility),
            is_configured=configured is not None,
        )

    def _campaign_source_state_map(self, campaign_slug: str) -> dict[str, CampaignSourceState]:
        def _load_state_map() -> dict[str, CampaignSourceState]:
            return {
                row.source.source_id: row
                for row in self.list_campaign_source_states(campaign_slug)
                if row.source.source_id
            }

        return dict(
            _systems_service_cache_get(
                ("campaign-source-state-map", campaign_slug),
                _load_state_map,
                systems_service=self,
                campaign_slug=campaign_slug,
            )
            or {}
        )

    def _campaign_source_state_map_for_character_read(
        self,
        campaign_slug: str,
        *,
        source_id: str | None = None,
    ) -> dict[str, CampaignSourceState] | CampaignSourceState | None:
        cache_key = ("character-read-campaign-source-state-map", id(self.store), campaign_slug)

        def load_state_map():
            return {
                row.source.source_id: row
                for row in self.list_campaign_source_states_for_character_read(campaign_slug)
                if row.source.source_id
            }

        if source_id is not None:
            if getattr(self, "source_read_phase", None) is None:
                return self._campaign_source_state_map_for_character_read(campaign_slug).get(source_id)
            return _systems_service_cache_record(
                cache_key, source_id, load_state_map,
                systems_service=self, campaign_slug=campaign_slug,
            )
        return dict(
            _systems_service_cache_get(
                cache_key,
                load_state_map,
                systems_service=self,
                campaign_slug=campaign_slug,
            )
            or {}
        )

    def get_builder_static_revision(
        self,
        campaign_slug: str,
        *,
        entry_types: tuple[str, ...],
    ) -> tuple[object, ...] | None:
        prepared = self._combat_detail_preparation(campaign_slug)
        library = prepared.library() if prepared is not None else self.get_campaign_library(campaign_slug)
        if library is None:
            return None
        return self._build_builder_static_revision(
            campaign_slug,
            library=library,
            entry_types=entry_types,
        )

    def get_builder_static_revision_for_character_read(
        self,
        campaign_slug: str,
        *,
        entry_types: tuple[str, ...],
    ) -> tuple[object, ...] | None:
        library_slug = self.get_campaign_library_slug(campaign_slug)
        if not library_slug:
            return None
        library, revision = self.store.get_library_with_revision(library_slug)
        if library is None:
            # Preserve the existing missing-library bootstrap, then capture the
            # completed seed's identity before any cache content is built.
            if self.ensure_builtin_library_seeded(library_slug) is None:
                return None
            library, revision = self.store.get_library_with_revision(library_slug)
        if library is None:
            return None
        return self._build_builder_static_revision(
            campaign_slug,
            library=library,
            entry_types=entry_types,
            revision=revision,
        )

    def _build_builder_static_revision(
        self,
        campaign_slug: str,
        *,
        library: SystemsLibraryRecord,
        entry_types: tuple[str, ...],
        revision: str | None = None,
    ) -> tuple[object, ...] | None:
        normalized_entry_types = tuple(
            sorted(
                {
                    str(entry_type or "").strip()
                    for entry_type in tuple(entry_types or ())
                    if str(entry_type or "").strip()
                }
            )
        )
        if not normalized_entry_types:
            return None

        if revision is None:
            revision = self.get_durable_revision()
        if revision is None:
            return None
        return (
            library.library_slug,
            normalized_entry_types,
            self.get_cache_context(campaign_slug, entry_types=()),
            revision,
        )

    def get_campaign_source_state(self, campaign_slug: str, source_id: str) -> CampaignSourceState | None:
        normalized_source_id = source_id.strip()
        if not normalized_source_id:
            return None
        return self._campaign_source_state_map(campaign_slug).get(normalized_source_id)

    def get_campaign_source_state_for_character_read(
        self,
        campaign_slug: str,
        source_id: str,
    ) -> CampaignSourceState | None:
        normalized_source_id = source_id.strip()
        if not normalized_source_id:
            return None
        return self._campaign_source_state_map_for_character_read(
            campaign_slug, source_id=normalized_source_id
        )

    def list_entry_type_counts_for_campaign_source(
        self,
        campaign_slug: str,
        source_id: str,
    ) -> list[tuple[str, int]]:
        state = self.get_campaign_source_state(campaign_slug, source_id)
        if state is None or not state.is_enabled:
            return []
        return self.store.list_entry_type_counts_for_campaign_source(
            campaign_slug,
            state.source.library_slug,
            state.source.source_id,
        )

    def list_entries_for_campaign_source(
        self,
        campaign_slug: str,
        source_id: str,
        *,
        entry_type: str | None = None,
        query: str = "",
        limit: int | None = None,
    ) -> list[SystemsEntryRecord]:
        state = self.get_campaign_source_state(campaign_slug, source_id)
        if state is None or not state.is_enabled:
            return []
        return self.list_entries_for_source_state(
            campaign_slug, state, entry_type=entry_type, query=query, limit=limit,
        )

    def list_source_category_entry_ids(
        self, campaign_slug: str, state: CampaignSourceState, *,
        entry_type: str, query: str, entry_ids: list[int],
    ) -> list[int]:
        return self.store.list_source_category_entry_ids(
            campaign_slug, state.source.library_slug, state.source.source_id,
            entry_type=entry_type, query=query, entry_ids=entry_ids, book_sort_key=self._book_browse_sort_key,
        )

    def list_entries_for_source_state(
        self,
        campaign_slug: str,
        state: CampaignSourceState,
        *,
        entry_type: str | None = None,
        query: str = "",
        limit: int | None = None,
        entry_ids: list[int] | None = None,
    ) -> list[SystemsEntryRecord]:
        """Read one group from a source already resolved in this snapshot."""
        entries = self.store.list_entries_for_campaign_source(
            campaign_slug,
            state.source.library_slug,
            state.source.source_id,
            entry_type=entry_type,
            query=query,
            limit=limit,
            **({"entry_ids": entry_ids} if entry_ids is not None else {}),
        )
        if any(entry.entry_type == "book" for entry in entries):
            return sorted(entries, key=self._entry_source_browse_sort_key)
        return entries

    def list_enabled_entries_for_campaign(
        self,
        campaign_slug: str,
        *,
        entry_type: str | None = None,
        query: str = "",
        limit: int | None = None,
    ) -> list[SystemsEntryRecord]:
        prepared = self._combat_detail_preparation(campaign_slug)
        library = prepared.library() if prepared is not None else self.get_campaign_library(campaign_slug)
        if library is None:
            return []

        return self._list_enabled_entries_for_campaign_library(
            campaign_slug,
            library=library,
            source_states=self.list_campaign_source_states(campaign_slug),
            entry_type=entry_type,
            query=query,
            limit=limit,
            cache_namespace="enabled-entries",
        )

    def select_enabled_entries_for_campaign(
        self,
        campaign_slug: str,
        *,
        entry_type: str,
        select_entry_ids: Callable[[list[tuple]], set[int]],
        include_slug: bool = False,
        include_metadata: bool = False,
    ) -> list[SystemsEntryRecord]:
        """Select from eligible ID, key and title rows with optional source fields."""
        library = self.get_campaign_library(campaign_slug)
        if library is None:
            return []
        source_ids = [
            str(row.source.source_id or "").strip()
            for row in self.list_campaign_source_states(campaign_slug)
            if row.is_enabled and str(row.source.source_id or "").strip()
        ]
        metadata_options = {"include_metadata": True} if include_metadata else {}
        return self.store.select_entries_for_campaign(
            campaign_slug, library.library_slug, source_ids, entry_type=entry_type,
            select_entry_ids=select_entry_ids, include_slug=include_slug, **metadata_options,
        )

    def get_enabled_entry_by_raw_key_for_campaign(
        self, campaign_slug: str, entry_key: str, *, entry_type: str,
    ) -> SystemsEntryRecord | None:
        """Apply the enabled catalog's policy to one verbatim, indexed identity."""
        library = self.get_campaign_library(campaign_slug)
        if library is None:
            return None
        entries = self.store.list_entries_for_campaign_by_identity(
            campaign_slug, library.library_slug, enabled_source_ids(self.list_campaign_source_states(campaign_slug)),
            entry_type=entry_type, raw_entry_key=entry_key,
        )
        return entries[0] if entries else None

    def list_enabled_entries_by_identity_for_campaign(
        self,
        campaign_slug: str,
        *,
        entry_type: str,
        entry_keys: list[str] | None = None,
        entry_slugs: list[str] | None = None,
        exact_titles: list[str] | None = None,
    ) -> list[SystemsEntryRecord]:
        library = self.get_campaign_library(campaign_slug)
        if library is None:
            return []
        enabled_source_ids = [
            str(row.source.source_id or "").strip()
            for row in self.list_campaign_source_states(campaign_slug)
            if row.is_enabled and str(row.source.source_id or "").strip()
        ]
        if not enabled_source_ids:
            return []
        return self.store.list_entries_for_campaign_by_identity(
            campaign_slug,
            library.library_slug,
            enabled_source_ids,
            entry_type=entry_type,
            entry_keys=entry_keys,
            entry_slugs=entry_slugs,
            exact_titles=exact_titles,
        )

    def list_enabled_entries_for_character_read(
        self,
        campaign_slug: str,
        *,
        entry_type: str | None = None,
        query: str = "",
        limit: int | None = None,
    ) -> list[SystemsEntryRecord]:
        library = self.get_campaign_library_for_character_read(campaign_slug)
        if library is None:
            return []
        return self._list_enabled_entries_for_campaign_library(
            campaign_slug,
            library=library,
            source_states=self.list_campaign_source_states_for_character_read(campaign_slug),
            entry_type=entry_type,
            query=query,
            limit=limit,
            cache_namespace="character-read-enabled-entries",
        )

    def _list_enabled_entries_for_campaign_library(
        self,
        campaign_slug: str,
        *,
        library: SystemsLibraryRecord,
        source_states: list[CampaignSourceState],
        entry_type: str | None,
        query: str,
        limit: int | None,
        cache_namespace: str,
    ) -> list[SystemsEntryRecord]:

        normalized_query = str(query or "").strip()

        def _load_entries() -> list[SystemsEntryRecord]:
            source_ids = enabled_source_ids(source_states)
            if not source_ids:
                return []
            return self.store.list_entries_for_campaign(
                campaign_slug,
                library.library_slug,
                source_ids,
                entry_type=entry_type,
                query=normalized_query,
                limit=limit,
            )

        return list(
            _systems_service_cache_get(
                (
                    cache_namespace,
                    id(self.store),
                    campaign_slug,
                    library.library_slug,
                    entry_type or "",
                    normalized_query,
                    limit,
                ),
                _load_entries,
                systems_service=self,
                campaign_slug=campaign_slug,
            )
            or []
        )

    def count_entries_for_source(
        self,
        campaign_slug: str,
        source_id: str,
        *,
        entry_type: str | None = None,
    ) -> int:
        state = self.get_campaign_source_state(campaign_slug, source_id)
        if state is None:
            return 0
        return self.store.count_entries_for_campaign_source(
            campaign_slug,
            state.source.library_slug,
            state.source.source_id,
            entry_type=entry_type,
        )

    def _class_feature_entries_by_class_identity(
        self,
        campaign_slug: str,
        *, identity: tuple[str, str] | None = None,
    ) -> dict[tuple[str, str], list[SystemsEntryRecord]] | list[SystemsEntryRecord]:
        def _load_lookup() -> dict[tuple[str, str], list[SystemsEntryRecord]]:
            return feature_entries_by_identity(self.list_enabled_entries_for_campaign(
                campaign_slug, entry_type="classfeature", limit=None,
            ), kind="classfeature")

        cache_key = (
            "class-feature-entries-by-class", self._policy_read_cache_namespace(), campaign_slug,
        )
        if identity is not None:
            return _systems_service_cache_bucket(
                cache_key, identity, _load_lookup, systems_service=self,
                campaign_slug=campaign_slug, entry_types=("classfeature",),
            )
        return dict(
            _systems_service_cache_get(
                cache_key,
                _load_lookup,
                systems_service=self,
                campaign_slug=campaign_slug,
                entry_types=("classfeature",),
            )
            or {}
        )

    def _subclass_feature_entries_by_class_and_source(
        self,
        campaign_slug: str,
        *, identity: tuple[str, str, str] | None = None,
    ) -> dict[tuple[str, str, str], list[SystemsEntryRecord]] | list[SystemsEntryRecord]:
        def _load_lookup() -> dict[tuple[str, str, str], list[SystemsEntryRecord]]:
            return feature_entries_by_identity(self.list_enabled_entries_for_campaign(
                campaign_slug, entry_type="subclassfeature", limit=None,
            ), kind="subclassfeature")

        cache_key = (
            "subclass-feature-entries-by-class-source", self._policy_read_cache_namespace(), campaign_slug,
        )
        if identity is not None:
            return _systems_service_cache_bucket(
                cache_key, identity, _load_lookup, systems_service=self,
                campaign_slug=campaign_slug, entry_types=("subclassfeature",),
            )
        return dict(
            _systems_service_cache_get(
                cache_key,
                _load_lookup,
                systems_service=self,
                campaign_slug=campaign_slug,
                entry_types=("subclassfeature",),
            )
            or {}
        )








    def build_class_starting_proficiency_rows(
        self,
        campaign_slug: str,
        entry: SystemsEntryRecord,
    ) -> list[dict[str, object]]:
        if entry.entry_type != "class":
            return []

        raw_rows = entry.body.get("starting_proficiencies")
        if not isinstance(raw_rows, list):
            return []

        skill_lookup = self._build_skill_entry_lookup(campaign_slug)
        rows: list[dict[str, object]] = []
        for raw_row in raw_rows:
            if not isinstance(raw_row, dict):
                continue
            name = str(raw_row.get("name", "") or "").strip()
            if not name:
                continue
            rows.append(
                {
                    "name": name,
                    "blocks": self._build_class_proficiency_blocks(
                        raw_row.get("entries"),
                        skill_lookup=skill_lookup if name.lower() == "skills" else None,
                    ),
                }
            )
        return [row for row in rows if row["blocks"]]

    def build_class_optionalfeature_sections(
        self,
        campaign_slug: str,
        entry: SystemsEntryRecord,
        class_feature_progression_groups: list[dict[str, object]],
    ) -> list[dict[str, object]]:
        if entry.entry_type != "class":
            return []

        raw_progression = entry.metadata.get("optionalfeature_progression")
        if not isinstance(raw_progression, list):
            return []

        feature_type_lookup = self._build_optionalfeature_feature_type_lookup(campaign_slug)
        optionalfeature_lookup = self._build_optionalfeature_entry_lookup(campaign_slug)
        standalone_sections: list[dict[str, object]] = []
        for raw_section in raw_progression:
            section = self._build_class_optionalfeature_section(
                campaign_slug,
                raw_section,
                feature_type_lookup=feature_type_lookup,
                optionalfeature_lookup=optionalfeature_lookup,
            )
            if section is None:
                continue
            if not self._attach_optionalfeature_section_to_matching_class_feature(
                section,
                class_feature_progression_groups,
            ):
                standalone_sections.append(section)
        return standalone_sections

    def build_subclass_optionalfeature_sections(
        self,
        campaign_slug: str,
        entry: SystemsEntryRecord,
        subclass_feature_progression_groups: list[dict[str, object]],
    ) -> list[dict[str, object]]:
        if entry.entry_type != "subclass":
            return []

        raw_progression = entry.metadata.get("optionalfeature_progression")
        if not isinstance(raw_progression, list):
            return []

        feature_type_lookup = self._build_optionalfeature_feature_type_lookup(campaign_slug)
        optionalfeature_lookup = self._build_optionalfeature_entry_lookup(campaign_slug)
        standalone_sections: list[dict[str, object]] = []
        for raw_section in raw_progression:
            section = self._build_class_optionalfeature_section(
                campaign_slug,
                raw_section,
                feature_type_lookup=feature_type_lookup,
                optionalfeature_lookup=optionalfeature_lookup,
            )
            if section is None:
                continue
            if not self._attach_optionalfeature_section_to_matching_class_feature(
                section,
                subclass_feature_progression_groups,
            ):
                standalone_sections.append(section)
        return standalone_sections

    def build_feature_detail_card(
        self,
        campaign_slug: str,
        entry: SystemsEntryRecord,
    ) -> dict[str, object] | None:
        if entry.entry_type not in {"classfeature", "subclassfeature", "optionalfeature"}:
            return None
        return self._build_embedded_feature_card(
            campaign_slug,
            entry,
            optionalfeature_lookup=self._build_optionalfeature_entry_lookup(campaign_slug),
        )

    def build_character_sheet_entry_body_html(
        self,
        campaign_slug: str,
        entry: SystemsEntryRecord,
    ) -> str:
        updated_at = getattr(entry, "updated_at", None)
        entry_revision = (
            updated_at.isoformat()
            if callable(getattr(updated_at, "isoformat", None))
            else str(updated_at or "").strip()
        )

        def _build_body_html() -> str:
            body_entries = entry.body.get("entries")
            if body_entries is not None:
                body_html, _ = self._render_embedded_content(
                    campaign_slug,
                    body_entries,
                    heading_level=5,
                    extract_option_groups=False,
                    optionalfeature_lookup=self._build_optionalfeature_entry_lookup(campaign_slug),
                    preferred_source_id=entry.source_id,
                )
                if body_html.strip():
                    return body_html

            if entry.entry_type == "class":
                progression_html = self._render_character_sheet_progression_groups(
                    self.build_class_feature_progression_for_class_entry(campaign_slug, entry),
                )
                if progression_html:
                    return progression_html
            if entry.entry_type == "subclass":
                progression_html = self._render_character_sheet_progression_groups(
                    self.build_subclass_feature_progression_for_subclass_entry(campaign_slug, entry),
                )
                if progression_html:
                    return progression_html

            return self._strip_systems_entry_summary_section(entry.rendered_html)

        return str(
            _systems_service_cache_get(
                (
                    "character-sheet-entry-body-html",
                    self._policy_read_cache_namespace(),
                    id(self.store),
                    campaign_slug,
                    int(getattr(entry, "id", 0) or 0),
                    str(getattr(entry, "entry_key", "") or "").strip(),
                    entry_revision,
                ),
                _build_body_html,
                systems_service=self,
                campaign_slug=campaign_slug,
                entry_types={"class": ("classfeature",), "subclass": ("subclassfeature",)}.get(entry.entry_type, ()),
            )
            or ""
        )

    def get_entry_by_slug_for_campaign(self, campaign_slug: str, entry_slug: str) -> SystemsEntryRecord | None:
        slot = _systems_combat_entry(self, campaign_slug, entry_slug, by_slug=True)
        if slot is None:
            return self._load_entry_by_slug_for_campaign(campaign_slug, entry_slug)
        memo, key = slot
        if key not in memo:
            memo[key] = deepcopy(self._load_entry_by_slug_for_campaign(campaign_slug, entry_slug))
        return deepcopy(memo[key])

    def _load_entry_by_slug_for_campaign(self, campaign_slug: str, entry_slug: str) -> SystemsEntryRecord | None:
        # Global search has already seeded and selected this exact campaign
        # library. Its selected-result authorization still reloads each entry,
        # but need not repeat the four built-in seed checks for every result.
        library_slug = self.get_campaign_library_slug(campaign_slug)
        if (
            library_slug
            and has_request_context()
            and getattr(g, "_systems_search_seeded_library", None)
                == (id(self), campaign_slug, library_slug)
        ):
            return self.store.get_entry_by_slug(library_slug, entry_slug.strip())
        library = self.get_campaign_library(campaign_slug)
        if library is None:
            return None
        return self.store.get_entry_by_slug(library.library_slug, entry_slug.strip())

    def get_entry_by_slug_for_character_read(
        self,
        campaign_slug: str,
        entry_slug: str,
    ) -> SystemsEntryRecord | None:
        library = self.get_campaign_library_for_character_read(campaign_slug)
        if library is None:
            return None
        return self.store.get_entry_by_slug(library.library_slug, entry_slug.strip())

    def available_monster_reference_keys(
        self, campaign_slug: str, entry_keys: set[str], *,
        visible_to: tuple[str, ...], is_admin: bool,
    ) -> set[str]:
        """Qualify tracked references from the current catalog without seeding or loading bodies."""
        if not entry_keys or not visible_to:
            return set()
        library = self.get_campaign_library_slug(campaign_slug)
        if not library:
            return set()

        seeds = self._campaign_source_seed_map(campaign_slug)
        states = {}

        def source_state(raw_source_id):
            source_id = (raw_source_id or "").strip()
            if not source_id:
                return None
            if source_id not in states:
                source = self.store.get_source(library, source_id)
                configured = self.store.get_campaign_enabled_source(campaign_slug, source_id)
                if configured is not None and configured.library_slug != library:
                    configured = None
                states[source_id] = (
                    self._resolve_campaign_source_state(source, configured, seeds.get(source_id, {}))
                    if source is not None else None
                )
            return states[source_id]

        available = set()
        for entry in self.store.monster_reference_candidates(
            campaign_slug, library, entry_keys, check_slug_access=not is_admin,
        ):
            state = source_state(entry["source_id"])
            if state is None or not state.is_enabled:
                continue
            enabled = entry["is_enabled_override"]
            if enabled is not None and not enabled and entry["override_library"] == library:
                continue
            if not is_admin:
                # Ordinary detail resolves the entry key for enablement, then
                # authorizes the entry found at its normalized slug.
                access = source_state(entry["access_source_id"])
                access_enabled = entry["access_enabled"]
                if access is None or not access.is_enabled or (access_enabled is not None and not access_enabled):
                    continue
                visibility = entry["access_visibility"] or self.default_source_entry_visibility(
                    access, entry["access_entry_type"],
                )
                if self.clamp_visibility_for_source(access.source, visibility) not in visible_to:
                    continue
            available.add(entry["entry_key"])
        return available

    def get_entry_for_campaign(self, campaign_slug: str, entry_key: str) -> SystemsEntryRecord | None:
        slot = _systems_combat_entry(self, campaign_slug, entry_key, by_slug=False)
        if slot is None:
            return self._load_entry_for_campaign(campaign_slug, entry_key)
        memo, key = slot
        if key not in memo:
            memo[key] = deepcopy(self._load_entry_for_campaign(campaign_slug, entry_key))
        return deepcopy(memo[key])

    def _load_entry_for_campaign(self, campaign_slug: str, entry_key: str) -> SystemsEntryRecord | None:
        library = self.get_campaign_library(campaign_slug)
        if library is None:
            return None
        entry = self.store.get_entry(library.library_slug, entry_key.strip())
        if entry is None or not self.is_entry_enabled_for_campaign(campaign_slug, entry):
            return None
        return entry

    def get_entry_for_character_read(
        self,
        campaign_slug: str,
        entry_key: str,
    ) -> SystemsEntryRecord | None:
        library = self.get_campaign_library_for_character_read(campaign_slug)
        if library is None:
            return None
        entry = self.store.get_entry(library.library_slug, entry_key.strip())
        if entry is None or not self.is_entry_enabled_for_character_read(campaign_slug, entry):
            return None
        return entry

    def build_related_rules_for_entry(
        self,
        campaign_slug: str,
        entry: SystemsEntryRecord,
    ) -> list[SystemsEntryRecord]:
        if entry.source_id == DND5E_RULES_REFERENCE_SOURCE_ID or entry.entry_type == "rule":
            return []

        rules_by_key = self._build_rules_reference_lookup(campaign_slug)
        if not rules_by_key:
            return []

        rule_keys = self._collect_related_rule_keys_for_entry(entry)
        return self._resolve_rule_entries_by_key(rules_by_key, rule_keys)

    def build_base_rule_refs_for_campaign_option(
        self,
        campaign_slug: str,
        campaign_option: dict[str, object] | None,
    ) -> list[dict[str, object]]:
        option = dict(campaign_option or {})
        raw_refs = normalize_campaign_base_rule_refs(option.get("base_rule_refs"))
        if not raw_refs:
            return []

        rules_by_key = self._build_rules_reference_lookup(campaign_slug)
        resolved_refs: list[dict[str, object]] = []
        seen_keys: set[tuple[str, str]] = set()
        for raw_ref in raw_refs:
            resolved_ref = self._resolve_campaign_base_rule_ref(
                campaign_slug,
                raw_ref,
                rules_by_key=rules_by_key,
            )
            if resolved_ref is None:
                continue
            marker = (
                str(resolved_ref["entry"].entry_key or "").strip(),
                str(resolved_ref.get("anchor") or "").strip().casefold(),
            )
            if marker in seen_keys:
                continue
            seen_keys.add(marker)
            resolved_refs.append(resolved_ref)
        return resolved_refs

    def build_overlay_support_for_campaign_option(
        self,
        campaign_option: dict[str, object] | None,
        *,
        base_rule_refs: list[dict[str, object]] | None = None,
    ) -> dict[str, str] | None:
        if not list(base_rule_refs or []):
            return None
        option = dict(campaign_option or {})
        overlay_support = normalize_campaign_overlay_support(option.get("overlay_support"), option=option)
        if overlay_support == "modeled":
            return {
                "key": "modeled",
                "label": "Mechanically Modeled Overlay",
                "description": (
                    "This overlay uses existing structured campaign metadata that the app can already project on "
                    "supported character and build surfaces."
                ),
            }
        return {
            "key": "reference_only",
            "label": "Reference-Only Overlay",
            "description": (
                "This house rule stays visible beside the baseline links, but the app does not currently automate "
                "the change."
            ),
        }

    def build_active_campaign_overlays_for_entry(
        self,
        campaign_slug: str,
        entry: SystemsEntryRecord,
    ) -> list[dict[str, object]]:
        from .systems_access import read_systems_entry_overlays

        overlay_cards = read_systems_entry_overlays(self, campaign_slug, entry)
        if overlay_cards is None:
            overlay_cards = []
            seen_markers: set[tuple[str, str]] = set()
            for record in self._list_visible_campaign_mechanics_page_records(campaign_slug):
                overlay_cards.extend(
                    self._build_active_campaign_overlay_cards_from_record(
                        campaign_slug,
                        entry,
                        record,
                        seen_markers=seen_markers,
                    )
                )
        return sorted(
            overlay_cards,
            key=lambda item: (
                normalize_lookup(str(item.get("title") or "")),
                str(item.get("page_ref") or "").casefold(),
            ),
        )

    def build_related_monsters_for_entry(
        self,
        campaign_slug: str,
        entry: SystemsEntryRecord,
    ) -> list[SystemsEntryRecord]:
        if entry.entry_type != "book":
            return []
        normalized_source_id = str(entry.source_id or "").strip().upper()
        if normalized_source_id == "VGM":
            matcher = VGM_MONSTER_LORE_WRAPPER_MONSTER_MATCHERS.get(normalize_lookup(entry.title))
            if not matcher:
                return []

            def build_value() -> list[SystemsEntryRecord]:
                related_entries: list[SystemsEntryRecord] = []
                seen_entry_keys: set[str] = set()
                for candidate in self.list_enabled_entries_for_campaign(
                    campaign_slug,
                    entry_type="monster",
                    limit=None,
                ):
                    if str(candidate.source_id or "").strip().upper() not in {"MM", "VGM"}:
                        continue
                    if candidate.entry_key in seen_entry_keys:
                        continue
                    if not self._monster_entry_matches_family(candidate, matcher):
                        continue
                    seen_entry_keys.add(candidate.entry_key)
                    related_entries.append(candidate)
                return sorted(
                    related_entries,
                    key=lambda candidate: (
                        *self._source_catalog_sort_key(candidate.source_id),
                        self._coerce_int(candidate.source_page, default=10_000),
                        candidate.title.lower(),
                        candidate.id,
                    ),
                )

            return _systems_service_cache_get(
                ("related_monsters_for_entry", campaign_slug, entry.entry_key),
                build_value,
                systems_service=self,
                campaign_slug=campaign_slug,
                entry_types=("monster",),
            )

        title_keys = MTF_BOOK_WRAPPER_MONSTER_TITLE_KEYS.get(normalize_lookup(entry.title))
        if normalized_source_id != "MTF" or not title_keys:
            return []
        return self._build_curated_related_entries_for_entry(
            campaign_slug,
            entry=entry,
            entry_type="monster",
            source_ids=("MTF",),
            title_keys=title_keys,
            cache_prefix="related_monsters_for_entry",
        )

    def build_related_races_for_entry(
        self,
        campaign_slug: str,
        entry: SystemsEntryRecord,
    ) -> list[SystemsEntryRecord]:
        if entry.entry_type != "book":
            return []
        normalized_source_id = str(entry.source_id or "").strip().upper()
        if normalized_source_id == "VGM":
            matcher = VGM_CHARACTER_RACE_WRAPPER_RACE_MATCHERS.get(normalize_lookup(entry.title))
        elif normalized_source_id == "MTF":
            matcher = MTF_ANCESTRY_WRAPPER_RACE_MATCHERS.get(normalize_lookup(entry.title))
        elif normalized_source_id == "EGW":
            matcher = EGW_RACE_WRAPPER_RACE_MATCHERS.get(normalize_lookup(entry.title))
        else:
            matcher = None
        if not matcher:
            return []

        def build_value() -> list[SystemsEntryRecord]:
            related_entries: list[SystemsEntryRecord] = []
            seen_entry_keys: set[str] = set()
            for candidate in self.list_enabled_entries_for_campaign(
                campaign_slug,
                entry_type="race",
                limit=None,
            ):
                if str(candidate.source_id or "").strip().upper() != normalized_source_id:
                    continue
                if candidate.entry_key in seen_entry_keys:
                    continue
                if not self._race_entry_matches_wrapper(candidate, matcher):
                    continue
                seen_entry_keys.add(candidate.entry_key)
                related_entries.append(candidate)
            return sorted(
                related_entries,
                key=lambda candidate: (
                    self._coerce_int(candidate.source_page, default=10_000),
                    candidate.title.lower(),
                    candidate.id,
                ),
            )

        return _systems_service_cache_get(
            ("related_races_for_entry", campaign_slug, entry.entry_key),
            build_value,
            systems_service=self,
            campaign_slug=campaign_slug,
            entry_types=("race",),
        )

    def build_related_feats_for_entry(
        self,
        campaign_slug: str,
        entry: SystemsEntryRecord,
    ) -> list[SystemsEntryRecord]:
        if entry.entry_type != "book":
            return []
        if str(entry.source_id or "").strip().upper() != "MTF":
            return []
        title_keys = MTF_BOOK_WRAPPER_FEAT_TITLE_KEYS.get(normalize_lookup(entry.title))
        if not title_keys:
            return []
        return self._build_curated_related_entries_for_entry(
            campaign_slug,
            entry=entry,
            entry_type="feat",
            source_ids=("MTF",),
            title_keys=title_keys,
            cache_prefix="related_feats_for_entry",
        )

    def build_related_items_for_entry(
        self,
        campaign_slug: str,
        entry: SystemsEntryRecord,
    ) -> list[SystemsEntryRecord]:
        if entry.entry_type != "book":
            return []
        if str(entry.source_id or "").strip().upper() != "MTF":
            return []
        title_keys = MTF_BOOK_WRAPPER_ITEM_TITLE_KEYS.get(normalize_lookup(entry.title))
        if not title_keys:
            return []
        return self._build_curated_related_entries_for_entry(
            campaign_slug,
            entry=entry,
            entry_type="item",
            source_ids=("MTF",),
            title_keys=title_keys,
            cache_prefix="related_items_for_entry",
        )

    def build_source_context_sections_for_entry(
        self,
        entry: SystemsEntryRecord,
    ) -> list[dict[str, str]]:
        if entry.entry_type != "book":
            return []
        if str(entry.source_id or "").strip().upper() != "VGM":
            return []

        raw_outline = (entry.metadata or {}).get("section_outline")
        if not isinstance(raw_outline, list) or not raw_outline:
            return []

        def build_value() -> list[dict[str, str]]:
            sections: list[dict[str, str]] = []
            seen_anchors: set[str] = set()
            for item in raw_outline:
                if not isinstance(item, dict):
                    continue
                title = str(item.get("title") or "").strip()
                anchor = str(item.get("anchor") or "").strip()
                if not title or not anchor or anchor in seen_anchors:
                    continue
                if not self._is_vgm_source_context_section_title(title):
                    continue
                seen_anchors.add(anchor)
                section = {
                    "title": title,
                    "anchor": anchor,
                }
                page = str(item.get("page") or "").strip()
                if page:
                    section["page"] = page
                sections.append(section)
            return sections

        return _systems_service_cache_get(
            ("source_context_sections_for_entry", entry.entry_key),
            build_value,
            systems_service=self,
        )

    def build_source_chapter_context_entries_for_entry(
        self,
        campaign_slug: str,
        entry: SystemsEntryRecord,
    ) -> list[dict[str, object]]:
        if entry.entry_type == "book":
            return []
        source_id = str(entry.source_id or "").strip().upper()
        if not source_id:
            return []

        wrapper_titles = self._build_source_chapter_context_titles(entry)
        if not wrapper_titles:
            return []

        def build_value() -> list[dict[str, object]]:
            book_lookup = {
                normalize_lookup(candidate.title): candidate
                for candidate in self.list_entries_for_campaign_source(
                    campaign_slug,
                    source_id,
                    entry_type="book",
                    limit=None,
                )
            }
            context_entries: list[dict[str, object]] = []
            seen_entry_keys: set[str] = set()
            for title in wrapper_titles:
                candidate = book_lookup.get(normalize_lookup(title))
                if candidate is None or candidate.entry_key in seen_entry_keys:
                    continue
                seen_entry_keys.add(candidate.entry_key)
                metadata = dict(candidate.metadata or {})
                context_entries.append(
                    {
                        "entry": candidate,
                        "section_label": str(metadata.get("section_label") or "").strip(),
                        "chapter_title": str(metadata.get("chapter_title") or "").strip(),
                        "page": str(candidate.source_page or "").strip(),
                    }
                )
            return context_entries

        return _systems_service_cache_get(
            ("source_chapter_context_entries_for_entry", campaign_slug, entry.entry_key),
            build_value,
            systems_service=self,
            campaign_slug=campaign_slug,
        )

    def _build_source_chapter_context_titles(
        self,
        entry: SystemsEntryRecord,
    ) -> tuple[str, ...]:
        source_id = str(entry.source_id or "").strip().upper()
        if source_id == "SCAG":
            return self._build_scag_source_chapter_context_titles(entry)
        if source_id == "EGW":
            return self._build_egw_source_chapter_context_titles(entry)
        return ()

    def build_related_rules_for_book_sections(
        self,
        campaign_slug: str,
        entry: SystemsEntryRecord,
    ) -> dict[str, list[SystemsEntryRecord]]:
        if entry.entry_type != "book" or str(entry.source_id or "").strip().upper() != "PHB":
            return {}

        raw_outline = (entry.metadata or {}).get("section_outline")
        if not isinstance(raw_outline, list) or not raw_outline:
            return {}

        rules_by_key = self._build_rules_reference_lookup(campaign_slug)
        if not rules_by_key:
            return {}

        related_by_anchor: dict[str, list[SystemsEntryRecord]] = {}
        for item in raw_outline:
            if not isinstance(item, dict):
                continue
            anchor = str(item.get("anchor") or "").strip()
            if not anchor:
                continue
            rule_keys = PHB_BOOK_SECTION_RULE_KEY_MAP.get(anchor, ())
            if not rule_keys:
                continue
            related_entries = self._resolve_rule_entries_by_key(rules_by_key, rule_keys)
            if related_entries:
                related_by_anchor[anchor] = related_entries
        return related_by_anchor

    def build_related_entities_for_book_sections(
        self,
        campaign_slug: str,
        entry: SystemsEntryRecord,
    ) -> dict[str, list[dict[str, object]]]:
        if entry.entry_type != "book":
            return {}

        raw_outline = (entry.metadata or {}).get("section_outline")
        if not isinstance(raw_outline, list) or not raw_outline:
            return {}

        body_entries = dict(entry.body or {}).get("entries")
        if body_entries in (None, "", [], {}):
            return {}

        visible_anchors = {
            str(item.get("anchor") or "").strip()
            for item in raw_outline
            if isinstance(item, dict) and str(item.get("anchor") or "").strip()
        }
        if not visible_anchors:
            return {}

        related_refs_by_anchor: dict[str, list[dict[str, str | None]]] = defaultdict(list)
        self._collect_book_section_entity_refs(
            body_entries,
            current_path=(),
            visible_anchors=visible_anchors,
            related_refs_by_anchor=related_refs_by_anchor,
        )
        if not related_refs_by_anchor:
            return {}

        from .systems_access import read_book_section_entry_lookups

        current_source_id = str(entry.source_id or "").strip().upper()
        lookups = read_book_section_entry_lookups(
            self, campaign_slug, entry, related_refs_by_anchor, current_source_id,
        )
        if lookups is None:
            lookups = self._build_book_section_entity_lookups(campaign_slug)
        entries_by_identity, exact_title_lookup = lookups
        if not entries_by_identity and not exact_title_lookup:
            return {}

        related_by_anchor: dict[str, list[dict[str, object]]] = {}
        for anchor, related_refs in related_refs_by_anchor.items():
            grouped_entries = self._resolve_book_section_entity_refs(
                related_refs,
                current_source_id=current_source_id,
                entries_by_identity=entries_by_identity,
                exact_title_lookup=exact_title_lookup,
            )
            if not grouped_entries:
                continue
            related_by_anchor[anchor] = grouped_entries
        return related_by_anchor

    def _build_rules_reference_lookup(self, campaign_slug: str) -> dict[str, SystemsEntryRecord]:
        rows = self.list_entries_for_campaign_source(
            campaign_slug,
            DND5E_RULES_REFERENCE_SOURCE_ID,
            entry_type="rule",
            limit=None,
        )
        lookup: dict[str, SystemsEntryRecord] = {}
        for entry in rows:
            metadata = dict(entry.metadata or {})
            rule_key = str(metadata.get("rule_key") or "").strip() or normalize_lookup(entry.title)
            if rule_key:
                lookup[rule_key] = entry
        return lookup

    def _resolve_rule_entries_by_key(
        self,
        rules_by_key: dict[str, SystemsEntryRecord],
        rule_keys: list[str] | tuple[str, ...],
    ) -> list[SystemsEntryRecord]:
        related_entries: list[SystemsEntryRecord] = []
        seen_entry_keys: set[str] = set()
        for rule_key in rule_keys:
            entry = rules_by_key.get(str(rule_key or "").strip())
            if entry is None or entry.entry_key in seen_entry_keys:
                continue
            seen_entry_keys.add(entry.entry_key)
            related_entries.append(entry)
        return related_entries

    def _resolve_campaign_base_rule_ref(
        self,
        campaign_slug: str,
        raw_ref: dict[str, object],
        *,
        rules_by_key: dict[str, SystemsEntryRecord],
    ) -> dict[str, object] | None:
        ref = dict(raw_ref or {})
        rule_key = str(ref.get("rule_key") or "").strip()
        entry_key = str(ref.get("entry_key") or "").strip()
        slug = str(ref.get("slug") or "").strip()
        expected_source_id = str(ref.get("source_id") or "").strip().upper()
        expected_entry_type = str(ref.get("entry_type") or "").strip().lower()
        anchor = str(ref.get("anchor") or "").strip()
        section_title = str(ref.get("section_title") or "").strip()

        entry: SystemsEntryRecord | None = None
        if rule_key:
            entry = rules_by_key.get(rule_key)
        if entry is None and entry_key:
            entry = self.get_entry_for_campaign(campaign_slug, entry_key)
        if entry is None and slug:
            entry = self.get_entry_by_slug_for_campaign(campaign_slug, slug)
        if entry is None or not self.is_entry_enabled_for_campaign(campaign_slug, entry):
            return None
        if expected_source_id and expected_source_id != str(entry.source_id or "").strip().upper():
            return None
        if expected_entry_type and expected_entry_type != str(entry.entry_type or "").strip().lower():
            return None

        label = entry.title
        if section_title and section_title.casefold() != str(entry.title or "").strip().casefold():
            label = f"{entry.title}: {section_title}"
        return {
            "entry": entry,
            "label": label,
            "anchor": anchor,
            "section_title": section_title,
        }

    def _build_curated_related_entries_for_entry(
        self,
        campaign_slug: str,
        *,
        entry: SystemsEntryRecord,
        entry_type: str,
        source_ids: tuple[str, ...],
        title_keys: tuple[str, ...],
        cache_prefix: str,
    ) -> list[SystemsEntryRecord]:
        normalized_source_ids = {
            str(source_id or "").strip().upper()
            for source_id in source_ids
            if str(source_id or "").strip()
        }
        if not normalized_source_ids or not title_keys:
            return []

        def build_value() -> list[SystemsEntryRecord]:
            related_entries: list[SystemsEntryRecord] = []
            seen_entry_keys: set[str] = set()
            for candidate in self.list_enabled_entries_for_campaign(
                campaign_slug,
                entry_type=entry_type,
                limit=None,
            ):
                if str(candidate.source_id or "").strip().upper() not in normalized_source_ids:
                    continue
                if candidate.entry_key in seen_entry_keys:
                    continue
                if normalize_lookup(candidate.title) not in title_keys:
                    continue
                seen_entry_keys.add(candidate.entry_key)
                related_entries.append(candidate)
            return sorted(
                related_entries,
                key=lambda candidate: (
                    *self._source_catalog_sort_key(candidate.source_id),
                    self._coerce_int(candidate.source_page, default=10_000),
                    candidate.title.lower(),
                    candidate.id,
                ),
            )

        return _systems_service_cache_get(
            (cache_prefix, campaign_slug, entry.entry_key),
            build_value,
            systems_service=self,
            campaign_slug=campaign_slug,
            entry_types=(entry_type,),
        )

    def _monster_entry_matches_family(
        self,
        entry: SystemsEntryRecord,
        matcher: dict[str, tuple[str, ...]],
    ) -> bool:
        if entry.entry_type != "monster":
            return False

        title_key = normalize_lookup(entry.title)
        if title_key and title_key in matcher.get("title_keys", ()):
            return True
        if title_key and any(
            title_key.startswith(prefix_key) for prefix_key in matcher.get("title_prefix_keys", ())
        ):
            return True
        if title_key and any(
            title_key.endswith(suffix_key) for suffix_key in matcher.get("title_suffix_keys", ())
        ):
            return True

        metadata = dict(entry.metadata or {})
        group_keys = self._monster_metadata_group_keys(metadata.get("group"))
        if group_keys.intersection(matcher.get("group_keys", ())):
            return True

        type_keys, tag_keys = self._monster_metadata_type_keys(metadata.get("type"))
        if type_keys.intersection(matcher.get("type_keys", ())):
            return True
        if tag_keys.intersection(matcher.get("tag_keys", ())):
            return True
        return False

    def _race_entry_matches_wrapper(
        self,
        entry: SystemsEntryRecord,
        matcher: dict[str, tuple[str, ...]],
    ) -> bool:
        if entry.entry_type != "race":
            return False

        title_key = normalize_lookup(entry.title)
        if title_key and title_key in matcher.get("title_keys", ()):
            return True

        metadata = dict(entry.metadata or {})
        base_race_key = normalize_lookup(str(metadata.get("base_race_name") or ""))
        if base_race_key and base_race_key in matcher.get("base_race_keys", ()):
            return True
        return False

    def _build_scag_source_chapter_context_titles(
        self,
        entry: SystemsEntryRecord,
    ) -> tuple[str, ...]:
        if entry.entry_type == "race":
            wrapper_title = self._resolve_scag_race_wrapper_title(entry)
            return (wrapper_title,) if wrapper_title else ()
        if entry.entry_type in {"subclass", "subclassfeature"}:
            metadata = dict(entry.metadata or {})
            class_key = normalize_lookup(str(metadata.get("class_name") or ""))
            wrapper_title = SCAG_SUBCLASS_WRAPPER_TITLE_BY_CLASS_KEY.get(class_key, "")
            return (wrapper_title,) if wrapper_title else ()
        if entry.entry_type == "background":
            return ("Backgrounds",)
        if entry.entry_type == "item":
            wrapper_title = self._resolve_scag_item_wrapper_title(entry)
            return (wrapper_title,) if wrapper_title else ()
        return ()

    def _build_egw_source_chapter_context_titles(
        self,
        entry: SystemsEntryRecord,
    ) -> tuple[str, ...]:
        if entry.entry_type == "race":
            wrapper_title = self._resolve_egw_race_wrapper_title(entry)
            return (wrapper_title,) if wrapper_title else ()
        if entry.entry_type in {"subclass", "subclassfeature"}:
            metadata = dict(entry.metadata or {})
            class_key = normalize_lookup(str(metadata.get("class_name") or ""))
            wrapper_title = EGW_SUBCLASS_WRAPPER_TITLE_BY_CLASS_KEY.get(class_key, "")
            return (wrapper_title,) if wrapper_title else ()
        if entry.entry_type == "spell":
            return EGW_SPELL_WRAPPER_TITLES
        if entry.entry_type == "background":
            return ("Backgrounds",)
        if entry.entry_type == "item":
            return self._build_egw_item_source_chapter_context_titles(entry)
        return ()

    def _resolve_scag_race_wrapper_title(self, entry: SystemsEntryRecord) -> str:
        metadata = dict(entry.metadata or {})
        candidate_keys = [
            normalize_lookup(str(metadata.get("base_race_name") or "")),
            normalize_lookup(str(entry.title or "")),
        ]
        for candidate_key in candidate_keys:
            if not candidate_key:
                continue
            direct_match = SCAG_RACE_WRAPPER_TITLE_BY_KEY.get(candidate_key, "")
            if direct_match:
                return direct_match
            for race_key in SCAG_RACE_WRAPPER_MATCH_ORDER:
                if race_key and race_key in candidate_key:
                    return SCAG_RACE_WRAPPER_TITLE_BY_KEY.get(race_key, "")
        return ""

    def _resolve_egw_race_wrapper_title(self, entry: SystemsEntryRecord) -> str:
        metadata = dict(entry.metadata or {})
        candidate_keys = [
            normalize_lookup(str(metadata.get("base_race_name") or "")),
            normalize_lookup(str(entry.title or "")),
        ]
        for candidate_key in candidate_keys:
            if not candidate_key:
                continue
            wrapper_title = EGW_RACE_WRAPPER_TITLE_BY_KEY.get(candidate_key, "")
            if wrapper_title:
                return wrapper_title
        return ""

    def _build_egw_item_source_chapter_context_titles(
        self,
        entry: SystemsEntryRecord,
    ) -> tuple[str, ...]:
        normalized_title = normalize_lookup(str(entry.title or ""))
        if normalized_title in EGW_VESTIGE_ITEM_TITLE_KEYS:
            return ("Advancement of a Vestige of Divergence",)
        if normalized_title in EGW_BETRAYER_ITEM_TITLE_KEYS:
            return ("Betrayer Artifact Properties",)

        base_title = re.sub(
            r"\s+\((?:Dormant|Awakened|Exalted)\)\s*$",
            "",
            str(entry.title or ""),
            flags=re.IGNORECASE,
        ).strip()
        normalized_base_title = normalize_lookup(base_title)
        if normalized_base_title in EGW_VESTIGE_ITEM_TITLE_KEYS:
            return ("Advancement of a Vestige of Divergence",)
        if normalized_base_title in EGW_BETRAYER_ITEM_TITLE_KEYS:
            return ("Betrayer Artifact Properties",)
        return ()

    def _resolve_scag_item_wrapper_title(self, entry: SystemsEntryRecord) -> str:
        metadata = dict(entry.metadata or {})
        item_type_key = normalize_lookup(str(metadata.get("type") or ""))
        if item_type_key == normalize_lookup("INS"):
            return "Musical Instruments"

        title_key = normalize_lookup(entry.title)
        if title_key == normalize_lookup("Spiked Armor"):
            return "Primal Paths"

        page_key = str(entry.source_page or "").strip()
        return SCAG_ITEM_WRAPPER_TITLE_BY_PAGE.get(page_key, "")

    def _monster_metadata_group_keys(self, value: object) -> set[str]:
        keys: set[str] = set()
        raw_values = value if isinstance(value, list) else [value]
        for raw_value in raw_values:
            normalized_value = normalize_lookup(str(raw_value or ""))
            if normalized_value:
                keys.add(normalized_value)
        return keys

    def _monster_metadata_type_keys(self, value: object) -> tuple[set[str], set[str]]:
        type_keys: set[str] = set()
        tag_keys: set[str] = set()
        raw_values = value if isinstance(value, list) else [value]
        for raw_value in raw_values:
            if isinstance(raw_value, dict):
                normalized_type = normalize_lookup(str(raw_value.get("type") or ""))
                if normalized_type:
                    type_keys.add(normalized_type)
                raw_tags = raw_value.get("tags")
                tag_values = raw_tags if isinstance(raw_tags, list) else [raw_tags]
                for raw_tag in tag_values:
                    if isinstance(raw_tag, dict):
                        raw_tag = raw_tag.get("tag") or raw_tag.get("name") or raw_tag.get("value")
                    normalized_tag = normalize_lookup(str(raw_tag or ""))
                    if normalized_tag:
                        tag_keys.add(normalized_tag)
                continue

            normalized_type = normalize_lookup(str(raw_value or ""))
            if normalized_type:
                type_keys.add(normalized_type)
        return type_keys, tag_keys

    def _build_book_section_entity_lookups(
        self,
        campaign_slug: str,
    ) -> tuple[dict[tuple[str, str, str], SystemsEntryRecord], dict[tuple[str, str], list[SystemsEntryRecord]]]:
        def build_value():
            enabled_source_ids = [
                str(row.source.source_id or "").strip().upper()
                for row in self.list_campaign_source_states(campaign_slug)
                if row.is_enabled
            ]
            entries_by_identity: dict[tuple[str, str, str], SystemsEntryRecord] = {}
            exact_title_lookup: dict[tuple[str, str], list[SystemsEntryRecord]] = defaultdict(list)
            for source_id in enabled_source_ids:
                for entry_type in BOOK_SECTION_ENTITY_TYPE_ORDER:
                    for entry in self.list_entries_for_campaign_source(
                        campaign_slug,
                        source_id,
                        entry_type=entry_type,
                        limit=None,
                    ):
                        normalized_title = normalize_lookup(entry.title)
                        if not normalized_title:
                            continue
                        entries_by_identity.setdefault((source_id, entry_type, normalized_title), entry)
                        exact_title_lookup[(source_id, normalized_title)].append(entry)
            return entries_by_identity, dict(exact_title_lookup)

        return _systems_service_cache_get(
            ("book_section_entity_lookups", campaign_slug),
            build_value,
            systems_service=self,
            campaign_slug=campaign_slug,
        )

    def _resolve_book_section_entity_refs(
        self,
        related_refs: list[dict[str, str | None]],
        *,
        current_source_id: str,
        entries_by_identity: dict[tuple[str, str, str], SystemsEntryRecord],
        exact_title_lookup: dict[tuple[str, str], list[SystemsEntryRecord]],
    ) -> list[dict[str, object]]:
        grouped_entries: dict[str, list[SystemsEntryRecord]] = defaultdict(list)
        seen_entry_keys: set[str] = set()
        for related_ref in related_refs:
            entry = self._resolve_book_section_entity_ref(
                related_ref,
                current_source_id=current_source_id,
                entries_by_identity=entries_by_identity,
                exact_title_lookup=exact_title_lookup,
            )
            if entry is None or entry.entry_key in seen_entry_keys:
                continue
            seen_entry_keys.add(entry.entry_key)
            grouped_entries[entry.entry_type].append(entry)

        groups: list[dict[str, object]] = []
        for entry_type in BOOK_SECTION_ENTITY_TYPE_ORDER:
            entries = grouped_entries.get(entry_type, [])
            if not entries:
                continue
            groups.append(
                {
                    "label": BOOK_SECTION_ENTITY_GROUP_LABELS.get(
                        entry_type,
                        entry_type.replace("_", " ").title(),
                    ),
                    "entries": entries,
                }
            )
        return groups

    def _resolve_book_section_entity_ref(
        self,
        related_ref: dict[str, str | None],
        *,
        current_source_id: str,
        entries_by_identity: dict[tuple[str, str, str], SystemsEntryRecord],
        exact_title_lookup: dict[tuple[str, str], list[SystemsEntryRecord]],
    ) -> SystemsEntryRecord | None:
        normalized_title = str(related_ref.get("title") or "").strip()
        if not normalized_title:
            return None
        entry_type = str(related_ref.get("entry_type") or "").strip().lower() or None
        source_ids = self._book_section_entity_ref_sources(
            related_ref, current_source_id=current_source_id, entry_type=entry_type,
        )
        if not source_ids:
            return None

        if entry_type:
            for source_id in source_ids:
                entry = entries_by_identity.get((source_id, entry_type, normalized_title))
                if entry is not None:
                    return entry
            return None

        for source_id in source_ids:
            candidates = exact_title_lookup.get((source_id, normalized_title), [])
            if len(candidates) == 1:
                return candidates[0]
        return None

    def _book_section_entity_ref_sources(
        self, related_ref: dict[str, str | None], *, current_source_id: str, entry_type: str | None,
    ) -> tuple[str, ...]:
        explicit_source_id = str(related_ref.get("source_id") or "").strip().upper()
        if explicit_source_id:
            return (explicit_source_id,)
        return self._candidate_book_section_entity_source_ids(
            current_source_id=current_source_id, entry_type=entry_type,
        )

    def _candidate_book_section_entity_source_ids(
        self,
        *,
        current_source_id: str,
        entry_type: str | None,
    ) -> tuple[str, ...]:
        normalized_source_id = str(current_source_id or "").strip().upper()
        if not normalized_source_id:
            return ()

        candidate_source_ids = [normalized_source_id]
        fallback_by_type = BOOK_SECTION_ENTITY_SOURCE_FALLBACKS.get(normalized_source_id, {})
        fallback_types = (entry_type,) if entry_type else BOOK_SECTION_ENTITY_TYPE_ORDER
        for fallback_type in fallback_types:
            normalized_fallback_type = str(fallback_type or "").strip().lower()
            if not normalized_fallback_type:
                continue
            for fallback_source_id in fallback_by_type.get(normalized_fallback_type, ()):
                normalized_fallback_source_id = str(fallback_source_id or "").strip().upper()
                if (
                    normalized_fallback_source_id
                    and normalized_fallback_source_id not in candidate_source_ids
                ):
                    candidate_source_ids.append(normalized_fallback_source_id)
        return tuple(candidate_source_ids)

    def _collect_book_section_entity_refs(
        self,
        value: object,
        *,
        current_path: tuple[str, ...],
        visible_anchors: set[str],
        related_refs_by_anchor: dict[str, list[dict[str, str | None]]],
    ) -> None:
        if value is None:
            return
        current_anchor = self._resolve_visible_book_section_anchor(current_path, visible_anchors)
        if isinstance(value, str):
            self._collect_inline_book_section_entity_refs(
                value,
                visible_anchor=current_anchor,
                related_refs_by_anchor=related_refs_by_anchor,
            )
            return
        if isinstance(value, list):
            for item in value:
                self._collect_book_section_entity_refs(
                    item,
                    current_path=current_path,
                    visible_anchors=visible_anchors,
                    related_refs_by_anchor=related_refs_by_anchor,
                )
            return
        if not isinstance(value, dict):
            return

        next_path = current_path
        if self._is_book_navigation_section(value):
            name = self._clean_embedded_text(str(value.get("name", "") or ""))
            if name:
                next_path = (*current_path, name)
        next_anchor = self._resolve_visible_book_section_anchor(next_path, visible_anchors)
        self._collect_named_book_section_entity_refs(
            value,
            visible_anchor=next_anchor,
            related_refs_by_anchor=related_refs_by_anchor,
        )

        value_type = str(value.get("type", "") or "").strip().lower()
        nested_values: list[object] = []
        if value_type == "list":
            nested_values.append(value.get("items"))
        elif value_type == "table":
            nested_values.append(value.get("rows"))
            nested_values.append(value.get("rowsSpellProgression"))
        elif value_type == "options":
            nested_values.append(value.get("entries"))
        else:
            if value.get("entries") is not None:
                nested_values.append(value.get("entries"))
            elif value.get("entry") is not None:
                nested_values.append(value.get("entry"))
        for nested_value in nested_values:
            self._collect_book_section_entity_refs(
                nested_value,
                current_path=next_path,
                visible_anchors=visible_anchors,
                related_refs_by_anchor=related_refs_by_anchor,
            )

    def _collect_inline_book_section_entity_refs(
        self,
        value: str,
        *,
        visible_anchor: str | None,
        related_refs_by_anchor: dict[str, list[dict[str, str | None]]],
    ) -> None:
        if not visible_anchor:
            return
        for match in INLINE_TAG_PATTERN.finditer(str(value or "")):
            body = match.group(1).strip()
            tag, _, remainder = body.partition(" ")
            tag_name = tag.lower().strip()
            entry_type = BOOK_SECTION_ENTITY_TAG_ENTRY_TYPES.get(tag_name)
            if not entry_type or not remainder.strip():
                continue
            resolved_entry_type, title, source_id = self._parse_book_section_entity_reference(
                tag_name,
                remainder,
                default_entry_type=entry_type,
            )
            if not resolved_entry_type or not title:
                continue
            self._append_book_section_entity_ref(
                related_refs_by_anchor,
                visible_anchor=visible_anchor,
                entry_type=resolved_entry_type,
                title=title,
                source_id=source_id,
            )

    def _collect_named_book_section_entity_refs(
        self,
        value: dict[str, object],
        *,
        visible_anchor: str | None,
        related_refs_by_anchor: dict[str, list[dict[str, str | None]]],
    ) -> None:
        if not visible_anchor:
            return

        candidate_titles: list[str] = []
        name = self._clean_embedded_text(str(value.get("name", "") or ""))
        if name:
            candidate_titles.append(name)

        raw_aliases = value.get("alias")
        alias_values = raw_aliases if isinstance(raw_aliases, list) else [raw_aliases]
        for raw_alias in alias_values:
            alias = self._clean_embedded_text(str(raw_alias or ""))
            if alias:
                candidate_titles.append(alias)

        for title in candidate_titles:
            self._append_book_section_entity_ref(
                related_refs_by_anchor,
                visible_anchor=visible_anchor,
                entry_type=None,
                title=title,
                source_id=None,
            )

    def _append_book_section_entity_ref(
        self,
        related_refs_by_anchor: dict[str, list[dict[str, str | None]]],
        *,
        visible_anchor: str,
        entry_type: str | None,
        title: str,
        source_id: str | None,
    ) -> None:
        normalized_title = normalize_lookup(self._clean_embedded_text(str(title or "")))
        if not normalized_title:
            return
        normalized_source_id = str(source_id or "").strip().upper() or None
        related_refs_by_anchor.setdefault(visible_anchor, []).append(
            {
                "entry_type": entry_type,
                "title": normalized_title,
                "source_id": normalized_source_id,
            }
        )

    def _parse_book_section_entity_reference(
        self,
        tag_name: str,
        raw_reference: str,
        *,
        default_entry_type: str,
    ) -> tuple[str | None, str, str | None]:
        parts = [part.strip() for part in str(raw_reference or "").split("|")]
        if not parts:
            return None, "", None
        title = self._clean_embedded_text(parts[0])
        if not title:
            return None, "", None

        normalized_tag = str(tag_name or "").strip().lower()
        if normalized_tag == "class":
            subclass_title = self._clean_embedded_text(parts[2]) if len(parts) > 2 else ""
            if subclass_title:
                return (
                    "subclass",
                    subclass_title,
                    self._normalize_book_section_source_id(parts[4] if len(parts) > 4 else "")
                    or self._normalize_book_section_source_id(parts[1] if len(parts) > 1 else ""),
                )
            return (
                default_entry_type,
                title,
                self._normalize_book_section_source_id(parts[1] if len(parts) > 1 else ""),
            )

        if normalized_tag == "subclass":
            return (
                default_entry_type,
                title,
                self._normalize_book_section_source_id(parts[4] if len(parts) > 4 else "")
                or self._normalize_book_section_source_id(parts[3] if len(parts) > 3 else "")
                or self._normalize_book_section_source_id(parts[2] if len(parts) > 2 else ""),
            )

        if normalized_tag == "classfeature":
            return (
                default_entry_type,
                title,
                self._normalize_book_section_source_id(parts[4] if len(parts) > 4 else "")
                or self._normalize_book_section_source_id(parts[2] if len(parts) > 2 else ""),
            )

        if normalized_tag == "subclassfeature":
            return (
                default_entry_type,
                title,
                self._normalize_book_section_source_id(parts[6] if len(parts) > 6 else "")
                or self._normalize_book_section_source_id(parts[4] if len(parts) > 4 else "")
                or self._normalize_book_section_source_id(parts[2] if len(parts) > 2 else ""),
            )

        return (
            default_entry_type,
            title,
            self._normalize_book_section_source_id(parts[1] if len(parts) > 1 else ""),
        )

    def _normalize_book_section_source_id(self, value: object) -> str | None:
        normalized_value = str(value or "").strip().upper()
        return normalized_value or None

    def _resolve_visible_book_section_anchor(
        self,
        current_path: tuple[str, ...],
        visible_anchors: set[str],
    ) -> str | None:
        if not current_path or not visible_anchors:
            return None
        for length in range(len(current_path), 0, -1):
            anchor = self._build_book_section_anchor(current_path[:length])
            if anchor in visible_anchors:
                return anchor
        return None

    def _build_book_section_anchor(self, path: tuple[str, ...]) -> str:
        parts: list[str] = []
        for item in path:
            cleaned_item = self._clean_embedded_text(str(item or ""))
            if not cleaned_item:
                continue
            anchor_part = slugify(cleaned_item).replace("/", "-") or normalize_lookup(cleaned_item)
            if anchor_part:
                parts.append(anchor_part)
        return "--".join(parts) or "book-section"

    def _is_book_navigation_section(self, value: object) -> bool:
        if not isinstance(value, dict):
            return False
        value_type = str(value.get("type", "") or "").strip().lower()
        if value_type not in {"", "section", "entries"}:
            return False
        if not self._clean_embedded_text(str(value.get("name", "") or "")):
            return False
        return value.get("entries") is not None or value.get("entry") is not None

    def _collect_related_rule_keys_for_entry(self, entry: SystemsEntryRecord) -> list[str]:
        metadata = dict(entry.metadata or {})
        title_key = normalize_lookup(entry.title)
        entry_type = str(entry.entry_type or "").strip().lower()
        rule_keys: list[str] = []

        def add_rule_key(rule_key: str) -> None:
            normalized_rule_key = str(rule_key or "").strip()
            if normalized_rule_key and normalized_rule_key not in rule_keys:
                rule_keys.append(normalized_rule_key)

        if entry_type == "skill":
            add_rule_key("ability-scores-and-ability-modifiers")
            add_rule_key("proficiency-bonus")
            add_rule_key("skill-bonuses-and-proficiency")
            if title_key in PASSIVE_CHECK_SKILL_KEYS:
                add_rule_key("passive-checks")
            return rule_keys

        if entry_type == "item":
            item_type = str(metadata.get("type") or "").strip().upper()
            is_armor = bool(metadata.get("armor")) or item_type in ARMOR_ITEM_TYPE_CODES or bool(metadata.get("ac"))
            is_weapon = item_type in WEAPON_ITEM_TYPE_CODES
            if is_armor:
                add_rule_key("armor-class")
            if is_weapon:
                add_rule_key("attack-rolls-and-attack-bonus")
                add_rule_key("damage-rolls")
            add_rule_key("equipped-items-inventory-and-attunement")
            return rule_keys

        if entry_type == "spell":
            add_rule_key("spell-attacks-and-save-dcs")
            return rule_keys

        if entry_type == "class":
            add_rule_key("proficiency-bonus")
            add_rule_key("hit-points-and-hit-dice")
            if self._entry_has_spellcasting_metadata(metadata):
                add_rule_key("spell-attacks-and-save-dcs")
            return rule_keys

        if entry_type == "subclass":
            if self._entry_has_spellcasting_metadata(metadata):
                add_rule_key("spell-attacks-and-save-dcs")
            return rule_keys

        if entry_type in {"classfeature", "subclassfeature", "feat", "optionalfeature"}:
            if metadata.get("additional_spells") is not None:
                add_rule_key("spell-attacks-and-save-dcs")
            return rule_keys

        if entry_type == "variantrule":
            if title_key == "encumbrance":
                add_rule_key("carrying-capacity-and-encumbrance")
            return rule_keys

        return rule_keys

    def _entry_has_spellcasting_metadata(self, metadata: dict[str, object]) -> bool:
        return any(
            metadata.get(key)
            for key in (
                "spellcasting_ability",
                "caster_progression",
                "prepared_spells",
                "prepared_spells_change",
                "prepared_spells_progression",
                "cantrip_progression",
                "spells_known_progression",
                "spells_known_progression_fixed",
                "slot_progression",
            )
        )

    def _book_browse_sort_key(
        self, metadata: dict[str, Any], source_page: str, title: str, entry_id: int,
    ) -> tuple[int, int, int, int, str, int]:
        return (
            0,
            self._coerce_int(metadata.get("chapter_index"), default=10_000),
            self._coerce_int(metadata.get("target_order"), default=10_000),
            self._coerce_int(source_page, default=10_000),
            title.lower(),
            entry_id,
        )

    def _entry_source_browse_sort_key(self, entry: SystemsEntryRecord | RulesReferenceEntry) -> tuple:
        if entry.entry_type == "book":
            return self._book_browse_sort_key(entry.metadata or {}, entry.source_page, entry.title, entry.id)
        return (1, 10_000, 10_000, entry.title.lower(), entry.id)

    def _source_catalog_sort_key(self, source_id: str) -> tuple[int, str]:
        normalized_source_id = str(source_id or "").strip().upper()
        for index, source in enumerate(DND_5E_SOURCE_CATALOG):
            if str(source.get("source_id") or "").strip().upper() == normalized_source_id:
                return (index, normalized_source_id)
        return (len(DND_5E_SOURCE_CATALOG), normalized_source_id)

    def _source_catalog_entry(
        self,
        source: SystemsSourceRecord | str,
        *,
        library_slug: str | None = None,
    ) -> dict[str, object] | None:
        if isinstance(source, SystemsSourceRecord):
            library_slug = source.library_slug
            source_id = source.source_id
        else:
            source_id = str(source or "").strip()
        resolved_library_slug = str(library_slug or DND_5E_SYSTEM_CODE).strip()
        if not resolved_library_slug or not str(source_id or "").strip():
            return None
        catalog = BUILTIN_LIBRARY_CATALOG.get(resolved_library_slug, {})
        normalized_source_id = str(source_id or "").strip().upper()
        for item in catalog.get("sources", ()):
            if str(item.get("source_id") or "").strip().upper() == normalized_source_id:
                return dict(item)
        return None

    def get_rules_reference_search_scope_for_source(
        self,
        source: SystemsSourceRecord | str,
        *,
        library_slug: str | None = None,
    ) -> str:
        catalog_entry = self._source_catalog_entry(source, library_slug=library_slug)
        scope = str(
            (catalog_entry or {}).get(
                "rules_reference_search_scope",
                RULES_REFERENCE_SEARCH_SCOPE_GLOBAL,
            )
            or RULES_REFERENCE_SEARCH_SCOPE_GLOBAL
        ).strip().lower()
        if scope not in {
            RULES_REFERENCE_SEARCH_SCOPE_GLOBAL,
            RULES_REFERENCE_SEARCH_SCOPE_SOURCE_ONLY,
        }:
            return RULES_REFERENCE_SEARCH_SCOPE_GLOBAL
        return scope

    def get_default_entry_visibility_for_campaign(
        self,
        campaign_slug: str,
        entry: SystemsEntryRecord,
    ) -> str:
        source_state = self.get_campaign_source_state(campaign_slug, entry.source_id)
        if source_state is None or not source_state.is_enabled:
            return VISIBILITY_PRIVATE
        return self.default_source_entry_visibility(source_state, entry.entry_type)

    def default_source_entry_visibility(self, source_state: CampaignSourceState, entry_type: str) -> str:
        default_visibility = source_state.default_visibility
        entry_default_visibility = self._entry_default_visibility_for_source(
            source_state.source,
            entry_type,
        )
        if entry_default_visibility:
            default_visibility = most_private_visibility(default_visibility, entry_default_visibility)
        return self.clamp_visibility_for_source(source_state.source, default_visibility)

    def get_book_entry_policy_note_for_source(
        self,
        source: SystemsSourceRecord | str,
        *,
        library_slug: str | None = None,
    ) -> str:
        catalog_entry = self._source_catalog_entry(source, library_slug=library_slug)
        return str((catalog_entry or {}).get("book_entry_policy_note") or "").strip()

    def rules_reference_entry_sort_key(self, entry: SystemsEntryRecord | RulesReferenceEntry) -> tuple:
        return (*self._source_catalog_sort_key(entry.source_id), *self._entry_source_browse_sort_key(entry))

    def _normalize_source_filter(self, source_ids: list[str] | None) -> list[str] | None:
        if source_ids is None:
            return None
        normalized = [
            str(source_id or "").strip().upper()
            for source_id in list(source_ids or [])
            if str(source_id or "").strip()
        ]
        return normalized

    def _entry_default_visibility_for_source(
        self,
        source: SystemsSourceRecord,
        entry_type: str,
    ) -> str:
        if entry_type != "book":
            return ""
        catalog_entry = self._source_catalog_entry(source)
        default_visibility = normalize_visibility_choice(
            str((catalog_entry or {}).get("book_entry_default_visibility") or "")
        )
        if is_valid_visibility(default_visibility):
            return default_visibility
        return ""

    def _reference_search_values(self, value: object) -> list[str]:
        if isinstance(value, list):
            values: list[str] = []
            for item in value:
                values.extend(self._reference_search_values(item))
            return values
        if isinstance(value, dict):
            values: list[str] = []
            for key in ("title", "label", "name"):
                cleaned = str(value.get(key) or "").strip()
                if cleaned:
                    values.append(cleaned)
            return values
        cleaned = str(value or "").strip()
        return [cleaned] if cleaned else []

    def build_rules_reference_search_text(self, entry: SystemsEntryRecord | RulesReferenceEntry) -> str:
        metadata = dict(entry.metadata or {})
        search_parts: list[str] = [entry.title, entry.source_id, entry.entry_type]
        if entry.entry_type == "book":
            search_parts.extend(
                [
                    str(metadata.get("section_label") or "").strip(),
                    *self._reference_search_values(metadata.get("headers")),
                    *self._reference_search_values(metadata.get("section_outline")),
                ]
            )
        elif entry.entry_type == "rule":
            search_parts.extend(
                [
                    str(metadata.get("rule_key") or "").strip(),
                    str(metadata.get("formula") or "").strip(),
                    *self._reference_search_values(metadata.get("aliases")),
                    *self._reference_search_values(metadata.get("rule_facets")),
                ]
            )
        search_parts.extend(self._reference_search_values(metadata.get("reference_terms")))
        return " ".join(normalize_lookup(part) for part in search_parts if str(part or "").strip())

    def list_rules_reference_entries_for_campaign(
        self,
        campaign_slug: str,
        *,
        include_source_ids: list[str] | None = None,
        limit: int | None = None,
    ) -> list[SystemsEntryRecord]:
        normalized_source_ids = self._normalize_source_filter(include_source_ids)
        if include_source_ids is not None and not normalized_source_ids:
            return []

        entries: list[SystemsEntryRecord] = []
        for entry_type in RULES_REFERENCE_ENTRY_TYPES:
            entries.extend(
                self.list_enabled_entries_for_campaign(
                    campaign_slug,
                    entry_type=entry_type,
                    limit=None,
                )
            )
        if normalized_source_ids is not None:
            entries = [entry for entry in entries if str(entry.source_id or "").strip().upper() in normalized_source_ids]
        entries = sorted(entries, key=self.rules_reference_entry_sort_key)
        if limit is not None:
            return entries[:limit]
        return entries

    def search_rules_reference_entries_for_campaign(
        self,
        campaign_slug: str,
        *,
        query: str,
        include_source_ids: list[str] | None = None,
        limit: int | None = 100,
    ) -> list[SystemsEntryRecord]:
        normalized_terms = [
            normalize_lookup(term)
            for term in str(query or "").split()
            if normalize_lookup(term)
        ]
        if not normalized_terms:
            return []

        matches = [
            entry
            for entry in self.list_rules_reference_entries_for_campaign(
                campaign_slug,
                include_source_ids=include_source_ids,
                limit=None,
            )
            if all(term in self.build_rules_reference_search_text(entry) for term in normalized_terms)
        ]
        if limit is not None:
            return matches[:limit]
        return matches

    def build_monster_combat_seed(self, entry: SystemsEntryRecord) -> SystemsMonsterCombatSeed:
        if entry.entry_type != "monster":
            raise ValueError("Only monster entries can seed combat NPCs.")
        metadata = dict(entry.metadata or {})
        abilities = dict(metadata.get("abilities") or {})
        dex_score = self._coerce_int(abilities.get("dex"), default=10)
        initiative_bonus = (dex_score - 10) // 2
        speed = metadata.get("speed")
        return SystemsMonsterCombatSeed(
            entry_key=entry.entry_key,
            title=entry.title,
            source_id=entry.source_id,
            max_hp=self._extract_monster_hp_average(metadata.get("hp")),
            movement_total=self._extract_max_distance(speed),
            speed_label=self._format_speed_label(speed),
            initiative_bonus=initiative_bonus,
            dexterity_modifier=initiative_bonus,
        )

    def resolve_mechanics_impact_entry(
        self,
        identity: MechanicsImpactIdentity,
    ) -> SystemsEntryRecord | None:
        """Resolve only the frozen three-part identity; never title/slug fallback."""

        return self.store.get_entry_by_identity(
            identity.library_slug,
            identity.source_id,
            identity.entry_key,
        )

    def filter_mechanics_impact_authorized_identities(
        self,
        context: SourceHealthAccessContext,
        identities: tuple[MechanicsImpactIdentity, ...],
    ) -> frozenset[MechanicsImpactIdentity]:
        """Apply existing source/entry policy in one cache-free exact-ref read."""

        unique_identities = tuple(dict.fromkeys(identities))
        references = tuple(
            SourceHealthReference(
                target_kind="systems",
                library_slug=identity.library_slug,
                source_id=identity.source_id,
                entry_key=identity.entry_key,
            )
            for identity in unique_identities
        )
        if not references:
            return frozenset()
        resolutions = self.resolve_source_health_targets(context, references)
        authorized: set[MechanicsImpactIdentity] = set()
        for identity, reference in zip(unique_identities, references, strict=True):
            resolution = resolutions.get(reference, SourceHealthResolution())
            if any(
                target.canonical_identity == identity.canonical_identity
                and target.source_id == identity.source_id
                and target.enabled
                and target.accessible
                and not target.wrong_system
                for target in resolution.targets
            ):
                authorized.add(identity)
        return frozenset(authorized)

    @staticmethod
    def mechanics_impact_destination(campaign_slug: str, entry_slug: str) -> str:
        normalized_campaign = str(campaign_slug or "").strip()
        normalized_slug = str(entry_slug or "").strip()
        if not normalized_campaign or not normalized_slug or "/" in normalized_slug:
            return ""
        return f"/campaigns/{normalized_campaign}/systems/entries/{normalized_slug}"

    @staticmethod
    def mechanics_impact_consumer_destination(
        campaign_slug: str,
        owner_id: str,
        raw_destination: str,
    ) -> str:
        """Allow only owner-canonical, campaign-confined destinations."""

        campaign = str(campaign_slug or "").strip()
        destination = str(raw_destination or "").strip()
        allowed_prefixes = {
            "characters": (f"/campaigns/{campaign}/characters/",),
            "mechanics": (f"/campaigns/{campaign}/pages/",),
            "combat": (f"/campaigns/{campaign}/combat/dm",),
            "presets": (f"/campaigns/{campaign}/combat/dm",),
        }
        if destination and any(
            destination.startswith(prefix)
            for prefix in allowed_prefixes.get(str(owner_id or ""), ())
        ):
            return destination[:256]
        if owner_id == "presets" and campaign:
            return f"/campaigns/{campaign}/combat/dm?view=presets"
        return ""

    def filter_mechanics_impact_consumers(
        self,
        context: SourceHealthAccessContext,
        entry: SystemsEntryRecord,
        consumers: tuple[object, ...],
    ) -> tuple[object, ...]:
        """Retain only exact durable refs resolving to the selected canonical row."""

        typed_consumers = tuple(
            consumer
            for consumer in consumers
            if hasattr(consumer, "reference")
            and isinstance(consumer.reference, SourceHealthReference)
            and consumer.reference.target_kind == "systems"
        )
        references = tuple(dict.fromkeys(consumer.reference for consumer in typed_consumers))
        if not references:
            return ()
        resolutions = self.resolve_source_health_targets(context, references)
        canonical_identity = f"{entry.library_slug}:{entry.entry_key}"
        selected: list[object] = []
        for consumer in typed_consumers:
            resolution = resolutions.get(consumer.reference, SourceHealthResolution())
            if any(
                target.canonical_identity == canonical_identity
                and target.source_id == entry.source_id
                for target in resolution.targets
            ):
                selected.append(consumer)
        return tuple(selected)

    @staticmethod
    def mechanics_impact_input_digest(entry: SystemsEntryRecord) -> str:
        review, support = mechanics_impact_statuses(entry.metadata)
        if entry.entry_type == "item":
            candidate_metadata = dict(entry.metadata or {})
            candidate_metadata["campaign_item_mechanics_review_status"] = "approved"
            interpretation = {
                "activated": campaign_item_character_metadata(entry.metadata),
                "candidate": campaign_item_character_metadata(candidate_metadata),
                "review": review,
                "support": support,
                "flags": list(
                    dict(entry.metadata or {}).get("campaign_item_mechanics_flags") or []
                ),
                "title": entry.title,
            }
        elif entry.entry_type == "monster":
            interpretation = {
                "metadata": dict(entry.metadata or {}),
                "body": dict(entry.body or {}),
                "review": review,
                "support": support,
                "title": entry.title,
            }
        else:
            interpretation = {
                "entry_type": entry.entry_type,
                "review": review,
                "support": support,
            }
        payload = {
            "identity": [entry.library_slug, entry.source_id, entry.entry_key],
            "interpretation": interpretation,
        }
        return sha256(
            json.dumps(
                payload,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                default=str,
            ).encode("utf-8")
        ).hexdigest()

    @staticmethod
    def build_mechanics_impact_approval_proposal(
        entry: SystemsEntryRecord,
    ) -> SystemsEntryRecord:
        """Build the frozen 10B proposal without accepting browser metadata."""

        if not isinstance(entry, SystemsEntryRecord):
            raise ValueError("A normalized Systems record is required for preview.")
        review, _support = validate_mechanics_impact_statuses(entry.metadata)
        if review == "approved":
            return replace(entry, metadata=dict(entry.metadata or {}))

        metadata = dict(entry.metadata or {})
        review_key = (
            "campaign_item_mechanics_review_status"
            if entry.entry_type == "item"
            else "review_status"
        )
        metadata[review_key] = "approved"
        return replace(entry, metadata=metadata)

    @staticmethod
    def _mechanics_impact_flag_codes(metadata: dict[str, object]) -> list[str]:
        codes: set[str] = set()
        for raw_flag in list(metadata.get("campaign_item_mechanics_flags") or []):
            if isinstance(raw_flag, dict):
                value = raw_flag.get("code") or raw_flag.get("kind")
            else:
                value = raw_flag
            normalized = str(value or "").strip().lower().replace("-", "_")
            if normalized and re.fullmatch(r"[a-z0-9_]{1,64}", normalized):
                codes.add(normalized)
        return sorted(codes)

    def _item_mechanics_impact_projection(
        self,
        entry: SystemsEntryRecord,
    ) -> dict[str, object]:
        review, support = validate_mechanics_impact_statuses(entry.metadata)
        activated = campaign_item_character_metadata(entry.metadata)
        return {
            "review_status": review,
            "support_state": support,
            "activated_modeled_fields": sorted(
                key for key, value in activated.items() if value not in (None, "", [], {})
            ),
            "review_flag_codes": self._mechanics_impact_flag_codes(
                dict(entry.metadata or {})
            ),
        }

    def _monster_mechanics_impact_projection(
        self,
        entry: SystemsEntryRecord,
    ) -> dict[str, object]:
        seed = self.build_monster_combat_seed(entry)
        counters, notes = build_npc_resource_seeds_from_systems_entry(entry)
        return {
            "max_hp": seed.max_hp,
            "movement_total": seed.movement_total,
            "initiative_bonus": seed.initiative_bonus,
            "dexterity_modifier": seed.dexterity_modifier,
            "resource_counters": [
                {
                    "position": index,
                    "current_value": counter.current_value,
                    "max_value": counter.max_value,
                    "reset_kind": counter.reset_kind,
                    "recharge_threshold": counter.recharge_threshold,
                }
                for index, counter in enumerate(counters)
            ],
            "resource_note_count": len(notes),
        }

    def dispatch_mechanics_impact_preview(
        self,
        current: SystemsEntryRecord,
        proposed: SystemsEntryRecord,
        *,
        character_projection: tuple[str, str] | None = None,
    ) -> dict[str, object]:
        """Dispatch exclusively to the two already-modeled interpreter lanes."""

        if current.entry_type == "item":
            current_payload = self._item_mechanics_impact_projection(current)
            proposed_payload = self._item_mechanics_impact_projection(proposed)
            if character_projection is not None:
                current_payload["character_projection_digest"] = character_projection[0]
                proposed_payload["character_projection_digest"] = character_projection[1]
                proposed_payload["character_projection_changed"] = (
                    character_projection[0] != character_projection[1]
                )
            return {
                "state": "preview_ready",
                "current": current_payload,
                "proposed": proposed_payload,
                "disclosure": "Preview only; the selected Character remains unchanged.",
            }
        if current.entry_type == "monster":
            return {
                "state": "preview_ready",
                "current": self._monster_mechanics_impact_projection(current),
                "proposed": self._monster_mechanics_impact_projection(proposed),
                "disclosure": (
                    "Future seed projection only; existing presets and active combatants "
                    "remain unchanged."
                ),
            }
        return {
            "state": "preview_not_supported",
            "current": {},
            "proposed": {},
            "disclosure": (
                "This entry type remains reference-only for preview; no modeled "
                "activation is implied."
            ),
        }

    def search_entries_for_campaign(
        self,
        campaign_slug: str,
        *,
        query: str,
        include_source_ids: list[str] | None = None,
        entry_type: str | None = None,
        limit: int = 100,
        visible_to: tuple[str, ...] | None = None,
    ) -> list[SystemsEntryRecord]:
        library = self.get_campaign_library(campaign_slug)
        if library is None:
            return []

        return self._search_entries_for_source_states(
            campaign_slug, library.library_slug, self.list_campaign_source_states(campaign_slug),
            query=query, include_source_ids=include_source_ids, entry_type=entry_type,
            limit=limit, visible_to=visible_to,
        )

    def search_entries_for_character_read(
        self,
        campaign_slug: str,
        *,
        query: str,
        include_source_ids: list[str] | None = None,
        entry_type: str | None = None,
        limit: int = 100,
        visible_to: tuple[str, ...] | None = None,
    ) -> list[SystemsEntryRecord]:
        library = self.get_campaign_library_for_character_read(campaign_slug)
        if library is None:
            return []
        return self._search_entries_for_source_states(
            campaign_slug, library.library_slug, self.list_campaign_source_states_for_character_read(campaign_slug),
            query=query, include_source_ids=include_source_ids, entry_type=entry_type,
            limit=limit, visible_to=visible_to,
        )

    def _search_entries_for_source_states(
        self,
        campaign_slug: str,
        library_slug: str,
        source_states: list[CampaignSourceState],
        *,
        query: str,
        include_source_ids: list[str] | None,
        entry_type: str | None,
        limit: int,
        visible_to: tuple[str, ...] | None,
        search_cards: bool = False,
        check_direct_access: bool = False,
    ) -> list[SystemsEntryRecord] | list[SystemsSearchEntry] | None:
        # None preserves the enabled-option contract of non-browser Character callers.
        enabled_sources = {row.source.source_id: row for row in source_states if row.is_enabled}
        if include_source_ids is not None:
            requested = {str(source_id).strip() for source_id in include_source_ids if str(source_id).strip()}
            enabled_sources = {key: value for key, value in enabled_sources.items() if key in requested}
        if not enabled_sources or visible_to == ():
            return []
        source_visibility = None
        if visible_to is not None:
            source_visibility = {}
            for source_id, row in enabled_sources.items():
                book_visibility = normalize_visibility_choice(str((self._source_catalog_entry(row.source) or {}).get("book_entry_default_visibility") or ""))
                book_default = most_private_visibility(row.default_visibility, book_visibility) if is_valid_visibility(book_visibility) else row.default_visibility
                source_visibility[source_id] = {
                    "default": self.clamp_visibility_for_source(row.source, row.default_visibility) in visible_to,
                    "book": self.clamp_visibility_for_source(row.source, book_default) in visible_to,
                    "fallback": self.clamp_visibility_for_source(row.source, "") in visible_to,
                    **{visibility: self.clamp_visibility_for_source(row.source, visibility) in visible_to for visibility in (VISIBILITY_PUBLIC, VISIBILITY_PLAYERS, VISIBILITY_DM, VISIBILITY_PRIVATE)},
                }
        if search_cards or check_direct_access:
            return self.store._search_eligible_campaign_entries(
                library_slug, campaign_slug=campaign_slug, query=query.strip().lower(),
                source_ids=sorted(enabled_sources), entry_type=entry_type, limit=limit, offset=0,
                source_visibility=source_visibility, search_cards=search_cards, check_direct_access=check_direct_access,
            )
        return self.store.search_entries(
            library_slug, query=query, source_ids=sorted(enabled_sources),
            entry_type=entry_type, limit=limit, campaign_slug=campaign_slug,
            source_visibility=source_visibility,
        )

    def search_monster_entries_for_campaign(
        self,
        campaign_slug: str,
        *,
        query: str,
        limit: int = 30,
    ) -> list[SystemsEntryRecord]:
        return self.search_entries_for_campaign(
            campaign_slug,
            query=query,
            entry_type="monster",
            limit=limit,
        )

    def _campaign_entry_override_map(
        self,
        campaign_slug: str,
        library_slug: str,
        *,
        entry_key: str | None = None,
    ) -> dict[str, CampaignEntryOverrideRecord] | CampaignEntryOverrideRecord | None:
        def _load_override_map() -> dict[str, CampaignEntryOverrideRecord]:
            return {
                override.entry_key: override
                for override in self.store.list_campaign_entry_overrides(
                    campaign_slug,
                    library_slug,
                )
                if override.entry_key
            }

        cache_key = ("campaign-entry-override-map", campaign_slug, library_slug)
        if entry_key is not None:
            if getattr(self, "source_read_phase", None) is None:
                return self._campaign_entry_override_map(campaign_slug, library_slug).get(entry_key)
            return _systems_service_cache_record(
                cache_key, entry_key, _load_override_map,
                systems_service=self, campaign_slug=campaign_slug,
            )
        return dict(
            _systems_service_cache_get(
                cache_key,
                _load_override_map,
                systems_service=self,
                campaign_slug=campaign_slug,
            )
            or {}
        )

    def is_entry_enabled_for_campaign(self, campaign_slug: str, entry: SystemsEntryRecord) -> bool:
        source_state = self._campaign_source_state_map(campaign_slug).get(
            str(entry.source_id or "").strip()
        )
        if source_state is None or not source_state.is_enabled:
            return False
        override = self._campaign_entry_override_map(
            campaign_slug,
            source_state.source.library_slug,
            entry_key=str(entry.entry_key or "").strip(),
        )
        if override is not None and override.is_enabled_override is False:
            return False
        return True

    def is_entry_enabled_for_character_read(
        self,
        campaign_slug: str,
        entry: SystemsEntryRecord,
    ) -> bool:
        library = self.get_campaign_library_for_character_read(campaign_slug)
        if (library is None or library.status != "active"
                or entry.library_slug != library.library_slug):
            return False
        source_state = self._campaign_source_state_map_for_character_read(
            campaign_slug, source_id=str(entry.source_id or "").strip()
        )
        if (source_state is None or not source_state.is_enabled
                or source_state.source.status != "active"
                or source_state.source.library_slug != library.library_slug
                or source_state.source.source_id != entry.source_id):
            return False
        override = self._campaign_entry_override_map(
            campaign_slug,
            source_state.source.library_slug,
            entry_key=str(entry.entry_key or "").strip(),
        )
        if override is not None and override.is_enabled_override is False:
            return False
        return True

    def update_campaign_sources(
        self,
        campaign_slug: str,
        *,
        updates: tuple[SystemsSourcePolicyUpdate, ...],
        actor_user_id: int,
        acknowledge_proprietary: bool,
        expected_library_slug: str | None = None,
        commit: bool = True,
        prepared: PreparedSystemsMutation | None = None,
    ) -> list[SystemsSourceRecord]:
        context = resolve_systems_mutation(
            self, campaign_slug, commit=commit, prepared=prepared,
        )
        with systems_transaction(commit=commit):
            actor = require_source_policy_manager(campaign_slug, actor_user_id)
            library_slug = self.get_campaign_library_slug(campaign_slug)
            if (library_slug != context.library.library_slug
                    or expected_library_slug is not None and library_slug != expected_library_slug):
                raise SystemsPolicyValidationError("The campaign Systems library changed. Open the source controls again.")
            library = self.store.get_library(library_slug)
            if library is None:
                raise SystemsPolicyValidationError("The current Systems library is unavailable.")
            current_policy = self.store.get_campaign_policy(campaign_slug)
            acknowledged = (
                current_policy is not None and current_policy.library_slug == library_slug
                and current_policy.proprietary_acknowledged_at is not None
            )
            states = {state.source.source_id: state for state in self._build_campaign_source_states(campaign_slug, library)}
            changes = []
            newly_enabled_proprietary = False
            custom_source_id = self.get_unambiguous_campaign_custom_source_id(campaign_slug) if any(
                update.source_id in states and is_custom_campaign_source(states[update.source_id].source)
                for update in updates
            ) else None
            for update in updates:
                state = states.get(update.source_id)
                if state is None or not is_selectable_campaign_source(state.source, custom_source_id):
                    raise SystemsPolicyValidationError("Choose a valid Systems source.")
                source = state.source
                enabling = update.is_enabled and not state.is_enabled
                if enabling and source.status != "active":
                    raise SystemsPolicyValidationError(f"{source.title} is unavailable for enablement.")
                visibility = update.default_visibility if update.default_visibility is not None else state.default_visibility
                if visibility == VISIBILITY_PRIVATE and not actor.is_admin:
                    raise SystemsPolicyValidationError("Private visibility is reserved for app admins.")
                if visibility == VISIBILITY_PUBLIC and not source.public_visibility_allowed:
                    raise SystemsPolicyValidationError(
                        f"{source.title} cannot be made public because that source is marked as proprietary or otherwise non-public."
                    )
                if enabling and source.license_class == "proprietary_private" and not acknowledged:
                    newly_enabled_proprietary = True

                effective = self.clamp_visibility_for_source(source, visibility)
                if (update.is_enabled, effective) != (state.is_enabled, state.default_visibility):
                    changes.append((source, update.is_enabled, effective))

            if newly_enabled_proprietary and not acknowledge_proprietary:
                raise SystemsPolicyValidationError(
                    "Acknowledge the proprietary-source notice before enabling a protected systems source."
                )
            if not changes:
                return []

            self.store.upsert_campaign_policy(
                campaign_slug,
                library_slug=library_slug,
                proprietary_acknowledged_at=isoformat(utcnow()) if newly_enabled_proprietary else None,
                proprietary_acknowledged_by_user_id=actor.id if newly_enabled_proprietary else None,
                updated_by_user_id=actor.id,
                commit=False,
            )
            for source, enabled, visibility in changes:
                self.store.upsert_campaign_enabled_source(
                    campaign_slug, library_slug=library_slug, source_id=source.source_id,
                    is_enabled=enabled, default_visibility=visibility,
                    updated_by_user_id=actor.id, commit=False,
                )

        if commit:
            _systems_service_cache_clear()
        return [source for source, _, _ in changes]

    def update_campaign_entry_override(
        self,
        campaign_slug: str,
        *,
        entry_key: str,
        visibility_override: str | None,
        is_enabled_override: bool | None,
        actor_user_id: int,
        can_set_private: bool,
        commit: bool = True,
        prepared: PreparedSystemsMutation | None = None,
    ):
        context = resolve_systems_mutation(
            self, campaign_slug, commit=commit, prepared=prepared,
        )
        with systems_transaction(commit=commit):
            library = context.library
            if self.get_campaign_library_slug(campaign_slug) != library.library_slug:
                raise SystemsPolicyValidationError("The campaign Systems library changed. Open the entry controls again.")
            entry = self._read_management_entry(campaign_slug, library.library_slug, entry_key)
            if entry is None:
                raise SystemsPolicyValidationError("Choose a valid systems entry before saving an override.")
            source = self.store.get_source(library.library_slug, entry.source_id)
            source_state = next((state for state in context.source_states if state.source.source_id == entry.source_id), None)
            if source is None or source_state is None:
                raise SystemsPolicyValidationError("That source is not available for this campaign.")
            normalized_visibility = None
            if visibility_override not in (None, ""):
                normalized_visibility = self._normalize_or_default_visibility(
                    visibility_override,
                    fallback=source_state.default_visibility,
                )
                if normalized_visibility == VISIBILITY_PRIVATE and not can_set_private:
                    raise SystemsPolicyValidationError("Private visibility is reserved for app admins.")
                if normalized_visibility == VISIBILITY_PUBLIC and not source.public_visibility_allowed:
                    title = source.title
                    if (is_custom_campaign_source(source)
                            and source.source_id != self.get_unambiguous_campaign_custom_source_id(campaign_slug)):
                        title = "Custom Systems"
                    raise SystemsPolicyValidationError(
                        f"{title} cannot be made public because that source is marked as proprietary or otherwise non-public."
                    )
            self.store.upsert_campaign_policy(
                campaign_slug,
                library_slug=library.library_slug,
                updated_by_user_id=actor_user_id,
                commit=False,
            )
            override = self.store.upsert_campaign_entry_override(
                campaign_slug,
                library_slug=library.library_slug,
                entry_key=entry.entry_key,
                visibility_override=normalized_visibility,
                is_enabled_override=is_enabled_override,
                updated_by_user_id=actor_user_id,
                commit=False,
            )
        if commit:
            _systems_service_cache_clear()
        return override

    def clamp_visibility_for_source(self, source: SystemsSourceRecord, visibility: str) -> str:
        normalized = self._normalize_or_default_visibility(
            visibility,
            fallback=self._default_visibility_for_source(source),
        )
        if normalized == VISIBILITY_PUBLIC and not source.public_visibility_allowed:
            return VISIBILITY_PLAYERS
        return normalized

    def campaign_exists_for_read(self, campaign_slug: str) -> bool:
        """Preserve ordinary virtual lookup semantics without exposing its graph."""
        return self._get_campaign(campaign_slug) is not None

    def _get_campaign(self, campaign_slug: str):
        from .committed_publication import character_authoring_request
        from .repository_store import _ordinary_wiki_store

        if character_authoring_request(campaign_slug):
            repository = self.repository_store
            if (ordinary_selected_character_service(self) and _ordinary_wiki_store(repository)
                    and repository is current_app.extensions.get("repository_store")
                    and _function_recipe_matches(_AUTHORING_CAMPAIGN_PROVIDER,
                        vars(type(repository)).get("get_character_browser_campaign"))
                    and "get_character_browser_campaign" not in vars(repository)):
                return repository.get_character_browser_campaign(campaign_slug)
        return self.repository_store.get().get_campaign(campaign_slug)

    def _get_campaign_item_page_record(self, campaign_slug: str, page_ref: str):
        campaign = self._get_campaign(campaign_slug)
        page_store = getattr(self.repository_store, "page_store", None)
        if campaign is None or page_store is None:
            return None
        try:
            record = page_store.get_page_record(
                campaign_slug,
                page_ref,
                content_dir=Path(campaign.player_content_dir),
                include_body=True,
            )
        except CampaignPageReferenceError as exc:
            raise SystemsPolicyValidationError(str(exc)) from exc
        if record is None:
            return None
        page = getattr(record, "page", None)
        if (
            str(getattr(page, "section", "") or "").strip() != "Items"
            or not bool(getattr(page, "published", False))
        ):
            return None
        return record

    def _list_campaign_item_page_records(self, campaign_slug: str) -> list[object]:
        campaign = self._get_campaign(campaign_slug)
        page_store = getattr(self.repository_store, "page_store", None)
        if campaign is None or page_store is None:
            return []
        records = page_store.list_page_records(
            campaign_slug,
            content_dir=Path(campaign.player_content_dir),
            include_body=True,
        )
        return [
            record
            for record in records
            if (page := getattr(record, "page", None)) is not None
            and str(getattr(page, "section", "") or "").strip() == "Items"
            and bool(getattr(page, "published", False))
        ]

    def _custom_campaign_item_entries_by_linked_page(
        self, campaign_slug: str, *, source_states: list[CampaignSourceState] | None = None,
    ) -> dict[str, SystemsEntryRecord]:
        if source_states is None:
            if self.get_campaign_library(campaign_slug) is None:
                return {}
            source_states = self.list_campaign_source_states(campaign_slug)
        if not source_states:
            return {}
        return self._list_owned_item_page_entries(campaign_slug, source_states)

    @read_snapshot
    def _list_owned_item_page_entries(self, campaign_slug, source_states):
        owned = self.store.list_owned_campaign_custom_entries(
            campaign_slug, source_states[0].source.library_slug,
            self.get_unambiguous_campaign_custom_source_id(campaign_slug), entry_type="item",
        )
        return index_custom_items_by_page(
            entry for state in source_states for entry in owned.get(state.source.source_id, ())
        )

    def _campaign_source_seed_map(self, campaign_slug: str) -> dict[str, dict[str, object]]:
        policy = self._campaign_policy_inputs(campaign_slug)
        if policy is None:
            return {}
        seed_map: dict[str, dict[str, object]] = {}
        for item in policy[2]:
            if not isinstance(item, dict):
                continue
            source_id = str(item.get("source_id", "") or "").strip()
            if not source_id:
                continue
            seed_map[source_id] = dict(item)
        return seed_map

    def _default_visibility_for_source(self, source: SystemsSourceRecord) -> str:
        catalog = BUILTIN_LIBRARY_CATALOG.get(source.library_slug, {})
        for item in catalog.get("sources", ()):
            if item["source_id"] == source.source_id:
                return str(item.get("default_visibility", VISIBILITY_DM))
        return VISIBILITY_DM

    def _default_enabled_for_source(self, source: SystemsSourceRecord) -> bool:
        catalog = BUILTIN_LIBRARY_CATALOG.get(source.library_slug, {})
        for item in catalog.get("sources", ()):
            if item["source_id"] == source.source_id:
                return bool(item.get("enabled_by_default", False))
        return False

    def _ensure_builtin_reference_entries_seeded(self, library_slug: str, *, connection=None) -> None:
        if not is_dnd_5e_systems_library(library_slug):
            return
        self._ensure_reference_seed(
            library_slug, DND5E_RULES_REFERENCE_SOURCE_ID,
            DND5E_RULES_REFERENCE_SENTINEL_ENTRY_KEY, DND5E_RULES_REFERENCE_VERSION,
            build_dnd5e_rules_reference_entries, connection=connection,
        )

    def _ensure_xianxia_systems_entries_seeded(self, library_slug: str, *, connection=None) -> None:
        if library_slug != XIANXIA_SYSTEM_CODE:
            return
        expected_entries = _packaged_reference_entries(build_xianxia_systems_seed_entries)
        if not expected_entries:
            return
        self._ensure_reference_seed(
            library_slug, XIANXIA_HOMEBREW_SOURCE_ID,
            str(expected_entries[0]["entry_key"]), XIANXIA_SYSTEMS_SEED_VERSION,
            build_xianxia_systems_seed_entries, connection=connection,
        )

    def _ensure_reference_seed(self, library_slug, source_id, sentinel_key, version,
                               builder, *, connection) -> None:
        expected_entries = _packaged_reference_entries(builder)
        transaction = {} if connection is None else {"connection": connection}
        sentinel_metadata = self.store.get_entry_seed_metadata(library_slug, sentinel_key, **transaction)
        existing_count = self.store.count_entries_for_source(library_slug, source_id, **transaction)
        if (
            sentinel_metadata is not None
            and sentinel_metadata["source_id"] == source_id
            and sentinel_metadata["seed_version"] == version
            and existing_count == len(expected_entries)
        ):
            if connection is not None:
                expected_identity = _packaged_reference_identity(source_id, builder)
                retained_identity = self.store.get_reference_catalog_identity(
                    library_slug, source_id, connection=connection,
                )
                if retained_identity != expected_identity:
                    logger.warning(
                        "Retaining managed Systems catalog %s/%s with identity %s (packaged %s)",
                        library_slug, source_id, retained_identity, expected_identity,
                    )
            return
        if play_linked_repository_active():
            from .character_source_reads import SourceReadConflict
            raise SourceReadConflict("Linked Character cannot replace Systems reference entries.")
        if connection is None:
            if source_active(self):
                # Browsing keeps retained catalog edits and only fills an empty seed.
                if not existing_count and sentinel_metadata is None:
                    self.store.bootstrap_reference_entries(
                        library_slug, source_id, sentinel_key=sentinel_key, entries=deepcopy(expected_entries),
                    )
                return
            self.store.replace_entries_for_source(library_slug, source_id, entries=deepcopy(expected_entries))
        else:
            if existing_count or sentinel_metadata is not None:
                raise SystemsSetupConflict("A retained built-in Systems reference seed requires review.")
            self.store._replace_entries_for_source(
                library_slug, source_id, entries=deepcopy(expected_entries), connection=connection,
            )

    def _normalize_or_default_visibility(self, value: object, *, fallback: str) -> str:
        normalized = normalize_visibility_choice(str(value or ""))
        if is_valid_visibility(normalized):
            return normalized
        return fallback

    def _build_skill_entry_lookup(self, campaign_slug: str) -> dict[str, SystemsEntryRecord]:
        enabled_source_ids = [
            row.source.source_id
            for row in self.list_campaign_source_states(campaign_slug)
            if row.is_enabled
        ]
        lookup: dict[str, SystemsEntryRecord] = {}
        for source_id in enabled_source_ids:
            for entry in self.list_entries_for_campaign_source(
                campaign_slug,
                source_id,
                entry_type="skill",
                limit=None,
            ):
                lookup.setdefault(normalize_lookup(entry.title), entry)
        return lookup

    def _build_optionalfeature_entry_lookup(self, campaign_slug: str) -> dict[str, list[SystemsEntryRecord]]:
        def _load_lookup() -> dict[str, tuple[SystemsEntryRecord, ...]]:
            enabled_source_ids = [
                row.source.source_id
                for row in self.list_campaign_source_states(campaign_slug)
                if row.is_enabled
            ]
            lookup: dict[str, list[SystemsEntryRecord]] = defaultdict(list)
            for source_id in enabled_source_ids:
                for entry in self.list_entries_for_campaign_source(
                    campaign_slug,
                    source_id,
                    entry_type="optionalfeature",
                    limit=None,
                ):
                    lookup[normalize_lookup(entry.title)].append(entry)
            return {key: tuple(entries) for key, entries in lookup.items()}

        cached_lookup = dict(
            _systems_service_cache_get(
                (
                    "optionalfeature-entry-lookup",
                    self._policy_read_cache_namespace(),
                    id(self.store),
                    campaign_slug,
                ),
                _load_lookup,
                systems_service=self,
                campaign_slug=campaign_slug,
            )
            or {}
        )
        # Detach mutable mapping/list containers from the request cache.
        # SystemsEntryRecord values are datastore records and stay immutable while rendered.
        return {key: list(entries) for key, entries in cached_lookup.items()}

    def _build_optionalfeature_feature_type_lookup(
        self,
        campaign_slug: str,
    ) -> dict[str, list[SystemsEntryRecord]]:
        enabled_source_ids = [
            row.source.source_id
            for row in self.list_campaign_source_states(campaign_slug)
            if row.is_enabled
        ]
        lookup: dict[str, list[SystemsEntryRecord]] = defaultdict(list)
        for source_id in enabled_source_ids:
            for entry in self.list_entries_for_campaign_source(
                campaign_slug,
                source_id,
                entry_type="optionalfeature",
                limit=None,
            ):
                for feature_type in self._normalize_optionalfeature_type_codes(entry.metadata.get("feature_type")):
                    lookup[feature_type].append(entry)
        for feature_type, entries in lookup.items():
            lookup[feature_type] = sorted(
                entries,
                key=lambda item: (
                    item.title.lower(),
                    item.source_id,
                    item.id,
                ),
            )
        return dict(lookup)



    def _build_embedded_feature_badges(self, entry: SystemsEntryRecord) -> list[str]:
        entry_type_labels = {
            "classfeature": "Class Feature",
            "optionalfeature": "Optional Feature",
            "subclassfeature": "Subclass Feature",
        }
        badges: list[str] = []
        entry_type_label = entry_type_labels.get(entry.entry_type)
        if entry_type_label:
            badges.append(entry_type_label)

        class_name = str(entry.metadata.get("class_name", "") or "").strip()
        if class_name:
            badges.append(class_name)

        subclass_name = str(entry.metadata.get("subclass_name", "") or "").strip()
        if subclass_name:
            badges.append(subclass_name)

        if entry.source_id:
            badges.append(entry.source_id)

        level = self._coerce_int(entry.metadata.get("level"), default=0)
        if level > 0:
            badges.append(f"Level {level}")
        return badges

    def _campaign_progression_entries_for_class_entry(
        self,
        campaign_slug: str,
        entry: SystemsEntryRecord,
    ) -> list[SystemsEntryRecord]:
        return [
            candidate
            for candidate in self._list_campaign_progression_entries(campaign_slug)
            if candidate.entry_type == "classfeature"
            and self._campaign_progression_entry_matches_class(entry, candidate)
        ]

    def _campaign_progression_entries_for_subclass_entry(
        self,
        campaign_slug: str,
        entry: SystemsEntryRecord,
    ) -> list[SystemsEntryRecord]:
        return [
            candidate
            for candidate in self._list_campaign_progression_entries(campaign_slug)
            if candidate.entry_type == "subclassfeature"
            and self._campaign_progression_entry_matches_subclass(entry, candidate)
        ]

    def _list_campaign_progression_entries(self, campaign_slug: str) -> list[SystemsEntryRecord]:
        def _load_entries() -> list[SystemsEntryRecord]:
            entries: list[SystemsEntryRecord] = []
            seen_keys: set[str] = set()
            for record in self._list_visible_campaign_mechanics_page_records(campaign_slug):
                for entry in build_campaign_page_progression_entries(record):
                    entry_key = str(entry.entry_key or "").strip()
                    if entry_key and entry_key in seen_keys:
                        continue
                    if entry_key:
                        seen_keys.add(entry_key)
                    entries.append(entry)
            return entries

        return list(
            _systems_service_cache_get(
                (
                    "campaign-progression-entries",
                    self._policy_read_cache_namespace(),
                    id(self.store),
                    campaign_slug,
                ),
                _load_entries,
                systems_service=self,
                campaign_slug=campaign_slug,
            )
            or []
        )

    def _list_visible_campaign_mechanics_page_records(self, campaign_slug: str) -> list[object]:
        campaign = self._get_campaign(campaign_slug)
        page_store = getattr(self.repository_store, "page_store", None)
        if campaign is None or page_store is None:
            return []
        from .committed_publication import active
        if source_active(self):
            return [
                record for record in list_visible_character_page_records(
                    page_store, campaign_slug, campaign, include_body=True,
                )
                if str(getattr(record.page, "section", "") or "").strip() == "Mechanics"
            ]
        records = page_store.list_page_records(
            campaign_slug,
            content_dir=Path(campaign.player_content_dir),
            include_body=True,
        )
        return [
            record
            for record in records
            if (page := getattr(record, "page", None)) is not None
            and campaign.is_page_visible(page)
            and str(getattr(page, "section", "") or "").strip() == "Mechanics"
        ]

    def _build_active_campaign_overlay_cards_from_record(
        self,
        campaign_slug: str,
        entry: SystemsEntryRecord,
        record: object,
        *,
        seen_markers: set[tuple[str, str]],
    ) -> list[dict[str, object]]:
        page_ref = str(getattr(record, "page_ref", "") or "").strip()
        page = getattr(record, "page", None)
        if not page_ref or page is None:
            return []
        page_title = str(getattr(page, "title", "") or "").strip() or page_ref
        from .committed_publication import active, CommittedSourceConflict
        if source_active(self):
            campaign = self._get_campaign(campaign_slug)
            page_store = getattr(self.repository_store, "page_store", None)
            if campaign is None or page_store is None:
                return []
            try:
                body_html = str(render_page_content(campaign, page, page_store) or "").strip()
            except CommittedSourceConflict:
                return []
        else:
            body_html = self._build_campaign_page_body_html(campaign_slug, page_ref)

        return self._collect_active_campaign_overlay_cards(
            campaign_slug, entry, record, page_ref=page_ref, page_title=page_title,
            body_html=body_html, seen_markers=seen_markers,
        )

    def _collect_active_campaign_overlay_cards(
        self,
        campaign_slug: str,
        entry: SystemsEntryRecord,
        record: object,
        *,
        page_ref: str,
        page_title: str,
        body_html: str,
        seen_markers: set[tuple[str, str]],
    ) -> list[dict[str, object]]:
        overlay_cards: list[dict[str, object]] = []
        page_option = build_campaign_page_character_option(record, default_kind="feature")
        page_option_card = self._build_active_campaign_overlay_card(
            campaign_slug,
            entry,
            page_ref=page_ref,
            page_title=page_title,
            overlay_title=str(dict(page_option or {}).get("display_name") or page_title).strip() or page_title,
            overlay_key=f"page|{page_ref}",
            campaign_option=page_option,
            body_html=body_html,
            seen_markers=seen_markers,
        )
        if page_option_card is not None:
            overlay_cards.append(page_option_card)

        for progression_entry in build_campaign_page_progression_entries(record):
            page_progression_card = self._build_active_campaign_overlay_card(
                campaign_slug,
                entry,
                page_ref=page_ref,
                page_title=page_title,
                overlay_title=str(progression_entry.title or page_title).strip() or page_title,
                overlay_key=str(progression_entry.entry_key or "").strip()
                or f"progression|{page_ref}|{progression_entry.title}",
                campaign_option=dict(progression_entry.metadata.get("campaign_option") or {}),
                body_html=body_html,
                seen_markers=seen_markers,
            )
            if page_progression_card is not None:
                overlay_cards.append(page_progression_card)
        return overlay_cards

    def _build_active_campaign_overlay_card(
        self,
        campaign_slug: str,
        entry: SystemsEntryRecord,
        *,
        page_ref: str,
        page_title: str,
        overlay_title: str,
        overlay_key: str,
        campaign_option: dict[str, object] | None,
        body_html: str,
        seen_markers: set[tuple[str, str]],
    ) -> dict[str, object] | None:
        option = dict(campaign_option or {})
        if not option:
            return None
        base_rule_refs = self.build_base_rule_refs_for_campaign_option(campaign_slug, option)
        matching_refs = self._filter_active_campaign_overlay_refs_for_entry(entry, base_rule_refs)
        if not matching_refs:
            return None
        target_labels, targets_entry_wide = self._build_overlay_target_labels_for_entry(entry, matching_refs)
        marker = (
            str(overlay_key or page_ref).strip().casefold(),
            "|".join(label.casefold() for label in target_labels)
            or ("entry" if targets_entry_wide else ""),
        )
        if marker in seen_markers:
            return None
        seen_markers.add(marker)
        return {
            "title": overlay_title,
            "page_ref": page_ref,
            "page_title": page_title,
            "overlay_support": self.build_overlay_support_for_campaign_option(
                option,
                base_rule_refs=base_rule_refs,
            ),
            "body_html": body_html,
            "target_labels": target_labels,
            "targets_entry_wide": targets_entry_wide,
        }

    def _filter_active_campaign_overlay_refs_for_entry(
        self,
        entry: SystemsEntryRecord,
        base_rule_refs: list[dict[str, object]],
    ) -> list[dict[str, object]]:
        entry_key = str(entry.entry_key or "").strip()
        if not entry_key:
            return []
        matching_refs: list[dict[str, object]] = []
        seen_markers: set[tuple[str, str, str]] = set()
        for ref in list(base_rule_refs or []):
            ref_entry = ref.get("entry")
            if ref_entry is None or str(ref_entry.entry_key or "").strip() != entry_key:
                continue
            marker = (
                str(ref.get("label") or "").strip().casefold(),
                str(ref.get("anchor") or "").strip().casefold(),
                str(ref.get("section_title") or "").strip().casefold(),
            )
            if marker in seen_markers:
                continue
            seen_markers.add(marker)
            matching_refs.append(ref)
        return matching_refs

    def _build_overlay_target_labels_for_entry(
        self,
        entry: SystemsEntryRecord,
        matching_refs: list[dict[str, object]],
    ) -> tuple[list[str], bool]:
        book_section_lookup = self._build_book_section_title_lookup(entry)
        target_labels: list[str] = []
        seen_labels: set[str] = set()
        targets_entry_wide = False
        for ref in matching_refs:
            section_title = str(ref.get("section_title") or "").strip()
            anchor = str(ref.get("anchor") or "").strip()
            label = section_title or book_section_lookup.get(anchor, "")
            if label:
                marker = label.casefold()
                if marker in seen_labels:
                    continue
                seen_labels.add(marker)
                target_labels.append(label)
                continue
            if not anchor:
                targets_entry_wide = True
        return target_labels, targets_entry_wide

    def _build_book_section_title_lookup(self, entry: SystemsEntryRecord) -> dict[str, str]:
        if entry.entry_type != "book":
            return {}
        lookup: dict[str, str] = {}
        for raw_item in list((entry.metadata or {}).get("section_outline") or []):
            item = dict(raw_item or {}) if isinstance(raw_item, dict) else {}
            anchor = str(item.get("anchor") or "").strip()
            title = str(item.get("title") or "").strip()
            if anchor and title and anchor not in lookup:
                lookup[anchor] = title
        return lookup

    def _campaign_progression_entry_matches_class(
        self,
        class_entry: SystemsEntryRecord,
        progression_entry: SystemsEntryRecord,
    ) -> bool:
        class_name = str(progression_entry.metadata.get("class_name", "") or "").strip()
        if class_name != class_entry.title:
            return False
        class_source = str(progression_entry.metadata.get("class_source", "") or "").strip().upper()
        return not class_source or class_source == str(class_entry.source_id or "").strip().upper()

    def _campaign_progression_entry_matches_subclass(
        self,
        subclass_entry: SystemsEntryRecord,
        progression_entry: SystemsEntryRecord,
    ) -> bool:
        if not self._campaign_progression_entry_matches_class_name_only(subclass_entry, progression_entry):
            return False
        subclass_name = str(progression_entry.metadata.get("subclass_name", "") or "").strip()
        if subclass_name:
            subclass_title_variants = self._build_optionalfeature_title_variants(subclass_entry.title)
            feature_title_variants = self._build_optionalfeature_title_variants(subclass_name)
            if not (
                self._optionalfeature_titles_exactly_match(subclass_title_variants, feature_title_variants)
                or self._optionalfeature_titles_loosely_match(subclass_title_variants, feature_title_variants)
            ):
                return False
        subclass_source = str(progression_entry.metadata.get("subclass_source", "") or "").strip().upper()
        return not subclass_source or subclass_source == str(subclass_entry.source_id or "").strip().upper()

    def _campaign_progression_entry_matches_class_name_only(
        self,
        subclass_entry: SystemsEntryRecord,
        progression_entry: SystemsEntryRecord,
    ) -> bool:
        class_name = str(progression_entry.metadata.get("class_name", "") or "").strip()
        if class_name != str(subclass_entry.metadata.get("class_name", "") or "").strip():
            return False
        class_source = str(progression_entry.metadata.get("class_source", "") or "").strip().upper()
        subclass_class_source = str(subclass_entry.metadata.get("class_source", "") or "").strip().upper()
        return not class_source or class_source == subclass_class_source

    def _build_campaign_page_body_html(self, campaign_slug: str, page_ref: str) -> str:
        repository = self.repository_store.get()
        return str(repository.get_page_body_html(campaign_slug, page_ref) or "").strip()

    def _render_character_sheet_progression_groups(self, groups: list[dict[str, object]]) -> str:
        list_items: list[str] = []
        for group in groups:
            level_label = str(group.get("level_label") or "").strip()
            feature_rows = group.get("feature_rows")
            if not isinstance(feature_rows, list):
                continue
            labels = [
                str(row.get("label") or "").strip()
                for row in feature_rows
                if isinstance(row, dict) and str(row.get("label") or "").strip()
            ]
            if not labels:
                continue
            joined_labels = ", ".join(labels)
            if level_label:
                list_items.append(
                    f"<li><strong>{escape(level_label)}:</strong> {escape(joined_labels)}</li>"
                )
            else:
                list_items.append(f"<li>{escape(joined_labels)}</li>")
        if not list_items:
            return ""
        return "<p>Feature progression:</p><ul>" + "".join(list_items) + "</ul>"

    def _strip_systems_entry_summary_section(self, rendered_html: str) -> str:
        html = str(rendered_html or "").strip()
        if not html:
            return ""
        return re.sub(
            r"^\s*<section class=\"systems-entry-summary\">.*?</section>\s*",
            "",
            html,
            count=1,
            flags=re.IGNORECASE | re.DOTALL,
        ).strip()



    def _build_class_optionalfeature_section(
        self,
        campaign_slug: str,
        raw_section: object,
        *,
        feature_type_lookup: dict[str, list[SystemsEntryRecord]],
        optionalfeature_lookup: dict[str, list[SystemsEntryRecord]],
    ) -> dict[str, object] | None:
        if not isinstance(raw_section, dict):
            return None
        title = self._clean_embedded_text(str(raw_section.get("name", "") or "")) or "Optional Features"
        feature_types = self._normalize_optionalfeature_type_codes(raw_section.get("featureType"))
        if not feature_types:
            return None

        options: list[dict[str, object]] = []
        seen_entry_keys: set[str] = set()
        for feature_type in feature_types:
            for entry in feature_type_lookup.get(feature_type, []):
                if entry.entry_key in seen_entry_keys:
                    continue
                seen_entry_keys.add(entry.entry_key)
                options.append(
                    self._build_embedded_optionalfeature_option(
                        campaign_slug,
                        entry,
                        optionalfeature_lookup=optionalfeature_lookup,
                    )
                )
        if not options:
            return None

        return {
            "title": title,
            "progression_text": self._format_optionalfeature_progression_text(raw_section.get("progression")),
            "options": options,
        }

    def _attach_optionalfeature_section_to_matching_class_feature(
        self,
        section: dict[str, object],
        class_feature_progression_groups: list[dict[str, object]],
    ) -> bool:
        section_title = normalize_lookup(str(section.get("title", "") or ""))
        section_title_variants = self._build_optionalfeature_title_variants(section_title)
        section_option_labels = self._collect_optionalfeature_section_option_labels(section)

        exact_matches: list[dict[str, object]] = []
        loose_matches: list[dict[str, object]] = []
        label_matches: list[dict[str, object]] = []
        for group in class_feature_progression_groups:
            if not isinstance(group, dict):
                continue
            feature_rows = group.get("feature_rows")
            if not isinstance(feature_rows, list):
                continue
            for row in feature_rows:
                if not isinstance(row, dict):
                    continue
                entry = row.get("entry")
                if not isinstance(entry, SystemsEntryRecord):
                    continue
                candidate_title = normalize_lookup(entry.title)
                candidate_title_variants = self._build_optionalfeature_title_variants(candidate_title)
                if self._optionalfeature_titles_exactly_match(section_title_variants, candidate_title_variants):
                    exact_matches.append(row)
                elif self._optionalfeature_titles_loosely_match(section_title_variants, candidate_title_variants):
                    loose_matches.append(row)
                if section_option_labels:
                    row_option_labels = self._collect_feature_row_optionalfeature_labels(row)
                    if (
                        row_option_labels
                        and (
                            row_option_labels == section_option_labels
                            or row_option_labels.issubset(section_option_labels)
                            or section_option_labels.issubset(row_option_labels)
                        )
                    ):
                        label_matches.append(row)

        if any(self._feature_row_already_surfaces_optionalfeatures(row) for row in label_matches):
            return True

        candidates = exact_matches or label_matches or loose_matches
        if not candidates:
            return False
        if any(self._feature_row_already_surfaces_optionalfeatures(row) for row in candidates):
            return True

        target_row = candidates[0]
        sections = target_row.setdefault("optionalfeature_sections", [])
        if isinstance(sections, list):
            sections.append(section)
        else:
            target_row["optionalfeature_sections"] = [section]
        return True

    def _feature_row_already_surfaces_optionalfeatures(self, row: dict[str, object]) -> bool:
        embedded_card = row.get("embedded_card")
        if isinstance(embedded_card, dict) and embedded_card.get("option_groups"):
            return True
        existing_sections = row.get("optionalfeature_sections")
        return isinstance(existing_sections, list) and bool(existing_sections)

    def _build_optionalfeature_title_variants(self, value: str) -> set[str]:
        normalized = normalize_lookup(value)
        if not normalized:
            return set()
        variants = {normalized}
        if normalized.endswith("s") and len(normalized) > 3:
            variants.add(normalized[:-1])
        return variants

    def _optionalfeature_titles_exactly_match(
        self,
        left_variants: set[str],
        right_variants: set[str],
    ) -> bool:
        return bool(left_variants and right_variants and (left_variants & right_variants))

    def _optionalfeature_titles_loosely_match(
        self,
        left_variants: set[str],
        right_variants: set[str],
    ) -> bool:
        if not left_variants or not right_variants:
            return False
        for left_value in left_variants:
            for right_value in right_variants:
                if left_value in right_value or right_value in left_value:
                    return True
        return False

    def _is_vgm_source_context_section_title(self, title: str) -> bool:
        normalized = normalize_lookup(title)
        if not normalized:
            return False
        if normalized.startswith("roleplaying"):
            return True
        if normalized == "regioneffects" or "lair" in normalized:
            return True
        if "tactics" in normalized:
            return True
        if normalized == "variantabilities" or normalized.startswith("variant") or normalized.endswith("variants"):
            return True
        return False

    def _collect_optionalfeature_section_option_labels(self, section: dict[str, object]) -> set[str]:
        options = section.get("options")
        if not isinstance(options, list):
            return set()
        labels = {
            normalize_lookup(str(option.get("label", "") or ""))
            for option in options
            if isinstance(option, dict)
        }
        return {label for label in labels if label}

    def _collect_feature_row_optionalfeature_labels(self, row: dict[str, object]) -> set[str]:
        labels: set[str] = set()
        embedded_card = row.get("embedded_card")
        if isinstance(embedded_card, dict):
            option_groups = embedded_card.get("option_groups")
            if isinstance(option_groups, list):
                for option_group in option_groups:
                    if not isinstance(option_group, dict):
                        continue
                    options = option_group.get("options")
                    if not isinstance(options, list):
                        continue
                    for option in options:
                        if not isinstance(option, dict):
                            continue
                        label = normalize_lookup(str(option.get("label", "") or ""))
                        if label:
                            labels.add(label)
        existing_sections = row.get("optionalfeature_sections")
        if isinstance(existing_sections, list):
            for section in existing_sections:
                if not isinstance(section, dict):
                    continue
                labels.update(self._collect_optionalfeature_section_option_labels(section))
        return labels

    def _normalize_optionalfeature_type_codes(self, value: object) -> list[str]:
        if isinstance(value, list):
            codes = [str(item or "").strip().upper() for item in value]
        elif value is None:
            codes = []
        else:
            code = str(value or "").strip().upper()
            codes = [code] if code else []
        return [code for code in codes if code]

    def _format_optionalfeature_progression_text(self, value: object) -> str:
        if isinstance(value, dict):
            parts = []
            for raw_level, raw_count in sorted(
                value.items(),
                key=lambda item: self._coerce_int(item[0], default=0),
            ):
                level = self._coerce_int(raw_level, default=0)
                count = self._coerce_int(raw_count, default=0)
                if level <= 0 or count <= 0:
                    continue
                parts.append(f"Level {level}: {count}")
            return ", ".join(parts)
        if isinstance(value, list):
            parts = []
            last_count: int | None = None
            for index, raw_count in enumerate(value, start=1):
                count = self._coerce_int(raw_count, default=0)
                if count <= 0 or count == last_count:
                    last_count = count
                    continue
                parts.append(f"Level {index}: {count}")
                last_count = count
            return ", ".join(parts)
        return ""




    def _render_embedded_table(self, value: dict[str, object]) -> str:
        rows = value.get("rows")
        if not isinstance(rows, list):
            return ""
        parts = ['<div class="table-scroll"><table>']
        caption = self._clean_embedded_text(str(value.get("caption", "") or ""))
        if caption:
            parts.append(f"<caption>{escape(caption)}</caption>")
        headers = value.get("colLabels")
        if isinstance(headers, list) and headers:
            parts.append("<thead><tr>")
            for header in headers:
                header_text = self._clean_embedded_text(str(header or ""))
                parts.append(f"<th>{escape(header_text)}</th>")
            parts.append("</tr></thead>")
        parts.append("<tbody>")
        for row in rows:
            if not isinstance(row, list):
                continue
            parts.append("<tr>")
            for cell in row:
                cell_text = self._clean_embedded_text(str(cell or ""))
                parts.append(f"<td>{escape(cell_text)}</td>")
            parts.append("</tr>")
        parts.append("</tbody></table></div>")
        return "".join(parts)

    def _render_embedded_ability_scores(self, value: dict[str, object]) -> str:
        headers: list[str] = []
        cells: list[str] = []
        for ability in ("str", "dex", "con", "int", "wis", "cha"):
            score = value.get(ability)
            if score is None:
                continue
            headers.append(f"<th>{escape(ability.upper())}</th>")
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

    def _render_embedded_ability_formula(self, value: dict[str, object]) -> str:
        value_type = str(value.get("type", "") or "").strip().lower()
        name = self._clean_embedded_text(str(value.get("name", "") or "")) or "Spell"
        ability_phrase = self._format_embedded_ability_attribute_phrase(value.get("attributes"))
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

    def _format_embedded_ability_attribute_phrase(self, value: object) -> str:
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

    def _render_embedded_reference(
        self,
        campaign_slug: str,
        value: dict[str, object],
        *,
        optionalfeature_lookup: dict[str, list[SystemsEntryRecord]],
        preferred_source_id: str,
    ) -> str:
        label = self._format_feature_reference(value)
        if not label:
            return ""
        value_type = str(value.get("type", "") or "").strip().lower()
        if value_type == "refoptionalfeature":
            resolved_entry = self._resolve_optionalfeature_entry(
                value,
                optionalfeature_lookup,
                preferred_source_id=preferred_source_id,
            )
            if resolved_entry is not None:
                href = self._build_entry_href(campaign_slug, resolved_entry.slug)
                return f'<p><a href="{escape(href)}">{escape(resolved_entry.title)}</a></p>'
        return f"<p>{escape(label)}</p>"

    def _build_entry_href(self, campaign_slug: str, entry_slug: str) -> str:
        return f"/campaigns/{campaign_slug}/systems/entries/{entry_slug}"

    def _resolve_optionalfeature_entry(
        self,
        value: object,
        optionalfeature_lookup: dict[str, list[SystemsEntryRecord]],
        *,
        preferred_source_id: str,
    ) -> SystemsEntryRecord | None:
        label, source_id = self._split_optionalfeature_reference(value)
        if not label:
            return None
        candidates = optionalfeature_lookup.get(normalize_lookup(label), [])
        if not candidates:
            return None
        if source_id:
            for candidate in candidates:
                if candidate.source_id.upper() == source_id:
                    return candidate
        for candidate in candidates:
            if candidate.source_id.upper() == preferred_source_id.upper():
                return candidate
        return candidates[0]

    def _split_optionalfeature_reference(self, value: object) -> tuple[str, str | None]:
        raw_reference = value
        if isinstance(value, dict):
            raw_reference = value.get("optionalfeature")
        if isinstance(raw_reference, str):
            parts = [part.strip() for part in raw_reference.split("|")]
            label = parts[0] if parts else ""
            source_id = parts[1].upper() if len(parts) > 1 and parts[1] else None
            return label, source_id
        return self._format_feature_reference(value), None

    def _format_feature_reference(self, value: object) -> str:
        if isinstance(value, str):
            parts = [part.strip() for part in value.split("|")]
            return self._clean_embedded_text(parts[0]) if parts else ""
        if isinstance(value, dict):
            raw_reference = (
                value.get("classFeature")
                or value.get("subclassFeature")
                or value.get("optionalfeature")
            )
            label = self._format_feature_reference(raw_reference)
            if value.get("gainSubclassFeature") and label:
                return f"{label} (choose subclass feature)"
            return label
        return self._clean_embedded_text(str(value or ""))

    def _clean_embedded_text(self, value: str) -> str:
        stripped = self._strip_embedded_inline_tags(value)
        return re.sub(r"\s+", " ", stripped).strip()

    def _strip_embedded_inline_tags(self, value: str) -> str:
        rendered = str(value or "")
        while True:
            updated = INLINE_TAG_PATTERN.sub(self._replace_embedded_inline_tag, rendered)
            if updated == rendered:
                return updated
            rendered = updated

    def _replace_embedded_inline_tag(self, match: re.Match[str]) -> str:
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

    def _build_class_proficiency_blocks(
        self,
        value: object,
        *,
        skill_lookup: dict[str, SystemsEntryRecord] | None = None,
    ) -> list[dict[str, object]]:
        if value in (None, "", [], {}):
            return []
        if isinstance(value, str):
            return [{"kind": "text", "text": value}]
        if isinstance(value, list):
            if not value:
                return []
            if all(not isinstance(item, (dict, list)) for item in value):
                rendered = ", ".join(part for part in (str(item).strip() for item in value) if part)
                return [{"kind": "text", "text": rendered}] if rendered else []

            blocks: list[dict[str, object]] = []
            for item in value:
                if isinstance(item, dict) and isinstance(item.get("choose"), dict):
                    choose = item.get("choose") or {}
                    raw_options = choose.get("from")
                    options: list[dict[str, str | None]] = []
                    if isinstance(raw_options, list):
                        for raw_option in raw_options:
                            label = self._humanize_skill_or_term(raw_option)
                            normalized = normalize_lookup(label)
                            linked_entry = skill_lookup.get(normalized) if skill_lookup else None
                            options.append(
                                {
                                    "label": linked_entry.title if linked_entry is not None else label,
                                    "slug": linked_entry.slug if linked_entry is not None else None,
                                }
                            )
                    blocks.append(
                        {
                            "kind": "choice",
                            "count": self._coerce_int(choose.get("count"), default=1),
                            "options": options,
                        }
                    )
                    continue
                rendered = self._format_proficiency_block_text(item)
                if rendered:
                    blocks.append({"kind": "text", "text": rendered})
            return blocks
        rendered = self._format_proficiency_block_text(value)
        return [{"kind": "text", "text": rendered}] if rendered else []

    def _format_proficiency_block_text(self, value: object) -> str:
        if isinstance(value, str):
            return value.strip()
        if isinstance(value, list):
            return ", ".join(
                part for part in (self._format_proficiency_block_text(item) for item in value) if part
            )
        if isinstance(value, dict):
            parts: list[str] = []
            for key, nested_value in value.items():
                rendered = self._format_proficiency_block_text(nested_value)
                if not rendered:
                    continue
                parts.append(f"{str(key).replace('_', ' ').title()}: {rendered}")
            return "; ".join(parts)
        return str(value).strip()

    def _humanize_skill_or_term(self, value: object) -> str:
        text = str(value or "").strip()
        if not text:
            return ""
        return " ".join(part.capitalize() for part in text.split())

    def _extract_level_from_progression_label(self, value: str) -> int:
        match = re.search(r"(\d+)", str(value or ""))
        if match is None:
            return 0
        return self._coerce_int(match.group(1), default=0)

    def _normalize_class_feature_progression_label(self, value: str) -> str:
        cleaned = str(value or "").replace(" (choose subclass feature)", "").strip()
        return normalize_lookup(cleaned)

    def _pop_matching_class_feature_entry(
        self,
        candidates: list[SystemsEntryRecord],
        label: str,
    ) -> SystemsEntryRecord | None:
        normalized_label = self._normalize_class_feature_progression_label(label)
        for index, candidate in enumerate(candidates):
            if normalize_lookup(candidate.title) == normalized_label:
                return candidates.pop(index)
        return None

    def _looks_like_ability_block(self, value: dict[str, object]) -> bool:
        return any(key in value for key in ("str", "dex", "con", "int", "wis", "cha"))

    def _strip_outer_paragraph(self, html: str) -> str:
        cleaned = html.strip()
        if cleaned.startswith("<p>") and cleaned.endswith("</p>"):
            return cleaned[3:-4].strip()
        return cleaned

    def _coerce_int(self, value: object, *, default: int = 0) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            return default

    def _extract_monster_hp_average(self, value: object) -> int:
        if isinstance(value, dict):
            return self._coerce_int(value.get("average"), default=0)
        return self._coerce_int(value, default=0)

    def _extract_max_distance(self, value: object) -> int:
        if isinstance(value, (int, float)):
            return int(value)
        if isinstance(value, str):
            distances = [int(match) for match in re.findall(r"\d+", value)]
            return max(distances) if distances else 0
        if isinstance(value, list):
            distances = [self._extract_max_distance(item) for item in value]
            return max(distances) if distances else 0
        if isinstance(value, dict):
            distances = [self._extract_max_distance(item) for item in value.values()]
            return max(distances) if distances else 0
        return 0

    def _format_speed_label(self, value: object) -> str:
        if isinstance(value, (int, float)):
            return f"{int(value)} ft."
        if isinstance(value, str):
            return value.strip()
        if isinstance(value, dict):
            parts: list[str] = []
            for movement_type in ("walk", "burrow", "climb", "fly", "swim"):
                if movement_type not in value:
                    continue
                movement_value = value[movement_type]
                if movement_value is True:
                    rendered_value = "equal to walking speed"
                else:
                    distance = self._extract_max_distance(movement_value)
                    rendered_value = f"{distance} ft." if distance else str(movement_value).strip()
                parts.append(f"{movement_type.title()} {rendered_value}".strip())
            return ", ".join(parts)
        return ""


class _CombatDetailPreparation:
    """Prepared values belong to one admitted detail operation, never a request cache."""

    def __init__(self, service, campaign_slug, page_store):
        self.service = service
        self.systems_service = service
        self.campaign_slug = campaign_slug
        self.page_store = page_store
        self.generation = None
        self.prepared_library = None
        self.raw_pages = None
        self.active = True
        self._identity_objects = ()

    def __getattr__(self, name):
        return getattr(self.service, name)

    def _generation(self):
        if not self.active or not has_request_context():
            return None
        connection = getattr(g, "db_connection", None)
        repository_store = self.service.repository_store
        repository = getattr(repository_store, "_repository", None)
        if connection is None or repository is None:
            return None
        revision = self.service.get_durable_revision()
        if revision is None:
            return None
        # Keep the prior objects alive until their replacements are observed;
        # integer ids alone can be reused after a connection/store is released.
        self._identity_objects = (
            self.service.store, connection, repository_store, repository,
            repository_store.page_store, self.page_store,
        )
        return (
            id(self.service.store), id(connection), connection.total_changes,
            id(repository_store), id(repository), id(repository_store.page_store),
            id(self.page_store), getattr(g, "_systems_service_cache_generation", 0),
            revision,
        )

    def _invalidate(self):
        self.prepared_library = None
        self.raw_pages = None
        _systems_service_cache_clear()

    def _check(self):
        generation = self._generation()
        if generation is None or generation != self.generation:
            if self.generation is not None or self.prepared_library is not None or self.raw_pages is not None:
                self._invalidate()
            self.generation = self._generation()
        return self.generation is not None

    def library(self):
        # Keep each original public repository refresh opportunity. A refresh can
        # seed pages, so check the generation only after resolving the campaign.
        library_slug = self.service.get_campaign_library_slug(self.campaign_slug)
        reusable = self._check()
        library = self.prepared_library
        if reusable and library is not None and library.library_slug == library_slug:
            return library
        if not library_slug:
            return None
        before = self.generation
        library = self.service.ensure_builtin_library_seeded(library_slug)
        self._check()  # Seed repair invalidates any earlier page capture/cache.
        # A commit during the read must not relabel the captured library with
        # the newer generation. The next read will obtain the committed value.
        if before is not None and before == self.generation:
            self.prepared_library = library
        return library

    def sources(self):
        self._check()

        def load():
            library = self.library()
            if library is None:
                return []
            rows = self.service._build_campaign_source_states(self.campaign_slug, library)
            self._check()
            return rows

        return list(_systems_service_cache_get(
            ("campaign-source-states", self.campaign_slug), load,
            systems_service=self.service, campaign_slug=self.campaign_slug,
        ) or [])

    def list_page_records(self, campaign_slug, *, include_body=False):
        if not self.active:
            raise RuntimeError("Combat page preparation has ended")
        if campaign_slug != self.campaign_slug or not include_body:
            return self.page_store.list_page_records(campaign_slug, include_body=include_body)
        reusable = self._check()
        if reusable and self.raw_pages is not None:
            return list(self.raw_pages)
        before = self._generation()
        rows = list(self.page_store.list_page_records(campaign_slug, include_body=True))
        self._check()
        if before is not None and before == self.generation:
            self.raw_pages = list(rows)
        return rows


class CharacterReadSystemsService(SystemsService):
    """Stable read-only view whose inherited helpers stay on Character hot reads."""

    def __init__(self, service: SystemsService) -> None:
        # Deliberately do not call SystemsService.__init__: that would recursively
        # construct another Character view. Both views share the same stores.
        self.store = service.store
        self.repository_store = service.repository_store
        self._character_read_view = self

    def character_read_view(self) -> CharacterReadSystemsService:
        return self

    def _policy_read_cache_namespace(self) -> str:
        return "character-read-systems"

    def bind_campaign_for_request(self, campaign_slug: str, campaign: Any) -> None:
        """Pin one repository/page generation for the current Character request."""
        if not has_request_context():
            return
        campaigns = getattr(g, "_character_read_campaigns", None)
        if not isinstance(campaigns, dict):
            campaigns = {}
            g._character_read_campaigns = campaigns
        campaigns[str(campaign_slug or "").strip()] = campaign

    def _bound_campaign_for_request(self, campaign_slug: str):
        if not has_request_context():
            return None
        campaigns = getattr(g, "_character_read_campaigns", None)
        if not isinstance(campaigns, dict):
            return None
        return campaigns.get(str(campaign_slug or "").strip())

    def _get_campaign(self, campaign_slug: str):
        bound_campaign = self._bound_campaign_for_request(campaign_slug)
        if bound_campaign is not None:
            return bound_campaign
        return super()._get_campaign(campaign_slug)

    def _list_visible_campaign_mechanics_page_records(
        self,
        campaign_slug: str,
    ) -> list[object]:
        campaign = self._get_campaign(campaign_slug)
        page_store = getattr(self.repository_store, "page_store", None)
        if campaign is None or page_store is None:
            return []
        from .committed_publication import active
        if source_active(self):
            return [
                record for record in list_visible_character_page_records(
                    page_store, campaign_slug, campaign, include_body=True,
                )
                if str(getattr(record.page, "section", "") or "").strip() == "Mechanics"
            ]
        records = page_store.list_page_records(
            campaign_slug,
            include_body=True,
        )
        return [
            record
            for record in records
            if (page := getattr(record, "page", None)) is not None
            and campaign.is_page_visible(page)
            and str(getattr(page, "section", "") or "").strip()
            == "Mechanics"
        ]

    def _build_campaign_page_body_html(
        self,
        campaign_slug: str,
        page_ref: str,
    ) -> str:
        campaign = self._get_campaign(campaign_slug)
        page_store = getattr(self.repository_store, "page_store", None)
        if campaign is None or page_store is None:
            return ""
        record = page_store.get_page_record(
            campaign_slug,
            page_ref,
            include_body=True,
        )
        page = getattr(record, "page", None)
        if page is None or not campaign.is_page_visible(page):
            return ""
        return str(render_page_content(campaign, page, page_store) or "").strip()

    def set_enabled_entry_subset_for_request(
        self,
        campaign_slug: str,
        *,
        entry_type: str,
        entries: list[SystemsEntryRecord],
        source_generation: tuple[object, ...] | None = None,
    ) -> None:
        """Install a prefetch with the generation captured before its source read."""
        if not has_request_context():
            return
        subsets = getattr(g, "_character_read_enabled_entry_subsets", None)
        if not isinstance(subsets, dict):
            subsets = {}
            g._character_read_enabled_entry_subsets = subsets
        key = (id(self.store), campaign_slug, str(entry_type or "").strip())
        if (not isinstance(source_generation, tuple) or len(source_generation) != 2
                or not source_generation[0] or not isinstance(source_generation[1], tuple)):
            # A receipt taken only now could mislabel records loaded before a
            # concurrent commit. Unknown provenance uses the authoritative path.
            subsets.pop(key, None)
            return
        detached = deepcopy(tuple(entries or ()))
        fingerprint = sha256(json.dumps(
            [asdict(entry) for entry in detached], sort_keys=True, separators=(",", ":"), default=str,
        ).encode("utf-8")).hexdigest()
        subsets[key] = (fingerprint, detached, source_generation)

    def _expire_entry_subsets_for_revision(self, revision: str | None) -> None:
        if not has_request_context():
            return
        subsets = getattr(g, "_character_read_enabled_entry_subsets", None)
        if not isinstance(subsets, dict):
            return
        for key, (_, _, generation) in tuple(subsets.items()):
            store_id, campaign_slug, _ = key
            if store_id == id(self.store) and (
                revision is None or generation[0] != revision
                or generation[1] != self.get_cache_context(campaign_slug, entry_types=())
            ):
                subsets.pop(key, None)

    def get_durable_revision(self) -> str | None:
        revision = super().get_durable_revision()
        self._expire_entry_subsets_for_revision(revision)
        return revision

    def _enabled_entry_subset_for_request(
        self,
        campaign_slug: str,
        entry_type: str | None,
    ) -> tuple[SystemsEntryRecord, ...] | None:
        if not has_request_context() or not str(entry_type or "").strip():
            return None
        subsets = getattr(g, "_character_read_enabled_entry_subsets", None)
        if not isinstance(subsets, dict):
            return None
        key = (id(self.store), campaign_slug, str(entry_type or "").strip())
        if key not in subsets:
            return None
        # Direct service callers also cross a fresh revision barrier. Builder
        # cache barriers normally expire stale receipts before key capture.
        self.get_durable_revision()
        subset = subsets.get(key)
        return deepcopy(subset[1]) if subset is not None else None

    def get_cache_context(self, campaign_slug: str, *, entry_types: tuple[str, ...] | None = None) -> tuple[object, ...]:
        context = super().get_cache_context(campaign_slug, entry_types=entry_types)
        subsets = getattr(g, "_character_read_enabled_entry_subsets", None) if has_request_context() else None
        identities = tuple(sorted(
            (entry_type, value[0], value[2])
            for (store_id, slug, entry_type), value in (subsets or {}).items()
            if store_id == id(self.store) and slug == campaign_slug
            and (entry_types is None or entry_type in entry_types)
        ))
        # Empty and absent subsets differ. Enclosing consumers bind the types
        # they actually enumerate; policy and exact-identity lookups use none.
        return (*context, identities)

    def get_campaign_library(self, campaign_slug: str) -> SystemsLibraryRecord | None:
        return self.get_campaign_library_for_character_read(campaign_slug)

    def list_campaign_source_states(self, campaign_slug: str) -> list[CampaignSourceState]:
        return self.list_campaign_source_states_for_character_read(campaign_slug)

    def get_builder_static_revision(
        self,
        campaign_slug: str,
        *,
        entry_types: tuple[str, ...],
    ) -> tuple[object, ...] | None:
        revision = self.get_builder_static_revision_for_character_read(
            campaign_slug,
            entry_types=entry_types,
        )
        self._expire_entry_subsets_for_revision(revision[-1] if revision is not None else None)
        return revision

    def list_enabled_entries_for_campaign(
        self,
        campaign_slug: str,
        *,
        entry_type: str | None = None,
        query: str = "",
        limit: int | None = None,
    ) -> list[SystemsEntryRecord]:
        subset = self._enabled_entry_subset_for_request(campaign_slug, entry_type)
        if subset is not None and not str(query or "").strip() and limit is None:
            return list(subset)
        return self.list_enabled_entries_for_character_read(
            campaign_slug,
            entry_type=entry_type,
            query=query,
            limit=limit,
        )

    def get_campaign_source_state(
        self,
        campaign_slug: str,
        source_id: str,
    ) -> CampaignSourceState | None:
        return self.get_campaign_source_state_for_character_read(campaign_slug, source_id)

    def is_entry_enabled_for_campaign(
        self,
        campaign_slug: str,
        entry: SystemsEntryRecord,
    ) -> bool:
        return self.is_entry_enabled_for_character_read(campaign_slug, entry)

    def get_entry_by_slug_for_campaign(
        self,
        campaign_slug: str,
        entry_slug: str,
    ) -> SystemsEntryRecord | None:
        return self.get_entry_by_slug_for_character_read(campaign_slug, entry_slug)

    def get_entry_for_campaign(
        self,
        campaign_slug: str,
        entry_key: str,
    ) -> SystemsEntryRecord | None:
        return self.get_entry_for_character_read(campaign_slug, entry_key)

    def search_entries_for_campaign(
        self,
        campaign_slug: str,
        *,
        query: str,
        include_source_ids: list[str] | None = None,
        entry_type: str | None = None,
        limit: int = 100,
        visible_to: tuple[str, ...] | None = None,
    ) -> list[SystemsEntryRecord]:
        return self.search_entries_for_character_read(
            campaign_slug,
            query=query,
            include_source_ids=include_source_ids,
            entry_type=entry_type,
            limit=limit,
            visible_to=visible_to,
        )


class PhaseCharacterReadSystemsService(CharacterReadSystemsService):
    """Detached source snapshot; none of the HTTP g hooks participate."""

    def __init__(self, service, phase):
        self.source_read_phase = phase
        self._ordinary_feature_source = ((type(service) is SystemsService or type(service) is CharacterReadSystemsService)
            and all(getattr(type(service), name) is expected[type(service)]
                    for name, expected in _FEATURE_PROVIDER_METHODS.items())
            and not any(name in object.__getattribute__(service, "__dict__")
                        for name in _FEATURE_PROVIDER_METHODS))
        self._ordinary_current_input_source = (
            (type(service) is SystemsService or type(service) is CharacterReadSystemsService)
            and all(getattr(type(service), name) is expected[type(service)]
                    for name, expected in _CURRENT_INPUT_PROVIDER_METHODS.items())
            and not any(name in object.__getattribute__(service, "__dict__")
                        for name in _CURRENT_INPUT_PROVIDER_METHODS))
        self.store = phase.store
        from .character_source_reads import PhaseRepositoryStore
        self.repository_store = PhaseRepositoryStore(phase)
        self._character_read_view = self
        self._phase_subsets = {}
        self._feature_read_model = None

    def _supports_current_inputs(self):
        """Finite stock read-provider boundary; unknown callbacks keep legacy."""
        from .systems_store import ordinary_current_input_store
        source = self.source_read_phase._service
        return (PhaseCharacterReadSystemsService is _CURRENT_INPUT_PHASE_CLASS
            and type(self) is _CURRENT_INPUT_PHASE_CLASS
            and self._ordinary_feature_source and self._ordinary_current_input_source
            and (type(source) is SystemsService or type(source) is CharacterReadSystemsService)
            and all(getattr(type(source), name) is expected[type(source)]
                    for recipe in (_FEATURE_PROVIDER_METHODS, _CURRENT_INPUT_PROVIDER_METHODS)
                    for name, expected in recipe.items())
            and not any(name in vars(source)
                        for recipe in (_FEATURE_PROVIDER_METHODS, _CURRENT_INPUT_PROVIDER_METHODS)
                        for name in recipe)
            and not any(name in vars(self) for name, _original in _CURRENT_INPUT_PHASE_METHODS)
            and all(getattr(type(self), name) is original for name, original in _CURRENT_INPUT_PHASE_METHODS)
            and ordinary_systems_catalog_selection()
            and ordinary_current_input_store(self.store))

    def _feature_engine(self, campaign_slug):
        from .systems_feature_read_model import PhaseFeatureReadModel
        self._check_campaign(campaign_slug)
        if (not self._ordinary_feature_source or not self.store._supports_feature_facts()
                or not ordinary_systems_catalog_selection()):
            return None  # Decline before any native producer has entered.
        if self._feature_read_model is None:
            self._feature_read_model = PhaseFeatureReadModel(self)
        return self._feature_read_model

    def _read_catalog_observation(self, campaign_slug, kind):
        """Complete policy-selected row observations for a private read input."""
        self._check_campaign(campaign_slug)
        if kind not in {"item", "spell"} or not self.store._supports_feature_facts():
            raise ValueError("Unsupported private read catalog.")
        if not ordinary_systems_catalog_selection():
            from .character_source_reads import SourceReadConflict
            raise SourceReadConflict("Systems catalog selection changed after source dispatch.")
        library = self.get_campaign_library(campaign_slug)
        if library is None:
            return ("sequence", list, ()), True
        source_ids = enabled_source_ids(self.list_campaign_source_states(campaign_slug))
        if not source_ids:
            return ("sequence", list, ()), True
        return self.store._feature_catalog_facts(campaign_slug, library.library_slug,
            source_ids, entry_type=kind, query="", limit=None)

    def build_class_feature_progression_for_class_entry(self, campaign_slug, entry, *, include_embedded_cards=True):
        engine = self._feature_engine(campaign_slug)
        if engine is None:
            return super().build_class_feature_progression_for_class_entry(campaign_slug, entry,
                include_embedded_cards=include_embedded_cards)
        return engine.result_for("build_class_feature_progression_for_class_entry",
            campaign_slug, entry, include_embedded_cards=include_embedded_cards)

    def build_subclass_feature_progression_for_subclass_entry(self, campaign_slug, entry, *, include_embedded_cards=True):
        engine = self._feature_engine(campaign_slug)
        if engine is None:
            return super().build_subclass_feature_progression_for_subclass_entry(campaign_slug, entry,
                include_embedded_cards=include_embedded_cards)
        return engine.result_for("build_subclass_feature_progression_for_subclass_entry",
            campaign_slug, entry, include_embedded_cards=include_embedded_cards)

    def collect_attained_deterministic_feature_entries(self, campaign_slug, entry, *, attained_level,
                                                       selected_feature_branches=None):
        engine = self._feature_engine(campaign_slug)
        if engine is None:
            return super().collect_attained_deterministic_feature_entries(campaign_slug, entry,
                attained_level=attained_level, selected_feature_branches=selected_feature_branches)
        return engine.result_for("collect_attained_deterministic_feature_entries",
            campaign_slug, entry, attained_level=attained_level,
            selected_feature_branches=selected_feature_branches)

    def has_unique_class_progression_member(self, campaign_slug, owner, member, *, level):
        engine = self._feature_engine(campaign_slug)
        if engine is None:
            return super().has_unique_class_progression_member(campaign_slug, owner, member, level=level)
        return engine.result_for("has_unique_class_progression_member", campaign_slug, owner, member, level=level)

    def _check_campaign(self, campaign_slug):
        self.source_read_phase.require_open()
        if campaign_slug != self.source_read_phase.owner.campaign_slug:
            from .character_source_reads import SourceReadConflict
            raise SourceReadConflict("Cross-campaign source view.")

    def campaign_exists_for_read(self, campaign_slug):
        """Presence in this open snapshot needs settings, not a page/link graph."""
        self._check_campaign(campaign_slug)
        _, settings = self.source_read_phase.fact("config")
        if type(settings) is not dict or settings.get("slug") != campaign_slug:
            from .character_source_reads import SourceReadConflict
            raise SourceReadConflict("Captured campaign settings do not prove this campaign.")
        return True

    def _combat_detail_preparation(self, campaign_slug):
        self._check_campaign(campaign_slug)
        return None

    def _campaign_policy_inputs(self, campaign_slug):
        self._check_campaign(campaign_slug)
        from .campaign_rules_settings import policy
        prepared_policy = policy(campaign_slug)
        if prepared_policy is not None:
            return prepared_policy
        def load():
            source, settings = self.source_read_phase.fact("config")
            return (normalize_system_code(settings.get("system", "")),
                    default_systems_library_slug(settings.get("systems_library", "")),
                    list(settings.get("systems_sources") or []), source)
        return self.source_read_phase.resolve("normalized-campaign-policy", campaign_slug, load)

    def bind_campaign_for_request(self, campaign_slug, campaign):
        self._check_campaign(campaign_slug)
        captured = self.source_read_phase.campaign()
        if any(getattr(campaign, key) != getattr(captured, key) for key in (
                "slug", "system", "systems_library_slug", "systems_source_defaults", "current_session")):
            from .character_source_reads import SourceReadConflict
            raise SourceReadConflict("Supplied campaign differs from captured settings.")

    def _bound_campaign_for_request(self, campaign_slug):
        return self._get_campaign(campaign_slug)

    def _get_campaign(self, campaign_slug):
        self._check_campaign(campaign_slug)
        return self.source_read_phase.campaign()

    def get_durable_revision(self):
        self.source_read_phase.require_open()
        return self.store.get_durable_revision()

    def _expire_entry_subsets_for_revision(self, revision):
        self.source_read_phase.require_open()
        if revision != self.get_durable_revision():
            self._phase_subsets.clear()

    def _enabled_entry_subset_for_request(self, campaign_slug, entry_type):
        self._check_campaign(campaign_slug)
        from .character_source_reads import thaw
        value = self._phase_subsets.get(str(entry_type or "").strip())
        return thaw(value[1]) if value is not None else None

    def set_enabled_entry_subset_for_request(self, campaign_slug, *, entry_type, entries,
                                            source_generation=None):
        self._check_campaign(campaign_slug)
        from .character_source_reads import freeze
        kind = str(entry_type or "").strip()
        expected_generation = (self.get_durable_revision(), self.get_cache_context(campaign_slug, entry_types=()))
        if source_generation != expected_generation:
            self._phase_subsets.pop(kind, None)
            return
        # Admit only a full authoritative same-phase list, never an HTTP receipt.
        actual = self.list_enabled_entries_for_character_read(campaign_slug, entry_type=kind)
        if freeze(list(entries or [])) != freeze(actual):
            self._phase_subsets.pop(kind, None)
            return
        detached = tuple(actual)
        fingerprint = sha256(json.dumps([asdict(entry) for entry in detached],
            sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")).hexdigest()
        self._phase_subsets[kind] = (fingerprint, freeze(detached), source_generation)

    def get_cache_context(self, campaign_slug, *, entry_types=None):
        self._check_campaign(campaign_slug)
        # Base policy/revision facts cannot change inside this read-only phase.
        # Selected-entry subsets remain a separate dynamic suffix below.
        context = self.source_read_phase.resolve("campaign-policy-context", campaign_slug,
            lambda: SystemsService.get_cache_context(self, campaign_slug, entry_types=()))
        identities = tuple(sorted((kind, value[0], value[2])
            for kind, value in self._phase_subsets.items()
            if entry_types is None or kind in entry_types))
        return (*context, identities)

    def _build_builder_static_revision(self, campaign_slug, *, library, entry_types,
                                       revision=None):
        result = super()._build_builder_static_revision(
            campaign_slug, library=library, entry_types=entry_types, revision=revision)
        phase = self.source_read_phase
        from .character_state_normalization import native_normalization_phase
        if (result is None or (phase.purpose not in {"selected-character-read", "ordinary-state-action"}
                              and not native_normalization_phase(phase))
                or (phase.owner._reserved and not getattr(phase.owner, "_state_action", False))
                or type(phase._service) is not SystemsService):
            return result
        # Plain Quick readers never included the CharacterRead subset suffix
        # in authority revision identity. Preserve that originating shape while
        # get_cache_context and the private memo retain complete phase subsets.
        context = phase.resolve("campaign-policy-context", campaign_slug,
            lambda: SystemsService.get_cache_context(self, campaign_slug, entry_types=()))
        return result[0], result[1], context, result[3]

    def ensure_builtin_library_seeded(self, library_slug):
        library = self.store.get_library(library_slug)
        if library is None:
            self.source_read_phase.owner._failed = True
            from .character_source_reads import SourceReadConflict
            raise SourceReadConflict("No Systems bootstrap is allowed in a source phase.")
        return library

    def _list_visible_campaign_mechanics_page_records(self, campaign_slug):
        self._check_campaign(campaign_slug)
        return self.source_read_phase.page_records(include_body=True, sections={"Mechanics"})

    def _build_campaign_page_body_html(self, campaign_slug, page_ref):
        self._check_campaign(campaign_slug)
        phase = self.source_read_phase
        campaign = phase.campaign()
        record = phase.page_store().get_page_record(campaign_slug, page_ref, include_body=True)
        if record is None or not campaign.is_page_visible(record.page):
            return ""
        return str(render_page_content(campaign, record.page, phase.page_store()) or "").strip()


_COMBAT_SYSTEMS_CONTEXT_PROVIDERS = tuple((name, vars(SystemsService)[name]) for name in (
    "_campaign_policy_inputs", "get_cache_context", "get_durable_revision",
    "_normalize_or_default_visibility",
))
_COMBAT_SYSTEMS_STORE_REVISION = SystemsStore.get_durable_revision


def _level_up_policy_modules():
    from . import campaign_rules_settings, committed_publication, committed_source_store, migrations

    return campaign_rules_settings, committed_publication, committed_source_store, migrations


_LEVEL_UP_POLICY_MODULES = _level_up_policy_modules()
_LEVEL_UP_POLICY_PROVIDERS = tuple(
    tuple((name, _capture_function_recipe(vars(module)[name])) for name in names)
    for module, names in zip(_LEVEL_UP_POLICY_MODULES, (
        ("policy",),
        ("active", "_activation_schema_matches", "config", "get_db", "current",
         "_read_validated_config", "_validated_config_parts", "_decode_config_mapping"),
        ("_validate_config_payload", "_decode_mapping"),
        ("_migration_ledger_exists", "_read_and_validate_ledger"),
    ), strict=True)
)
_LEVEL_UP_SOURCE_ACTIVE = _capture_function_recipe(source_active)
_LEVEL_UP_GET_DB_RECIPE = _capture_function_recipe(get_db)
_LEVEL_UP_STORE_REVISION = _capture_function_recipe(_COMBAT_SYSTEMS_STORE_REVISION)
_LEVEL_UP_CONTEXT_PROVIDERS = tuple((name, _capture_function_recipe(provider))
                                    for name, provider in _COMBAT_SYSTEMS_CONTEXT_PROVIDERS)
_LEVEL_UP_PROVIDER_RECIPES = _group_function_recipes((
    (globals(), "source_active", _LEVEL_UP_SOURCE_ACTIVE),
    (vars(SystemsStore), "get_durable_revision", _LEVEL_UP_STORE_REVISION),
    *((vars(SystemsService), name, recipe) for name, recipe in _LEVEL_UP_CONTEXT_PROVIDERS),
    *((vars(module), name, recipe)
      for module, providers in zip(_LEVEL_UP_POLICY_MODULES, _LEVEL_UP_POLICY_PROVIDERS, strict=True)
      for name, recipe in providers),
))
_LEVEL_UP_LEDGER_INSPECTOR = _LEVEL_UP_POLICY_MODULES[-1].inspect_migration_ledger
_LEVEL_UP_LEDGER_CODE = _LEVEL_UP_LEDGER_INSPECTOR.__code__
_LEVEL_UP_LEDGER_SCHEMA = _LEVEL_UP_POLICY_MODULES[-1].CURRENT_SCHEMA_SQL
_LEVEL_UP_LEDGER_REGISTRY = _LEVEL_UP_POLICY_MODULES[-1].MIGRATIONS


_LEVEL_UP_SYSTEMS_SERVICE = SystemsService
_LEVEL_UP_SYSTEMS_STORE = SystemsStore
_LEVEL_UP_ABSENT = object()
# Whole class layout is checked when enrolling the native service. During a
# phase, recheck the lookup paths and the exact providers the memo can bypass.
_LEVEL_UP_DISPATCH = tuple(
    (kind, kind.__mro__, tuple((name, vars(kind).get(name, _LEVEL_UP_ABSENT)) for name in names))
    for kind, names in (
        (SystemsService, ("__dict__", "__getattribute__", "__getattr__", "source_read_phase", "store")),
        (FeatureSemantics, ("__dict__", "__getattribute__", "__getattr__", "source_read_phase", "store")),
        (SystemsStore, ("__dict__", "__getattribute__", "__getattr__")),
    )
)


def _stock_level_up_systems_providers(service, store):
    if (type(service) is not _LEVEL_UP_SYSTEMS_SERVICE or SystemsService is not _LEVEL_UP_SYSTEMS_SERVICE
            or type(store) is not _LEVEL_UP_SYSTEMS_STORE or SystemsStore is not _LEVEL_UP_SYSTEMS_STORE
            or any(kind.__mro__ is not bases or any(vars(kind).get(name, _LEVEL_UP_ABSENT) is not provider
                                                  for name, provider in entries)
                   for kind, bases, entries in _LEVEL_UP_DISPATCH)):
        return False
    values = vars(service)
    return (values.get("store") is store and "source_read_phase" not in values and not vars(store)
            and all(current is stock for current, stock in
                    zip(_level_up_policy_modules(), _LEVEL_UP_POLICY_MODULES, strict=True))
            and _stock_level_up_ledger_inspector()
            and all(name not in values for name, _ in _LEVEL_UP_CONTEXT_PROVIDERS)
            and _function_recipe_group_matches(_LEVEL_UP_PROVIDER_RECIPES))


def _stock_level_up_ledger_inspector():
    migrations = _LEVEL_UP_POLICY_MODULES[-1]
    inspector = migrations.inspect_migration_ledger
    if (inspector is not _LEVEL_UP_LEDGER_INSPECTOR or inspector.__code__ is not _LEVEL_UP_LEDGER_CODE
            or inspector.__defaults__ is not None):
        return False
    defaults = inspector.__kwdefaults__
    return (type(defaults) is dict and len(defaults) == 2
            and defaults.get("schema_sql") is migrations.CURRENT_SCHEMA_SQL is _LEVEL_UP_LEDGER_SCHEMA
            and defaults.get("registry") is migrations.MIGRATIONS is _LEVEL_UP_LEDGER_REGISTRY)


_COMBAT_SYSTEMS_ENTRY_PROVIDERS = (*_COMBAT_SYSTEMS_CONTEXT_PROVIDERS, *((name, vars(SystemsService)[name])
    for name in ("get_campaign_library", "get_campaign_library_slug", "ensure_builtin_library_seeded",
                 "_load_entry_for_campaign", "_load_entry_by_slug_for_campaign",
                 "is_entry_enabled_for_campaign", "_campaign_source_state_map", "_campaign_entry_override_map",
                 "list_campaign_source_states", "get_entry_for_campaign", "get_entry_by_slug_for_campaign")))
_COMBAT_SYSTEMS_STORE_ENTRIES = tuple((name, vars(SystemsStore)[name]) for name in (
    "get_durable_revision", "get_entry", "get_entry_by_slug", "_map_entry", "get_library",
))

_LEVEL_UP_READBACK_ENTRY_RECIPES = _group_function_recipes((
    *((vars(owner), name, _capture_function_recipe(provider, allow_empty_tuple=True))
      for owner, providers in ((SystemsService, _COMBAT_SYSTEMS_ENTRY_PROVIDERS),
                               (SystemsStore, _COMBAT_SYSTEMS_STORE_ENTRIES))
      for name, provider in providers),
    *((globals(), name, _capture_function_recipe(globals()[name], allow_empty_tuple=True))
      for name in ("_systems_combat_entry", "_systems_service_cache_get", "enabled_source_ids",
                   "feature_entries_by_identity")),
))


def ordinary_level_up_readback_service(service):
    """Admit the same stock Systems policy and entry readers for one shared check."""
    return (ordinary_reconstruction_systems_service(service)
            and _stock_level_up_systems_providers(service, service.store)
            and _function_recipe_group_matches(_LEVEL_UP_READBACK_ENTRY_RECIPES)
            and _function_binding_groups_match(_LEVEL_UP_READBACK_METHOD_BINDINGS)
            and all(method.__code__ is code and method.__defaults__ is defaults
                    and method.__kwdefaults__ is keywords
                    and (keywords is None or (len(keywords) == len(values)
                        and all(name in keywords and keywords[name] is value for name, value in values)))
                    for method, code, defaults, keywords, values in _LEVEL_UP_READBACK_METHODS))


# Positive ordinary-provider boundary; custom dispatch remains on the legacy
# phase facade before any private catalog producer is entered.
_FEATURE_PROVIDER_METHODS = {name: {
    kind: getattr(kind, name) for kind in (SystemsService, CharacterReadSystemsService)
} for name in (
    "__getattribute__", "list_enabled_entries_for_campaign", "list_enabled_entries_for_character_read",
    "_list_enabled_entries_for_campaign_library", "get_campaign_library",
    "get_campaign_library_for_character_read", "list_campaign_source_states",
    "list_campaign_source_states_for_character_read",
    "_class_feature_entries_by_class_identity", "_subclass_feature_entries_by_class_and_source",
    "has_unique_class_progression_member",
)}


_CURRENT_INPUT_PROVIDER_METHODS = {name: {
    kind: getattr(kind, name) for kind in (SystemsService, CharacterReadSystemsService)
} for name in (
    "get_entry_for_campaign", "get_enabled_entry_by_raw_key_for_campaign",
    "get_entry_for_character_read", "get_entry_by_slug_for_campaign",
    "get_entry_by_slug_for_character_read", "is_entry_enabled_for_campaign", "is_entry_enabled_for_character_read",
    "build_class_feature_progression_for_class_entry",
    "_campaign_source_state_map_for_character_read", "_campaign_entry_override_map",
)}
_CURRENT_INPUT_PHASE_CLASS = PhaseCharacterReadSystemsService
_CURRENT_INPUT_PHASE_METHODS = tuple((name, getattr(PhaseCharacterReadSystemsService, name))
    for name in dict.fromkeys((*_FEATURE_PROVIDER_METHODS, *_CURRENT_INPUT_PROVIDER_METHODS,
        "__getattribute__", "_supports_current_inputs", "get_entry_for_campaign",
        "get_entry_for_character_read", "get_entry_by_slug_for_campaign", "get_entry_by_slug_for_character_read",
        "is_entry_enabled_for_campaign", "is_entry_enabled_for_character_read",
        "build_class_feature_progression_for_class_entry")))
_CURRENT_INPUT_PHASE_SUPPORT = PhaseCharacterReadSystemsService._supports_current_inputs


def ordinary_current_input_service(service):
    """Identity-only predispatch check; never probe an overridden callback."""
    if (type(service) is not _CURRENT_INPUT_PHASE_CLASS
            or PhaseCharacterReadSystemsService is not _CURRENT_INPUT_PHASE_CLASS
            or any(getattr(_CURRENT_INPUT_PHASE_CLASS, name) is not original
                   for name, original in _CURRENT_INPUT_PHASE_METHODS)
            or any(name in object.__getattribute__(service, "__dict__")
                   for name, _original in _CURRENT_INPUT_PHASE_METHODS)):
        return False
    return _CURRENT_INPUT_PHASE_SUPPORT(service)


# Selected read adoption replaces these exact ordinary provider dispatches.
_SELECTED_READ_ABSENT = object()


def _selected_read_declaration(kind, name):
    # Raw lookup over these fixed stock classes: never bind a custom descriptor.
    for base in type.__getattribute__(kind, "__mro__"):
        declaration = type.__getattribute__(base, "__dict__")
        if name in declaration:
            return declaration[name]
    return _SELECTED_READ_ABSENT


_SELECTED_READ_NAMES = tuple(dict.fromkeys((*_FEATURE_PROVIDER_METHODS, "__dict__",
    *_CURRENT_INPUT_PROVIDER_METHODS, "character_read_view", "get_cache_context",
    "get_durable_revision", "get_campaign_library_slug", "_campaign_policy_inputs",
    "ensure_builtin_library_seeded", "get_builder_static_revision",
    "get_builder_static_revision_for_character_read", "_build_builder_static_revision", "_get_campaign",
    "_list_visible_campaign_mechanics_page_records", "_build_campaign_page_body_html",
    "_enabled_entry_subset_for_request", "_expire_entry_subsets_for_revision",
    "set_enabled_entry_subset_for_request", "search_entries_for_campaign",
    "search_entries_for_character_read")))
_SELECTED_READ_PROVIDERS = {kind: tuple((name, _selected_read_declaration(kind, name))
    for name in _SELECTED_READ_NAMES
    if _selected_read_declaration(kind, name) is not _SELECTED_READ_ABSENT)
    for kind in (SystemsService, CharacterReadSystemsService)}
_SELECTED_READ_PHASE = tuple((name, _selected_read_declaration(PhaseCharacterReadSystemsService, name))
    for name in _SELECTED_READ_NAMES
    if _selected_read_declaration(PhaseCharacterReadSystemsService, name) is not _SELECTED_READ_ABSENT)
_SELECTED_READ_TYPES = (SystemsService, CharacterReadSystemsService)
_AUTHORING_CAMPAIGN_PROVIDER = _capture_function_recipe(RepositoryStore.get_character_browser_campaign)
_COMBAT_DETAIL_PROVIDER = SystemsService.combat_detail_read
_COMBAT_DETAIL_WRAPPER_CODE = _COMBAT_DETAIL_PROVIDER.__code__
_COMBAT_DETAIL_BODY = _COMBAT_DETAIL_PROVIDER.__wrapped__
_COMBAT_DETAIL_BODY_RECIPE = _capture_function_recipe(_COMBAT_DETAIL_BODY)
_COMBAT_DETAIL_LOOKUP_RECIPE = _capture_function_recipe(SystemsService._combat_detail_preparation)


def ordinary_selected_character_service(service):
    """No custom callback is invoked to determine selected-read eligibility."""
    kind = type(service)
    if not any(kind is original for original in _SELECTED_READ_TYPES):
        return False
    recipe = _SELECTED_READ_PROVIDERS[kind]
    return (recipe is not None
        and all(_selected_read_declaration(kind, name) is original for name, original in recipe)
        and all(_selected_read_declaration(kind, name) is _SELECTED_READ_ABSENT
                for name in ("store", "repository_store", "__getattr__"))
        and type(vars(service)) is dict and all(type(name) is str for name in vars(service))
        and not any(name in vars(service) for name, _original in recipe))


def ordinary_combat_detail_service(service):
    """Check the ordinary provider before replacing its legacy read context."""
    return (type(service) is _SELECTED_READ_TYPES[0]
        and ordinary_selected_character_service(service)
        and "combat_detail_read" not in vars(service)
        and "_combat_detail_preparation" not in vars(service)
        and _selected_read_declaration(type(service), "combat_detail_read") is _COMBAT_DETAIL_PROVIDER
        and _COMBAT_DETAIL_PROVIDER.__code__ is _COMBAT_DETAIL_WRAPPER_CODE
        and _COMBAT_DETAIL_PROVIDER.__closure__[0].cell_contents is _COMBAT_DETAIL_BODY
        and _function_recipe_matches(_COMBAT_DETAIL_BODY_RECIPE, _COMBAT_DETAIL_BODY)
        and _function_recipe_matches(_COMBAT_DETAIL_LOOKUP_RECIPE,
            _selected_read_declaration(type(service), "_combat_detail_preparation")))


def ordinary_selected_character_phase(service):
    return (type(service) is _CURRENT_INPUT_PHASE_CLASS
        and all(_selected_read_declaration(type(service), name) is original
                for name, original in _SELECTED_READ_PHASE)
        and not any(name in vars(service) for name, _original in _SELECTED_READ_PHASE)
        and ordinary_current_input_service(service)
        and ordinary_selected_character_service(service.source_read_phase._service))


# Reconstruction folds an unchanged authority build only with the ordinary
# Systems dispatch. Its calls traverse service methods, inherited feature
# semantics and backing-store lookups, including policy/cache identity reads.
_RECONSTRUCTION_SYSTEMS_CLASSES = (SystemsService, FeatureSemantics, SystemsStore)
_RECONSTRUCTION_SYSTEMS_DECLARATIONS = tuple(
    (kind, kind.__mro__, tuple(vars(kind).items()))
    for kind in _RECONSTRUCTION_SYSTEMS_CLASSES
)


def _capture_level_up_readback_methods():
    recipes = []
    for _kind, _bases, declarations in _RECONSTRUCTION_SYSTEMS_DECLARATIONS:
        for _name, provider in declarations:
            method = provider.__func__ if type(provider) in (classmethod, staticmethod) else provider
            if type(method) is FunctionType:
                recipes.append((method, method.__code__, method.__defaults__, method.__kwdefaults__,
                                tuple((method.__kwdefaults__ or {}).items())))
    return tuple(recipes)


_LEVEL_UP_READBACK_METHODS = _capture_level_up_readback_methods()
_LEVEL_UP_READBACK_METHOD_BINDINGS = _group_function_bindings(
    _capture_function_bindings(method) for method, *_ in _LEVEL_UP_READBACK_METHODS
)


def ordinary_reconstruction_systems_service(service):
    """Conservatively detect stock dispatch without resolving provider hooks."""
    service_type, feature_type, store_type = _RECONSTRUCTION_SYSTEMS_CLASSES
    if (type(service) is not service_type or SystemsService is not service_type
            or FeatureSemantics is not feature_type or SystemsStore is not store_type):
        return False
    for kind, bases, declarations in _RECONSTRUCTION_SYSTEMS_DECLARATIONS:
        current = vars(kind)
        if (kind.__mro__ is not bases or len(current) != len(declarations)
                or any(name not in current or current[name] is not original
                       for name, original in declarations)):
            return False
    data = vars(service)
    if (type(data) is not dict or any(type(name) is not str for name in data)
            or data.keys() != {"store", "repository_store", "_character_read_view", "_combat_detail_scope"}):
        return False
    store, scope = data["store"], data["_combat_detail_scope"]
    if (type(store) is not store_type or type(scope) is not ContextVar
            or type(data["repository_store"]) is not RepositoryStore
            or type(data["_character_read_view"]) is not CharacterReadSystemsService):
        return False
    store_data = vars(store)
    if type(store_data) is not dict or store_data:
        return False
    try:
        return scope.get() is None
    except LookupError:
        return False
