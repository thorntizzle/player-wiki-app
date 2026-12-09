from __future__ import annotations

from collections import OrderedDict
from copy import deepcopy
from dataclasses import dataclass
from html import escape
import json
import re
from types import MappingProxyType
from typing import Any

import markdown
from flask import g, has_app_context, has_request_context, request

from ._native_read_policy import _capture_function_recipe, _function_recipe_matches

from .character_adjustments import effective_recoverable_max_hp
from .character_builder import (
    SKILL_ABILITY_KEYS,
    DAMAGE_TYPE_LABELS,
    FULL_DND_DERIVATION_COMPONENTS,
    WEAPON_PROPERTY_LABELS,
    _format_weight_value,
    _load_phb_armor_profiles,
    _load_phb_weapon_profiles,
    _spell_access_badge_label,
)
from .character_builder_foundation import (
    _load_phb_class_progression,
    _spellcasting_mode_for_class,
    _spellcasting_mode_from_progression,
)
from . import character_numeric_presentation as _numeric_presentation
from .character_feature_values import is_current_family_member
from .character_feature_capacities import assignment_kind
from .character_mechanics_projection import (
    FULL_CHARACTER_MECHANICS_CATALOGS,
    FULL_CHARACTER_MECHANICS_COMPONENTS,
    build_armorer_combat_availability,
    build_character_header_definition,
    build_character_inventory_item_ref,
    build_character_mechanics_projection,
    build_dnd_roster_projection,
    coerce_xianxia_active_state_record,
    normalize_feature_name,
    normalize_page_ref_slug,
    ordinary_character_mechanics_projection,
    prepare_dnd_roster_projection,
    present_arcane_armor_state,
    present_xianxia_rule_references,
    project_spell_action_state,
    resolve_projected_item_metadata,
)
from .character_models import CharacterDefinition, CharacterRecord
from .character_page_companion import blocks_page_companion_heuristics
from .character_hit_dice import hit_dice_summary_from_state
from .character_profile import (
    profile_class_level_text,
    profile_class_row_by_id,
    profile_primary_class_ref,
    profile_primary_subclass_name,
    profile_primary_subclass_ref,
)
from .character_spell_grants import GrantContractError, _exact_entry as _exact_spellcasting_entry
from .character_spell_slots import normalize_spell_slot_lane_id, spell_slot_lanes_from_spellcasting
from .models import Campaign, WikiLinkIndex
from .repository import build_alias_index, normalize_campaign_markdown_hrefs, normalize_lookup, wiki_markdown_renderer
from .rich_text import sanitize_rich_html
from .system_policy import is_dnd_5e_system, is_xianxia_system
from .xianxia_systems_seed import (
    XIANXIA_HOMEBREW_SOURCE_ID,
    XIANXIA_MARTIAL_ART_RANK_KEYS,
)
from .xianxia_character_model import (
    _REALM_LABELS,
    XIANXIA_ATTRIBUTE_KEYS,
    XIANXIA_ATTRIBUTE_LABELS,
    XIANXIA_DAO_IMMOLATING_INSIGHT_COST,
    XIANXIA_ENERGY_KEYS,
    XIANXIA_CURRENCY_DESCRIPTIONS,
    XIANXIA_CURRENCY_KEYS,
    XIANXIA_CURRENCY_LABELS,
    XIANXIA_EFFORT_KEYS,
    XIANXIA_EFFORT_LABELS,
    XIANXIA_ITEM_TYPES,
)

ABILITY_ORDER = (
    ("str", "strength", "Strength"),
    ("dex", "dexterity", "Dexterity"),
    ("con", "constitution", "Constitution"),
    ("int", "intelligence", "Intelligence"),
    ("wis", "wisdom", "Wisdom"),
    ("cha", "charisma", "Charisma"),
)
_CAMPAIGN_MARKDOWN_REQUEST_CACHE_MAX_ENTRIES = 64
_CAMPAIGN_MARKDOWN_RENDERER_REQUEST_CACHE_MAX_ENTRIES = 8
_CAMPAIGN_MARKDOWN_EXTENSIONS = ("fenced_code", "tables", "sane_lists")
PROFICIENCY_TITLES = (
    ("armor", "Armor"),
    ("weapons", "Weapons"),
    ("tools", "Tools"),
    ("languages", "Languages"),
)
FEATURE_GROUP_TITLES = {
    "class_feature": "Class Features",
    "species_trait": "Species Traits",
    "feat": "Feats",
    "background_feature": "Background Features",
    "custom_feature": "Custom Features",
}
REDUNDANT_FEATURE_CHOICE_NAMES = {
    "ability score increase",
    "ability score improvement",
}
REDUNDANT_PASSIVE_FEATURE_NAMES = {
    "fighting style",
    "martial archetype",
    "psi warrior",
}
ARMORER_COMPONENT_PARENT_NAMES = {
    "armor model": "arcane armor",
    "guardian": "armor model",
    "infiltrator": "armor model",
}
ARMORER_ARMOR_MODEL_PARENT_NAMES = {
    "guardian armor:": "guardian",
    "infiltrator armor:": "infiltrator",
}
FEATURE_PARENT_ID_KEYS = (
    "native_edit_parent_feature_id",
    "parent_feature_id",
)
ARTIFICER_INFUSIONS_PARENT_NAME = "artificer infusions"
ARTIFICER_INFUSIONS_SYSTEMS_TITLE = "Infuse Item"
REPLICATE_MAGIC_ITEM_FEATURE_NAME = "replicate magic item"
REPLICATE_MAGIC_ITEM_SYSTEMS_TITLE = "Replicate Magic Item"
ARTIFICER_INFUSION_CHILD_NAMES = {
    "enhanced defense",
    "homunculus servant",
    "replicate magic item",
    "replicate magic item (goggles of night)",
    "repeating shot",
    "boots of the winding path",
    "armor of magical strength",
}
ARTIFICER_INFUSIONS_SUMMARY_REMOVAL_MARKERS = (
    "known infusions at artificer level",
    "replicate magic item selection:",
)
ARMORER_EMPTY_MODE_SUFFIX_RE = re.compile(r"\s+\((?:STR|DEX|CON|INT|WIS|CHA)\)$", re.IGNORECASE)
ARMOR_TYPE_LABELS = {
    "light": "Light armor",
    "medium": "Medium armor",
    "heavy": "Heavy armor",
    "shield": "Shield",
}
XIANXIA_READ_SUBPAGE_LABELS = (
    ("quick", "Quick Reference"),
    ("martial_arts", "Martial Arts"),
    ("techniques", "Techniques"),
    ("resources", "Resources"),
    ("skills", "Skills"),
    ("equipment", "Equipment"),
    ("inventory", "Inventory"),
    ("portrait", "Portrait"),
    ("personal", "Personal"),
    ("notes", "Notes"),
    ("controls", "Controls"),
)
XIANXIA_ENERGY_LABELS = {
    "jing": "Jing",
    "qi": "Qi",
    "shen": "Shen",
}
XIANXIA_APPROVAL_STATUS_GROUPS = (
    (
        "karmic_constraints",
        "Karmic Constraints",
        "No Karmic Constraint approval records yet.",
    ),
    (
        "ascendant_arts",
        "Ascendant Arts",
        "No Ascendant Art approval records yet.",
    ),
    (
        "dao_immolating_use_records",
        "Dao Immolating Technique Use Records",
        "No Dao Immolating Technique use records yet.",
    ),
)
XIANXIA_APPROVAL_KIND_LABELS = {
    "karmic_constraints": "Karmic Constraint",
    "ascendant_arts": "Ascendant Art",
    "dao_immolating_use_records": "Dao Immolating Technique Use",
}
XIANXIA_APPROVAL_STATUS_LABELS = {
    "approved": "Approved",
    "pending": "Pending",
    "rejected": "Rejected",
    "denied": "Rejected",
    "not_approved": "Not approved",
    "unapproved": "Not approved",
}
XIANXIA_DAO_IMMOLATING_USE_NOTE_FIELDS = (
    "use_notes",
    "usage_notes",
    "one_use_notes",
)
XIANXIA_DAO_IMMOLATING_PREPARED_NAME_FIELDS = (
    "prepared_record_name",
    "prepared_name",
    "prepared_note_name",
    "prepared_technique_name",
)
XIANXIA_DAO_IMMOLATING_PREPARED_NOTE_FIELDS = (
    "prepared_record_notes",
    "prepared_notes",
    "preparation_notes",
    "prepared_description",
)
XIANXIA_APPROVAL_NOTE_FIELDS = (
    "approval_notes",
    "gm_approval_notes",
    "gm_notes",
    "notes",
)
XIANXIA_APPROVAL_TIMESTAMP_FIELDS = (
    "approval_timestamp",
    "approval_time",
    "approval_at",
    "approved_at",
    "approved_on",
    "reviewed_at",
    "reviewed_on",
    "rejected_at",
    "rejected_on",
    "gm_approval_timestamp",
    "gm_approval_time",
    "gm_approved_at",
    "gm_approved_on",
    "gm_reviewed_at",
    "gm_reviewed_on",
)
XIANXIA_VARIANT_BASE_ABILITY_REF_FIELDS = (
    "base_ability_ref",
    "ability_ref",
    "base_technique_ref",
    "technique_ref",
    "parent_ability_ref",
)
XIANXIA_VARIANT_BASE_ABILITY_KIND_FIELDS = (
    "base_ability_kind",
    "base_ability_kind_key",
    "ability_kind",
    "ability_kind_key",
    "ability_type",
    "base_ability_type",
)
XIANXIA_MARTIAL_ART_RANK_LABELS = {
    "initiate": "Initiate",
    "novice": "Novice",
    "apprentice": "Apprentice",
    "master": "Master",
    "legendary": "Legendary",
}
ATTACK_NAME_SUFFIX_PATTERN = re.compile(r"\s*\([^)]*\)\s*$")


@dataclass(frozen=True, slots=True)
class CharacterSectionDependency:
    output_fields: tuple[str, ...]
    mechanics_components: frozenset[str]
    catalog_components: frozenset[str]
    derivation_components: frozenset[str]
    spellcasting_summary_only: bool = False


DND_COMMON_PRESENTATION_FIELDS = (
    "slug",
    "name",
    "state_revision",
    "source_authority_identity",
    "current_hp",
    "max_hp",
    "temp_hp",
    "hit_dice",
    "numeric_statuses",
    "historical_numeric_rows",
    "projection_warnings",
    "hp_edit_allowed",
    "hit_dice_edit_allowed",
    "max_hp_raw",
    "class_level_text",
    "header_segments",
    "species",
    "background",
    "alignment",
    "identity_details",
)
_DND_OVERVIEW_FIELDS = (
    "overview_stats",
    "overview_stat_rows",
    "defensive_rules",
    "death_save_summary",
)
_DND_QUICK_FIELDS = (
    *_DND_OVERVIEW_FIELDS,
    "abilities",
    "skills",
    "proficiency_groups",
    "resources",
    "attacks",
    "hidden_attacks",
    "attack_reminders",
    "spellcasting",
)
_DND_SPELL_FIELDS = ("spellcasting",)
_DND_PROFILE_LINK_DERIVATION_COMPONENTS = frozenset({"sheet_entries"})
_DND_ITEM_ABILITY_DERIVATION_COMPONENTS = frozenset(
    {"item_ability_minimums", "sheet_entries"}
)
_DND_SPELL_DEPENDENCY = CharacterSectionDependency(
    output_fields=_DND_SPELL_FIELDS,
    mechanics_components=frozenset({"divine_avatar"}),
    catalog_components=frozenset({"spells"}),
    derivation_components=frozenset(
        {
            "item_ability_minimums",
            "item_spell_grants",
            "sheet_entries",
            "spellcasting",
        }
    ),
)
DND_SECTION_DEPENDENCY_MANIFEST = MappingProxyType(
    {
        "versioned_detail": CharacterSectionDependency(
            output_fields=(
                "spellcasting", "inventory", "item_use_actions", "arcane_armor_state", "artificer_recipe_view",
                "xianxia_read", "overview_stats", "overview_stat_rows", "abilities", "skills", "proficiency_groups",
                "player_notes_markdown", "player_notes_html", "reference_sections", "physical_description_markdown",
                "physical_description_html", "personal_background_markdown", "personal_background_html",
            ),
            mechanics_components=FULL_CHARACTER_MECHANICS_COMPONENTS,
            catalog_components=FULL_CHARACTER_MECHANICS_CATALOGS,
            derivation_components=FULL_DND_DERIVATION_COMPONENTS,
        ),
        "combat_summary": CharacterSectionDependency(
            output_fields=("feature_groups", "attacks", "hidden_attacks"),
            mechanics_components=FULL_CHARACTER_MECHANICS_COMPONENTS,
            catalog_components=FULL_CHARACTER_MECHANICS_CATALOGS,
            derivation_components=FULL_DND_DERIVATION_COMPONENTS,
        ),
        "combat_workspace": CharacterSectionDependency(
            output_fields=(
                "overview_stats", "defensive_rules", "attacks", "hidden_attacks", "attack_reminders",
                "abilities", "skills", "proficiency_groups", "feature_groups", "divine_avatar_forms_state",
                "spellcasting", "resources", "arcane_armor_state", "item_use_actions", "inventory",
                "currency", "other_currency",
            ),
            mechanics_components=FULL_CHARACTER_MECHANICS_COMPONENTS,
            catalog_components=FULL_CHARACTER_MECHANICS_CATALOGS,
            derivation_components=FULL_DND_DERIVATION_COMPONENTS,
        ),
        "overview": CharacterSectionDependency(
            output_fields=_DND_OVERVIEW_FIELDS,
            mechanics_components=frozenset(
                {
                    "defensive_rules",
                    "divine_avatar",
                }
            ),
            catalog_components=frozenset(),
            derivation_components=_DND_ITEM_ABILITY_DERIVATION_COMPONENTS,
        ),
        "quick": CharacterSectionDependency(
            output_fields=_DND_QUICK_FIELDS,
            mechanics_components=frozenset(
                {
                    "arcane_armor",
                    "attacks",
                    "attack_reminders",
                    "defensive_rules",
                    "divine_avatar",
                    "equipment",
                    "inventory",
                }
            ),
            catalog_components=frozenset({"spells"}),
            derivation_components=frozenset(
                {
                    "item_ability_minimums",
                    "item_resource_bonuses",
                    "item_spell_grants",
                    "sheet_entries",
                    "spellcasting",
                }
            ),
            spellcasting_summary_only=True,
        ),
        "spells": _DND_SPELL_DEPENDENCY,
        "spellcasting": _DND_SPELL_DEPENDENCY,
        "resources": CharacterSectionDependency(
            output_fields=("resources",),
            mechanics_components=frozenset(),
            catalog_components=frozenset(),
            derivation_components=frozenset(
                {
                    "item_ability_minimums",
                    "item_resource_bonuses",
                    "sheet_entries",
                }
            ),
        ),
        "features": CharacterSectionDependency(
            output_fields=("feature_groups", "divine_avatar_forms_state"),
            mechanics_components=frozenset(
                {"arcane_armor", "divine_avatar", "equipment", "inventory"}
            ),
            catalog_components=frozenset(),
            derivation_components=frozenset(
                {
                    "item_ability_minimums",
                    "item_resource_bonuses",
                    "sheet_entries",
                }
            ),
        ),
        "equipment": CharacterSectionDependency(
            output_fields=("arcane_armor_state", "item_use_actions"),
            mechanics_components=frozenset(
                {
                    "arcane_armor",
                    "divine_avatar",
                    "equipment",
                    "inventory",
                    "item_actions",
                }
            ),
            catalog_components=frozenset({"items"}),
            derivation_components=frozenset(
                {
                    "item_ability_minimums",
                    "sheet_entries",
                    "spellcasting_math",
                }
            ),
        ),
        "inventory": CharacterSectionDependency(
            output_fields=("inventory", "currency", "currency_values", "other_currency"),
            mechanics_components=frozenset({"equipment", "inventory"}),
            catalog_components=frozenset({"items"}),
            derivation_components=_DND_PROFILE_LINK_DERIVATION_COMPONENTS,
        ),
        "abilities_skills": CharacterSectionDependency(
            output_fields=("abilities", "skills", "proficiency_groups"),
            mechanics_components=frozenset({"divine_avatar"}),
            catalog_components=frozenset(),
            derivation_components=_DND_ITEM_ABILITY_DERIVATION_COMPONENTS,
        ),
        "personal": CharacterSectionDependency(
            output_fields=(
                "physical_description_markdown",
                "physical_description_html",
                "personal_background_markdown",
                "personal_background_html",
            ),
            mechanics_components=frozenset(),
            catalog_components=frozenset(),
            derivation_components=_DND_PROFILE_LINK_DERIVATION_COMPONENTS,
        ),
        "portrait": CharacterSectionDependency(
            output_fields=(),
            mechanics_components=frozenset(),
            catalog_components=frozenset(),
            derivation_components=_DND_PROFILE_LINK_DERIVATION_COMPONENTS,
        ),
        "notes": CharacterSectionDependency(
            output_fields=("player_notes_markdown", "player_notes_html", "reference_sections"),
            mechanics_components=frozenset(),
            catalog_components=frozenset(),
            derivation_components=_DND_PROFILE_LINK_DERIVATION_COMPONENTS,
        ),
        "controls": CharacterSectionDependency(
            output_fields=(),
            mechanics_components=frozenset(),
            catalog_components=frozenset(),
            derivation_components=_DND_PROFILE_LINK_DERIVATION_COMPONENTS,
        ),
    }
)


_XIANXIA_PRESENTATION_FIELDS = (
    "xianxia_read", "xianxia_defense", "xianxia_actions", "xianxia_effort_damage",
    "xianxia_check_formula", "xianxia_difficulty_states", "xianxia_honor_interactions",
    "xianxia_skill_use_guardrails", "xianxia_rule_text_references",
    "xianxia_active_state_reminders", "xianxia_stance_break",
)

_COMBAT_SERIALIZER_CONTEXT = CharacterSectionDependency(
    output_fields=(
        *DND_SECTION_DEPENDENCY_MANIFEST["combat_summary"].output_fields,
        "inventory", "personal_background_markdown", "xianxia_read",
    ),
    mechanics_components=FULL_CHARACTER_MECHANICS_COMPONENTS,
    catalog_components=FULL_CHARACTER_MECHANICS_CATALOGS,
    derivation_components=FULL_DND_DERIVATION_COMPONENTS,
)

_ARCHIVED_XIANXIA_BROWSER_DEPENDENCY = CharacterSectionDependency(
    # Play counts Notes and Personal content from every pane.
    output_fields=(
        "overview_stats", "overview_stat_rows", "death_save_summary", "defensive_rules",
        "resources", "inventory", "player_notes_markdown", "player_notes_html",
        "reference_sections", "physical_description_markdown", "physical_description_html",
        "personal_background_markdown", "personal_background_html",
        *_XIANXIA_PRESENTATION_FIELDS,
    ),
    mechanics_components=frozenset({"xianxia", "inventory", "defensive_rules"}),
    catalog_components=frozenset(),
    derivation_components=frozenset(),
)

_RETAINED_CHARACTER_BROWSER_DEPENDENCY = CharacterSectionDependency(
    # Retained mirrors can pair a saved Character with a different campaign ruleset.
    # Keep the sections and navigation counts available to both browser surfaces.
    output_fields=(
        *_DND_OVERVIEW_FIELDS, "abilities", "skills", "proficiency_groups",
        "resources", "attacks", "hidden_attacks", "feature_groups", "spellcasting",
        "inventory", "currency", "currency_values", "other_currency",
        "item_use_actions", "arcane_armor_state", "divine_avatar_forms_state",
        "player_notes_markdown", "player_notes_html", "reference_sections",
        "physical_description_markdown", "physical_description_html",
        "personal_background_markdown", "personal_background_html",
        *_XIANXIA_PRESENTATION_FIELDS,
    ),
    mechanics_components=FULL_CHARACTER_MECHANICS_COMPONENTS,
    catalog_components=FULL_CHARACTER_MECHANICS_CATALOGS,
    derivation_components=FULL_DND_DERIVATION_COMPONENTS,
)

_XIANXIA_CULTIVATION_DEPENDENCY = CharacterSectionDependency(
    output_fields=("xianxia_read",),
    mechanics_components=frozenset({"xianxia"}),
    catalog_components=frozenset(),
    derivation_components=frozenset(),
)

_CHARACTER_AUTHORING_HEADER_DEPENDENCY = CharacterSectionDependency(
    output_fields=(),
    mechanics_components=FULL_CHARACTER_MECHANICS_COMPONENTS,
    catalog_components=FULL_CHARACTER_MECHANICS_CATALOGS,
    derivation_components=FULL_DND_DERIVATION_COMPONENTS,
)

_CHARACTER_MARKDOWN_DEPENDENCY = CharacterSectionDependency(
    output_fields=(
        *_DND_QUICK_FIELDS, "feature_groups", "inventory", "currency", "other_currency",
        "player_notes_markdown", "reference_sections",
        "physical_description_markdown", "personal_background_markdown",
    ),
    mechanics_components=FULL_CHARACTER_MECHANICS_COMPONENTS,
    catalog_components=FULL_CHARACTER_MECHANICS_CATALOGS,
    derivation_components=FULL_DND_DERIVATION_COMPONENTS,
)

_CHARACTER_PACKAGE_DEPENDENCY = CharacterSectionDependency(
    # The version-2 package persists this presentation and traverses it for links.
    output_fields=(
        *_CHARACTER_MARKDOWN_DEPENDENCY.output_fields, *_XIANXIA_PRESENTATION_FIELDS,
        "artificer_recipe_view", "item_use_actions", "arcane_armor_state",
        "divine_avatar_forms_state", "source_definition_label", "activation_source",
        "currency_values", "player_notes_html", "physical_description_html", "personal_background_html",
    ),
    mechanics_components=FULL_CHARACTER_MECHANICS_COMPONENTS,
    catalog_components=FULL_CHARACTER_MECHANICS_CATALOGS,
    derivation_components=FULL_DND_DERIVATION_COMPONENTS,
)


def _present_tool_proficiency_values(proficiencies: dict[str, Any]) -> list[str]:
    tools = [str(value).strip() for value in list(proficiencies.get("tools") or []) if str(value).strip()]
    tool_expertise = [str(value).strip() for value in list(proficiencies.get("tool_expertise") or []) if str(value).strip()]
    expertise_lookup = {
        normalize_lookup(value): value
        for value in tool_expertise
        if normalize_lookup(value)
    }
    presented: list[str] = []
    seen: set[str] = set()
    for value in tools + tool_expertise:
        cleaned = str(value).strip()
        normalized = normalize_lookup(cleaned)
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        label = cleaned
        if normalized in expertise_lookup:
            label = f"{label} (Expertise)"
        presented.append(label)
    return presented


def _present_dnd_proficiency_groups(
    proficiencies: dict[str, Any],
) -> list[dict[str, Any]]:
    groups: list[dict[str, Any]] = []
    for key, title in PROFICIENCY_TITLES:
        if key == "tools":
            values = _present_tool_proficiency_values(proficiencies)
        else:
            values = [
                str(value).strip()
                for value in list(proficiencies.get(key) or [])
                if str(value).strip()
            ]
        if values:
            groups.append({"title": title, "values_list": values})
    return groups


def _presented_spell_remove_label(*, mode: str, is_cantrip: bool, is_prepared: bool) -> str:
    if is_cantrip:
        return "Remove cantrip"
    if mode == "prepared" and is_prepared:
        return "Unprepare spell"
    if mode == "wizard":
        return "Remove from spellbook"
    if mode == "ritual_book":
        return "Remove from ritual book"
    return "Remove spell"


_XIANXIA_STOCK_CLASS_LABELS = frozenset(f"{realm} Xianxia Character" for realm in _REALM_LABELS.values())


def _present_character_class_level_text(definition: CharacterDefinition, *, default: str = "Character") -> str:
    profile = definition.profile
    if is_xianxia_system(definition.system):
        stored = profile.get("class_level_text")
        if isinstance(stored, str) and stored.strip() and stored not in _XIANXIA_STOCK_CLASS_LABELS:
            return stored
        realm = definition.xianxia.get("realm")
        if realm in _REALM_LABELS.values():
            return f"{realm} Xianxia Character"
    return profile_class_level_text(profile, default=default)


def character_roster_search_text(definition: CharacterDefinition) -> str:
    profile = definition.profile
    parts = (
        definition.name, _present_character_class_level_text(definition, default=""),
        str(profile.get("species") or ""), str(profile.get("background") or ""),
    )
    return " ".join(part for part in parts if part).lower()


def present_character_directory(records: list[CharacterRecord]) -> list[dict[str, str]]:
    """Identity-only directory; mechanics and diagnostics belong to the opened sheet."""
    return present_character_definition_directory([record.definition for record in records])


def present_character_definition_directory(definitions: list[CharacterDefinition]) -> list[dict[str, str]]:
    """The native identity labels shared by ordinary and prepared directories."""
    cards = []
    for definition in definitions:
        profile = definition.profile
        class_level_text = _present_character_class_level_text(definition)
        species = str(profile.get("species") or "")
        background = str(profile.get("background") or "")
        cards.append({
            "slug": definition.character_slug,
            "name": definition.name,
            "class_level_text": class_level_text,
            "species": species,
            "background": background,
            "search_text": character_roster_search_text(definition),
        })
    return cards


_ROSTER_PROJECTION_RECIPES = tuple(_capture_function_recipe(function) for function in (
    build_character_mechanics_projection, build_dnd_roster_projection,
))


def ordinary_numeric_roster_projection():
    return (
        _function_recipe_matches(_ROSTER_CARD_RECIPE, _present_character_roster_card)
        and _function_recipe_matches(_ROSTER_PROJECTION_RECIPES[0], build_character_mechanics_projection)
        and _function_recipe_matches(_ROSTER_PROJECTION_RECIPES[1], build_dnd_roster_projection)
    )


def present_character_roster(
    records: list[CharacterRecord], *, campaign: Campaign | None = None,
    systems_service: Any | None = None,
    campaign_page_records: list[Any] | None = None,
    use_source_phases: bool = False,
) -> list[dict[str, Any]]:
    from .committed_publication import (
        active, character_api_campaign_request, character_browser_campaign_request,
    )
    from .character_source_reads import native_character_source_context, phase_of
    from .committed_source_store import roster_history_mappings
    from .db import SourceReadConnectionFatal, get_db

    activated = active()
    cards: list[dict[str, Any]] = []
    for record in records:
        eligible = (use_source_phases and activated
            and is_dnd_5e_system(record.definition.system)
            and campaign is not None and systems_service is not None
            and campaign_page_records is not None
            and campaign.slug == record.definition.campaign_slug
            and phase_of(systems_service) is None and not get_db().in_transaction)
        if eligible:
            try:
                prepared = None
                with native_character_source_context(record, systems_service=systems_service,
                        campaign=campaign, purpose="roster-card-read", include_page_records=False
                ) as (phase, reader, _pages, _owner):
                    from .systems_service import ordinary_selected_character_phase
                    versioned = (character_api_campaign_request(campaign.slug)
                        and request.endpoint == "api.character_list")
                    comparison = (character_browser_campaign_request(campaign.slug)
                        and request.endpoint == "campaign_play_view" and request.args.get("compare") == "1")
                    narrow = (
                        phase is not None and (versioned or comparison)
                        and ordinary_selected_character_phase(reader)
                        and ordinary_numeric_roster_projection()
                    )
                    if narrow and versioned:
                        from .prepared_character_api import read_versioned_roster
                        prepared = read_versioned_roster(phase, record)
                    if prepared is None:
                        with roster_history_mappings(phase):
                            proposed = deepcopy(_present_character_roster_card(record,
                                activated=activated, campaign=phase.campaign() if phase is not None else campaign,
                                systems_service=reader, campaign_page_records=campaign_page_records,
                                narrow=narrow))
                # No card escapes until the fresh post-snapshot guard succeeds.
                if prepared is not None:
                    from .prepared_character_api import closing_versioned_input_current
                    from .character_source_reads import SourceReadConflict
                    proposed, evidence = prepared
                    if not closing_versioned_input_current(campaign.slug, record.definition.character_slug, evidence):
                        raise SourceReadConflict("Prepared roster values changed before response.")
                cards.append(proposed)
            except SourceReadConnectionFatal:
                raise
            except (RuntimeError, TypeError, ValueError):
                # Discard the rejected result; do not replay a source producer.
                cards.append(_present_character_roster_card(record, activated=activated,
                    campaign=campaign, systems_service=systems_service,
                    campaign_page_records=campaign_page_records, allow_projection=False))
        else:
            cards.append(_present_character_roster_card(record, activated=activated,
                campaign=campaign, systems_service=systems_service,
                campaign_page_records=campaign_page_records))
    return cards


def _present_character_roster_card(record, *, activated, campaign=None,
        systems_service=None, campaign_page_records=None, allow_projection=True, narrow=False,
        prepare_api_scores=False, prepared_projection=None):
    from .db import SourceReadConnectionFatal

    definition = record.definition
    profile = definition.profile
    state = dict(record.state_record.state or {})
    vitals = dict(state.get("vitals") or {})
    hit_dice = hit_dice_summary_from_state(definition, state)
    authority = None
    source_warnings: list[dict[str, str]] = []
    projected_definition = definition
    projected_state = state
    retired_tracker_ids = set()
    needs_authority = activated and is_dnd_5e_system(definition.system)
    if (needs_authority and allow_projection and campaign is not None and systems_service is not None
            and campaign_page_records is not None
            and campaign.slug == definition.campaign_slug):
        try:
            if prepared_projection is not None:
                projection = prepared_projection
            elif narrow:
                projection = build_dnd_roster_projection(
                    campaign, record, systems_service=systems_service,
                    campaign_page_records=campaign_page_records,
                )
            else:
                projection = build_character_mechanics_projection(
                    campaign=campaign, definition=definition, state=state,
                    state_revision=record.state_record.revision,
                    systems_service=systems_service,
                    campaign_page_records=campaign_page_records,
                    include_assignment_observations=False,
                )
            if not any(
                row.get("code") in {"read_time_projection_failed", "transient_mechanics_projection_failed"}
                for row in projection.get("projection_warnings") or []
            ):
                candidate = projection.get("source_authority")
                if candidate is not None and candidate.state_revision == record.state_record.revision:
                    authority = candidate
                    projected_definition = projection["definition"]
                    projected_state = projection["state"]
                    retired_tracker_ids = set(projection.get("capacity_resource_roles", {}).get("retired_tracker_ids", []))
                    source_warnings = [
                        dict(row) for row in projection.get("projection_warnings") or []
                        if isinstance(row, dict)
                    ]
        except SourceReadConnectionFatal:
            raise
        except (RuntimeError, TypeError, ValueError):
            # An incomplete read context cannot authenticate historical numbers.
            pass
    if needs_authority and authority is None:
        source_warnings = [{
            "code": "source_authority_unavailable",
            "message": "Current Character source authority is unavailable; shown numbers are historical table values.",
        }]

    def status_label(status: Any) -> str:
        return "NEEDS ATTENTION" if status is not None and status.status == "CONFLICT" else "NEEDS REPAIR"

    def raw_label(value: Any, status: Any) -> str:
        return f"Raw {value} · table reference · {status_label(status)}"

    max_hp: int | str = int(definition.stats.get("max_hp") or 0)
    if needs_authority:
        hp_status = authority.field_status("stats.max_hp") if authority is not None else None
        effective_hp = hp_status.effective if hp_status is not None else None
        if hp_status is not None and hp_status.is_effective and type(effective_hp) is int:
            max_hp = effective_hp
        else:
            max_hp = raw_label(
                definition.stats.get("max_hp") if definition.stats.get("max_hp") is not None else "—",
                hp_status,
            )
    elif is_dnd_5e_system(definition.system):
        max_hp = effective_recoverable_max_hp(definition.stats, max_hp)

    resources = sorted(
        [row for row in record.state_record.state.get("resources") or []
         if row.get("id") not in retired_tracker_ids],
        key=lambda item: (int(item.get("display_order") or 0), str(item.get("label") or "").lower()),
    )
    projected_resources = {
        str(row.get("id") or ""): row
        for row in projected_state.get("resources") or [] if isinstance(row, dict)
    }
    resource_preview = []
    for resource in resources[:3]:
        value = summarize_resource_value(resource) if resource.get("current") is not None else "Needs repair"
        if needs_authority:
            stable_id = str(resource.get("id") or "")
            status = authority.resource_status("resource", stable_id) if authority is not None else None
            projected = projected_resources.get(stable_id)
            if status is not None and status.is_effective and projected is not None:
                value = summarize_resource_value(projected)
            else:
                value = "Needs repair" if resource.get("current") is None else raw_label(value, status)
        resource_preview.append({"label": str(resource.get("label") or "Resource"), "value": value})

    if needs_authority:
        projected_hit_dice = hit_dice_summary_from_state(projected_definition, projected_state)
        projected_pools = {pool["faces"]: pool for pool in projected_hit_dice["pools"]}
        raw_pools = {
            pool.get("faces"): pool for pool in dict(state.get("hit_dice") or {}).get("pools") or []
            if isinstance(pool, dict)
        }
        pools = []
        display_pools = list(hit_dice["pools"])
        display_faces = {pool["faces"] for pool in display_pools}
        for faces, raw_pool in raw_pools.items():
            if type(faces) is int and faces > 0 and faces not in display_faces:
                display_pools.append({
                    "faces": faces, "label": f"d{faces}",
                    "current": raw_pool.get("current"), "max": raw_pool.get("max"),
                })
        for pool in display_pools:
            faces = pool["faces"]
            status = authority.resource_status("hit_die", str(faces)) if authority is not None else None
            effective_pool = projected_pools.get(faces)
            if status is not None and status.is_effective and effective_pool is not None:
                pools.append(effective_pool)
            else:
                raw_pool = raw_pools.get(faces, pool)
                raw_value = f"d{faces} {raw_pool.get('current', '—')}/{raw_pool.get('max', '—')}"
                pools.append({**pool, "value": raw_label(raw_value, status), "unresolved": True})
        hit_dice = {
            **hit_dice, "pools": pools,
            "value": " | ".join(
                pool["value"] if pool.get("unresolved") else
                f"d{pool['faces']} {pool['current']}/{pool['max']}"
                for pool in pools
            ) or "--",
        }

    card = {
        "slug": definition.character_slug,
        "name": definition.name,
        "class_level_text": _present_character_class_level_text(definition),
        "species": str(profile.get("species") or ""),
        "background": str(profile.get("background") or ""),
        "current_hp": int(vitals.get("current_hp") or 0),
        "max_hp": max_hp,
        "temp_hp": int(vitals.get("temp_hp") or 0),
        "hit_dice": hit_dice,
        "resource_preview": resource_preview,
        "source_authority_identity": authority.identity if authority is not None else "",
        "projection_warnings": source_warnings,
        "numeric_owner": (
            "current_source_authority" if authority is not None
            else "historical_table" if needs_authority else "saved_character"
        ),
        "search_text": character_roster_search_text(definition),
    }
    if prepare_api_scores:
        from .session_presenter import _passive_score_inputs_supported, _passive_score_row

        score = None
        if authority is not None and _passive_score_inputs_supported(record):
            try:
                score = _passive_score_row(record, projection, checked_passive_scores=False)
            except (TypeError, ValueError, OverflowError):
                pass  # An optional API row cannot block ordinary sheet preparation.
        return card, score
    return card


def prepare_character_roster_values(campaign, record, *, systems_service, campaign_page_records,
                                    effective_values, prepare_api_scores):
    """Use the same full worker projection for its card and optional API score."""
    from .committed_publication import active
    if has_request_context():
        raise ValueError("Prepared roster values require the worker context.")
    from .character_builder import CharacterBuildError

    projection = None
    if ordinary_numeric_roster_projection():
        try:
            projection = prepare_dnd_roster_projection(
                campaign, record, systems_service=systems_service, effective_values=effective_values,
            )
        except (CharacterBuildError, TypeError, ValueError):
            pass
    result = _present_character_roster_card(
        record, activated=active(), campaign=campaign, systems_service=systems_service,
        campaign_page_records=campaign_page_records, prepare_api_scores=prepare_api_scores,
        prepared_projection=projection,
    )
    return result if prepare_api_scores else (result, None)


def prepare_versioned_roster_card(campaign_slug, record, *, systems_service, connection):
    """Calculate the API roster identity inside the same kind of owned roster phase."""
    from flask import current_app
    from .character_source_reads import native_character_source_context
    from .committed_publication import preparation_page_reads
    from .committed_source_store import preparation_history_mappings
    from .systems_service import ordinary_selected_character_phase

    if has_request_context() or not ordinary_numeric_roster_projection():
        return None
    with native_character_source_context(record, systems_service=systems_service,
            purpose="roster-card-read") as (phase, reader, pages, owner):
        if phase is None or phase.connection is not connection or not ordinary_selected_character_phase(reader):
            return None
        with (
            preparation_page_reads(current_app._get_current_object(), campaign_slug, connection, source_owner=owner),
            preparation_history_mappings(phase),
        ):
            return _present_character_roster_card(record, activated=True, campaign=phase.campaign(),
                systems_service=reader, campaign_page_records=pages, narrow=True)


def present_character_authoring_header(
    campaign: Campaign,
    record: CharacterRecord,
    *,
    systems_service: Any,
    campaign_page_records: list[Any],
) -> dict[str, Any]:
    """Provide the current identity fields used by the Character authoring forms."""
    if (not ordinary_character_detail_formatter()
            or not ordinary_character_mechanics_projection(build_character_mechanics_projection)):
        detail = _present_character_detail(
            campaign, record,
            systems_service=systems_service, campaign_page_records=campaign_page_records,
            _presentation_dependency=_CHARACTER_AUTHORING_HEADER_DEPENDENCY,
        )
        return {field: detail[field] for field in ("slug", "name", "class_level_text")}
    definition = build_character_header_definition(
        campaign, record, systems_service=systems_service,
        campaign_page_records=campaign_page_records,
    )
    return {
        "slug": definition.character_slug,
        "name": definition.name,
        "class_level_text": _present_character_class_level_text(definition),
    }


def present_character_browser_detail(
    campaign: Campaign,
    record: CharacterRecord,
    *,
    include_player_notes_section: bool,
    systems_service: Any,
    campaign_page_records: list[Any],
    xianxia_read_section: str | None,
) -> dict[str, Any]:
    matching_archive = (
        xianxia_read_section is not None
        and is_xianxia_system(campaign.system)
        and is_xianxia_system(record.definition.system)
    )
    return _present_character_detail(
        campaign, record, include_player_notes_section=include_player_notes_section,
        systems_service=systems_service, campaign_page_records=campaign_page_records,
        xianxia_read_section=xianxia_read_section,
        _presentation_dependency=(
            _ARCHIVED_XIANXIA_BROWSER_DEPENDENCY if matching_archive
            else _RETAINED_CHARACTER_BROWSER_DEPENDENCY
        ),
    )


def present_xianxia_cultivation_character(
    campaign: Campaign,
    record: CharacterRecord,
    *,
    systems_service: Any,
    campaign_page_records: list[Any],
) -> dict[str, Any]:
    """Render the Character fields consumed by the gated Cultivation views."""
    return _present_character_detail(
        campaign, record, systems_service=systems_service,
        campaign_page_records=campaign_page_records,
        _presentation_dependency=_XIANXIA_CULTIVATION_DEPENDENCY,
    )


def present_character_package(
    campaign: Campaign,
    record: CharacterRecord,
    *,
    systems_service: Any,
    campaign_page_records: list[Any],
) -> dict[str, Any]:
    """Render the private package presentation from its pinned operator inputs."""
    return _present_character_detail(
        campaign, record, systems_service=systems_service,
        campaign_page_records=campaign_page_records, include_operator_systems_references=True,
        _presentation_dependency=_CHARACTER_PACKAGE_DEPENDENCY,
    )


def present_dnd_character_markdown_fields(
    campaign: Campaign,
    record: CharacterRecord,
    *,
    systems_service: Any | None,
    campaign_page_records: list[Any] | None,
) -> dict[str, Any]:
    """Render the current fields used by standalone Character Markdown."""
    return _present_character_detail(
        campaign, record, systems_service=systems_service,
        campaign_page_records=campaign_page_records,
        _presentation_dependency=_CHARACTER_MARKDOWN_DEPENDENCY,
    )


def present_dnd_character_section(
    campaign: Campaign,
    record: CharacterRecord,
    *,
    section: str,
    include_player_notes_section: bool = True,
    systems_service: Any | None = None,
    campaign_page_records: list[Any] | None = None,
) -> dict[str, Any]:
    if not is_dnd_5e_system(record.definition.system):
        raise ValueError("Scoped character presentation is available only for DND-5E characters.")
    normalized_section = re.sub(r"[^a-z0-9]+", "_", str(section or "").strip().lower()).strip("_")
    normalized_section = {
        "quick_reference": "quick",
        "abilities_and_skills": "abilities_skills",
    }.get(normalized_section, normalized_section)
    if normalized_section not in DND_SECTION_DEPENDENCY_MANIFEST:
        allowed = ", ".join(DND_SECTION_DEPENDENCY_MANIFEST)
        raise ValueError(
            f"Unknown DND character presentation section {section!r}; expected one of: {allowed}."
        )
    return _present_character_detail(
        campaign,
        record,
        include_player_notes_section=include_player_notes_section,
        systems_service=systems_service,
        campaign_page_records=campaign_page_records,
        dnd_scope=normalized_section,
    )


def present_combat_character_summary(campaign: Campaign, record: CharacterRecord, *,
                                     systems_service: Any, campaign_page_records: list[Any]) -> dict[str, Any]:
    """Project the Character fields serialized by the Combat API."""
    return _present_character_detail(campaign, record, dnd_scope="combat_summary",
        include_player_notes_section=False, include_inventory_management_choices=False,
        systems_service=systems_service, campaign_page_records=campaign_page_records)


def present_combat_serializer_context(
    campaign: Campaign, record: CharacterRecord, *,
    systems_service: Any, campaign_page_records: list[Any],
) -> dict[str, Any]:
    """Provide the additional Character context used by configured Combat serializers."""
    return _present_character_detail(
        campaign, record, include_player_notes_section=False,
        systems_service=systems_service, campaign_page_records=campaign_page_records,
        _presentation_dependency=_COMBAT_SERIALIZER_CONTEXT,
    )


def present_combat_character_workspace(campaign: Campaign, record: CharacterRecord, *,
                                       systems_service: Any, campaign_page_records: list[Any]) -> dict[str, Any]:
    """Project the Character fields that the Combat workspace displays."""
    return _present_character_detail(campaign, record, dnd_scope="combat_workspace",
        include_player_notes_section=False, include_inventory_management_choices=False,
        systems_service=systems_service, campaign_page_records=campaign_page_records)


def present_versioned_character_detail(campaign: Campaign, record: CharacterRecord, *,
                                       systems_service: Any, campaign_page_records: list[Any]) -> dict[str, Any]:
    """Project the fields of the versioned Character response from current sources."""
    return _present_character_detail(campaign, record, dnd_scope="versioned_detail",
        systems_service=systems_service, campaign_page_records=campaign_page_records)


def present_prepared_dnd_character_section(campaign, record, *, section,
        mechanics_projection, systems_service=None, campaign_page_records=None):
    """Worker formatter for qualified arithmetic, using the actual record/state.

    This accepts presentation inputs, never write authority. Native request
    entry points continue acquiring their own ordinary mechanics projection.
    """
    from flask import has_request_context
    if has_request_context() or section not in DND_SECTION_DEPENDENCY_MANIFEST:
        raise ValueError("Prepared section formatting requires a worker scope")
    if not is_dnd_5e_system(record.definition.system):
        raise ValueError("Prepared section formatting requires a DND character")
    return _present_character_detail(campaign, record, dnd_scope=section,
        include_player_notes_section=False, systems_service=systems_service,
        campaign_page_records=campaign_page_records, _prepared_projection=mechanics_projection)


def present_dnd_character_section_counts(
    campaign: Campaign,
    record: CharacterRecord,
    *,
    systems_service: Any | None = None,
    campaign_page_records: list[Any] | None = None,
) -> dict[str, int]:
    mechanics_projection = _build_dnd_character_section_counts_projection(
        campaign, record, systems_service=systems_service,
        campaign_page_records=campaign_page_records,
    )
    return _dnd_character_section_counts_from_projection(
        campaign, mechanics_projection, systems_service=systems_service,
    )


def present_dnd_notes_with_reference_inputs(campaign, record, *, systems_service, campaign_page_records, reference_inputs):
    """Present Notes with detached inputs for the stock browser's live formatter."""
    return _present_character_detail(campaign, record, dnd_scope="notes",
        systems_service=systems_service, campaign_page_records=campaign_page_records,
        _notes_reference_inputs=reference_inputs)


def _build_dnd_character_section_counts_projection(
    campaign: Campaign,
    record: CharacterRecord,
    *,
    systems_service: Any | None,
    campaign_page_records: list[Any] | None,
) -> dict[str, Any]:
    if not is_dnd_5e_system(record.definition.system):
        raise ValueError("DND section counts are available only for DND-5E characters.")
    return build_character_mechanics_projection(
        campaign=campaign,
        definition=record.definition,
        state=record.state_record.state or {},
        state_revision=record.state_record.revision,
        systems_service=systems_service,
        campaign_page_records=campaign_page_records,
        include_assignment_observations=False,
        components=frozenset(
            {
                "arcane_armor",
                "defensive_rules",
                "divine_avatar",
                "equipment",
                "inventory",
            }
        ),
        catalog_components=frozenset(),
        derivation_components=frozenset(
            {
                "item_ability_minimums",
                "item_resource_bonuses",
                "item_spell_grants",
                "sheet_entries",
                "spellcasting",
            }
        ),
    )


def _dnd_character_section_counts_from_projection(
    campaign: Campaign,
    mechanics_projection: dict[str, Any],
    *,
    systems_service: Any | None,
) -> dict[str, int]:
    definition = mechanics_projection["definition"]
    state = mechanics_projection["state"]
    stats = dict(definition.stats or {})
    notes = dict(state.get("notes") or {})
    definition_payload = definition.to_dict()

    overview_count = 10
    if max(0, min(6, int(state.get("exhaustion_level") or 0))):
        overview_count += 1
    if stats.get("carrying_capacity") not in (None, ""):
        overview_count += 1
    if stats.get("push_drag_lift") not in (None, ""):
        overview_count += 1
    overview_count += len(list(mechanics_projection.get("defensive_rules") or []))

    player_notes_markdown = str(notes.get("player_notes_markdown") or "")
    physical_description_markdown = str(notes.get("physical_description_markdown") or "")
    personal_background_markdown = str(notes.get("background_markdown") or "")
    return {
        "overview": overview_count,
        "spells": _count_presented_dnd_spells(
            campaign,
            definition,
            systems_service=systems_service,
            source_authority_active=mechanics_projection.get("source_authority") is not None,
        ),
        "resources": sum(row.get("id") not in mechanics_projection.get("capacity_resource_roles", {}).get("retired_tracker_ids", [])
                         for row in state.get("resources") or []),
        "features": _count_presented_dnd_features(
            campaign,
            definition,
            state,
            systems_service=systems_service,
            feature_values=mechanics_projection.get("feature_value_presentations", {}),
            parent_facets=mechanics_projection.get("parent_facet_presentations", {}),
            background_features=mechanics_projection.get("background_feature_projections", []),
        )
        + int(bool(dict(mechanics_projection.get("divine_avatar_forms_state") or {}).get("available"))),
        "equipment": _count_projected_dnd_item_actions(
            campaign,
            inventory_lookup=dict(mechanics_projection.get("inventory_lookup") or {}),
            equipment_catalog_lookup=dict(
                mechanics_projection.get("equipment_catalog_lookup") or {}
            ),
            systems_service=systems_service,
        )
        + int(bool(dict(mechanics_projection.get("arcane_armor_state") or {}).get("available"))),
        "inventory": len(list(state.get("inventory") or [])),
        "abilities_skills": len(list(definition.skills or [])),
        "notes": int(
            _campaign_markdown_has_rendered_output(campaign, player_notes_markdown)
        )
        + _count_presented_reference_sections(campaign, definition_payload),
        "personal": int(
            _campaign_markdown_has_rendered_output(
                campaign,
                physical_description_markdown,
            )
        )
        + int(
            _campaign_markdown_has_rendered_output(
                campaign,
                personal_background_markdown,
            )
        ),
    }


def _count_presented_reference_sections(
    campaign: Campaign,
    definition_payload: dict[str, Any],
) -> int:
    count = 0
    seen_keys: set[tuple[str, str]] = set()
    profile = dict(definition_payload.get("profile") or {})
    reference_notes = dict(definition_payload.get("reference_notes") or {})

    def count_section(title: str, markdown_text: str) -> None:
        nonlocal count
        clean_title = title.strip()
        clean_body = markdown_text.strip()
        if not clean_title or not clean_body:
            return
        signature = (clean_title.lower(), clean_body)
        if signature in seen_keys:
            return
        if not _campaign_markdown_has_rendered_output(campaign, clean_body):
            return
        seen_keys.add(signature)
        count += 1

    count_section("Biography", str(profile.get("biography_markdown") or ""))
    count_section("Personality", str(profile.get("personality_markdown") or ""))

    custom_sections = list(reference_notes.get("custom_sections") or [])
    if not any(
        str(section.get("title") or "").strip().lower() == "additional notes"
        for section in custom_sections
    ):
        count_section(
            "Additional Notes",
            str(reference_notes.get("additional_notes_markdown") or ""),
        )

    count_section(
        "Allies and Organizations",
        str(reference_notes.get("allies_and_organizations_markdown") or ""),
    )
    for section in custom_sections:
        title = str(section.get("title") or "")
        if title.strip().lower().startswith("actions:"):
            continue
        count_section(title, str(section.get("body_markdown") or ""))

    return count


def _count_projected_dnd_item_actions(
    campaign: Campaign,
    *,
    inventory_lookup: dict[str, dict[str, Any]],
    equipment_catalog_lookup: dict[str, dict[str, Any]],
    systems_service: Any | None,
) -> int:
    count = 0
    for item_ref, inventory_item in inventory_lookup.items():
        equipment_item = dict(equipment_catalog_lookup.get(item_ref) or {})
        if not equipment_item:
            continue
        quantity = int(
            inventory_item["quantity"] if "quantity" in inventory_item
            else equipment_item.get("default_quantity") or 0
        )
        if quantity <= 0:
            continue
        item_metadata = resolve_projected_item_metadata(
            campaign,
            equipment_item,
            systems_service=systems_service,
        )
        count += sum(
            1
            for raw_action in list(item_metadata.get("item_use_actions") or [])
            if str(dict(raw_action or {}).get("id") or "").strip()
            and str(dict(raw_action or {}).get("kind") or "").strip()
            == "spell_slot_item_attack"
        )
    return count


def _display_class_spell_rows(
    campaign: Campaign,
    definition: CharacterDefinition,
    spellcasting: dict[str, Any],
    *,
    systems_service: Any | None,
) -> list[dict[str, Any]]:
    rows = [dict(row) for row in spellcasting.get("class_rows") or [] if isinstance(row, dict)]
    if not rows and not any(
        str(dict(row or {}).get("source_row_id") or "").strip()
        for row in spellcasting.get("source_rows") or []
    ) and (spellcasting.get("spellcasting_class") or spellcasting.get("spells")):
        rows.append({
            "class_row_id": "class-row-1",
            "class_name": str(spellcasting.get("spellcasting_class") or "").strip() or "Spellcasting",
            "level": 0,
            "spellcasting_ability": str(spellcasting.get("spellcasting_ability") or "").strip(),
            "spell_save_dc": spellcasting.get("spell_save_dc"),
            "spell_attack_bonus": spellcasting.get("spell_attack_bonus"),
            "class_ref": profile_primary_class_ref(definition.profile),
            "subclass_ref": profile_primary_subclass_ref(definition.profile),
        })
    for row in rows:
        row.setdefault("row_kind", "class")
        if str(row.get("spell_mode") or "").strip():
            continue
        saved_profile_row = profile_class_row_by_id(definition.profile, row.get("class_row_id"))
        class_ref = saved_profile_row.get("systems_ref") or row.get("class_ref")
        subclass_ref = saved_profile_row.get("subclass_ref") or row.get("subclass_ref")
        class_name = str(row.get("class_name") or "").strip()
        row["spell_mode"] = ""
        if not class_ref and not subclass_ref:
            # Old sheets need a classification for their saved preparation
            # marks. This display fallback supplies no progression or grants.
            row["spell_mode"] = _spellcasting_mode_from_progression(
                _load_phb_class_progression().get(class_name, {}),
            )
        elif class_ref and systems_service is not None:
            try:
                selected_class = _exact_spellcasting_entry(systems_service, campaign.slug, class_ref, "class")
                selected_subclass = (
                    _exact_spellcasting_entry(systems_service, campaign.slug, subclass_ref)
                    if subclass_ref else None
                )
            except GrantContractError:
                continue
            row["spell_mode"] = _spellcasting_mode_for_class(
                selected_class.title, selected_class=selected_class,
                selected_subclass=selected_subclass, row_level=int(row.get("level") or 0),
            )
    return rows


def _count_presented_dnd_spells(
    campaign: Campaign,
    definition: Any,
    *,
    systems_service: Any | None,
    source_authority_active: bool = False,
) -> int:
    spellcasting = dict(definition.spellcasting or {})
    class_rows = _display_class_spell_rows(campaign, definition, spellcasting, systems_service=systems_service)
    source_rows = [
        {
            "class_row_id": str(dict(row or {}).get("source_row_id") or "").strip(),
            "row_kind": str(dict(row or {}).get("source_row_kind") or "source").strip() or "source",
            "spell_mode": str(dict(row or {}).get("spell_mode") or "").strip(),
        }
        for row in list(spellcasting.get("source_rows") or [])
        if str(dict(row or {}).get("source_row_id") or "").strip()
    ]
    rows = class_rows + source_rows
    rows_by_id = {
        str(row.get("class_row_id") or "").strip(): row
        for row in rows
        if str(row.get("class_row_id") or "").strip()
    }
    fallback_row_id = (
        str(class_rows[0].get("class_row_id") or "").strip()
        if len(class_rows) == 1
        else ""
    )
    count = 0
    counted_native_spells: set[tuple[str, str]] = set()
    for raw_spell in list(spellcasting.get("spells") or []):
        spell = dict(raw_spell or {})
        linked_entry = resolve_linked_systems_entry(
            campaign,
            spell,
            systems_service=systems_service,
        )
        linked_metadata = dict(getattr(linked_entry, "metadata", None) or {})
        spell_level = spell_presentation_level(
            spell,
            linked_systems_metadata=linked_metadata,
        )
        target_row_id = str(
            spell.get("class_row_id")
            or spell.get("spell_source_row_id")
            or fallback_row_id
        ).strip()
        authority_status = str(
            spell.get("authority_status") or ("NEEDS REPAIR" if source_authority_active else "VERIFIED")
        ).strip().upper()
        action_state = project_spell_action_state(
            spell=spell,
            row_payload=dict(rows_by_id.get(target_row_id) or {}),
            spell_level=spell_level,
            mark=str(spell.get("mark") or "").strip(),
            always_prepared=(
                bool(spell.get("is_always_prepared")) if authority_status == "VERIFIED" else False
            ),
        )
        if authority_status in {"NEEDS REPAIR", "NEEDS ATTENTION", "MANUAL"}:
            action_state["can_show_in_current_view"] = True
        countable = bool(
            authority_status in {"VERIFIED", "MANUAL"}
            and not spell.get("item_spell_review_only")
            and not spell.get("spell_source_review_only")
            and bool(action_state.get("can_show_in_current_view"))
        )
        if countable and spell.get("native_grant_projection") is True:
            identity = str(dict(spell.get("systems_ref") or {}).get("entry_key") or spell.get("id") or "")
            count_key = (target_row_id, identity)
            if not identity or count_key in counted_native_spells:
                continue
            counted_native_spells.add(count_key)
        count += int(countable)
    return count


def _count_presented_dnd_features(
    campaign: Campaign,
    definition: Any,
    state: dict[str, Any],
    *,
    systems_service: Any | None,
    feature_values: dict[str, Any] | None = None,
    parent_facets: dict[str, Any] | None = None,
    background_features: list[dict[str, Any]] | None = None,
) -> int:
    stats = dict(definition.stats or {})
    proficiencies = dict(definition.proficiencies or {})
    proficiency_groups = _present_dnd_proficiency_groups(proficiencies)
    skills = list(definition.skills or [])
    resources_by_id = {
        str(resource.get("id") or ""): resource
        for resource in list(state.get("resources") or [])
    }
    has_hit_point_details = int(stats.get("max_hp") or 0) > 0
    has_language_details = any(
        group["title"] == "Languages" and group["values_list"]
        for group in proficiency_groups
    )
    has_proficiency_details = bool(proficiency_groups)
    has_skill_details = bool(skills)
    has_named_feats = any(
        normalize_feature_name(feature.get("name")) != "feat"
        for feature in list(definition.features or [])
        if str(feature.get("category") or "").strip() == "feat"
    )
    groups: OrderedDict[str, list[dict[str, Any]]] = OrderedDict()
    presentation_rows = [(row, (parent_facets or {}).get(row.get("id"))) for row in list(definition.features or [])]
    presentation_rows += [(row, row.get("parent_facet_presentation")) for row in list(background_features or [])]
    for raw_feature, parent_facet in presentation_rows:
        feature = dict(raw_feature or {})
        historical_only = bool(parent_facet and parent_facet.get("historical_only"))
        value = (feature_values or {}).get(feature.get("id"), {}) if not _suppressed_activated_feature(feature) else {}
        if hide_noncontributing_feature(feature, parent_facet, value):
            continue
        if not parent_facet and should_hide_redundant_choice_feature(
            feature,
            has_hit_point_details=has_hit_point_details,
            has_language_details=has_language_details,
            has_proficiency_details=has_proficiency_details,
            has_skill_details=has_skill_details,
            has_named_feats=has_named_feats,
        ):
            continue
        group_title = FEATURE_GROUP_TITLES.get(
            str(feature.get("category") or ""),
            humanize_value(feature.get("category")) or "Features",
        )
        suppressed = _suppressed_activated_feature(feature) or historical_only
        tracker_ref = "" if suppressed else str(feature.get("tracker_ref") or "").strip()
        linked_resource = resources_by_id.get(tracker_ref) if tracker_ref and not suppressed else None
        feature_systems_ref = {} if suppressed else dict(feature.get("systems_ref") or {})
        feature_has_page_ref = not suppressed and bool(normalize_page_ref_slug(feature.get("page_ref")))
        feature_presentation_systems_ref = feature_systems_ref
        feature_name = str(feature.get("name") or "Feature")
        normalized_feature_name = normalize_feature_name(feature_name)
        is_potential_empty_armorer_component = bool(
            not blocks_page_companion_heuristics(feature) and not suppressed
            and
            any(
                normalized_feature_name.startswith(prefix)
                for prefix in ARMORER_ARMOR_MODEL_PARENT_NAMES
            )
            and ARMORER_EMPTY_MODE_SUFFIX_RE.search(feature_name)
        )
        if (
            is_potential_empty_armorer_component
            and not feature_presentation_systems_ref
            and not feature_has_page_ref
        ):
            feature_presentation_systems_ref = resolve_feature_presentation_systems_ref(
                campaign,
                feature,
                systems_service=systems_service,
            )
        groups.setdefault(group_title, []).append(
            {
                "id": str(feature.get("id") or "").strip(),
                "name": feature_name,
                "page_choice_display": blocks_page_companion_heuristics(feature),
                "suppressed_historical": suppressed,
                "href": "" if suppressed else build_character_entry_href(
                    campaign.slug,
                    systems_ref=feature_presentation_systems_ref,
                    page_ref=feature.get("page_ref"),
                ),
                "native_edit_parent_feature_id": str(
                    feature.get("native_edit_parent_feature_id") or ""
                ).strip(),
                "parent_feature_id": str(feature.get("parent_feature_id") or "").strip(),
                "metadata": [
                    part
                    for part in (
                        "Historical association" if historical_only else _suppressed_feature_messages(feature)[0] if suppressed else humanize_value(feature.get("activation_type")),
                        summarize_linked_resource(linked_resource),
                    )
                    if part
                ],
                "description_markdown": str(
                    feature.get("description_markdown") or ""
                ),
            }
        )
    return sum(
        _count_top_level_feature_entries(campaign, entries)
        for entries in groups.values()
    )


def _count_top_level_feature_entries(
    campaign: Campaign,
    entries: list[dict[str, Any]],
) -> int:
    if not entries:
        return 0

    entries_by_name: dict[str, list[dict[str, Any]]] = {}
    entries_by_id: dict[str, dict[str, Any]] = {}
    for entry in entries:
        if not entry.get("page_choice_display") and not entry.get("suppressed_historical"):
            entries_by_name.setdefault(
                normalize_feature_name(entry.get("name")),
                [],
            ).append(entry)
        entry_id = str(entry.get("id") or "").strip()
        if entry_id:
            entries_by_id.setdefault(entry_id, entry)

    hidden_ids: set[int] = set()
    for entry in entries:
        if entry.get("page_choice_display") or entry.get("suppressed_historical"):
            continue
        name = str(entry.get("name") or "").strip()
        normalized_name = normalize_feature_name(name)
        if not any(
            normalized_name.startswith(prefix)
            for prefix in ARMORER_ARMOR_MODEL_PARENT_NAMES
        ):
            continue
        base_name = ARMORER_EMPTY_MODE_SUFFIX_RE.sub("", name).strip()
        if not base_name or normalize_feature_name(base_name) == normalized_name:
            continue
        if normalize_feature_name(base_name) not in entries_by_name:
            continue
        if str(entry.get("href") or "").strip():
            continue
        if _campaign_markdown_has_rendered_output(
            campaign,
            str(entry.get("description_markdown") or ""),
        ):
            continue
        metadata = [
            str(item).strip()
            for item in list(entry.get("metadata") or [])
            if str(item).strip()
            and normalize_feature_name(item)
            not in {"action", "bonus action", "reaction", "passive"}
        ]
        if not metadata:
            hidden_ids.add(id(entry))

    moved_ids: set[int] = set()

    def first_entry(name: str) -> dict[str, Any] | None:
        for candidate in entries_by_name.get(name, []):
            if id(candidate) not in hidden_ids:
                return candidate
        return None

    def move_to_parent(
        parent: dict[str, Any] | None,
        child: dict[str, Any],
    ) -> bool:
        if (
            parent is None
            or parent is child
            or id(parent) in hidden_ids
            or id(child) in hidden_ids
        ):
            return False
        moved_ids.add(id(child))
        return True

    for child_name, parent_name in ARMORER_COMPONENT_PARENT_NAMES.items():
        child = first_entry(child_name)
        if child is not None:
            move_to_parent(first_entry(parent_name), child)

    for entry in entries:
        if id(entry) in hidden_ids or id(entry) in moved_ids or entry.get("page_choice_display") or entry.get("suppressed_historical"):
            continue

        parent_feature_id = ""
        for candidate_key in FEATURE_PARENT_ID_KEYS:
            candidate_value = str(entry.get(candidate_key) or "").strip()
            if candidate_value:
                parent_feature_id = candidate_value
                break
        if parent_feature_id and move_to_parent(
            entries_by_id.get(parent_feature_id),
            entry,
        ):
            continue

        entry_name = normalize_feature_name(entry.get("name"))
        for prefix, parent_name in ARMORER_ARMOR_MODEL_PARENT_NAMES.items():
            if entry_name.startswith(prefix):
                move_to_parent(first_entry(parent_name), entry)
                break
        else:
            if entry_name in ARTIFICER_INFUSION_CHILD_NAMES:
                move_to_parent(
                    first_entry(ARTIFICER_INFUSIONS_PARENT_NAME),
                    entry,
                )

    return sum(
        1
        for entry in entries
        if id(entry) not in hidden_ids and id(entry) not in moved_ids
    )


def _is_empty_import_metadata_feature(feature):
    """Recognize a closed parser heading; unknown content stays visible."""
    if type(feature) is not dict or set(feature) - {
        "id", "name", "category", "source", "description_markdown",
        "activation_type", "authority_status", "mechanics_suppressed",
    }:
        return False
    name, identity = feature.get("name"), feature.get("id")
    if type(name) is not str or type(identity) is not str:
        return False
    if any(type(feature.get(key, "")) is not str or feature.get(key, "").strip()
           for key in ("description_markdown", "source")):
        return False
    activation = feature.get("activation_type", "passive")
    if type(activation) is not str or activation not in {
        "", "passive", "action", "bonus_action", "reaction", "special",
    }:
        return False
    if ("authority_status" in feature and type(feature["authority_status"]) is not str
            or "mechanics_suppressed" in feature and type(feature["mechanics_suppressed"]) is not bool):
        return False
    from .character_importer import is_standalone_metadata_feature
    from .repository import slugify
    if not is_standalone_metadata_feature(name):
        return False
    category = feature.get("category")
    prefix = "feats" if category == "feat" else "actions" if category == "class_feature" else ""
    return bool(prefix and re.fullmatch(
        re.escape(prefix + "-" + slugify(name)) + r"-[1-9][0-9]*", identity))


def hide_noncontributing_feature(feature, parent_facet=None, current_value=None):
    """Hide proved history/redundancy, not passive rules or temporary unavailability."""
    if _is_empty_import_metadata_feature(feature):
        return True
    if parent_facet and (parent_facet.get("historical_only") or parent_facet.get("parent_summary")):
        return True
    if _suppressed_activated_feature(feature) and feature.get("authority_status") == "REPLACED":
        return True
    return not is_current_family_member(feature.get("id"), current_value or {})


def present_dnd_feature_groups(
    campaign, definition, state, *, systems_service=None, campaign_page_records=None,
    source_authority=None, feature_values=None, parent_facets=None,
    background_features=None, recipe_view=None, arcane_armor_state=None,
    assignment_view=None, capacity_resource_roles=None,
):
    """Present already-projected feature facts; never load or replace authority.

    Normal readers supply their production projection. Nonpublishing observers
    may supply genuine pending-proof projections without claiming saved adoption.
    This stage changes neither the definition nor any play-state observation.
    """
    feature_groups_ordered: OrderedDict[str, list[dict[str, Any]]] = OrderedDict()
    stats = dict(definition.stats or {})
    feature_proficiency_groups = _present_dnd_proficiency_groups(dict(definition.proficiencies or {}))
    resource_lookup = {str(row.get("id") or ""): row for row in list(state.get("resources") or [])}
    feature_values = feature_values or {}
    parent_facets = parent_facets or {}
    recipe_view = recipe_view or {}
    arcane_armor_state = arcane_armor_state or {}
    assignment_view = assignment_view or {}
    capacity_resource_roles = capacity_resource_roles or {}
    has_hit_point_details = int(stats.get("max_hp") or 0) > 0
    has_language_details = any(
        group["title"] == "Languages" and group["values_list"]
        for group in feature_proficiency_groups
    )
    has_proficiency_details = bool(feature_proficiency_groups)
    has_skill_details = bool(definition.skills)
    has_named_feats = any(
        normalize_feature_name(feature.get("name")) != "feat"
        for feature in list(definition.features or [])
        if str(feature.get("category") or "").strip() == "feat"
    )
    recipe_results = {row["source_feature_id"]: row.get("selected_item_ref") for row in recipe_view.get("known", [])}
    presentation_features = [(row, parent_facets.get(row.get("id"))) for row in list(definition.features or [])]
    presentation_features += [(row, row.get("parent_facet_presentation"))
                              for row in (background_features or [])]
    for feature, parent_facet in presentation_features:
        suppressed = _suppressed_activated_feature(feature)
        historical_only = bool(parent_facet and parent_facet.get("historical_only"))
        current_value = feature_values.get(feature.get("id"), {}) if not suppressed else {}
        if hide_noncontributing_feature(feature, parent_facet, current_value):
            continue
        suppression_label, suppression_reason = (
            _suppressed_feature_messages(feature) if suppressed else ("", "")
        )
        if not parent_facet and should_hide_redundant_choice_feature(
            feature,
            has_hit_point_details=has_hit_point_details,
            has_language_details=has_language_details,
            has_proficiency_details=has_proficiency_details,
            has_skill_details=has_skill_details,
            has_named_feats=has_named_feats,
        ):
            continue
        group_title = FEATURE_GROUP_TITLES.get(
            str(feature.get("category") or ""),
            humanize_value(feature.get("category")) or "Features",
        )
        feature_groups_ordered.setdefault(group_title, [])
        tracker_ref = ("" if suppressed or historical_only or current_value.get("capacity_only")
                       else str(feature.get("tracker_ref") or "").strip())
        linked_resource = resource_lookup.get(tracker_ref) if tracker_ref else None
        metadata = ([suppression_label] if suppressed else [
            humanize_value(feature.get("activation_type")),
            summarize_linked_resource(linked_resource),
        ])
        assignment = {}
        if current_value.get("capacity_only") and not historical_only:
            assignment = assignment_view.get(assignment_kind(feature), {})
            if (assignment.get("available") and assignment.get("status") == "confirmed"
                    and assignment.get("feature_id") == feature.get("id")):
                metadata.append(f"Current assignments: {assignment['count']} / {assignment['maximum']}")
            elif assignment.get("available") and assignment.get("status") == "unknown":
                metadata.append(f"Current assignments: UNKNOWN (maximum {assignment['maximum']})")
            else:
                metadata.append("Current assignments unavailable")
        feature_systems_ref = {} if suppressed else dict(feature.get("systems_ref") or {})
        if parent_facet and parent_facet.get("systems_ref") and (
                not suppressed or historical_only and parent_facet.get("available")):
            feature_systems_ref = dict(parent_facet["systems_ref"])
        feature_has_page_ref = not suppressed and bool(normalize_page_ref_slug(feature.get("page_ref")))
        feature_presentation_systems_ref = feature_systems_ref
        if not suppressed and not historical_only and not feature_presentation_systems_ref and not feature_has_page_ref:
            feature_presentation_systems_ref = resolve_feature_presentation_systems_ref(
                campaign,
                feature,
                systems_service=systems_service,
            )
        feature_payload = dict(feature)
        if feature_presentation_systems_ref:
            feature_payload["systems_ref"] = feature_presentation_systems_ref
        if suppressed and not historical_only:
            historical_description = str(feature.get("description_markdown") or "").strip()
            description_html = (
                render_campaign_markdown(campaign, historical_description)
                if historical_description else ""
            )
        elif parent_facet:
            description_html = render_campaign_markdown(campaign, parent_facet["description_markdown"])
            metadata = (["Historical association" if parent_facet.get("available") else "Historical association needs repair"]
                        if historical_only else ["Current parent rule" if parent_facet.get("available", True) else "Source needs repair"])
            if parent_facet.get("parent_summary"):
                metadata.append("Historical summary; benefits belong to the selected parent")
        else:
            qualified_current_description = bool(
                source_authority is not None
                and source_authority.status_for("feature", feature.get("id")) == "VERIFIED"
                and (feature.get("systems_ref") or feature.get("page_ref")))
            description_html = resolve_feature_description_html(
                campaign,
                feature,
                systems_service=systems_service,
                campaign_page_records=campaign_page_records,
                prefer_current_source=qualified_current_description,
            )
            if (qualified_current_description
                    and dict(feature.get("systems_ref") or {}).get("entry_key")
                    == "dnd-5e|classfeature|phb|arcanerecovery-wizard-phb-1"):
                contexts = json.loads(source_authority.wizard_rule_context_json or "{}")
                budget = dict(contexts.get(feature.get("class_row_id")) or {}).get("recovery_budget")
                if type(budget) is int and budget > 0:
                    description_html = (
                        f"<p>Current Arcane Recovery budget: {budget} spell levels; "
                        "each slot must be below level 6. This is separate from the use tracker. "
                        "Recovery is table managed.</p>" + description_html)
            description_html = cleanup_feature_description_html(
                feature_payload,
                description_html,
            )
            if current_value:
                value_text = f"{current_value['label']}: {current_value['display']}"
                if not current_value.get("available"):
                    value_text += f". {current_value['reason']}"
                description_html = f"<p>{escape(value_text)}</p>" + description_html
            if current_value.get("capacity_only"):
                assignment_note = assignment.get("reason") or (
                    "Assignment effects remain table managed." if assignment.get("available") else
                    "Qualified current assignment observations are unavailable.")
                tracker_warning = capacity_resource_roles.get("warnings", {}).get(feature.get("id"))
                description_html = f"<p>{escape(assignment_note)}</p>" + description_html
                if tracker_warning:
                    description_html = f"<p>{escape(tracker_warning)}</p>" + description_html
        feature_groups_ordered[group_title].append(
            {
                "id": str(feature.get("id") or "").strip(),
                "name": str(feature.get("name") or "Feature"),
                "page_choice_display": blocks_page_companion_heuristics(feature),
                "suppressed_historical": suppressed or historical_only,
                "href": "" if suppressed and not (historical_only and parent_facet.get("available")) else build_character_entry_href(
                    campaign.slug,
                    systems_ref=feature_presentation_systems_ref,
                    page_ref=feature.get("page_ref"),
                ),
                "category": str(feature.get("category") or "").strip(),
                "class_row_id": str(feature.get("class_row_id") or "").strip(),
                "source_kind": str(feature.get("source_kind") or "").strip(),
                "systems_ref": feature_presentation_systems_ref,
                "native_edit_parent_feature_id": str(feature.get("native_edit_parent_feature_id") or "").strip(),
                "parent_feature_id": str(feature.get("parent_feature_id") or "").strip(),
                "activation_type": "passive" if suppressed or historical_only else str(feature.get("activation_type") or "").strip().lower(),
                "metadata": [part for part in metadata if part],
                "combat_availability": ({"available": False, "reason": "Historical association; use the current owner's qualified actions."}
                    if historical_only else {"available": False, "reason": suppression_reason} if suppressed else build_armorer_combat_availability(
                    "" if blocks_page_companion_heuristics(feature) else feature.get("name"),
                    arcane_armor_state,
                    feature_id=feature.get("id"), systems_ref=feature.get("systems_ref"),
                )),
                "description_html": description_html,
                "derived_feature_value": current_value,
                "assignment_character_slug": definition.character_slug,
                "assignment_kind": (assignment_kind(feature)
                    if current_value.get("capacity_only") and current_value.get("available") else None),
                "typed_recipe_mode": bool(recipe_view.get("typed")),
                "typed_recipe_result_ref": recipe_results.get(feature.get("id")),
            }
        )

    for group_entries in feature_groups_ordered.values():
        nest_feature_components(group_entries, campaign=campaign, systems_service=systems_service)

    return [{"title": title, "entries": entries}
            for title, entries in feature_groups_ordered.items() if entries]


def _present_character_detail(
    campaign: Campaign,
    record: CharacterRecord,
    *,
    include_player_notes_section: bool = True,
    systems_service: Any | None = None,
    campaign_page_records: list[Any] | None = None,
    dnd_scope: str | None = None,
    _prepared_projection: dict[str, Any] | None = None,
    include_operator_systems_references: bool = False,
    include_inventory_management_choices: bool = True,
    xianxia_read_section: str | None = None,
    _presentation_dependency: CharacterSectionDependency | None = None,
    _notes_reference_inputs: dict[str, Any] | None = None,
) -> dict[str, Any]:
    scope_dependency = (
        DND_SECTION_DEPENDENCY_MANIFEST[dnd_scope]
        if dnd_scope is not None
        else _presentation_dependency
    )
    if scope_dependency is None:
        raise ValueError("Character presentation requires an explicit scope.")
    scoped_mechanics = (
        scope_dependency.mechanics_components != FULL_CHARACTER_MECHANICS_COMPONENTS
        or scope_dependency.catalog_components != FULL_CHARACTER_MECHANICS_CATALOGS
        or scope_dependency.derivation_components != FULL_DND_DERIVATION_COMPONENTS
    ) and (
        _prepared_projection is not None
        or ordinary_character_mechanics_projection(build_character_mechanics_projection)
    )
    projection_kwargs: dict[str, Any] = {
        "campaign": campaign,
        "definition": record.definition,
        "state": record.state_record.state or {},
        "state_revision": record.state_record.revision,
        "systems_service": systems_service,
        "campaign_page_records": campaign_page_records,
        "include_assignment_observations": (
            not scoped_mechanics or "feature_groups" in scope_dependency.output_fields),
    }
    # A narrower response can still use the ordinary full mechanics call.
    if scoped_mechanics:
        projection_kwargs.update(
            {
                "components": scope_dependency.mechanics_components,
                "catalog_components": scope_dependency.catalog_components,
                "derivation_components": scope_dependency.derivation_components,
            }
        )
    if _prepared_projection is not None:
        from flask import has_request_context
        if has_request_context():
            raise ValueError("Prepared arithmetic cannot replace native request qualification")
        mechanics_projection = _prepared_projection
    else:
        mechanics_projection = build_character_mechanics_projection(**projection_kwargs)
    definition = mechanics_projection["definition"]
    state = mechanics_projection["state"]
    requested_fields = frozenset(scope_dependency.output_fields)

    def wants(*field_names: str) -> bool:
        return bool(requested_fields.intersection(field_names))

    build_overview = wants("overview_stats", "overview_stat_rows", "death_save_summary")
    build_abilities_skills = wants("abilities", "skills", "proficiency_groups")
    build_resources = wants("resources")
    build_spellcasting = wants("spellcasting")
    build_spellcasting_summary_only = scope_dependency.spellcasting_summary_only
    build_features = wants("feature_groups")
    build_attacks = wants("attacks", "hidden_attacks", "attack_reminders")
    build_inventory = wants("inventory", "currency", "currency_values", "other_currency")
    build_notes = wants("player_notes_markdown", "player_notes_html", "reference_sections")
    build_personal = wants(
        "physical_description_markdown",
        "physical_description_html",
        "personal_background_markdown",
        "personal_background_html",
    )
    vitals = dict(state.get("vitals") or {})
    stats = dict(definition.stats or {})
    raw_stats = dict(record.definition.stats or {})
    source_authority = mechanics_projection.get("source_authority")
    capacity_resource_roles = mechanics_projection.get("capacity_resource_roles", {})
    retired_tracker_ids = set(capacity_resource_roles.get("retired_tracker_ids", []))

    numeric_sheet = _numeric_presentation.NumericSheetStatus(
        source_authority,
        display_values=mechanics_projection.get("display_numeric_values", {}),
        display_statuses=mechanics_projection.get("display_numeric_statuses", {}),
    )
    numeric_status = numeric_sheet.for_path

    def numeric_display(path: str, effective: Any, raw: Any, *, signed: bool = False) -> str:
        status = numeric_status(path)
        if source_authority is None or (not status["needs_repair"] and effective is not None):
            return format_signed(effective) if signed else str(effective)
        label = status["status"]
        return f"Raw {raw} · {label}" if raw is not None else label

    numeric_statuses = numeric_sheet.all_rows()
    historical_numeric_rows = _numeric_presentation.historical_numeric_rows(numeric_statuses, retired_tracker_ids)
    profile = dict(definition.profile or {})
    is_xianxia_character = bool(mechanics_projection.get("is_xianxia_character"))
    hit_dice = (
        {"pools": [], "value": "--", "full_value": "--", "regain_on_long_rest": 0}
        if is_xianxia_character
        else hit_dice_summary_from_state(definition, state)
    )
    if not is_xianxia_character and source_authority is not None:
        hit_dice = dict(hit_dice)
        hit_dice["pools"] = [
            {**pool, "raw_max": pool["max"],
             "max": pool["max"] if not numeric_status(f"hit_die:{pool['faces']}", resource=True)["needs_repair"] else None,
             "status": numeric_status(f"hit_die:{pool['faces']}", resource=True)["status"],
             "can_edit": not numeric_status(f"hit_die:{pool['faces']}", resource=True)["needs_repair"]}
            for pool in hit_dice["pools"]
        ]
        if any(not pool["can_edit"] for pool in hit_dice["pools"]):
            hit_dice["value"] = f"Raw {hit_dice['value']} · NEEDS REPAIR"
            hit_dice["full_value"] = f"Raw {hit_dice['full_value']} · NEEDS REPAIR"
    xianxia_projection = dict(mechanics_projection.get("xianxia") or {})
    xianxia_defense = xianxia_projection.get("defense") if is_xianxia_character else None
    xianxia_actions = xianxia_projection.get("actions") if is_xianxia_character else None
    xianxia_effort_damage = xianxia_projection.get("effort_damage") if is_xianxia_character else None
    xianxia_check_formula = xianxia_projection.get("check_formula") if is_xianxia_character else None
    xianxia_difficulty_states = xianxia_projection.get("difficulty_states") if is_xianxia_character else None
    xianxia_references, xianxia_basic_actions, xianxia_basic_action_count = (
        _present_xianxia_systems_references(
            campaign, definition.xianxia, state, systems_service=systems_service,
            include_operator_systems_references=include_operator_systems_references,
            include_basic_action_details=xianxia_read_section in (None, "techniques"),
        )
        if is_xianxia_character
        else ({}, [], 0)
    )
    xianxia_honor_interactions = xianxia_references.get("honor_interactions")
    xianxia_skill_use_guardrails = xianxia_references.get("skill_use_guardrails")
    xianxia_rule_text_references = xianxia_references.get("rule_text_references", [])
    xianxia_active_state_reminders = xianxia_references.get("active_state_reminders", [])
    xianxia_stance_break = xianxia_references.get("stance_break")
    xianxia_read_context = (
        present_xianxia_read_context(
            campaign,
            definition.xianxia,
            state,
            systems_service=systems_service,
            basic_actions=xianxia_basic_actions,
            xianxia_defense=xianxia_defense,
            xianxia_actions=xianxia_actions,
            xianxia_effort_damage=xianxia_effort_damage,
            xianxia_check_formula=xianxia_check_formula,
            xianxia_difficulty_states=xianxia_difficulty_states,
            xianxia_honor_interactions=xianxia_honor_interactions,
            xianxia_skill_use_guardrails=xianxia_skill_use_guardrails,
            xianxia_rule_text_references=xianxia_rule_text_references,
            xianxia_active_state_reminders=xianxia_active_state_reminders,
            xianxia_stance_break=xianxia_stance_break,
        )
        if is_xianxia_character
        else None
    )
    if xianxia_read_context is not None and xianxia_read_section is not None:
        xianxia_read_context["basic_action_count"] = xianxia_basic_action_count
    notes_payload = dict(state.get("notes") or {})
    resource_lookup = (
        {
            str(resource.get("id") or ""): resource
            for resource in list(state.get("resources") or [])
        }
        if build_features
        else {}
    )
    equipment_catalog_lookup = dict(mechanics_projection.get("equipment_catalog_lookup") or {})
    inventory_lookup = dict(mechanics_projection.get("inventory_lookup") or {})
    arcane_armor_state = dict(mechanics_projection.get("arcane_armor_state") or {})
    divine_avatar_forms_state = dict(
        mechanics_projection.get("divine_avatar_forms_state") or {}
    )

    display_max_hp = stats.get("max_hp")
    overview_stats: list[dict[str, str]] = []
    overview_stat_rows: list[list[dict[str, str]]] = []
    if is_xianxia_character:
        xianxia_payload = dict(definition.xianxia or {})
        xianxia_durability = dict(xianxia_payload.get("durability") or {})
        display_max_hp = _coerce_int(xianxia_durability.get("hp_max"), default=10)
        overview_stats = [
            {
                "label": "Current HP",
                "value": (
                    f"{int(vitals.get('current_hp') or 0)} / "
                    f"{display_max_hp}"
                ),
            },
            {"label": "Temp HP", "value": str(int(vitals.get("temp_hp") or 0))},
            {
                "label": "Realm",
                "value": str((xianxia_actions or {}).get("realm") or "Mortal"),
            },
            {
                "label": "Actions per turn",
                "value": str((xianxia_actions or {}).get("actions_per_turn") or 2),
            },
            {
                "label": "Defense",
                "value": str((xianxia_defense or {}).get("value", 0)),
            },
        ]
        overview_stat_rows = []
    elif build_overview:
        raw_max_hp = raw_stats.get("max_hp")
        quick_row_1 = [
            {"label": "Current HP", "value": f"{int(vitals.get('current_hp') or 0)} / {numeric_display('stats.max_hp', stats.get('max_hp'), raw_max_hp)}"},
            {"label": "Temp HP", "value": str(int(vitals.get("temp_hp") or 0))},
            {"label": "Hit Dice", "value": str(hit_dice.get("value") or "--")},
        ]
        quick_row_2 = [
            {"label": "Armor Class", "value": numeric_display("stats.armor_class", stats.get("armor_class"), raw_stats.get("armor_class"))},
            {"label": "Initiative", "value": numeric_display("stats.initiative_bonus", stats.get("initiative_bonus"), raw_stats.get("initiative_bonus"), signed=True)},
            {"label": "Speed", "value": numeric_display("stats.speed", stats.get("speed"), raw_stats.get("speed"))},
        ]
        quick_row_3 = [
            {"label": "Proficiency", "value": numeric_display("stats.proficiency_bonus", stats.get("proficiency_bonus"), raw_stats.get("proficiency_bonus"), signed=True)},
            {"label": "Passive Perception", "value": numeric_display("stats.passive_perception", stats.get("passive_perception"), raw_stats.get("passive_perception"))},
            {"label": "Passive Insight", "value": numeric_display("stats.passive_insight", stats.get("passive_insight"), raw_stats.get("passive_insight"))},
            {"label": "Passive Investigation", "value": numeric_display("stats.passive_investigation", stats.get("passive_investigation"), raw_stats.get("passive_investigation"))},
        ]
        quick_row_4: list[dict[str, str]] = []
        exhaustion_level = max(0, min(6, int(state.get("exhaustion_level") or 0)))
        if exhaustion_level:
            quick_row_4.append(
                {
                    "label": "Exhaustion",
                    "value": f"{exhaustion_level}{' (fatal)' if exhaustion_level >= 6 else ''}",
                }
            )
        if stats.get("carrying_capacity") not in (None, ""):
            quick_row_4.append(
                {
                    "label": "Carrying Capacity",
                    "value": _format_weight_value(stats.get("carrying_capacity")) or "--",
                }
            )
        if stats.get("push_drag_lift") not in (None, ""):
            quick_row_4.append(
                {
                    "label": "Push / Drag / Lift",
                    "value": _format_weight_value(stats.get("push_drag_lift")) or "--",
                }
            )
        overview_stat_rows = [quick_row_1, quick_row_2, quick_row_3]
        if quick_row_4:
            overview_stat_rows.append(quick_row_4)
        overview_stats = [stat for row in overview_stat_rows for stat in row]
    death_save_summary = None
    death_saves = dict(vitals.get("death_saves") or {}) if build_overview else {}
    if build_overview and (
        int(death_saves.get("successes") or 0)
        or int(death_saves.get("failures") or 0)
    ):
        death_save_summary = (
            f"{int(death_saves.get('successes') or 0)} success"
            f"{'' if int(death_saves.get('successes') or 0) == 1 else 'es'}, "
            f"{int(death_saves.get('failures') or 0)} failure"
            f"{'' if int(death_saves.get('failures') or 0) == 1 else 's'}"
        )

    build_ability_skill_projection = build_abilities_skills
    abilities = []
    ability_scores = dict(stats.get("ability_scores") or {})
    for ability_key, legacy_key, ability_name in (
        ABILITY_ORDER if build_ability_skill_projection else ()
    ):
        ability = resolve_ability_score_payload(ability_scores, ability_key, legacy_key)
        raw_ability = resolve_ability_score_payload(
            dict(raw_stats.get("ability_scores") or {}), ability_key, legacy_key
        )
        ability_path = f"stats.ability_scores.{ability_key}"
        abilities.append(
            {
                "key": ability_key,
                "abbr": ability_key.upper(),
                "name": ability_name,
                "score": ability.get("score"),
                "score_label": numeric_display(f"{ability_path}.score", ability.get("score"), raw_ability.get("score")),
                "modifier": numeric_display(f"{ability_path}.modifier", ability.get("modifier"), raw_ability.get("modifier"), signed=True),
                "save_bonus": numeric_display(f"{ability_path}.save_bonus", ability.get("save_bonus"), raw_ability.get("save_bonus"), signed=True),
                "authority_status": numeric_status(f"{ability_path}.score")["status"],
            }
        )

    raw_skill_lookup = {
        str(row.get("name") or "").strip().casefold(): row
        for row in list(record.definition.skills or []) if isinstance(row, dict)
    }
    skills = [
        {
            "name": str(skill.get("name") or "Skill"),
            "bonus": numeric_display(
                f"skills.{str(skill.get('name') or '').strip().casefold()}",
                skill.get("bonus"),
                raw_skill_lookup.get(str(skill.get('name') or '').strip().casefold(), {}).get("bonus"),
                signed=True,
            ),
            "proficiency_label": (
                humanize_value(skill.get("proficiency_level"))
                if (skill.get("proficiency_level") not in (None, "")
                    and not numeric_status(f"skills.{str(skill.get('name') or '').strip().casefold()}")["needs_repair"])
                else numeric_status(f"skills.{str(skill.get('name') or '').strip().casefold()}")["status"]
            ),
            "is_proficient": (
                str(skill.get("proficiency_level") or "none") != "none"
                and not numeric_status(f"skills.{str(skill.get('name') or '').strip().casefold()}")["needs_repair"]
            ),
            "authority_status": numeric_status(f"skills.{str(skill.get('name') or '').strip().casefold()}")["status"],
            "ability_key": SKILL_ABILITY_KEYS.get(normalize_lookup(str(skill.get("name") or ""))),
        }
        for skill in (
            sorted(
                list(definition.skills or []),
                key=lambda item: str(item.get("name") or "").lower(),
            )
            if build_ability_skill_projection
            else []
        )
    ]
    ability_skills_map: dict[str, list[dict[str, Any]]] = {
        str(ability.get("key") or ""): [] for ability in abilities
    }
    for skill in skills:
        ability_key = str(skill.get("ability_key") or "")
        if ability_key in ability_skills_map:
            ability_skills_map[ability_key].append(skill)
    for ability in abilities:
        ability["skills"] = ability_skills_map.get(str(ability.get("key") or ""), [])

    proficiencies = dict(definition.proficiencies or {})
    proficiency_groups = (
        _present_dnd_proficiency_groups(proficiencies)
        if build_ability_skill_projection
        else []
    )

    resources = []
    for resource in (sorted(
        list(state.get("resources") or []),
        key=lambda item: (int(item.get("display_order") or 0),
                          str(item.get("label") or "").lower()),
    ) if build_resources else []):
        resource_id = str(resource.get("id") or "")
        if resource_id in retired_tracker_ids:
            continue
        status = numeric_status(f"resource:{resource_id}", resource=True)
        raw_max = resource.get("max")
        can_edit = not status["needs_repair"]
        resources.append({
            "id": resource_id,
            "label": str(resource.get("label") or "Resource"),
            "current": int(resource["current"]) if can_edit and resource.get("current") is not None else None,
            "max": int(raw_max) if can_edit and raw_max is not None else None,
            "raw_max": raw_max if can_edit else None,
            "value": summarize_resource_value(resource) if can_edit else status["status"],
            "reset_on": str(resource.get("reset_on") or "") if can_edit else "",
            "reset_label": humanize_value(resource.get("reset_on")) if can_edit else status["status"],
            "is_manual": str(resource.get("reset_on") or "").lower() in {"manual", "other"},
            "notes": str(resource.get("notes") or "").strip(),
            "authority_status": status["status"],
            "can_edit": can_edit,
        })

    spellcasting_payload = dict(definition.spellcasting or {}) if build_spellcasting else {}
    wizard_rule_notes = []
    if build_spellcasting and source_authority is not None and source_authority.wizard_rule_context_json:
        for context in json.loads(source_authority.wizard_rule_context_json).values():
            budget = context.get("recovery_budget")
            if type(budget) is int and budget > 0:
                wizard_rule_notes.append(
                    f"Arcane Recovery: after a short rest, recover expended slots totaling up to {budget} spell levels; "
                    "each slot must be below level 6. This budget is separate from the use tracker. Recovery is table managed.")
    from .character_spell_grants import has_native_grants
    native_choice_accounting = build_spellcasting and has_native_grants(record.definition)
    # Use the rebuilt authority, never a copied/imported projection field.
    native_choice_ledger = (
        mechanics_projection.get("display_spell_choice_ledger", source_authority.spell_choice_ledger)
        if native_choice_accounting and source_authority is not None
        else {"choices": [], "pools": []}
    )

    def native_pool(row_id: str, kind: str) -> dict[str, Any] | None:
        pools = [pool for pool in native_choice_ledger["pools"]
                 if pool["class_row_id"] == row_id and pool["kind"] == kind]
        return pools[0] if len(pools) == 1 else None

    def native_pool_count(row_id: str, kind: str, label: str) -> dict[str, str]:
        pool = native_pool(row_id, kind)
        if (pool is None or pool["status"] != "KNOWN"
                or pool["occupancy"] is None):
            return {"label": label, "value": "UNKNOWN"}
        value = str(pool["occupancy"])
        if pool["allowance"] is not None:
            value += "/" + str(pool["allowance"])
        return {"label": label, "value": value}

    spellcasting = None
    slot_lanes = (
        spell_slot_lanes_from_spellcasting(spellcasting_payload)
        if build_spellcasting
        else []
    )
    if build_spellcasting and (spellcasting_payload.get("spells") or slot_lanes or state.get("spell_slot_grants")):
        slot_pools = deepcopy(mechanics_projection["slot_contributions"])

        class_spell_rows = _display_class_spell_rows(
            campaign, definition, spellcasting_payload, systems_service=systems_service,
        )
        source_spell_rows = [
            {
                "class_row_id": str(dict(row or {}).get("source_row_id") or "").strip(),
                "class_name": str(dict(row or {}).get("title") or "").strip() or "Feature spells",
                "level": 0,
                "spellcasting_ability": str(
                    dict(row or {}).get("spellcasting_ability")
                    or ""
                ).strip(),
                "spell_save_dc": dict(row or {}).get("spell_save_dc"),
                "spell_attack_bonus": dict(row or {}).get("spell_attack_bonus"),
                "spell_metric_notes": list(dict(row or {}).get("spell_metric_notes") or []),
                "spell_mode": str(dict(row or {}).get("spell_mode") or "").strip(),
                "row_kind": str(dict(row or {}).get("source_row_kind") or "source").strip() or "source",
            }
            for row in list(spellcasting_payload.get("source_rows") or [])
            if str(dict(row or {}).get("source_row_id") or "").strip()
        ]
        spell_rows = class_spell_rows + source_spell_rows
        spell_rows_by_id = {
            str(row.get("class_row_id") or "").strip(): dict(row or {})
            for row in spell_rows
            if str(row.get("class_row_id") or "").strip()
        }
        effective_source_spell_rows: set[str] = set()
        review_source_spell_rows: set[str] = set()
        for row_spell in list(spellcasting_payload.get("spells") or []):
            if not isinstance(row_spell, dict):
                continue
            source_row_id = str(row_spell.get("spell_source_row_id") or "").strip()
            source_row = spell_rows_by_id.get(source_row_id) or {}
            if not source_row or str(source_row.get("row_kind") or "class").strip() == "class":
                continue
            status = str(row_spell.get("authority_status") or "VERIFIED").strip().upper()
            if (row_spell.get("item_spell_review_only")
                    or row_spell.get("spell_source_review_only")
                    or status not in {"VERIFIED", "MANUAL"}):
                review_source_spell_rows.add(source_row_id)
            else:
                effective_source_spell_rows.add(source_row_id)
        if len(class_spell_rows) > 1 and len(slot_pools) == 1 and not bool((slot_pools[0] or {}).get("shared")):
            slot_pools[0]["shared"] = True
            slot_pools[0]["title"] = "Shared spell slots"

        spells_by_row_id: dict[str, list[dict[str, Any]]] = {
            str(row.get("class_row_id") or "").strip(): []
            for row in spell_rows
            if str(row.get("class_row_id") or "").strip()
        }
        review_source_spells_by_row_id: dict[str, list[dict[str, Any]]] = {}
        fallback_row_id = (
            str((class_spell_rows[0] or {}).get("class_row_id") or "").strip()
            if len(class_spell_rows) == 1
            else ""
        )
        for spell in (
            ()
            if build_spellcasting_summary_only
            else list(spellcasting_payload.get("spells") or [])
        ):
            linked_systems_entry = resolve_linked_systems_entry(
                campaign,
                dict(spell or {}),
                systems_service=systems_service,
            )
            linked_systems_metadata = dict(getattr(linked_systems_entry, "metadata", None) or {})
            spell_level = spell_presentation_level(
                dict(spell or {}),
                linked_systems_metadata=linked_systems_metadata,
            )
            description_html = (
                resolve_spell_description_html(
                    campaign,
                    spell,
                    systems_service=systems_service,
                    campaign_page_records=campaign_page_records,
                )
                if build_character_entry_href(
                    campaign.slug,
                    systems_ref=spell.get("systems_ref"),
                    page_ref=spell.get("page_ref"),
                )
                else ""
            )
            at_higher_levels = spell_payload_higher_level_text(
                dict(spell or {}),
                linked_systems_entry=linked_systems_entry,
                linked_systems_metadata=linked_systems_metadata,
            )
            authority_status = str(
                spell.get("authority_status") or ("NEEDS REPAIR" if source_authority is not None else "VERIFIED")
            ).strip().upper()
            player_status = "NEEDS REPAIR" if authority_status == "NEEDS ATTENTION" else authority_status
            authority_note = (
                "Source needs repair; use this spell with your GM. Automatic benefits are unavailable."
                if authority_status == "NEEDS ATTENTION"
                else str(spell.get("authority_note") or "").strip()
            )
            if player_status == "NEEDS REPAIR" and not authority_note:
                authority_note = "Source needs repair; use this spell with your GM. Automatic benefits are unavailable."
            verified_source = authority_status == "VERIFIED"
            always_prepared = verified_source and bool(spell.get("is_always_prepared"))
            badges = []
            if authority_status in {"NEEDS REPAIR", "NEEDS ATTENTION", "MANUAL"}:
                badges.append(player_status)
            if verified_source and bool(spell.get("is_bonus_known")):
                badges.append("Feature granted")
            if always_prepared:
                badges.append("Always prepared")
            if bool(spell.get("is_ritual")):
                badges.append("Ritual")
            elif bool(linked_systems_metadata.get("ritual")):
                badges.append("Ritual tag")
            if spell_payload_has_concentration(dict(spell or {}), linked_systems_metadata=linked_systems_metadata):
                badges.append("Concentration")
            access_badge = _spell_access_badge_label(dict(spell or {})) if verified_source else ""
            native_choice_projection = spell.get("native_grant_projection") is True
            counted_class_choice = spell.get("grant_class_choice_counted") is True
            if native_choice_projection and not counted_class_choice and access_badge == "Known":
                access_badge = ""
            if access_badge and access_badge not in badges:
                badges.append(access_badge)
            mark = str(spell.get("mark") or "").strip()
            if (verified_source and mark and mark not in badges
                    and not (native_choice_projection and not counted_class_choice and mark == "Known")):
                badges.append(mark)
            historical_mark = (
                str(spell.get("historical_mark") or "").strip()
                if authority_status in {"NEEDS REPAIR", "NEEDS ATTENTION"} else ""
            )
            if historical_mark:
                badges.append(f"Saved {historical_mark} (historical)")
            source_label = str(spell.get("grant_source_label") or spell.get("source") or "").strip()
            management_note = ""
            if authority_note:
                management_note = (
                    f"Saved {historical_mark} mark (historical; not an active choice). {authority_note}"
                    if historical_mark else authority_note
                )
            elif always_prepared and source_label:
                management_note = f"Always prepared from {source_label}."
            elif verified_source and bool(spell.get("is_bonus_known")) and source_label:
                management_note = f"Granted by {source_label}."

            spell_href = build_character_entry_href(
                campaign.slug,
                systems_ref=spell.get("systems_ref"),
                page_ref=spell.get("page_ref"),
            )
            metric_presentation = None
            if source_authority is not None:
                from .character_spell_metrics import spell_attack_save_presentation
                metric_presentation = spell_attack_save_presentation(
                    mechanics_projection.get("spell_metric_presentations", {}), spell)
            presented_spell = (
                {
                    "name": str(spell.get("name") or "Spell"),
                    "href": spell_href,
                    "description_html": description_html,
                    "level": spell_level,
                    "level_sort": spell_level if spell_level is not None else 99,
                    "level_label": spell_presentation_level_label(spell_level),
                    "level_section_title": spell_presentation_level_section_title(spell_level),
                    "school": spell_presentation_school(
                        dict(spell or {}),
                        linked_systems_metadata=linked_systems_metadata,
                    ),
                    "casting_time": str(spell.get("casting_time") or "--"),
                    "range": str(spell.get("range") or "--"),
                    "duration": str(spell.get("duration") or "--"),
                    "components": str(spell.get("components") or "--"),
                    "save_or_hit": (metric_presentation["label"] if metric_presentation is not None
                                    else str(spell.get("save_or_hit") or "--")),
                    "spell_metric_presentation": deepcopy(metric_presentation),
                    "source": str(spell.get("source") or "").strip(),
                    "reference": str(spell.get("reference") or "").strip(),
                    "badges": badges,
                    "authority_status": player_status,
                    "authority_note": authority_note,
                    "historical_mark": historical_mark,
                    "native_grant_projection": native_choice_projection,
                    "grant_class_choice_counted": counted_class_choice,
                    "grant_class_choice_state": spell.get("grant_class_choice_state"),
                    "class_row_id": str(
                        spell.get("class_row_id") or spell.get("spell_source_row_id") or fallback_row_id
                    ).strip(),
                    "management_note": management_note,
                    "wizard_ritual_note": str(spell.get("wizard_ritual_note") or ""),
                    "spell_property_base": deepcopy(spell.get("spell_property_base")),
                    "spell_property_origins": deepcopy(list(spell.get("spell_property_origins") or [])),
                    "casting_time_options": list(spell.get("casting_time_options") or []),
                    "grant_origins": deepcopy(list(spell.get("grant_origins") or [])),
                    "casting_paths": deepcopy(list(spell.get("casting_paths") or [])),
                    "grant_unknown_observations": deepcopy(list(spell.get("grant_unknown_observations") or [])),
                    "is_upcastable": spell_payload_can_upcast(
                        dict(spell or {}),
                        spell_level=spell_level,
                        linked_systems_entry=linked_systems_entry,
                        description_html=description_html,
                    ),
                }
            )
            origin_details = []
            origins_by_id = {}
            for origin in presented_spell["grant_origins"]:
                if not isinstance(origin, dict):
                    continue
                source_ref = dict(origin.get("source_ref") or {})
                owners = [feature for feature in list(definition.features or [])
                          if isinstance(feature, dict) and (
                              feature.get("id") == origin.get("owner_id") or (
                                  source_ref.get("entry_key") and
                                  dict(feature.get("systems_ref") or {}).get("entry_key") == source_ref.get("entry_key")
                              ))]
                label = str(owners[0].get("name") or "Source feature") if len(owners) == 1 else "Source feature"
                origin_details.append({"label": label,
                    "status": str(origin.get("status") or "UNKNOWN"),
                    "occurrence": len(origin_details) + 1})
                origins_by_id[str(origin.get("id") or "")] = origin_details[-1]
            presented_spell["grant_origin_details"] = origin_details
            path_details = []
            for path in presented_spell["casting_paths"]:
                if not isinstance(path, dict):
                    continue
                usage = path.get("usage_ref")
                path_details.append({
                    "label": (origins_by_id.get(str(path.get("id") or "")) or {}).get("label", "Qualified spell source"),
                    "ability": str(path.get("ability") or "Ability unavailable"),
                    "resource": ("Existing class spell slots" if isinstance(usage, dict) and usage.get("kind") == "class_slots"
                                 else "Resource use is not automated for this option"),
                    "conditions": deepcopy(list(path.get("conditions") or [])),
                })
            presented_spell["casting_path_details"] = path_details
            historical_observations = []
            if presented_spell["grant_unknown_observations"]:
                saved_rows = [row for row in list((record.definition.spellcasting or {}).get("spells") or [])
                              if isinstance(row, dict) and row.get("id") == spell.get("id")]
                if len(saved_rows) == 1:
                    saved = saved_rows[0]
                    for key, label in (("is_always_prepared", "Always-prepared flag"),
                                       ("is_bonus_known", "Bonus-known flag"),
                                       ("base_is_always_prepared", "Base always-prepared flag"),
                                       ("base_is_bonus_known", "Base bonus-known flag"),
                                       ("mark", "Preparation mark")):
                        historical_observations.append({"label": label,
                            "value": json.dumps(saved[key], ensure_ascii=False, sort_keys=True) if key in saved else "MISSING"})
                    for key in ("always_prepared", "isAlwaysPrepared", "alwaysPrepared",
                                "bonus_known", "isBonusKnown", "bonusKnown", "base_mark"):
                        if key in saved:
                            historical_observations.append({"label": "Saved " + key,
                                "value": json.dumps(saved[key], ensure_ascii=False, sort_keys=True)})
            presented_spell["historical_grant_observations"] = historical_observations
            grant_notes = [presented_spell["management_note"]] if presented_spell["management_note"] else []
            choice_state = spell.get("grant_class_choice_state")
            if spell.get("native_grant_projection") is True:
                if choice_state == "retired":
                    badges.append("Class choice retired")
                    grant_notes.append("Class choice retired; independent feature origins remain available only when qualified.")
                elif choice_state == "active":
                    badges.append("Active class choice")
                    grant_notes.append(
                        "Active class choice; counts once against its qualified class pool."
                        if spell.get("grant_class_choice_counted") is True else
                        "Active class choice retained; current class capacity is UNKNOWN."
                    )
                elif choice_state == "UNKNOWN":
                    badges.append("Class choice UNKNOWN")
                    grant_notes.append("Class choice status UNKNOWN; saved observations do not confirm a selection or retirement.")
            for index, path in enumerate(path_details, start=1):
                grant_notes.append(f"Casting option {index} from {path['label']}: {path['ability']}; {path['resource']}.")
            if presented_spell["grant_unknown_observations"]:
                saved_note = "; ".join(f"{row['label']}: {row['value']}" for row in historical_observations)
                grant_notes.append("Historical grant origin UNKNOWN; these observations grant no additional benefit and do not prove another origin absent. " + saved_note)
            property_origins = presented_spell.get("spell_property_origins", [])
            presented_spell["spell_property_notes"] = [
                f"{origin.get('label') or 'Qualified source'}: range {origin.get('range_feet')} feet; "
                + ("active while wielded" if origin.get('active') and origin.get('kind') == 'item' else
                   "active" if origin.get('active') else "inactive" if origin.get('condition_known') else "condition unknown")
                for origin in property_origins]
            if any(dict(entry.get("observation", {}).get("systems_ref") or {}).get("entry_key")
                    == dict(spell.get("systems_ref") or {}).get("entry_key")
                    for entry in spellcasting_payload.get("spell_modifier_legacy_observations", [])):
                presented_spell["spell_property_notes"].append(
                    "The prior item-spell entry is preserved as history and grants no additional spell.")
            presented_spell["management_note"] = " ".join(grant_notes)
            if at_higher_levels:
                presented_spell["at_higher_levels"] = at_higher_levels
            target_row_id = str(presented_spell.get("class_row_id") or "").strip()
            row_payload = dict(spell_rows_by_id.get(target_row_id) or {})
            row_mode = str(row_payload.get("spell_mode") or "").strip()
            row_kind = str(row_payload.get("row_kind") or "class").strip() or "class"
            source_review_only = bool(
                spell.get("item_spell_review_only")
                or (row_kind != "class" and (spell.get("spell_source_review_only")
                    or authority_status not in {"VERIFIED", "MANUAL"}))
            )
            source_package_label = ""
            source_package_note = ""
            source_package_meta = ""
            source_package_key = ""
            source_package_kind_label = ""
            if row_kind != "class" and target_row_id and not source_review_only:
                source_package_label = str(row_payload.get("class_name") or "").strip()
                if row_kind == "feat":
                    source_package_kind_label = "Feat spells"
                    source_package_note = "Feat-granted spells stay read-only here in this slice."
                elif row_kind == "item":
                    source_package_kind_label = "Item spells"
                    source_package_note = "Item-granted spells stay read-only here in this slice."
                else:
                    source_package_kind_label = "Feature spells"
                    source_package_note = (
                        "Feature-granted spell packages are preserved on the sheet here, "
                        "but stay read-only in this slice."
                    )
                source_package_key = f"{target_row_id}:{source_package_label}"
            elif source_label and bool(spell.get("is_bonus_known")):
                source_package_label = source_label
                source_package_note = management_note
                source_package_key = f"{target_row_id}:{source_label}"
            if source_package_label:
                stat_line = spellcasting_stat_line(
                    str(row_payload.get("spellcasting_ability") or "").strip(),
                    row_payload.get("spell_save_dc"),
                    row_payload.get("spell_attack_bonus"),
                )
                source_package_meta = " | ".join(
                    part for part in (source_package_kind_label, stat_line) if part
                )
            presented_spell["source_package_label"] = source_package_label
            presented_spell["source_package_note"] = source_package_note
            presented_spell["source_package_meta"] = source_package_meta
            presented_spell["source_package_key"] = source_package_key
            if presented_spell["is_upcastable"] and "Upcast" not in badges:
                badges.append("Upcast")
            spell_action_state = project_spell_action_state(
                spell=dict(spell or {}),
                row_payload=row_payload,
                spell_level=spell_level,
                mark=mark,
                always_prepared=always_prepared,
            )
            if native_choice_accounting and row_kind == "class":
                # Match the manager's exact pool gate. Full occupancy does not
                # prevent Unprepare; missing/ambiguous authority grants no action.
                prepared_pool = native_pool(target_row_id, "prepared")
                spell_action_state["can_toggle_prepared"] = bool(
                    spell_action_state.get("can_toggle_prepared")
                    and prepared_pool is not None
                    and prepared_pool["status"] == "KNOWN"
                )
            if authority_status in {"NEEDS REPAIR", "NEEDS ATTENTION", "MANUAL"}:
                spell_action_state["can_show_in_current_view"] = True
            if authority_status in {"NEEDS REPAIR", "NEEDS ATTENTION"} or source_review_only:
                spell_action_state["can_toggle_prepared"] = False
                spell_action_state["can_remove"] = False
                spell_action_state["is_prepared"] = False
                spell_action_state["is_fixed"] = False
            presented_spell.update(spell_action_state)
            presented_spell["remove_label"] = (
                "" if not spell_action_state.get("can_remove") else "Remove class choice"
                if spell_action_state.get("can_remove_class_choice") else _presented_spell_remove_label(
                    mode=row_mode,
                    is_cantrip=bool(spell_action_state.get("is_cantrip")),
                    is_prepared=bool(spell_action_state.get("is_prepared")),
                )
            )
            if spell.get("item_spell_review_only") and row_kind == "class":
                spells_by_row_id.setdefault("", []).append(presented_spell)
            elif source_review_only and row_kind != "class" and target_row_id in spells_by_row_id:
                review_source_spells_by_row_id.setdefault(target_row_id, []).append(presented_spell)
            elif target_row_id and target_row_id in spells_by_row_id:
                spells_by_row_id[target_row_id].append(presented_spell)
            else:
                spells_by_row_id.setdefault("", []).append(presented_spell)

        current_row_sections = []
        preparation_row_sections = []
        for row in spell_rows:
            row_id = str(row.get("class_row_id") or "").strip()
            row_spells = list(spells_by_row_id.get(row_id) or [])
            review_source_spells = list(review_source_spells_by_row_id.get(row_id) or [])
            source_row = str(row.get("row_kind") or "class").strip() != "class"
            has_effective_source_spell = row_id in effective_source_spell_rows
            current_spells = [
                dict(spell)
                for spell in row_spells
                if bool(spell.get("can_show_in_current_view"))
            ]
            preparation_row_mode = str(row.get("row_kind") or "class").strip() == "class" and str(
                row.get("spell_mode") or ""
            ).strip() in {"prepared", "wizard"}
            preparation_spells = list(row_spells) if preparation_row_mode else []

            row_common_fields = {
                "class_row_id": row_id,
                "title": (
                    f"{row.get('class_name')} {int(row.get('level') or 0)}"
                    if int(row.get("level") or 0) > 0
                    else str(row.get("class_name") or "Spellcasting").strip()
                ),
                "spellcasting_ability": (
                    str(row.get("spellcasting_ability") or "").strip()
                    if not source_row or has_effective_source_spell else ""
                ),
                "spell_save_dc": (
                    row.get("spell_save_dc") if not source_row or has_effective_source_spell else None
                ),
                "spell_attack_bonus": (
                    format_signed(row.get("spell_attack_bonus"))
                    if not source_row or has_effective_source_spell else ""
                ),
                "spell_metric_notes": (
                    list(row.get("spell_metric_notes") or [])
                    if not source_row or has_effective_source_spell else []
                ),
                "row_kind": str(row.get("row_kind") or "class").strip() or "class",
                "spell_mode": str(row.get("spell_mode") or "").strip(),
            }

            current_counts = []
            effective_current_spells = [
                spell for spell in current_spells
                if str(spell.get("authority_status") or "VERIFIED").strip().upper()
                in {"VERIFIED", "MANUAL"}
            ]
            cantrip_count = sum(
                1 for spell in effective_current_spells if "Cantrip" in list(spell.get("badges") or [])
            )
            prepared_count = sum(1 for spell in effective_current_spells if bool(spell.get("is_prepared")))
            spellbook_count = sum(
                1 for spell in effective_current_spells if any("Spellbook" in badge for badge in list(spell.get("badges") or []))
            )
            ritual_book_count = sum(
                1 for spell in effective_current_spells if any("Ritual book" in badge for badge in list(spell.get("badges") or []))
            )
            known_count = sum(
                1 for spell in effective_current_spells
                if (spell.get("grant_class_choice_counted") is True
                    if spell.get("native_grant_projection") is True
                    else "Known" in list(spell.get("badges") or []))
            )
            if native_choice_accounting and not source_row:
                current_counts.append(native_pool_count(row_id, "cantrip", "Cantrips"))
            elif cantrip_count:
                current_counts.append({"label": "Cantrips", "value": str(cantrip_count)})
            if str(row.get("row_kind") or "class").strip() != "class":
                if str(row.get("spell_mode") or "").strip() == "ritual_book":
                    if effective_current_spells:
                        current_counts.append(
                            {"label": "Ritual book spells", "value": str(ritual_book_count or len(effective_current_spells))}
                        )
                elif effective_current_spells:
                    current_counts.append({"label": "Feature spells", "value": str(len(effective_current_spells))})
            elif native_choice_accounting:
                pool_labels = {
                    "known": (("known", "Known spells"),),
                    "wizard": (("prepared", "Prepared spells"), ("spellbook", "Spellbook spells")),
                    "prepared": (("prepared", "Prepared spells"),),
                }
                for kind, label in pool_labels.get(row_common_fields["spell_mode"], ()):
                    current_counts.append(native_pool_count(row_id, kind, label))
            elif str(row.get("spell_mode") or "").strip() == "known" and known_count:
                current_counts.append({"label": "Known spells", "value": str(known_count)})
            elif str(row.get("spell_mode") or "").strip() == "prepared" and prepared_count:
                current_counts.append({"label": "Prepared spells", "value": str(prepared_count)})
            elif str(row.get("spell_mode") or "").strip() == "wizard":
                if prepared_count:
                    current_counts.append({"label": "Prepared spells", "value": str(prepared_count)})
                if spellbook_count:
                    current_counts.append({"label": "Spellbook spells", "value": str(spellbook_count)})
            elif str(row.get("spell_mode") or "").strip() == "ritual_book":
                current_counts.append({"label": "Ritual book spells", "value": str(ritual_book_count)})

            if not (source_row and row_id in review_source_spell_rows and not has_effective_source_spell):
                current_row_sections.append(
                    {
                        **row_common_fields,
                        "counts": current_counts,
                        "spells": current_spells,
                        "spell_level_sections": spell_level_sections(
                            current_spells,
                            suppress_always_prepared_source_package=True,
                        ),
                    }
                )
            if row_id in review_source_spell_rows:
                review_current_spells = [
                    dict(spell) for spell in review_source_spells
                    if bool(spell.get("can_show_in_current_view"))
                ]
                current_row_sections.append({
                    **row_common_fields,
                    "review_only": True,
                    "title": f"{row_common_fields['title']} — spells needing review",
                    "spellcasting_ability": "",
                    "spell_save_dc": None,
                    "spell_attack_bonus": "",
                    "spell_metric_notes": [],
                    "counts": [],
                    "spells": review_current_spells,
                    "spell_level_sections": spell_level_sections(
                        review_current_spells,
                        suppress_always_prepared_source_package=True,
                    ),
                })
            if preparation_row_mode:
                effective_preparation_spells = [
                    spell for spell in preparation_spells
                    if str(spell.get("authority_status") or "VERIFIED").strip().upper()
                    in {"VERIFIED", "MANUAL"}
                ]
                preparation_counts = []
                prep_cantrip_count = sum(
                    1 for spell in effective_preparation_spells if "Cantrip" in list(spell.get("badges") or [])
                )
                prep_prepared_count = sum(
                    1 for spell in effective_preparation_spells if any("Prepared" in badge for badge in list(spell.get("badges") or []))
                )
                prep_fixed_count = sum(
                    1 for spell in effective_preparation_spells
                    if "Always prepared" in list(spell.get("badges") or []) or "Feature granted" in list(spell.get("badges") or [])
                )
                if native_choice_accounting:
                    preparation_counts.append(native_pool_count(row_id, "cantrip", "Cantrips"))
                    preparation_counts.append(native_pool_count(row_id, "prepared", "Prepared spells"))
                    if row_common_fields["spell_mode"] == "wizard":
                        preparation_counts.append(native_pool_count(row_id, "spellbook", "Spellbook spells"))
                elif prep_cantrip_count:
                    preparation_counts.append({"label": "Cantrips", "value": str(prep_cantrip_count)})
                if not native_choice_accounting and prep_prepared_count:
                    preparation_counts.append({"label": "Prepared spells", "value": str(prep_prepared_count)})
                if prep_fixed_count:
                    preparation_counts.append({"label": "Fixed feature spells", "value": str(prep_fixed_count)})
                preparation_row_sections.append(
                    {
                        **row_common_fields,
                        "counts": preparation_counts,
                        "spells": preparation_spells,
                        "spell_level_sections": spell_level_sections(
                            preparation_spells,
                            suppress_always_prepared_source_package=True,
                        ),
                    }
                )
        if list(spells_by_row_id.get("") or []):
            unassigned_spells = list(spells_by_row_id.get("") or [])
            unassigned_row_fields = {
                "class_row_id": "",
                "title": "Unassigned spells",
                "spellcasting_ability": "",
                "spell_save_dc": None,
                "spell_attack_bonus": "",
                "row_kind": "class",
                "spell_mode": "",
            }
            current_spells = [
                dict(spell)
                for spell in unassigned_spells
                if bool(spell.get("can_show_in_current_view"))
            ]
            current_row_sections.append(
                {
                    **unassigned_row_fields,
                    "counts": [],
                    "spells": current_spells,
                    "spell_level_sections": spell_level_sections(
                        current_spells,
                        suppress_always_prepared_source_package=True,
                    ),
                }
            )

        has_item_spell_review = any(
            isinstance(spell, dict) and spell.get("item_spell_review_only")
            for spell in list(spellcasting_payload.get("spells") or [])
        )
        if build_spellcasting_summary_only and has_item_spell_review:
            current_row_sections.append({
                "class_row_id": "item-spells-needing-repair",
                "title": "Item spells — Needs repair",
                "spellcasting_ability": "",
                "spell_save_dc": None,
                "spell_attack_bonus": "",
                "spell_metric_notes": [
                    "Saved item spell references need repair; automatic spell effects are unavailable."
                ],
                "row_kind": "item", "spell_mode": "",
            })
        elif build_spellcasting_summary_only and review_source_spells_by_row_id:
            current_row_sections.append({
                "class_row_id": "spell-references-needing-repair",
                "title": "Spell references — Needs repair",
                "spellcasting_ability": "", "spell_save_dc": None,
                "spell_attack_bonus": "",
                "spell_metric_notes": [
                    "Some saved spell references need source repair; automatic benefits are unavailable."
                ],
                "row_kind": "source", "spell_mode": "",
            })
        summary_row_sections = (
            [
                {
                    field: row.get(field, []) if field == "counts" else row[field]
                    for field in (
                        "class_row_id",
                        "title",
                        "spellcasting_ability",
                        "spell_save_dc",
                        "spell_attack_bonus",
                        "spell_metric_notes",
                        "row_kind",
                        "spell_mode",
                    ) + (("counts",) if native_choice_accounting else ())
                }
                for row in current_row_sections if not row.get("review_only")
            ]
            if build_spellcasting_summary_only
            else current_row_sections
        )
        from .character_flexible_casting import presentation as present_flexible_casting
        from .character_spell_slots import spell_slot_options_from_contributions
        spellcasting = {
            "slot_totals": deepcopy(mechanics_projection["slot_totals"]),
            "flexible_casting": present_flexible_casting(source_authority, state,
                spell_slot_options_from_contributions(slot_pools)),
            "spell_modifier_legacy_observations": deepcopy(spellcasting_payload.get("spell_modifier_legacy_observations", [])),
            "spell_property_diagnostics": deepcopy(spellcasting_payload.get("spell_property_diagnostics", [])),
            **({"native_choice_ledger": deepcopy(native_choice_ledger)} if native_choice_accounting else {}),
            "spellcasting_class": str(spellcasting_payload.get("spellcasting_class") or ""),
            "spellcasting_ability": str(spellcasting_payload.get("spellcasting_ability") or ""),
            "spell_save_dc": spellcasting_payload.get("spell_save_dc"),
            "spell_attack_bonus": format_signed(spellcasting_payload.get("spell_attack_bonus")),
            "spell_metric_notes": list(spellcasting_payload.get("spell_metric_notes") or []),
            "current_rule_notes": wizard_rule_notes,
            "slots": list((slot_pools[0] or {}).get("slots") or []) if len(slot_pools) == 1 else [],
            "slots_title": str((slot_pools[0] or {}).get("title") or "Spell slots") if len(slot_pools) == 1 else "",
            "slot_pools": slot_pools,
            "multiclass_summary": (
                "Shared spell slots are shown once below, with spells grouped by class row."
                if len(class_spell_rows) > 1 and len(slot_pools) == 1 and bool((slot_pools[0] or {}).get("shared"))
                else (
                    "Spell slot pools are shown below, with spells grouped by class row."
                    if len(class_spell_rows) > 1 and len(slot_pools) > 1
                    else "Spell slots are shown below, with spells grouped by class row."
                )
            ),
            "row_sections": summary_row_sections,
            "current_row_sections": (
                [] if build_spellcasting_summary_only else current_row_sections
            ),
            "preparation_row_sections": (
                [] if build_spellcasting_summary_only else preparation_row_sections
            ),
            "is_multiclass": len(class_spell_rows) > 1,
        }

    recipe_view = mechanics_projection.get("artificer_recipe_view", {})
    feature_groups = (present_dnd_feature_groups(
        campaign, definition, state, systems_service=systems_service,
        campaign_page_records=campaign_page_records, source_authority=source_authority,
        feature_values=mechanics_projection.get("feature_value_presentations", {}),
        parent_facets=mechanics_projection.get("parent_facet_presentations", {}),
        background_features=mechanics_projection.get("background_feature_projections", []),
        recipe_view=recipe_view,
        arcane_armor_state=arcane_armor_state,
        assignment_view=mechanics_projection.get("artificer_assignment_view", {}),
        capacity_resource_roles=capacity_resource_roles,
    ) if build_features else [])

    attacks = []
    hidden_attacks: list[dict[str, str]] = []
    for projected_attack in (
        list(mechanics_projection.get("attack_visibility") or [])
        if build_attacks
        else []
    ):
        attack = dict(projected_attack.get("attack") or {})
        attack_name = str(attack.get("name") or "Attack")
        attack_href = build_character_entry_href(
            campaign.slug,
            systems_ref=attack.get("systems_ref"),
            page_ref=attack.get("page_ref"),
        )
        if bool(projected_attack.get("hidden")):
            hidden_attacks.append(
                {
                    "name": attack_name,
                    "href": attack_href,
                }
            )
            continue
        raw_attack_bonus = attack.get("attack_bonus")
        attack_bonus = format_signed(raw_attack_bonus) if raw_attack_bonus not in {"", None} else ""
        damage = str(attack.get("damage") or "").strip()
        attacks.append(
            {
                "name": attack_name,
                "href": attack_href,
                "attack_bonus": attack_bonus,
                "damage": damage,
                "damage_type": str(attack.get("damage_type") or "").strip(),
                "category": humanize_value(attack.get("category")),
                "notes": " ".join(part for part in (str(attack.get("notes") or "").strip(),
                    str(projected_attack.get("availability_reason") or "").strip()) if part),
                "available": projected_attack.get("available", True),
                "linked_item_refs": list(projected_attack.get("linked_item_refs") or []),
                "is_equipped": projected_attack.get("is_equipped"),
            }
        )

    attack_reminders = [
        dict(item or {}) for item in list(mechanics_projection.get("attack_reminders") or [])
    ]
    defensive_rules = [
        dict(item or {}) for item in list(mechanics_projection.get("defensive_rules") or [])
    ]
    item_use_actions = [
        dict(item or {}) for item in list(mechanics_projection.get("item_use_actions") or [])
    ]
    if source_authority is not None:
        for action in item_use_actions:
            options = []
            for option in list(action.get("slot_options") or []):
                lane_id = normalize_spell_slot_lane_id(option.get("slot_lane_id"))
                level = option.get("level")
                safe = numeric_status(f"spell_slot:{lane_id}:{level}", resource=True)
                if not safe["needs_repair"]:
                    options.append(option)
            if len(options) != len(list(action.get("slot_options") or [])):
                action["slot_options"] = options
                if not any(int(option.get("available") or 0) > 0 for option in options):
                    action["enabled"] = False
                    action["disabled_reason"] = "Spell slot owner needs manager repair before this action."
    projection_warnings = [
        dict(item or {}) for item in list(mechanics_projection.get("projection_warnings") or [])
    ]

    from .character_item_casting import external_spell_references, modes_for_item
    from .character_item_actions import presentation as noncasting_item_presentation, conditional_notes
    from .character_item_prepared import presentation as prepared_item_presentation
    from .character_item_storage import present_storage
    from flask import has_request_context
    from .auth import can_manage_campaign_content
    inventory = []
    capability_entries = {entry["physical_id"]: entry for entry in source_authority.item_capability_entries(record.definition)} if source_authority is not None and build_inventory else {}
    external_choices = ()
    if (include_inventory_management_choices and has_request_context()
            and any(entry["capability"].get("storage") for entry in capability_entries.values())
            and can_manage_campaign_content(campaign.slug)):
        external_choices = external_spell_references(campaign.slug, systems_service)
    from .character_equipment_activation import effective_inventory_rows
    for item in effective_inventory_rows(record.definition, state) if build_inventory else []:
        item_ref = str(item.get("catalog_ref") or item.get("id") or "").strip()
        inventory_item_id = str(item.get("id") or "").strip()
        charge_status = numeric_status(f"item_charge:{inventory_item_id}", resource=True)
        charge_safe = not charge_status["needs_repair"]
        definition_item = equipment_catalog_lookup.get(item_ref, {})
        capability_entry = capability_entries.get(inventory_item_id)
        item_uses_rule = None
        capability_notes = conditional_notes(capability_entry)
        if capability_entry is not None:
            capability = capability_entry["capability"]
            counter = capability.get("counter")
            if counter is not None:
                item_uses_rule = {"maximum": counter["maximum"], "known": charge_safe,
                    "reset_label": "Long rest" if counter["reset_on"] == "long_rest" else "Short rest",
                    "can_admit": item.get("charges_current") is None and item.get("charges_max") is None}
            if capability.get("focus"):
                capability_notes.append("Spellcasting focus; component and hand requirements are table managed.")
            action = capability.get("self_action")
            if action is not None:
                capability_notes.append(f"Action while within {action['distance_feet']} feet: voluntarily fall asleep. Table managed; no limited use spent.")
            passive = capability.get("passive")
            if passive is not None and passive["hit_die_recovery_bonus"]:
                capability_notes.append(f"While attuned, recover {passive['hit_die_recovery_bonus']} extra Hit Die on a long rest, capped by missing dice.")
        href = build_character_entry_href(
            campaign.slug,
            systems_ref=definition_item.get("systems_ref"),
            page_ref=definition_item.get("page_ref"),
        )
        inventory.append(
            {
                "id": inventory_item_id,
                "item_ref": item_ref,
                "name": str(item.get("name") or "Item"),
                "href": href,
                "description_html": (
                    resolve_item_description_html(
                        campaign,
                        definition_item,
                        systems_service=systems_service,
                        campaign_page_records=campaign_page_records,
                    )
                    if href
                    else ""
                ),
                "quantity": int(item.get("quantity") or 0),
                "weight": str(item.get("weight") or "").strip(),
                "notes": str(item.get("notes") or "").strip(),
                "tags": [str(tag).strip() for tag in list(item.get("tags") or []) if str(tag).strip()],
                "is_equipped": bool(item.get("is_equipped", False)),
                "is_attuned": bool(item.get("is_attuned", False)),
                "charges_current": item.get("charges_current") if charge_safe else None,
                "charges_max": item.get("charges_max") if charge_safe else None,
                "charges_raw_current": item.get("charges_current"),
                "charges_raw_max": item.get("charges_max"),
                "charges_authority_status": charge_status["status"],
                "item_uses_rule": item_uses_rule,
                "item_capability_notes": capability_notes,
                "item_noncasting_action": noncasting_item_presentation(source_authority, record.definition, capability_entry),
                "prepared_ammunition": prepared_item_presentation(state, record.definition, source_authority, capability_entry, inventory_item_id),
                "item_casting_modes": (modes_for_item(
                    source_authority, record.definition, state, capability_entry)
                    if capability_entry is not None and capability_entry["capability"].get("schema_version") == 2 else []),
                "spell_storage": (present_storage(
                    state, record.definition, source_authority, capability_entry,
                    external_choices=external_choices)
                    if capability_entry is not None and capability_entry["capability"].get("storage") else None),
                "charges_label": (
                    f"{item.get('charges_current')} / {item.get('charges_max')}"
                    if charge_safe else
                    f"Raw {item.get('charges_current')} / {item.get('charges_max')} · {charge_status['status']}"
                ) if item.get("charges_current") is not None or item.get("charges_max") is not None else "",
                "active_infusions": [dict(value) for value in list(item.get("active_infusions") or []) if isinstance(value, dict)],
            }
        )

    currency_payload = dict(state.get("currency") or {}) if build_inventory else {}
    currency = [
        {
            "label": label.upper(),
            "amount": int(currency_payload.get(label) or 0),
            "key": label,
            "description": "",
        }
        for label in ("cp", "sp", "ep", "gp", "pp")
    ]
    other_currency = [str(item).strip() for item in list(currency_payload.get("other") or []) if str(item).strip()]

    definition_payload = definition.to_dict() if build_notes else None
    if _notes_reference_inputs is not None and definition_payload is not None:
        _notes_reference_inputs.update(profile={key: profile.get(key) for key in
            ("biography_markdown", "personality_markdown")},
            reference_notes=deepcopy(definition_payload.get("reference_notes")))
    reference_sections = (
        build_reference_sections(
            campaign,
            definition_payload,
            state,
            include_player_notes=include_player_notes_section,
        )
        if build_notes
        else []
    )
    player_notes_markdown = (
        str(notes_payload.get("player_notes_markdown") or "")
        if build_notes
        else ""
    )
    physical_description_markdown = (
        str(notes_payload.get("physical_description_markdown") or "")
        if build_personal
        else ""
    )
    personal_background_markdown = (
        str(notes_payload.get("background_markdown") or "")
        if build_personal
        else ""
    )

    class_level_href = build_systems_entry_href(
        campaign.slug,
        profile_primary_class_ref(profile),
    )
    subclass_ref = profile_primary_subclass_ref(profile)
    subclass_label = profile_primary_subclass_name(profile)
    class_level_text = _present_character_class_level_text(definition)
    header_segments = [
        {
            "text": class_level_text,
            "href": class_level_href,
        }
    ]
    if subclass_label:
        header_segments.append(
            {
                "text": subclass_label,
                "href": build_systems_entry_href(campaign.slug, subclass_ref),
            }
        )
    if str(profile.get("species") or "").strip():
        header_segments.append(
            {
                "text": str(profile.get("species") or ""),
                "href": build_character_entry_href(
                    campaign.slug,
                    systems_ref=profile.get("species_ref"),
                    page_ref=profile.get("species_page_ref"),
                ),
            }
        )
    if str(profile.get("background") or "").strip():
        header_segments.append(
            {
                "text": str(profile.get("background") or ""),
                "href": build_character_entry_href(
                    campaign.slug,
                    systems_ref=profile.get("background_ref"),
                    page_ref=profile.get("background_page_ref"),
                ),
            }
        )

    result = {
        "slug": definition.character_slug,
        "name": definition.name,
        "state_revision": record.state_record.revision,
        "source_authority_identity": str(mechanics_projection.get("source_authority_identity") or ""),
        "artificer_recipe_view": recipe_view,
        "current_hp": int(vitals.get("current_hp") or 0),
        "max_hp": (
            display_max_hp
            if is_xianxia_character
            else stats.get("max_hp")
        ),
        "max_hp_raw": raw_stats.get("max_hp") if not is_xianxia_character else display_max_hp,
        "numeric_statuses": numeric_statuses,
        "historical_numeric_rows": historical_numeric_rows,
        "hp_edit_allowed": is_xianxia_character or not numeric_status("stats.max_hp")["needs_repair"],
        "hit_dice_edit_allowed": is_xianxia_character or any(pool.get("can_edit", True) for pool in hit_dice.get("pools", [])),
        "temp_hp": int(vitals.get("temp_hp") or 0),
        "hit_dice": hit_dice,
        "player_notes_markdown": player_notes_markdown,
        "player_notes_html": render_campaign_markdown(campaign, player_notes_markdown)
        if wants("player_notes_html") and player_notes_markdown.strip()
        else "",
        "physical_description_markdown": physical_description_markdown,
        "physical_description_html": render_campaign_markdown(campaign, physical_description_markdown)
        if wants("physical_description_html") and physical_description_markdown.strip()
        else "",
        "personal_background_markdown": personal_background_markdown,
        "personal_background_html": render_campaign_markdown(campaign, personal_background_markdown)
        if wants("personal_background_html") and personal_background_markdown.strip()
        else "",
        "class_level_text": class_level_text,
        "header_segments": [segment for segment in header_segments if str(segment.get("text") or "").strip()],
        "species": str(profile.get("species") or ""),
        "background": str(profile.get("background") or ""),
        "alignment": str(profile.get("alignment") or ""),
        "identity_details": [
            {"label": "Size", "value": str(profile.get("size") or "").strip()},
            {"label": "Faith", "value": str(profile.get("faith") or "").strip()},
            {"label": "Guild", "value": str(profile.get("guild") or "").strip()},
            {"label": "Experience", "value": str(profile.get("experience_model") or "").strip()},
        ],
        "overview_stats": overview_stats,
        "overview_stat_rows": overview_stat_rows,
        "xianxia_defense": xianxia_defense,
        "xianxia_actions": xianxia_actions,
        "xianxia_effort_damage": xianxia_effort_damage,
        "xianxia_check_formula": xianxia_check_formula,
        "xianxia_difficulty_states": xianxia_difficulty_states,
        "xianxia_honor_interactions": xianxia_honor_interactions,
        "xianxia_skill_use_guardrails": xianxia_skill_use_guardrails,
        "xianxia_rule_text_references": xianxia_rule_text_references,
        "xianxia_active_state_reminders": xianxia_active_state_reminders,
        "xianxia_stance_break": xianxia_stance_break,
        "xianxia_read": xianxia_read_context,
        "attack_reminders": attack_reminders,
        "defensive_rules": defensive_rules,
        "item_use_actions": item_use_actions,
        "projection_warnings": projection_warnings,
        "source_definition_label": "historical_raw",
        "activation_source": "sqlite_inventory",
        "arcane_armor_state": arcane_armor_state,
        "divine_avatar_forms_state": divine_avatar_forms_state,
        "death_save_summary": death_save_summary,
        "abilities": abilities,
        "skills": skills,
        "proficiency_groups": proficiency_groups,
        "resources": resources,
        "attacks": attacks,
        "hidden_attacks": dedupe_hidden_attacks(hidden_attacks),
        "feature_groups": feature_groups,
        "spellcasting": spellcasting,
        "inventory": inventory,
        "currency": currency,
        "currency_values": {
            label: int(currency_payload.get(label) or 0) for label in ("cp", "sp", "ep", "gp", "pp")
        },
        "other_currency": other_currency,
        "reference_sections": reference_sections,
    }
    projection_fields = tuple(
        dict.fromkeys(
            (*DND_COMMON_PRESENTATION_FIELDS, *scope_dependency.output_fields)
        )
    )
    if dnd_scope is None:
        selected = set(projection_fields)
        return {field: value for field, value in result.items() if field in selected}
    return {
        "presentation_scope": str(dnd_scope or ""),
        "projection_fields": projection_fields,
        **{field: result[field] for field in projection_fields},
    }


def ordinary_character_detail_formatter() -> bool:
    return _function_recipe_matches(_CHARACTER_DETAIL_FORMATTER_RECIPE, _present_character_detail)


def dedupe_hidden_attacks(values: Any) -> list[dict[str, str]]:
    ordered: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for value in list(values or []):
        payload = dict(value or {}) if isinstance(value, dict) else {"name": str(value or "").strip(), "href": ""}
        name = str(payload.get("name") or "").strip()
        href = str(payload.get("href") or "").strip()
        if not name:
            continue
        key = (name, href)
        if key in seen:
            continue
        seen.add(key)
        ordered.append({"name": name, "href": href})
    return ordered


def present_xianxia_read_context(
    campaign: Campaign,
    xianxia_definition: dict[str, Any],
    state: dict[str, Any],
    *,
    systems_service: Any | None = None,
    basic_actions: list[dict[str, str]] | None = None,
    xianxia_defense: dict[str, Any] | None = None,
    xianxia_actions: dict[str, Any] | None = None,
    xianxia_effort_damage: dict[str, Any] | None = None,
    xianxia_check_formula: dict[str, Any] | None = None,
    xianxia_difficulty_states: dict[str, Any] | None = None,
    xianxia_honor_interactions: dict[str, Any] | None = None,
    xianxia_skill_use_guardrails: dict[str, Any] | None = None,
    xianxia_rule_text_references: list[dict[str, Any]] | None = None,
    xianxia_active_state_reminders: list[dict[str, Any]] | None = None,
    xianxia_stance_break: dict[str, Any] | None = None,
) -> dict[str, Any]:
    xianxia = dict(xianxia_definition or {})
    xianxia_state = dict(state.get("xianxia") or {})
    shared_vitals = dict(state.get("vitals") or {})
    xianxia_vitals = dict(xianxia_state.get("vitals") or {})
    durability = dict(xianxia.get("durability") or {})
    hp_max = _coerce_int(durability.get("hp_max"), default=10)
    stance_max = _coerce_int(durability.get("stance_max"), default=10)
    current_hp = _coerce_int(
        shared_vitals.get("current_hp", xianxia_vitals.get("current_hp")),
        default=hp_max,
    )
    temp_hp = _coerce_int(
        shared_vitals.get("temp_hp", xianxia_vitals.get("temp_hp")),
        default=0,
    )
    current_stance = _coerce_int(xianxia_vitals.get("current_stance"), default=stance_max)
    temp_stance = _coerce_int(xianxia_vitals.get("temp_stance"), default=0)
    energy_definition = dict(xianxia.get("energies") or {})
    energy_state = dict(xianxia_state.get("energies") or {})
    yin_yang_definition = dict(xianxia.get("yin_yang") or {})
    yin_yang_state = dict(xianxia_state.get("yin_yang") or {})
    dao_definition = dict(xianxia.get("dao") or {})
    dao_state = dict(xianxia_state.get("dao") or {})
    insight = dict(xianxia.get("insight") or {})
    effort_damage = dict(xianxia_effort_damage or {})
    effort_damage_entries = {
        str(entry.get("key") or ""): dict(entry or {})
        for entry in list(effort_damage.get("entries") or [])
        if str(entry.get("key") or "").strip()
    }
    active_stance = coerce_xianxia_active_state_record(xianxia_state.get("active_stance"))
    active_aura = coerce_xianxia_active_state_record(xianxia_state.get("active_aura"))
    dao_immolating = dict(xianxia.get("dao_immolating_techniques") or {})
    currency_state = dict(xianxia_state.get("currency") or {})
    inventory_records = _present_xianxia_inventory_records(
        dict(xianxia_state.get("inventory") or {}).get("quantities")
    )
    equipped_inventory_records = [
        item
        for item in inventory_records
        if item["is_equipped"] and item["item_type"] in XIANXIA_ITEM_TYPES[:3]
    ]

    return {
        "system_label": "Xianxia",
        "subpages": [
            {"slug": slug, "label": label}
            for slug, label in XIANXIA_READ_SUBPAGE_LABELS
        ],
        "identity": {
            "realm": str((xianxia_actions or {}).get("realm") or xianxia.get("realm") or "Mortal"),
            "actions_per_turn": _coerce_int(
                (xianxia_actions or {}).get("actions_per_turn"),
                default=_coerce_int(xianxia.get("actions_per_turn"), default=2),
            ),
            "honor": str(xianxia.get("honor") or "Honorable"),
            "reputation": str(xianxia.get("reputation") or "Unknown"),
        },
        "attributes": [
            {
                "key": key,
                "label": XIANXIA_ATTRIBUTE_LABELS[key],
                "score": _coerce_int(dict(xianxia.get("attributes") or {}).get(key), default=0),
            }
            for key in XIANXIA_ATTRIBUTE_KEYS
        ],
        "efforts": [
            {
                "key": key,
                "label": XIANXIA_EFFORT_LABELS[key],
                "score": _coerce_int(dict(xianxia.get("efforts") or {}).get(key), default=0),
                "damage": str(effort_damage_entries.get(key, {}).get("damage") or ""),
            }
            for key in XIANXIA_EFFORT_KEYS
        ],
        "resources": {
            "dying_rounds_remaining": xianxia_state.get("dying_rounds_remaining"),
            "durability": [
                {
                    "key": "hp",
                    "label": "HP",
                    "current": current_hp,
                    "max": hp_max,
                    "temp": temp_hp,
                },
                {
                    "key": "stance",
                    "label": "Stance",
                    "current": current_stance,
                    "max": stance_max,
                    "temp": temp_stance,
                },
            ],
            "energies": [
                {
                    "key": key,
                    "label": XIANXIA_ENERGY_LABELS[key],
                    "current": _coerce_int(
                        dict(energy_state.get(key) or {}).get("current"),
                        default=_coerce_int(dict(energy_definition.get(key) or {}).get("max"), default=0),
                    ),
                    "max": _coerce_int(dict(energy_definition.get(key) or {}).get("max"), default=0),
                }
                for key in XIANXIA_ENERGY_KEYS
            ],
            "yin_yang": [
                {
                    "key": "yin",
                    "label": "Yin",
                    "current": _coerce_int(
                        yin_yang_state.get("yin_current"),
                        default=_coerce_int(yin_yang_definition.get("yin_max"), default=1),
                    ),
                    "max": _coerce_int(yin_yang_definition.get("yin_max"), default=1),
                },
                {
                    "key": "yang",
                    "label": "Yang",
                    "current": _coerce_int(
                        yin_yang_state.get("yang_current"),
                        default=_coerce_int(yin_yang_definition.get("yang_max"), default=1),
                    ),
                    "max": _coerce_int(yin_yang_definition.get("yang_max"), default=1),
                },
            ],
            "dao": {
                "current": _coerce_int(dao_state.get("current"), default=0),
                "max": _coerce_int(dao_definition.get("max"), default=3),
            },
            "insight": {
                "available": _coerce_int(insight.get("available"), default=0),
                "spent": _coerce_int(insight.get("spent"), default=0),
            },
        },
        "skills": {
            "trained": [
                {"name": skill}
                for skill in _text_list(dict(xianxia.get("skills") or {}).get("trained"))
            ],
        },
        "equipment": {
            "manual_armor_bonus": _coerce_int(durability.get("manual_armor_bonus"), default=0),
            "defense": _coerce_int(durability.get("defense"), default=0),
            "equipped_items": equipped_inventory_records,
            "equipped_weapons": [
                item for item in equipped_inventory_records if item["item_type"] == "Weapon"
            ],
            "equipped_armor": [
                item for item in equipped_inventory_records if item["item_type"] == "Armor"
            ],
            "equipped_artifacts": [
                item for item in equipped_inventory_records if item["item_type"] == "Artifact"
            ],
            "necessary_weapons": _present_xianxia_named_records(
                dict(xianxia.get("equipment") or {}).get("necessary_weapons")
            ),
            "necessary_tools": _present_xianxia_named_records(
                dict(xianxia.get("equipment") or {}).get("necessary_tools")
            ),
        },
        "martial_arts": _present_xianxia_linked_records(
            campaign.slug,
            xianxia.get("martial_arts"),
            default_name="Martial Art",
            include_rank_refs=True,
            include_body_html=True,
            systems_service=systems_service,
        ),
        "generic_techniques": _present_xianxia_generic_technique_records(
            campaign.slug,
            xianxia.get("generic_techniques"),
            systems_service=systems_service,
        ),
        "basic_actions": list(basic_actions or []),
        "inventory": {
            "enabled": bool(dict(xianxia_state.get("inventory") or {}).get("enabled")),
            "currency": [
                {
                    "key": key,
                    "label": XIANXIA_CURRENCY_LABELS[key],
                    "amount": _coerce_int(currency_state.get(key), default=0),
                    "description": XIANXIA_CURRENCY_DESCRIPTIONS[key],
                }
                for key in XIANXIA_CURRENCY_KEYS
            ],
            "quantities": inventory_records,
        },
        "approval": {
            "variants": _present_xianxia_named_records(xianxia.get("variants")),
            "dao_immolating_prepared": _present_xianxia_named_records(
                dao_immolating.get("prepared")
            ),
            "dao_immolating_use_history": _present_xianxia_named_records(
                dao_immolating.get("use_history")
            ),
            "approval_requests": _present_xianxia_named_records(xianxia.get("approval_requests")),
            "status_groups": _present_xianxia_approval_status_groups(
                variants=xianxia.get("variants"),
                approval_requests=xianxia.get("approval_requests"),
                dao_immolating_use_history=dao_immolating.get("use_history"),
            ),
        },
        "active_state": {
            "stance": _present_xianxia_active_state(active_stance, label="Stance"),
            "aura": _present_xianxia_active_state(active_aura, label="Aura"),
        },
        "quick_reference": {
            "defense": xianxia_defense,
            "actions": xianxia_actions,
            "effort_damage": xianxia_effort_damage,
            "check_formula": xianxia_check_formula,
            "difficulty_states": xianxia_difficulty_states,
            "honor_interactions": xianxia_honor_interactions,
            "skill_use_guardrails": xianxia_skill_use_guardrails,
            "rule_text_references": list(xianxia_rule_text_references or []),
            "active_state_reminders": list(xianxia_active_state_reminders or []),
            "stance_break": xianxia_stance_break,
        },
    }


def _text_list(values: Any) -> list[str]:
    return [str(value).strip() for value in list(values or []) if str(value).strip()]


def _present_xianxia_named_records(values: Any) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for value in list(values or []):
        payload = dict(value or {}) if isinstance(value, dict) else {"name": value}
        name = str(payload.get("name") or payload.get("title") or "").strip()
        if not name and not payload:
            continue
        records.append(
            {
                "name": name or "Unnamed record",
                "reason": str(payload.get("reason") or "").strip(),
                "status": str(
                    payload.get("status")
                    or payload.get("approval_status")
                    or payload.get("request_status")
                    or ""
                ).strip(),
                "type": str(
                    payload.get("type")
                    or payload.get("variant_type")
                    or payload.get("request_type")
                    or ""
                ).strip(),
                "notes": _xianxia_first_present_text(payload, XIANXIA_APPROVAL_NOTE_FIELDS),
                "approval_timestamp": _xianxia_first_present_text(
                    payload,
                    XIANXIA_APPROVAL_TIMESTAMP_FIELDS,
                ),
                "insight_cost": _coerce_int(
                    payload.get("insight_cost"),
                    default=0,
                ),
                "insight_spent": _coerce_int(payload.get("insight_spent"), default=0),
                "one_use": bool(payload.get("one_use")),
                "one_use_status": str(payload.get("one_use_status") or "").strip(),
                "used": _xianxia_dao_immolating_record_is_used(payload),
                "use_notes": _xianxia_first_present_text(
                    payload,
                    XIANXIA_DAO_IMMOLATING_USE_NOTE_FIELDS,
                ),
            }
        )
    return records


def _present_xianxia_approval_status_groups(
    *,
    variants: Any,
    approval_requests: Any,
    dao_immolating_use_history: Any,
) -> list[dict[str, Any]]:
    grouped_records: dict[str, list[dict[str, Any]]] = {
        key: [] for key, _, _ in XIANXIA_APPROVAL_STATUS_GROUPS
    }

    for value in list(variants or []):
        payload = dict(value or {}) if isinstance(value, dict) else {"name": value}
        group_key = _xianxia_approval_group_key_from_payload(payload)
        if group_key not in grouped_records:
            continue
        grouped_records[group_key].append(
            _present_xianxia_approval_status_record(
                payload,
                source_label="Variant",
                group_key=group_key,
            )
        )

    for value in list(approval_requests or []):
        payload = dict(value or {}) if isinstance(value, dict) else {"name": value}
        group_key = _xianxia_approval_group_key_from_payload(payload)
        if group_key not in grouped_records:
            continue
        grouped_records[group_key].append(
            _present_xianxia_approval_status_record(
                payload,
                source_label="Approval request",
                group_key=group_key,
            )
        )

    for use_record_index, value in enumerate(list(dao_immolating_use_history or [])):
        payload = dict(value or {}) if isinstance(value, dict) else {"name": value}
        grouped_records["dao_immolating_use_records"].append(
            _present_xianxia_approval_status_record(
                payload,
                source_label=_xianxia_dao_immolating_use_source_label(payload),
                group_key="dao_immolating_use_records",
                use_record_index=use_record_index,
            )
        )

    return [
        {
            "key": key,
            "title": title,
            "empty_message": empty_message,
            "records": grouped_records[key],
        }
        for key, title, empty_message in XIANXIA_APPROVAL_STATUS_GROUPS
    ]


def _present_xianxia_approval_status_record(
    payload: dict[str, Any],
    *,
    source_label: str,
    group_key: str,
    use_record_index: int | None = None,
) -> dict[str, Any]:
    status = str(
        payload.get("approval_status")
        or payload.get("status")
        or payload.get("request_status")
        or ""
    ).strip()
    record_type = str(
        payload.get("type")
        or payload.get("variant_type")
        or payload.get("request_type")
        or ""
    ).strip()
    status_key = re.sub(r"[^a-z0-9]+", "_", status.lower()).strip("_")
    used = _xianxia_dao_immolating_record_is_used(payload)
    insight_cost = _coerce_int(
        payload.get("insight_cost"),
        default=(
            XIANXIA_DAO_IMMOLATING_INSIGHT_COST
            if group_key == "dao_immolating_use_records"
            else 0
        ),
    )
    record = {
        "name": str(payload.get("name") or payload.get("title") or "").strip()
        or "Unnamed record",
        "status": status,
        "status_key": status_key,
        "status_label": _format_xianxia_approval_status_label(status),
        "type": record_type,
        "type_label": _format_xianxia_approval_type_label(record_type, group_key=group_key),
        "source_label": source_label,
        "notes": _xianxia_first_present_text(payload, XIANXIA_APPROVAL_NOTE_FIELDS),
        "approval_timestamp": _xianxia_first_present_text(
            payload,
            XIANXIA_APPROVAL_TIMESTAMP_FIELDS,
        ),
        "insight_cost": insight_cost,
        "insight_spent": _coerce_int(payload.get("insight_spent"), default=0),
        "one_use": bool(payload.get("one_use")),
        "one_use_status": str(payload.get("one_use_status") or "").strip(),
        "one_use_status_label": _format_xianxia_one_use_status_label(
            payload.get("one_use_status")
        ),
        "used": used,
        "use_notes": _xianxia_first_present_text(
            payload,
            XIANXIA_DAO_IMMOLATING_USE_NOTE_FIELDS,
        ),
        "prepared_record_name": _xianxia_first_present_text(
            payload,
            XIANXIA_DAO_IMMOLATING_PREPARED_NAME_FIELDS,
        ),
        "prepared_record_notes": _xianxia_first_present_text(
            payload,
            XIANXIA_DAO_IMMOLATING_PREPARED_NOTE_FIELDS,
        ),
        "prepared_record_index": max(
            0,
            _coerce_int(payload.get("prepared_record_index"), default=0),
        ),
    }
    if group_key in {"karmic_constraints", "ascendant_arts"}:
        record.update(_present_xianxia_variant_technique_anchor(payload))
    if use_record_index is not None:
        record["use_record_index"] = use_record_index
    return record


def _present_xianxia_variant_technique_anchor(payload: dict[str, Any]) -> dict[str, Any]:
    status = str(payload.get("technique_anchor_status") or "").strip()
    return {
        "base_ability_ref": _xianxia_first_present_text(
            payload,
            XIANXIA_VARIANT_BASE_ABILITY_REF_FIELDS,
        ),
        "base_ability_kind": _xianxia_first_present_text(
            payload,
            XIANXIA_VARIANT_BASE_ABILITY_KIND_FIELDS,
        ),
        "base_ability_kind_key": str(payload.get("base_ability_kind_key") or "").strip(),
        "technique_anchor_required": bool(payload.get("technique_anchor_required")),
        "technique_anchor_status": status,
        "technique_anchor_label": _format_xianxia_technique_anchor_status(status),
        "technique_anchor_warning": str(payload.get("technique_anchor_warning") or "").strip(),
    }


def _format_xianxia_technique_anchor_status(value: Any) -> str:
    normalized = re.sub(r"[^a-z0-9]+", "_", str(value or "").strip().lower()).strip("_")
    if normalized == "technique":
        return "Technique anchor"
    if normalized == "invalid_non_technique":
        return "Invalid non-Technique anchor"
    if normalized == "unverified":
        return "Technique anchor unverified"
    return ""


def _xianxia_dao_immolating_use_source_label(payload: dict[str, Any]) -> str:
    request_source = re.sub(
        r"[^a-z0-9]+",
        "_",
        str(payload.get("request_source") or "").strip().lower(),
    ).strip("_")
    if request_source in {"prepared", "prepared_record", "prepared_note"}:
        return "Prepared note request"
    if request_source in {"ad_hoc", "adhoc"}:
        return "Ad hoc request"
    return "Use record"


def _xianxia_first_present_text(payload: dict[str, Any], fields: tuple[str, ...]) -> str:
    for field_name in fields:
        if field_name not in payload:
            continue
        value = str(payload.get(field_name) or "").strip()
        if value:
            return value
    return ""


def _xianxia_approval_group_key_from_payload(payload: dict[str, Any]) -> str:
    for field_name in ("variant_type", "request_type", "type", "category", "kind"):
        group_key = _normalize_xianxia_approval_group_key(payload.get(field_name))
        if group_key:
            return group_key
    return ""


def _normalize_xianxia_approval_group_key(value: Any) -> str:
    normalized = re.sub(r"[^a-z0-9]+", "_", str(value or "").strip().lower()).strip("_")
    if normalized in {"karmic_constraint", "karmic_constraints"}:
        return "karmic_constraints"
    if normalized in {"ascendant_art", "ascendant_arts"}:
        return "ascendant_arts"
    if normalized in {
        "dao_immolating",
        "dao_immolating_technique",
        "dao_immolating_techniques",
        "dao_immolating_use",
        "dao_immolating_use_record",
        "dao_immolating_use_records",
    }:
        return "dao_immolating_use_records"
    return ""


def _format_xianxia_approval_status_label(value: Any) -> str:
    normalized = re.sub(r"[^a-z0-9]+", "_", str(value or "").strip().lower()).strip("_")
    if not normalized:
        return "Status not recorded"
    if normalized in XIANXIA_APPROVAL_STATUS_LABELS:
        return XIANXIA_APPROVAL_STATUS_LABELS[normalized]
    return " ".join(part.capitalize() for part in normalized.split("_") if part)


def _format_xianxia_one_use_status_label(value: Any) -> str:
    normalized = re.sub(r"[^a-z0-9]+", "_", str(value or "").strip().lower()).strip("_")
    if normalized in {"used", "spent", "recorded", "expended"}:
        return "Used"
    if normalized:
        return " ".join(part.capitalize() for part in normalized.split("_") if part)
    return ""


def _format_xianxia_approval_type_label(value: Any, *, group_key: str) -> str:
    group_label = XIANXIA_APPROVAL_KIND_LABELS.get(group_key, "")
    normalized_group = _normalize_xianxia_approval_group_key(value)
    if normalized_group == group_key and group_label:
        return group_label
    cleaned = re.sub(r"[^a-z0-9]+", "_", str(value or "").strip().lower()).strip("_")
    if cleaned:
        return " ".join(part.capitalize() for part in cleaned.split("_") if part)
    return group_label


def _xianxia_dao_immolating_record_is_used(payload: dict[str, Any]) -> bool:
    for field_name in ("used", "one_use_used", "use_recorded", "spent"):
        value = payload.get(field_name)
        if isinstance(value, bool) and value:
            return True
        normalized = re.sub(r"[^a-z0-9]+", "_", str(value or "").strip().lower()).strip("_")
        if normalized in {"1", "true", "yes", "used", "spent", "recorded"}:
            return True
    status = re.sub(
        r"[^a-z0-9]+",
        "_",
        str(payload.get("one_use_status") or payload.get("use_status") or "").strip().lower(),
    ).strip("_")
    return status in {"used", "spent", "recorded", "expended"}


def _present_xianxia_inventory_records(values: Any) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for value in list(values or []):
        payload = dict(value or {}) if isinstance(value, dict) else {"name": value}
        name = str(
            payload.get("name")
            or payload.get("label")
            or payload.get("id")
            or payload.get("catalog_ref")
            or ""
        ).strip()
        if not name and not payload:
            continue
        records.append(
            {
                "name": name or "Unnamed item",
                "quantity": _coerce_int(payload.get("quantity"), default=0),
                "id": str(payload.get("id") or "").strip(),
                "catalog_ref": str(payload.get("catalog_ref") or "").strip(),
                "item_nature": str(payload.get("item_nature") or "Mundane").strip(),
                "item_type": str(payload.get("item_type") or "Miscellaneous").strip(),
                "equippable": bool(payload.get("equippable", False)),
                "is_equipped": bool(payload.get("is_equipped", False)),
                "notes": str(payload.get("notes") or "").strip(),
                "tags": [
                    str(tag or "").strip()
                    for tag in list(payload.get("tags") or [])
                    if str(tag or "").strip()
                ],
                "legacy_tags": [
                    str(tag or "").strip()
                    for tag in list(payload.get("legacy_tags") or [])
                    if str(tag or "").strip()
                ],
                "systems_ref": dict(payload.get("systems_ref") or {}),
            }
        )
    return records


def _present_xianxia_linked_records(
    campaign_slug: str,
    values: Any,
    *,
    default_name: str,
    include_rank_refs: bool = False,
    include_body_html: bool = False,
    systems_service: Any | None = None,
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for value in list(values or []):
        payload = dict(value or {}) if isinstance(value, dict) else {"name": value}
        systems_ref = dict(payload.get("systems_ref") or {})
        entry = _xianxia_entry_for_linked_record(
            campaign_slug,
            systems_ref=systems_ref,
            systems_service=systems_service,
        )
        if entry is not None and not systems_ref:
            systems_ref = _systems_ref_for_entry(entry)
        name = str(
            payload.get("name")
            or systems_ref.get("title")
            or getattr(entry, "title", "")
            or default_name
        ).strip()
        href = build_character_entry_href(
            campaign_slug,
            systems_ref=systems_ref if entry is not None else None,
            page_ref=payload.get("page_ref"),
        )
        record = {
            "name": name or default_name,
            "href": href,
            "systems_ref": systems_ref,
            "systems_source_id": str(systems_ref.get("source_id") or "").strip(),
            "systems_slug": str(systems_ref.get("slug") or "").strip(),
            "current_rank": str(
                payload.get("current_rank")
                or humanize_value(payload.get("current_rank_key"))
                or ""
            ).strip(),
            "current_rank_key": str(payload.get("current_rank_key") or "").strip(),
            "rank_records_status": str(payload.get("rank_records_status") or "").strip(),
            "custom": bool(payload.get("custom_martial_art") or payload.get("xianxia_custom_martial_art")),
            "starting_package": bool(payload.get("starting_package")),
        }
        if include_body_html:
            record["body_html"] = _xianxia_entry_body_html(
                campaign_slug=campaign_slug,
                systems_service=systems_service,
                entry=entry,
            )
        if include_rank_refs:
            rank_records_by_ref = _xianxia_rank_records_by_ref(entry)
            record["learned_rank_refs"] = _present_xianxia_rank_refs(
                list(payload.get("learned_rank_refs") or []),
                campaign_slug=campaign_slug,
                parent_href=href,
                rank_records_by_ref=rank_records_by_ref,
            )
            record["rank_progress"] = _present_xianxia_rank_progress(
                payload,
                campaign_slug=campaign_slug,
                parent_href=href,
                rank_catalog=_xianxia_rank_catalog(entry),
            )
        records.append(record)
    return records


def _xianxia_entry_body_html(
    *,
    campaign_slug: str,
    systems_service: Any | None,
    entry: Any | None,
) -> str:
    if systems_service is None or entry is None:
        return ""
    try:
        return str(
            systems_service.build_character_sheet_entry_body_html(campaign_slug, entry) or ""
        ).strip()
    except (AttributeError, TypeError, ValueError):
        return ""


def _present_xianxia_generic_technique_records(
    campaign_slug: str,
    values: Any,
    *,
    systems_service: Any | None = None,
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for value in list(values or []):
        payload = dict(value or {}) if isinstance(value, dict) else {"name": value}
        systems_ref = dict(payload.get("systems_ref") or {})
        entry = _xianxia_entry_for_linked_record(
            campaign_slug,
            systems_ref=systems_ref,
            systems_service=systems_service,
        )
        if entry is not None and not systems_ref:
            systems_ref = _systems_ref_for_entry(entry)
        metadata = dict(getattr(entry, "metadata", {}) or {})
        body = dict(getattr(entry, "body", {}) or {})
        technique_body = dict(body.get("xianxia_generic_technique") or {})
        support_state = _first_present_xianxia_value(
            payload.get("support_state"),
            payload.get("xianxia_support_state"),
            metadata.get("support_state"),
            metadata.get("xianxia_support_state"),
            technique_body.get("support_state"),
            technique_body.get("xianxia_support_state"),
        )
        insight_cost = _first_present_xianxia_value(
            payload.get("insight_cost"),
            metadata.get("insight_cost"),
            technique_body.get("insight_cost"),
        )
        reset_cadence = _first_present_xianxia_value(
            payload.get("reset_cadence"),
            metadata.get("reset_cadence"),
            technique_body.get("reset_cadence"),
        )
        records.append(
            {
                "name": str(
                    payload.get("name")
                    or systems_ref.get("title")
                    or getattr(entry, "title", "")
                    or "Generic Technique"
                ).strip()
                or "Generic Technique",
                "href": build_character_entry_href(
                    campaign_slug,
                    systems_ref=systems_ref if entry is not None else None,
                    page_ref=payload.get("page_ref"),
                ),
                "systems_ref": systems_ref,
                "support_label": _xianxia_support_label(support_state),
                "body_html": _xianxia_entry_body_html(
                    campaign_slug=campaign_slug,
                    systems_service=systems_service,
                    entry=entry,
                ),
                "insight_cost": str(insight_cost).strip() if insight_cost is not None else "",
                "prerequisites": _format_xianxia_prerequisites_for_sheet(
                    _first_present_xianxia_value(
                        payload.get("prerequisites"),
                        metadata.get("prerequisites"),
                        technique_body.get("prerequisites"),
                    )
                ),
                "resource_costs": _format_xianxia_resource_costs_for_sheet(
                    _first_present_xianxia_value(
                        payload.get("resource_costs"),
                        payload.get("costs"),
                        metadata.get("resource_costs"),
                        technique_body.get("resource_costs"),
                    )
                ),
                "range_tags": _format_xianxia_string_tags(
                    _first_present_xianxia_value(
                        payload.get("range_tags"),
                        payload.get("ranges"),
                        metadata.get("range_tags"),
                        technique_body.get("range_tags"),
                    )
                ),
                "effort_tags": _format_xianxia_string_tags(
                    _first_present_xianxia_value(
                        payload.get("effort_tags"),
                        payload.get("efforts"),
                        metadata.get("effort_tags"),
                        technique_body.get("effort_tags"),
                    )
                ),
                "reset_cadence": humanize_value(reset_cadence),
                "learnable_without_master": bool(
                    _first_present_xianxia_value(
                        payload.get("learnable_without_master"),
                        metadata.get("learnable_without_master"),
                        technique_body.get("learnable_without_master"),
                    )
                ),
                "requires_master": bool(
                    _first_present_xianxia_value(
                        payload.get("requires_master"),
                        metadata.get("requires_master"),
                        technique_body.get("requires_master"),
                    )
                ),
            }
        )
    return records


def _first_present_xianxia_value(*values: Any) -> Any:
    for value in values:
        if value is None:
            continue
        if isinstance(value, str) and not value.strip():
            continue
        return value
    return None


def _format_xianxia_prerequisites_for_sheet(values: Any) -> str:
    parts: list[str] = []
    for value in _xianxia_value_list(values):
        if isinstance(value, dict):
            label = str(value.get("label") or "").strip()
            if not label:
                label = humanize_value(value.get("value")) or humanize_value(value.get("kind"))
            if label:
                parts.append(label)
        else:
            label = humanize_value(value)
            if label:
                parts.append(label)
    return "; ".join(parts)


def _format_xianxia_resource_costs_for_sheet(values: Any) -> str:
    parts: list[str] = []
    for value in _xianxia_value_list(values):
        if isinstance(value, dict):
            resource = humanize_value(
                value.get("resource") or value.get("resource_key") or value.get("type")
            )
            amount = str(value.get("amount") or "").strip()
            if resource and amount:
                label = f"{amount} {resource}"
            else:
                label = resource or amount
            timing = humanize_value(value.get("timing"))
            note = str(value.get("note") or "").strip()
            details = [detail for detail in (timing, note) if detail]
            if label and details:
                label = f"{label} ({'; '.join(details)})"
            if label:
                parts.append(label)
            continue
        label = _format_xianxia_resource_cost_string(value)
        if label:
            parts.append(label)
    return "; ".join(parts)


def _format_xianxia_resource_cost_string(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    if ":" in text:
        resource, amount = text.split(":", 1)
        resource_label = humanize_value(resource)
        amount_label = amount.strip()
        if resource_label and amount_label:
            return f"{amount_label} {resource_label}"
    return humanize_value(text)


def _format_xianxia_string_tags(values: Any) -> str:
    return ", ".join(
        humanize_value(value) for value in _xianxia_value_list(values) if str(value).strip()
    )


def _xianxia_value_list(values: Any) -> list[Any]:
    if values is None:
        return []
    if isinstance(values, str):
        return [values]
    if isinstance(values, dict):
        return [values]
    return list(values or [])


def _present_xianxia_rank_refs(
    values: list[Any],
    *,
    campaign_slug: str,
    parent_href: str,
    rank_records_by_ref: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    rank_refs: list[dict[str, Any]] = []
    rank_records = dict(rank_records_by_ref or {})
    for value in values:
        ref = str(value or "").strip()
        if not ref:
            continue
        rank_record = dict(rank_records.get(ref) or {})
        rank_entry_slug = str(rank_record.get("rank_entry_slug") or "").strip()
        anchor = _xianxia_anchor_id_for_ref(ref)
        if parent_href:
            href = f"{parent_href}#{anchor}" if anchor else parent_href
        elif rank_entry_slug:
            href = build_systems_entry_href(
                campaign_slug,
                {"slug": rank_entry_slug},
            )
            if anchor:
                href = f"{href}#{anchor}"
        else:
            href = f"{parent_href}#{anchor}" if parent_href and anchor else ""
        rank_key = _normalize_xianxia_rank_key(ref.rsplit(":", 1)[-1] if ":" in ref else ref)
        rank_label = (
            str(rank_record.get("rank_name") or "").strip()
            or humanize_value(ref.rsplit(":", 1)[-1] if ":" in ref else ref)
            or ref
        )
        is_incomplete_rank = _xianxia_rank_record_is_incomplete(rank_record)
        rank_refs.append(
            {
                "ref": ref,
                "label": rank_label,
                "href": href,
                "key": rank_key,
                "is_incomplete": is_incomplete_rank,
                "status_label": (
                    "Incomplete draft"
                    if is_incomplete_rank
                    else "Learned"
                ),
                "incomplete_rank_status": str(
                    rank_record.get("rank_completion_status") or ""
                ).strip(),
                "incomplete_rank_reason": str(
                    rank_record.get("rank_completion_note")
                    or rank_record.get("incomplete_rank_reason")
                    or ""
                ).strip(),
                "concept_type": "martial_art_rank",
                "rank_ref": ref,
                "insight_cost": _coerce_int(rank_record.get("insight_cost"), default=0),
                "energy_bonus_text": _format_xianxia_rank_energy_grants(
                    rank_record.get("energy_maximum_increases")
                    or rank_record.get("xianxia_energy_maximum_increases")
                ),
                "prerequisite_text": _format_xianxia_rank_prerequisite(rank_record),
                "teacher_breakthrough_note": str(
                    rank_record.get("teacher_breakthrough_note") or ""
                ).strip(),
                "legendary_prerequisite_note": str(
                    rank_record.get("legendary_prerequisite_note") or ""
                ).strip(),
                "abilities": _present_xianxia_rank_abilities(
                    rank_record.get("ability_grants"),
                    parent_href=parent_href,
                    rank_label=rank_label,
                    rank_ref=ref,
                    rank_key=rank_key,
                    is_incomplete_rank=is_incomplete_rank,
                    rank_completion_note=str(
                        rank_record.get("rank_completion_note")
                        or rank_record.get("incomplete_rank_reason")
                        or ""
                    ).strip(),
                    rank_completion_status=str(
                        rank_record.get("rank_completion_status") or ""
                    ).strip(),
                ),
            }
        )
    return rank_refs


def _present_xianxia_rank_progress(
    payload: dict[str, Any],
    *,
    campaign_slug: str,
    parent_href: str,
    rank_catalog: list[dict[str, Any]],
) -> dict[str, Any]:
    learned_refs = {
        str(ref or "").strip()
        for ref in list(payload.get("learned_rank_refs") or [])
        if str(ref or "").strip()
    }
    learned_rank_keys = {
        _normalize_xianxia_rank_key(str(ref).rsplit(":", 1)[-1])
        for ref in learned_refs
    }
    current_rank_key = _normalize_xianxia_rank_key(payload.get("current_rank_key"))
    if current_rank_key:
        learned_rank_keys.add(current_rank_key)

    if not rank_catalog:
        fallback_steps = _present_xianxia_rank_refs(
            list(payload.get("learned_rank_refs") or []),
            campaign_slug=campaign_slug,
            parent_href=parent_href,
        )
        learned_count = len(fallback_steps)
        return {
            "summary": (
                f"Rank progress: {learned_count} recorded rank"
                f"{'' if learned_count == 1 else 's'}"
            ),
            "learned_count": learned_count,
            "available_count": learned_count,
            "total_count": learned_count,
            "missing_count": 0,
            "has_incomplete_ranks": False,
            "missing_rank_names": [],
            "incomplete_note": "",
            "steps": [
                {
                    "label": str(step.get("label") or "Rank"),
                    "href": str(step.get("href") or ""),
                    "status_label": "Current" if index == learned_count - 1 else "Learned",
                    "is_learned": True,
                    "is_current": index == learned_count - 1,
                    "is_incomplete": False,
                }
                for index, step in enumerate(fallback_steps)
            ],
        }

    steps: list[dict[str, Any]] = []
    missing_rank_names: list[str] = []
    learned_available_count = 0
    available_count = 0
    missing_count = 0
    incomplete_note = ""

    for rank_record in rank_catalog:
        rank_key = _normalize_xianxia_rank_key(rank_record.get("rank_key"))
        rank_ref = str(rank_record.get("rank_ref") or "").strip()
        label = (
            str(rank_record.get("rank_name") or "").strip()
            or humanize_value(rank_key)
            or "Rank"
        )
        is_incomplete = _xianxia_rank_record_is_incomplete(rank_record)
        is_learned = bool(
            (rank_ref and rank_ref in learned_refs)
            or (rank_key and rank_key in learned_rank_keys)
        )
        is_current = bool(current_rank_key and rank_key == current_rank_key)
        if is_incomplete:
            missing_count += 1
            missing_rank_names.append(label)
            incomplete_note = str(rank_record.get("rank_completion_note") or "").strip()
            status_label = "Incomplete draft"
            href = ""
        else:
            available_count += 1
            if is_learned:
                learned_available_count += 1
            status_label = "Current" if is_current else "Learned" if is_learned else "Unlearned"
            rank_entry_slug = str(rank_record.get("rank_entry_slug") or "").strip()
            if rank_entry_slug:
                href = build_systems_entry_href(
                    campaign_slug,
                    {"slug": rank_entry_slug},
                )
            else:
                href = (
                    f"{parent_href}#{_xianxia_anchor_id_for_ref(rank_ref)}"
                    if parent_href and rank_ref
                    else ""
                )
        steps.append(
            {
                "key": rank_key,
                "rank_ref": rank_ref,
                "label": label,
                "href": href,
                "status_label": status_label,
                "is_learned": is_learned,
                "is_current": is_current,
                "is_incomplete": is_incomplete,
                "insight_cost": _coerce_int(rank_record.get("insight_cost"), default=0),
                "prerequisite_rank_key": _normalize_xianxia_rank_key(
                    rank_record.get("prerequisite_rank_key")
                ),
                "prerequisite_rank_name": str(
                    rank_record.get("prerequisite_rank_name") or ""
                ).strip(),
                "teacher_breakthrough_requirement": str(
                    rank_record.get("teacher_breakthrough_requirement") or ""
                ).strip(),
                "teacher_breakthrough_note": str(
                    rank_record.get("teacher_breakthrough_note") or ""
                ).strip(),
                "legendary_prerequisite_note": str(
                    rank_record.get("legendary_prerequisite_note") or ""
                ).strip(),
            }
        )

    if not incomplete_note:
        incomplete_note = _xianxia_rank_catalog_completion_note(rank_catalog)
    if not incomplete_note and missing_rank_names:
        missing_label = ", ".join(missing_rank_names)
        incomplete_note = (
            "The reviewed source intentionally stops before the following higher "
            f"rank records: {missing_label}. These missing higher ranks are intentional draft content, "
            "not an import failure."
        )

    summary = f"Rank progress: {learned_available_count} / {available_count} available ranks learned"
    if not missing_count:
        summary = f"Rank progress: {learned_available_count} / {available_count} ranks learned"
    else:
        summary += f"; {missing_count} higher ranks incomplete"

    return {
        "summary": summary + ".",
        "learned_count": learned_available_count,
        "available_count": available_count,
        "total_count": len(steps),
        "missing_count": missing_count,
        "has_incomplete_ranks": bool(missing_count),
        "missing_rank_names": missing_rank_names,
        "incomplete_note": incomplete_note,
        "steps": steps,
    }


def _xianxia_anchor_id_for_ref(value: str) -> str:
    anchor = re.sub(r"[^A-Za-z0-9_-]+", "-", value.strip()).strip("-").lower()
    return anchor or "xianxia-ref"


def _format_xianxia_rank_energy_grants(value: Any) -> str:
    if not isinstance(value, dict):
        return ""
    parts: list[str] = []
    for key in XIANXIA_ENERGY_KEYS:
        if key not in value:
            continue
        amount = _coerce_int(value.get(key), default=0)
        if amount == 0:
            continue
        parts.append(f"{XIANXIA_ENERGY_LABELS[key]} {amount:+d}")
    return ", ".join(parts)


def _format_xianxia_rank_prerequisite(rank_record: dict[str, Any]) -> str:
    prerequisite = str(rank_record.get("prerequisite_rank_name") or "").strip()
    if prerequisite:
        return prerequisite
    prerequisite_key = _normalize_xianxia_rank_key(rank_record.get("prerequisite_rank_key"))
    if prerequisite_key:
        return XIANXIA_MARTIAL_ART_RANK_LABELS.get(prerequisite_key, humanize_value(prerequisite_key))
    return "None"


def _present_xianxia_rank_abilities(
    values: Any,
    *,
    parent_href: str,
    rank_label: str = "",
    rank_ref: str = "",
    rank_key: str = "",
    is_incomplete_rank: bool = False,
    rank_completion_note: str = "",
    rank_completion_status: str = "",
    source_artifact: str = "",
) -> list[dict[str, Any]]:
    abilities: list[dict[str, Any]] = []
    for value in list(values or []):
        payload = dict(value or {}) if isinstance(value, dict) else {}
        ability_ref = str(payload.get("ability_ref") or "").strip()
        if not payload and not ability_ref:
            continue
        name = str(payload.get("name") or "").strip()
        if not name:
            name = humanize_value(payload.get("ability_key")) or "Rank ability"
        href = f"{parent_href}#{_xianxia_anchor_id_for_ref(ability_ref)}" if parent_href and ability_ref else ""
        resource_cost_text = _format_xianxia_rank_ability_resource_costs(
            payload.get("resource_costs")
            or payload.get("costs")
            or payload.get("cost")
        )
        range_text = _format_xianxia_rank_ability_tags(
            payload.get("range_tags") or payload.get("ranges")
        )
        damage_text = _format_xianxia_rank_ability_tags(
            payload.get("damage_effort_tags") or payload.get("damage")
        )
        duration_text = _format_xianxia_rank_ability_tags(
            payload.get("duration_tags") or payload.get("durations")
        )
        abilities.append(
            {
                "name": name,
                "href": href,
                "ref": ability_ref,
                "concept_type": "ability",
                "source_ref": ability_ref,
                "source_artifact": str(source_artifact).strip(),
                "kind": str(payload.get("kind") or humanize_value(payload.get("kind_key"))).strip(),
                "kind_key": str(payload.get("kind_key") or "").strip(),
                "support_label": _xianxia_support_label(
                    payload.get("support_state") or payload.get("xianxia_support_state")
                ),
                "support_state": str(
                    payload.get("support_state") or payload.get("xianxia_support_state") or ""
                ).strip(),
                "rank_label": str(rank_label).strip(),
                "rank_ref": str(rank_ref).strip(),
                "rank_key": str(rank_key).strip(),
                "is_incomplete_rank": bool(is_incomplete_rank),
                "incomplete_rank_note": str(rank_completion_note).strip(),
                "incomplete_rank_status": str(rank_completion_status).strip(),
                "resource_cost_text": resource_cost_text,
                "range_text": range_text,
                "damage_effort_text": damage_text,
                "duration_text": duration_text,
                "text": str(payload.get("text") or "").strip()
                or _format_xianxia_rank_ability_text(payload),
            }
        )
        abilities[-1]["ability"] = {
            "name": abilities[-1]["name"],
            "ref": abilities[-1]["ref"],
            "kind": abilities[-1]["kind"],
            "kind_key": abilities[-1]["kind_key"],
            "text": abilities[-1]["text"],
        }
    return abilities


def _format_xianxia_rank_ability_text(payload: dict[str, Any]) -> str:
    parts: list[str] = []
    resource_costs = (
        payload.get("resource_costs")
        or payload.get("costs")
        or payload.get("cost")
    )
    range_tags = payload.get("range_tags") or payload.get("ranges")
    damage_tags = payload.get("damage_effort_tags") or payload.get("damage")
    duration_tags = payload.get("duration_tags") or payload.get("durations")

    cost_text = _format_xianxia_rank_ability_resource_costs(resource_costs)
    if cost_text:
        parts.append(f"Costs: {cost_text}")

    range_text = _format_xianxia_rank_ability_tags(range_tags)
    if range_text:
        parts.append(f"Ranges: {range_text}")

    damage_text = _format_xianxia_rank_ability_tags(damage_tags)
    if damage_text:
        parts.append(f"Damage/Effort: {damage_text}")

    duration_text = _format_xianxia_rank_ability_tags(duration_tags)
    if duration_text:
        parts.append(f"Duration: {duration_text}")

    return "; ".join(parts)


def _format_xianxia_rank_ability_tags(values: Any) -> str:
    parts: list[str] = []
    for value in _xianxia_value_list(values):
        if isinstance(value, dict):
            continue
        text = str(value).strip()
        if not text:
            continue
        parts.append(text.replace("_", " "))
    return ", ".join(parts)


def _format_xianxia_rank_ability_resource_costs(value: Any) -> str:
    costs = _xianxia_value_list(value)
    if not costs:
        return ""

    parts: list[str] = []
    for cost in costs:
        if isinstance(cost, str):
            if ":" in cost:
                resource_key, amount = cost.split(":", 1)
                resource = resource_key.strip()
                value_text = amount.strip()
            else:
                resource = ""
                value_text = cost.strip()
        elif isinstance(cost, dict):
            resource = str(
                cost.get("resource_key")
                or cost.get("resource")
                or cost.get("resource_name")
                or cost.get("type")
                or ""
            ).strip()
            value_text = str(cost.get("amount") or "").strip()
        else:
            resource = str(cost or "").strip()
            value_text = ""

        if resource and value_text:
            parts.append(f"{resource.replace('_', ' ')} {value_text}")
        elif resource:
            parts.append(resource.replace("_", " "))
        elif value_text:
            parts.append(value_text)

    return "; ".join(parts)


def _present_xianxia_systems_references(
    campaign, definition, state, *, systems_service, include_operator_systems_references,
    include_basic_action_details: bool,
):
    from .auth import campaign_systems_browse_access
    from .campaign_visibility import VISIBILITY_ORDER
    from .committed_publication import read_snapshot
    from .systems_access import select_source_browse_entry_ids

    def without_catalog():
        return present_xianxia_rule_references(
            campaign, definition, state, get_rule=lambda key, slug: None,
        ), [], 0

    actor_request = has_request_context()
    if systems_service is None or not (actor_request or include_operator_systems_references):
        return without_catalog()

    campaign_slug = campaign.slug
    # Materialize the built-in library on legacy first use before pinning the
    # catalog and the current audience together.
    systems_service.get_campaign_library_for_character_read(campaign_slug)

    @read_snapshot
    def present():
        visible_to = campaign_systems_browse_access(campaign_slug)[0] if actor_request else tuple(VISIBILITY_ORDER)
        if not visible_to:
            return without_catalog()
        states = {
            state.source.source_id: state
            for state in systems_service.list_campaign_source_states_for_character_read(campaign_slug)
        }
        source = states.get(XIANXIA_HOMEBREW_SOURCE_ID)
        if source is None or not source.is_enabled or source.source.status != "active":
            return without_catalog()
        library_slug = source.source.library_slug
        rule_ids, _ = select_source_browse_entry_ids(
            campaign_slug, source, states, systems_service, visible_to, entry_type="rule",
        )
        action_ids, _ = select_source_browse_entry_ids(
            campaign_slug, source, states, systems_service, visible_to, entry_type="basic_action",
        )
        rule_ids = set(rule_ids.get("rule", ()))
        store = systems_service.store

        def has_readable_identity(entry):
            key = entry.entry_key.strip()
            return (
                bool(entry.slug and entry.slug == entry.slug.strip() and key)
                # Retained keys with whitespace use the Character reader's
                # normalized enablement lookup in addition to the bulk check.
                and (key == entry.entry_key
                     or systems_service.is_entry_enabled_for_character_read(campaign_slug, entry))
            )

        def get_rule(key, slug):
            entry = store.get_entry(library_slug, key)
            if entry is None:
                entry = store.get_entry_by_slug(library_slug, slug)
            if entry is not None and entry.id in rule_ids and has_readable_identity(entry):
                return entry
            return None

        actions = systems_service.list_entries_for_source_state(
            campaign_slug, source, entry_type="basic_action", entry_ids=action_ids.get("basic_action", []),
        )
        references = present_xianxia_rule_references(campaign, definition, state, get_rule=get_rule)
        visible_actions = [entry for entry in actions if has_readable_identity(entry)]
        details = (
            _present_xianxia_basic_action_links(
                campaign_slug, systems_service=systems_service, entries=visible_actions,
            )
            if include_basic_action_details else []
        )
        return references, details, len(visible_actions)

    return present()


def _present_xianxia_basic_action_links(
    campaign_slug: str,
    *,
    systems_service,
    entries,
) -> list[dict[str, str]]:
    entries = sorted(entries, key=_xianxia_catalog_entry_sort_key)
    actions: list[dict[str, str]] = []
    for entry in entries:
        metadata = dict(getattr(entry, "metadata", {}) or {})
        body = dict(getattr(entry, "body", {}) or {})
        action_body = dict(body.get("xianxia_basic_action") or {})
        support_state = (
            metadata.get("support_state")
            or metadata.get("xianxia_support_state")
            or action_body.get("support_state")
            or action_body.get("xianxia_support_state")
        )
        actions.append(
            {
                "title": str(getattr(entry, "title", "") or "Basic Action"),
                "href": build_systems_entry_href(campaign_slug, _systems_ref_for_entry(entry)),
                "support_label": _xianxia_support_label(support_state),
                "body_html": _xianxia_entry_body_html(
                    campaign_slug=campaign_slug,
                    systems_service=systems_service,
                    entry=entry,
                ),
                "range_tags": ", ".join(
                    humanize_value(tag) for tag in list(action_body.get("range_tags") or []) if str(tag).strip()
                ),
                "timing_tags": ", ".join(
                    humanize_value(tag) for tag in list(action_body.get("timing_tags") or []) if str(tag).strip()
                ),
            }
        )
    return actions


def _xianxia_entry_for_linked_record(
    campaign_slug: str,
    *,
    systems_ref: dict[str, Any],
    systems_service: Any | None,
) -> Any | None:
    if systems_service is None:
        return None
    entry_key = str(systems_ref.get("entry_key") or "").strip()
    slug = str(systems_ref.get("slug") or "").strip()
    if not entry_key and not slug:
        return None
    entry = (
        systems_service.get_entry_for_character_read(campaign_slug, entry_key)
        if entry_key else
        systems_service.get_entry_by_slug_for_character_read(campaign_slug, slug)
    )
    if entry is None or not systems_service.is_entry_enabled_for_character_read(campaign_slug, entry):
        return None
    for claimed, actual in (
        ("entry_key", "entry_key"), ("slug", "slug"),
        ("library_slug", "library_slug"), ("source_id", "source_id"),
        ("entry_type", "entry_type"), ("title", "title"),
    ):
        value = str(systems_ref.get(claimed) or "").strip()
        if value and value != str(getattr(entry, actual, "") or "").strip():
            return None
    if not has_request_context():
        return None
    from .auth import can_access_campaign_systems_entry
    return entry if can_access_campaign_systems_entry(campaign_slug, entry.slug) else None


def _xianxia_rank_records_by_ref(entry: Any | None) -> dict[str, dict[str, Any]]:
    if entry is None:
        return {}
    metadata = dict(getattr(entry, "metadata", {}) or {})
    body = dict(getattr(entry, "body", {}) or {})
    martial_art_body = dict(body.get("xianxia_martial_art") or {})
    raw_records = (
        metadata.get("martial_art_rank_records")
        or metadata.get("xianxia_martial_art_rank_records")
        or martial_art_body.get("rank_records")
        or martial_art_body.get("xianxia_martial_art_rank_records")
        or []
    )
    records: dict[str, dict[str, Any]] = {}
    for value in list(raw_records or []):
        record = dict(value or {}) if isinstance(value, dict) else {}
        rank_ref = str(record.get("rank_ref") or "").strip()
        if rank_ref:
            records[rank_ref] = record
    return records


def _xianxia_rank_catalog(entry: Any | None) -> list[dict[str, Any]]:
    if entry is None:
        return []
    metadata = dict(getattr(entry, "metadata", {}) or {})
    body = dict(getattr(entry, "body", {}) or {})
    martial_art_body = dict(body.get("xianxia_martial_art") or {})
    present_records = _xianxia_rank_record_list(
        metadata.get("martial_art_rank_records")
        or metadata.get("xianxia_martial_art_rank_records")
        or martial_art_body.get("rank_records")
        or martial_art_body.get("xianxia_martial_art_rank_records")
    )
    missing_records = _xianxia_rank_record_list(
        metadata.get("martial_art_missing_rank_records")
        or metadata.get("xianxia_martial_art_missing_rank_records")
        or martial_art_body.get("missing_rank_records")
        or martial_art_body.get("xianxia_martial_art_missing_rank_records")
    )
    completion_note = str(
        metadata.get("rank_completion_note")
        or martial_art_body.get("rank_completion_note")
        or ""
    ).strip()
    records_by_key: dict[str, dict[str, Any]] = {}
    for record in present_records + missing_records:
        rank_key = _normalize_xianxia_rank_key(record.get("rank_key"))
        rank_ref = str(record.get("rank_ref") or "").strip()
        key = rank_key or rank_ref
        if not key:
            continue
        normalized = dict(record)
        normalized["rank_key"] = rank_key
        if completion_note and _xianxia_rank_record_is_incomplete(normalized):
            normalized["rank_completion_note"] = completion_note
        records_by_key[key] = normalized
    return sorted(records_by_key.values(), key=_xianxia_rank_record_sort_key)


def _xianxia_rank_record_list(values: Any) -> list[dict[str, Any]]:
    return [dict(record) for record in list(values or []) if isinstance(record, dict)]


def _xianxia_rank_record_sort_key(record: dict[str, Any]) -> tuple[int, str]:
    rank_key = _normalize_xianxia_rank_key(record.get("rank_key"))
    try:
        rank_order = int(record.get("rank_order"))
    except (TypeError, ValueError):
        rank_order = (
            list(XIANXIA_MARTIAL_ART_RANK_KEYS).index(rank_key)
            if rank_key in XIANXIA_MARTIAL_ART_RANK_KEYS
            else 10_000
        )
    return (rank_order, str(record.get("rank_name") or rank_key).casefold())


def _xianxia_rank_record_is_incomplete(record: dict[str, Any]) -> bool:
    return bool(
        record.get("is_incomplete_rank")
        or record.get("rank_available_in_seed") is False
        or str(record.get("rank_completion_status") or "").strip()
        == "missing_intentional_draft"
        or str(record.get("incomplete_rank_reason") or "").strip()
        == "intentional_draft_content"
    )


def _xianxia_rank_catalog_completion_note(rank_catalog: list[dict[str, Any]]) -> str:
    for record in rank_catalog:
        note = str(record.get("rank_completion_note") or "").strip()
        if note:
            return note
    return ""


def _normalize_xianxia_rank_key(value: Any) -> str:
    return str(value if value is not None else "").strip().lower().replace("-", "_").replace(" ", "_")


def _systems_ref_for_entry(entry: Any) -> dict[str, str]:
    return {
        "library_slug": str(getattr(entry, "library_slug", "") or ""),
        "source_id": str(getattr(entry, "source_id", "") or ""),
        "entry_key": str(getattr(entry, "entry_key", "") or ""),
        "slug": str(getattr(entry, "slug", "") or ""),
        "title": str(getattr(entry, "title", "") or ""),
        "entry_type": str(getattr(entry, "entry_type", "") or ""),
    }


def _xianxia_catalog_entry_sort_key(entry: Any) -> tuple[int, str]:
    metadata = dict(getattr(entry, "metadata", {}) or {})
    order = _coerce_int(
        metadata.get("basic_action_catalog_order")
        or metadata.get("generic_technique_catalog_order")
        or metadata.get("martial_art_catalog_order"),
        default=10_000,
    )
    return (order, str(getattr(entry, "title", "") or "").casefold())


def _xianxia_support_label(value: Any) -> str:
    support_state = str(value or "").strip()
    if support_state == "reference_only":
        return "Reference only"
    return humanize_value(support_state)


def _present_xianxia_active_state(record: dict[str, Any], *, label: str) -> dict[str, Any]:
    name = str(record.get("name") or "").strip()
    return {
        "label": label,
        "name": name,
        "status_label": f"Active {label}: {name}" if name else f"No active {label} recorded",
        "systems_ref": dict(record.get("systems_ref") or {}),
    }


def build_reference_sections(
    campaign: Campaign,
    definition_payload: dict[str, Any],
    state: dict[str, Any],
    *,
    include_player_notes: bool = True,
) -> list[dict[str, str]]:
    sections: list[dict[str, str]] = []
    seen_keys: set[tuple[str, str]] = set()
    profile = dict(definition_payload.get("profile") or {})
    reference_notes = dict(definition_payload.get("reference_notes") or {})
    alias_index: WikiLinkIndex | None = None
    alias_identity: tuple[tuple[str, str], ...] | None = None

    def add_section(title: str, markdown_text: str) -> None:
        nonlocal alias_identity, alias_index
        clean_title = title.strip()
        clean_body = markdown_text.strip()
        if not clean_title or not clean_body:
            return
        signature = (clean_title.lower(), clean_body)
        if signature in seen_keys:
            return
        if alias_index is None:
            alias_index = build_alias_index(campaign)
            alias_identity = _campaign_alias_identity(alias_index)
        html = render_campaign_markdown(
            campaign,
            clean_body,
            _alias_index=alias_index,
            _alias_identity=alias_identity,
        )
        if not html:
            return
        seen_keys.add(signature)
        sections.append({"title": clean_title, "html": html})

    add_section("Biography", str(profile.get("biography_markdown") or ""))
    add_section("Personality", str(profile.get("personality_markdown") or ""))

    custom_sections = list(reference_notes.get("custom_sections") or [])
    if not any(str(section.get("title") or "").strip().lower() == "additional notes" for section in custom_sections):
        add_section("Additional Notes", str(reference_notes.get("additional_notes_markdown") or ""))

    add_section(
        "Allies and Organizations",
        str(reference_notes.get("allies_and_organizations_markdown") or ""),
    )

    for section in custom_sections:
        title = str(section.get("title") or "")
        if title.strip().lower().startswith("actions:"):
            continue
        add_section(title, str(section.get("body_markdown") or ""))

    return sections


def build_systems_entry_href(campaign_slug: str, systems_ref: Any) -> str:
    payload = dict(systems_ref or {})
    slug = str(payload.get("slug") or "").strip()
    if not slug or not campaign_slug.strip():
        return ""
    return f"/campaigns/{campaign_slug}/systems/entries/{slug}"


def build_campaign_page_href(campaign_slug: str, page_ref: Any) -> str:
    payload = dict(page_ref or {}) if isinstance(page_ref, dict) else {}
    slug = str(payload.get("slug") or payload.get("page_slug") or "").strip()
    if not slug:
        slug = str(page_ref or "").strip()
    if not slug or not campaign_slug.strip():
        return ""
    return f"/campaigns/{campaign_slug}/pages/{slug}"


def build_character_entry_href(
    campaign_slug: str,
    *,
    systems_ref: Any = None,
    page_ref: Any = None,
) -> str:
    systems_href = build_systems_entry_href(campaign_slug, systems_ref)
    if systems_href:
        return systems_href
    return build_campaign_page_href(campaign_slug, page_ref)


def resolve_feature_description_html(
    campaign: Campaign,
    feature: dict[str, Any],
    *,
    systems_service: Any | None = None,
    campaign_page_records: list[Any] | None = None,
    prefer_current_source: bool = False,
) -> str:
    if prefer_current_source:
        # The caller establishes current feature authority and an explicit link.
        # Saved prose is retained in the durable definition for history. It must
        # not become current rules or accompany an active source-derived feature.
        current_payload = dict(feature)
        current_payload.pop("description_markdown", None)
        ref = dict(current_payload.get("systems_ref") or {})
        if ref:
            getter = getattr(systems_service, "get_entry_for_character_read", None)
            entry = (getter(campaign.slug, ref["entry_key"])
                     if callable(getter) and isinstance(ref.get("entry_key"), str) else None)
            exact = entry is not None and all(value == getattr(entry, key, None) for key, value in ref.items())
            current_html = (str(systems_service.build_character_sheet_entry_body_html(campaign.slug, entry) or "").strip()
                            if exact else "")
        else:
            current_html = resolve_linked_entry_description_html(
                campaign, current_payload, systems_service=systems_service,
                campaign_page_records=campaign_page_records)
        return current_html or "<p>Current source description is unavailable.</p>"
    return resolve_linked_entry_description_html(
        campaign,
        feature,
        systems_service=systems_service,
        campaign_page_records=campaign_page_records,
    )


def resolve_item_description_html(
    campaign: Campaign,
    item: dict[str, Any],
    *,
    systems_service: Any | None = None,
    campaign_page_records: list[Any] | None = None,
) -> str:
    description_markdown = str(item.get("description_markdown") or "").strip()
    if description_markdown:
        return render_campaign_markdown(campaign, description_markdown)

    entry = resolve_linked_systems_entry(campaign, item, systems_service=systems_service)
    if entry is not None and systems_service is not None:
        properties_html = build_item_properties_html(entry)
        body_html = str(systems_service.build_character_sheet_entry_body_html(campaign.slug, entry) or "").strip()
        return "".join(part for part in (properties_html, body_html) if part)

    return resolve_linked_entry_description_html(
        campaign,
        item,
        systems_service=systems_service,
        campaign_page_records=campaign_page_records,
    )


def build_item_properties_html(entry: Any) -> str:
    if str(getattr(entry, "entry_type", "") or "").strip() != "item":
        return ""
    rows = item_property_rows(entry)
    if not rows:
        return ""
    row_html = "".join(
        (
            "<li>"
            f"<span>{escape(label)}</span>"
            f"<strong>{escape(value)}</strong>"
            "</li>"
        )
        for label, value in rows
        if label and value
    )
    if not row_html:
        return ""
    return (
        '<div class="item-property-summary">'
        "<h5>Item properties</h5>"
        f'<ul class="plain-list slot-list">{row_html}</ul>'
        "</div>"
    )


def item_property_rows(entry: Any) -> list[tuple[str, str]]:
    metadata = dict(getattr(entry, "metadata", {}) or {})
    profile = item_weapon_profile(entry, metadata)
    armor_profile = item_armor_profile(entry, metadata)
    rows: list[tuple[str, str]] = []

    weapon_category = str(metadata.get("weapon_category") or profile.get("weapon_category") or "").strip()
    weapon_type = item_weapon_type_label(metadata.get("weapon_type") or metadata.get("type") or profile.get("type"))
    damage = item_damage_label(metadata, profile)
    versatile_damage = str(metadata.get("versatile_damage") or profile.get("versatile_damage") or "").strip()
    range_label = str(metadata.get("range") or profile.get("range") or "").strip()
    properties = item_properties_label(metadata.get("properties") or metadata.get("property") or profile.get("properties"))

    if weapon_category:
        rows.append(("Weapon Category", weapon_category.title()))
    if weapon_type:
        rows.append(("Weapon Type", weapon_type))
    if damage:
        rows.append(("Damage", damage))
    if versatile_damage:
        rows.append(("Versatile Damage", versatile_damage))
    if range_label:
        rows.append(("Range", range_label))
    if properties:
        rows.append(("Weapon Properties", properties))

    if armor_profile:
        armor_category = str(armor_profile.get("armor_category") or "").strip().lower()
        armor_category_label = ARMOR_TYPE_LABELS.get(armor_category, armor_category.title())
        if armor_category_label:
            rows.append(("Armor Category", armor_category_label))
        armor_class_label = item_armor_class_label(armor_profile)
        if armor_class_label:
            rows.append(("Armor Class", armor_class_label))
        dex_label = item_armor_dex_label(armor_profile)
        if dex_label:
            rows.append(("Dexterity", dex_label))
        minimum_strength = armor_profile.get("minimum_strength")
        if minimum_strength not in (None, "", False):
            rows.append(("Strength", f"Requires STR {minimum_strength}"))
        if armor_profile.get("stealth_disadvantage"):
            rows.append(("Stealth", "Disadvantage"))
    else:
        armor_class = str(metadata.get("ac") or "").strip()
        if armor_class:
            rows.append(("Armor Class", armor_class))
        strength = str(metadata.get("strength") or "").strip()
        if strength:
            rows.append(("Strength", strength))
        if metadata.get("stealth_disadvantage"):
            rows.append(("Stealth", "Disadvantage"))
    attunement = str(metadata.get("attunement") or "").strip()
    if attunement and attunement.lower() not in {"false", "none", "no"}:
        rows.append(("Attunement", attunement))

    return rows


def item_armor_profile(entry: Any, metadata: dict[str, Any]) -> dict[str, Any]:
    raw_profile = metadata.get("armor_profile")
    if isinstance(raw_profile, dict):
        return dict(raw_profile)

    title = str(getattr(entry, "title", "") or "").strip()
    title_key = normalize_lookup(title)
    profiles = _load_phb_armor_profiles()
    if title_key in profiles:
        return dict(profiles[title_key])

    base_item = str(metadata.get("base_item") or "").split("|", 1)[0].strip()
    base_item_key = normalize_lookup(base_item)
    if base_item_key in profiles:
        profile = dict(profiles[base_item_key])
        bonus_ac = _item_optional_int(metadata.get("bonus_ac"))
        if bonus_ac is not None:
            profile["bonus_ac"] = bonus_ac
        return profile

    type_code = str(metadata.get("type") or "").split("|", 1)[0].strip().upper()
    base_ac = _item_optional_int(metadata.get("ac"))
    if type_code not in {"LA", "MA", "HA", "S"} or base_ac is None:
        return {}
    armor_category = {
        "LA": "light",
        "MA": "medium",
        "HA": "heavy",
        "S": "shield",
    }[type_code]
    return {
        "title": title,
        "type": type_code,
        "armor_category": armor_category,
        "base_ac": base_ac,
        "uses_dex": type_code in {"LA", "MA"},
        "dex_cap": 2 if type_code == "MA" else None,
        "is_shield": type_code == "S",
        "bonus_ac": _item_optional_int(metadata.get("bonus_ac")) or 0,
        "minimum_strength": _item_optional_int(metadata.get("strength")),
        "stealth_disadvantage": bool(metadata.get("stealth_disadvantage")),
    }


def item_armor_class_label(profile: dict[str, Any]) -> str:
    base_ac = _item_optional_int(profile.get("base_ac"))
    bonus_ac = _item_optional_int(profile.get("bonus_ac")) or 0
    if base_ac is None:
        return ""
    if bool(profile.get("is_shield")):
        shield_bonus = base_ac + bonus_ac
        return f"+{shield_bonus} AC"
    final_base = base_ac + bonus_ac
    if bonus_ac:
        return f"{final_base} while worn ({base_ac} base + {bonus_ac} bonus)"
    if bool(profile.get("uses_dex")):
        dex_cap = profile.get("dex_cap")
        if dex_cap not in (None, "", False):
            return f"{base_ac} + Dex modifier (max {dex_cap})"
        return f"{base_ac} + Dex modifier"
    return str(base_ac)


def item_armor_dex_label(profile: dict[str, Any]) -> str:
    if bool(profile.get("is_shield")):
        return ""
    if not bool(profile.get("uses_dex")):
        return "No Dex modifier"
    dex_cap = profile.get("dex_cap")
    if dex_cap not in (None, "", False):
        return f"Dex modifier applies, max {dex_cap}"
    return "Dex modifier applies"


def _item_optional_int(value: Any) -> int | None:
    if value in (None, ""):
        return None
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)):
        return int(value)
    match = re.search(r"[-+]?\d+", str(value))
    if match is None:
        return None
    return int(match.group(0))


def item_weapon_profile(entry: Any, metadata: dict[str, Any]) -> dict[str, Any]:
    raw_profile = metadata.get("weapon_profile")
    if isinstance(raw_profile, dict):
        return dict(raw_profile)
    profiles = _load_phb_weapon_profiles()
    title = str(getattr(entry, "title", "") or "").strip()
    title_key = normalize_lookup(title)
    if title_key in profiles:
        return dict(profiles[title_key])
    base_item = str(metadata.get("base_item") or "").strip()
    base_item_key = normalize_lookup(base_item)
    if base_item_key in profiles:
        return dict(profiles[base_item_key])
    return {}


def item_weapon_type_label(value: Any) -> str:
    raw_value = str(value or "").split("|", 1)[0].strip().upper()
    if raw_value == "M":
        return "Melee weapon"
    if raw_value == "R":
        return "Ranged weapon"
    return ""


def item_damage_label(metadata: dict[str, Any], profile: dict[str, Any]) -> str:
    explicit_damage = str(metadata.get("damage") or "").strip()
    if explicit_damage:
        return explicit_damage
    damage = str(metadata.get("dmg1") or profile.get("damage") or "").strip()
    if not damage:
        return ""
    damage_type = str(metadata.get("damage_type") or profile.get("damage_type") or "").strip().upper()
    damage_type_label = DAMAGE_TYPE_LABELS.get(damage_type, str(metadata.get("damage_type") or "").strip())
    return " ".join(part for part in (damage, damage_type_label) if part)


def item_properties_label(value: Any) -> str:
    if value in (None, ""):
        return ""
    raw_values = value if isinstance(value, list) else [value]
    labels = []
    for raw_value in raw_values:
        clean_value = str(raw_value or "").strip()
        if not clean_value:
            continue
        labels.append(WEAPON_PROPERTY_LABELS.get(clean_value.upper(), clean_value))
    return ", ".join(labels)


def resolve_linked_systems_entry(
    campaign: Campaign,
    entry_payload: dict[str, Any],
    *,
    systems_service: Any | None = None,
) -> Any | None:
    if systems_service is None:
        return None
    systems_ref = dict(entry_payload.get("systems_ref") or {})
    slug = str(systems_ref.get("slug") or "").strip()
    if not slug:
        return None
    return systems_service.get_entry_by_slug_for_campaign(campaign.slug, slug)


def resolve_spell_description_html(
    campaign: Campaign,
    spell: dict[str, Any],
    *,
    systems_service: Any | None = None,
    campaign_page_records: list[Any] | None = None,
) -> str:
    return resolve_linked_entry_description_html(
        campaign,
        spell,
        systems_service=systems_service,
        campaign_page_records=campaign_page_records,
    )


SPELL_SCHOOL_LABELS = {
    "a": "Abjuration",
    "abj": "Abjuration",
    "abjuration": "Abjuration",
    "c": "Conjuration",
    "conj": "Conjuration",
    "conjuration": "Conjuration",
    "d": "Divination",
    "div": "Divination",
    "divination": "Divination",
    "e": "Enchantment",
    "enc": "Enchantment",
    "enchantment": "Enchantment",
    "v": "Evocation",
    "evoc": "Evocation",
    "evocation": "Evocation",
    "i": "Illusion",
    "ill": "Illusion",
    "illusion": "Illusion",
    "n": "Necromancy",
    "nec": "Necromancy",
    "necromancy": "Necromancy",
    "t": "Transmutation",
    "trans": "Transmutation",
    "transmutation": "Transmutation",
}


def spell_presentation_level(
    spell_payload: dict[str, Any],
    *,
    linked_systems_metadata: dict[str, Any] | None = None,
) -> int | None:
    for source in (spell_payload, dict(spell_payload.get("metadata") or {}), dict(linked_systems_metadata or {})):
        for key in ("spell_level", "level"):
            raw_level = source.get(key)
            if raw_level in {"", None}:
                continue
            try:
                return max(int(raw_level), 0)
            except (TypeError, ValueError):
                continue
    if "cantrip" in normalize_lookup(str(spell_payload.get("mark") or "")):
        return 0
    return None


def spell_presentation_level_label(level: int | None) -> str:
    if level is None:
        return "Spell"
    if level <= 0:
        return "Cantrip"
    return spell_level_label(level)


def spell_presentation_level_section_title(level: int | None) -> str:
    if level is None:
        return "Other spells"
    if level <= 0:
        return "Cantrips"
    return spell_level_label(level)


def spell_presentation_school(
    spell_payload: dict[str, Any],
    *,
    linked_systems_metadata: dict[str, Any] | None = None,
) -> str:
    for source in (spell_payload, dict(spell_payload.get("metadata") or {}), dict(linked_systems_metadata or {})):
        raw_school = str(source.get("school") or "").strip()
        if not raw_school:
            continue
        return SPELL_SCHOOL_LABELS.get(normalize_lookup(raw_school), raw_school)
    return ""


def spell_payload_has_concentration(
    spell_payload: dict[str, Any],
    *,
    linked_systems_metadata: dict[str, Any] | None = None,
) -> bool:
    if bool(spell_payload.get("concentration")):
        return True
    if "concentration" in normalize_lookup(str(spell_payload.get("duration") or "")):
        return True
    for duration in list(dict(linked_systems_metadata or {}).get("duration") or []):
        if isinstance(duration, dict) and bool(duration.get("concentration")):
            return True
    return False


def spell_payload_can_upcast(
    spell_payload: dict[str, Any],
    *,
    spell_level: int | None,
    linked_systems_entry: Any | None = None,
    description_html: str = "",
) -> bool:
    if spell_level is not None and spell_level <= 0:
        return False
    for key in (
        "can_upcast",
        "is_upcastable",
        "upcast",
        "upcastable",
    ):
        if bool(spell_payload.get(key)):
            return True
    for key in (
        "at_higher_levels",
        "higher_level",
        "higher_levels",
        "entries_higher_level",
        "entriesHigherLevel",
    ):
        if spell_payload.get(key):
            return True
    entry_body = dict(getattr(linked_systems_entry, "body", None) or {})
    if entry_body.get("entries_higher_level") or entry_body.get("entriesHigherLevel"):
        return True
    entry_metadata = dict(getattr(linked_systems_entry, "metadata", None) or {})
    if entry_metadata.get("entries_higher_level") or entry_metadata.get("entriesHigherLevel"):
        return True
    detail_text = normalize_lookup(description_html)
    return "at higher levels" in detail_text or "using a spell slot of" in detail_text


def _coerce_spell_detail_lines(
    payload_value: Any,
    *,
    max_depth: int = 5,
) -> list[str]:
    if max_depth <= 0:
        return []

    if payload_value in (None, "", 0, False, [], {}):
        return []

    if isinstance(payload_value, str):
        rendered = payload_value.strip()
        return [rendered] if rendered else []

    if isinstance(payload_value, dict):
        lines: list[str] = []
        preferred_keys = ("text", "entry", "entries", "name", "header", "title", "description")
        for key in preferred_keys:
            if key not in payload_value:
                continue
            lines.extend(
                _coerce_spell_detail_lines(
                    payload_value.get(key),
                    max_depth=max_depth - 1,
                )
            )
        if lines:
            return lines
        for nested in payload_value.values():
            lines.extend(
                _coerce_spell_detail_lines(
                    nested,
                    max_depth=max_depth - 1,
                )
            )
        return lines

    if isinstance(payload_value, (list, tuple)):
        lines: list[str] = []
        for item in payload_value:
            lines.extend(_coerce_spell_detail_lines(item, max_depth=max_depth - 1))
        return lines

    rendered = str(payload_value).strip()
    return [rendered] if rendered else []


def _coalesce_spell_detail_text(payload_value: Any) -> str:
    return " ".join(line for line in _coerce_spell_detail_lines(payload_value) if line.strip()).strip()


def spell_payload_higher_level_text(
    spell_payload: dict[str, Any],
    *,
    linked_systems_entry: Any | None = None,
    linked_systems_metadata: dict[str, Any] | None = None,
) -> str:
    payload_sources = (
        spell_payload,
        dict(spell_payload.get("metadata") or {}),
        dict(linked_systems_metadata or {}),
    )

    spell_payload_keys = (
        "at_higher_levels",
        "higher_level",
        "higher_levels",
        "entries_higher_level",
        "entriesHigherLevel",
    )

    for payload in payload_sources:
        for key in spell_payload_keys:
            text = _coalesce_spell_detail_text(payload.get(key))
            if text:
                return text

    entry_body = dict(getattr(linked_systems_entry, "body", None) or {})
    for key in ("entries_higher_level", "entriesHigherLevel"):
        text = _coalesce_spell_detail_text(entry_body.get(key))
        if text:
            return text

    entry_metadata = dict(getattr(linked_systems_entry, "metadata", None) or {})
    for key in ("entries_higher_level", "entriesHigherLevel"):
        text = _coalesce_spell_detail_text(entry_metadata.get(key))
        if text:
            return text

    return ""


def spellcasting_stat_line(
    ability: str,
    save_dc: Any | None,
    attack_bonus: Any | None,
) -> str:
    parts = []
    if ability:
        parts.append(f"{ability} spellcasting")
    if save_dc not in {"", None}:
        parts.append(f"Save DC {save_dc}")
    formatted_attack_bonus = format_signed(attack_bonus)
    if formatted_attack_bonus:
        parts.append(f"Attack {formatted_attack_bonus}")
    return " | ".join(parts)


def spell_level_sections(
    row_spells: list[dict[str, Any]],
    *,
    suppress_always_prepared_source_package: bool = False,
) -> list[dict[str, Any]]:
    spells_by_level: dict[object, list[dict[str, Any]]] = OrderedDict()
    for spell in row_spells:
        level = spell.get("level")
        key: object = int(level) if level is not None else "unknown"
        spells_by_level.setdefault(key, [])
        spells_by_level[key].append(spell)

    def _level_sort_key(level_key: object) -> int:
        if isinstance(level_key, int):
            return level_key
        return 99

    sections: list[dict[str, Any]] = []
    for level_key in sorted(spells_by_level.keys(), key=_level_sort_key):
        level_spells = spells_by_level[level_key]
        spell_groups: OrderedDict[str, dict[str, Any]] = OrderedDict()
        for spell in level_spells:
            package_key = str(spell.get("source_package_key") or "").strip()
            group_key = package_key or "__default__"
            if group_key not in spell_groups:
                group_spells = [
                    group_spell
                    for group_spell in level_spells
                    if str(group_spell.get("source_package_key") or "").strip() == package_key
                ]
                group_is_always_prepared_package = bool(
                    suppress_always_prepared_source_package
                    and package_key
                    and all(
                        "Always prepared" in list(group_spell.get("badges") or [])
                        for group_spell in group_spells
                    )
                )
                if group_is_always_prepared_package:
                    spell_level_title = ""
                    spell_level_note = ""
                    spell_level_meta = ""
                else:
                    spell_level_title = str(spell.get("source_package_label") or "").strip()
                    spell_level_note = str(spell.get("source_package_note") or "").strip()
                    spell_level_meta = str(spell.get("source_package_meta") or "").strip()
                spell_groups[group_key] = {
                    "title": spell_level_title,
                    "note": spell_level_note,
                    "meta": spell_level_meta,
                    "spells": [],
                }
            spell_groups[group_key]["spells"].append(spell)
        first_spell = level_spells[0] if level_spells else {}
        sections.append(
            {
                "level": None if level_key == "unknown" else int(level_key),
                "title": str(first_spell.get("level_section_title") or "Other spells"),
                "groups": list(spell_groups.values()),
            }
        )
    return sections


def resolve_linked_entry_description_html(
    campaign: Campaign,
    entry_payload: dict[str, Any],
    *,
    systems_service: Any | None = None,
    campaign_page_records: list[Any] | None = None,
) -> str:
    description_markdown = str(entry_payload.get("description_markdown") or "").strip()
    if description_markdown:
        return render_campaign_markdown(campaign, description_markdown)

    entry = resolve_linked_systems_entry(campaign, entry_payload, systems_service=systems_service)
    if entry is not None and systems_service is not None:
        return str(systems_service.build_character_sheet_entry_body_html(campaign.slug, entry) or "").strip()

    page_slug = normalize_page_ref_slug(entry_payload.get("page_ref"))
    if not page_slug:
        return ""
    normalized_page_slug = page_slug.replace("\\", "/").strip().lower()
    for page_record in list(campaign_page_records or []):
        record_ref = str(getattr(page_record, "page_ref", "") or "").replace("\\", "/").strip().lower()
        page = getattr(page_record, "page", None)
        route_slug = str(getattr(page, "route_slug", "") or "").replace("\\", "/").strip().lower()
        if normalized_page_slug not in {record_ref, route_slug}:
            continue
        body_markdown = str(getattr(page_record, "body_markdown", "") or "").strip()
        if not body_markdown and page is not None:
            body_markdown = str(getattr(page, "body_markdown", "") or "").strip()
        if body_markdown:
            return render_campaign_markdown(campaign, body_markdown)
        body_html = str(getattr(page, "body_html", "") or "").strip() if page is not None else ""
        if body_html:
            return body_html
    return ""


def should_hide_redundant_choice_feature(
    feature: dict[str, Any],
    *,
    has_hit_point_details: bool,
    has_language_details: bool,
    has_proficiency_details: bool,
    has_skill_details: bool,
    has_named_feats: bool,
) -> bool:
    if blocks_page_companion_heuristics(feature) or _suppressed_activated_feature(feature):
        return False
    if str(feature.get("tracker_ref") or "").strip():
        return False
    activation_type = str(feature.get("activation_type") or "").strip().lower()
    if activation_type and activation_type != "passive":
        return False

    feature_name = normalize_feature_name(feature.get("name"))
    if feature_name in REDUNDANT_FEATURE_CHOICE_NAMES:
        return True
    if feature_name in REDUNDANT_PASSIVE_FEATURE_NAMES:
        return True
    if feature_name == "hit points":
        return has_hit_point_details
    if feature_name == "proficiencies":
        return has_proficiency_details
    if feature_name == "languages":
        return has_language_details
    if feature_name == "skills":
        return has_skill_details
    if feature_name == "feat":
        return has_named_feats
    return False


def _suppressed_feature_messages(feature: dict[str, Any]) -> tuple[str, str]:
    """Describe an already-suppressed projected feature without changing eligibility."""
    if feature.get("authority_status") == "REPLACED":
        return "Replaced", "This feature has been replaced."
    return "Needs source repair", "Source needs repair."


def _suppressed_activated_feature(feature: dict[str, Any]) -> bool:
    status = str(feature.get("authority_status") or "").strip().upper()
    if not (feature.get("mechanics_suppressed") or status and status != "VERIFIED"):
        return False
    if not has_app_context():
        return False
    from .committed_publication import active
    return active()


def nest_feature_components(
    entries: list[dict[str, Any]],
    *,
    campaign: Campaign | None = None,
    systems_service: Any | None = None,
) -> None:
    if not entries:
        return

    def extract_selected_replicate_magic_item_name(entry: dict[str, Any]) -> str:
        if entry.get("page_choice_display") or entry.get("suppressed_historical"):
            return ""
        if not _is_replicate_magic_item_feature(entry):
            return ""
        return _replicate_magic_item_selection_name(entry.get("name"))

    def attach_replicate_magic_item_child(entry: dict[str, Any]) -> None:
        if entry.get("page_choice_display") or entry.get("suppressed_historical"):
            return
        if not _is_replicate_magic_item_feature(entry):
            return
        if entry.get("typed_recipe_mode"):
            item_systems_ref = entry.get("typed_recipe_result_ref")
            if not item_systems_ref:
                return
            item_name = item_systems_ref["title"]
        else:
            item_name = extract_selected_replicate_magic_item_name(entry)
            if not item_name:
                return
            item_systems_ref = resolve_systems_ref_by_exact_title(
                campaign, systems_service, item_name, entry_type="item")
        entry.setdefault("children", [])
        if any(
            normalize_feature_name(child.get("name")) == normalize_feature_name(item_name)
            for child in entry["children"]
        ):
            return
        entry["children"].append(
            {
                "id": "",
                "name": item_name,
                "category": str(entry.get("category") or "class_feature").strip(),
                "href": build_systems_entry_href(campaign.slug, item_systems_ref) if campaign is not None else "",
                "systems_ref": item_systems_ref,
                "metadata": [],
                "description_html": "",
                "children": [],
            }
        )

    entries_by_name: dict[str, list[dict[str, Any]]] = {}
    entries_by_id: dict[str, dict[str, Any]] = {}
    for entry in entries:
        if not entry.get("page_choice_display") and not entry.get("suppressed_historical"):
            entries_by_name.setdefault(normalize_feature_name(entry.get("name")), []).append(entry)
        entry_id = str(entry.get("id") or "").strip()
        if entry_id:
            entries_by_id.setdefault(entry_id, entry)

    moved_ids: set[int] = set()
    hidden_ids = {
        id(entry)
        for entry in entries
        if should_hide_empty_armorer_mode_component(entry, entries_by_name)
    }

    def first_entry(name: str) -> dict[str, Any] | None:
        for candidate in entries_by_name.get(name, []):
            if id(candidate) not in hidden_ids:
                return candidate
        return None

    def attach_child_to_parent(parent: dict[str, Any] | None, child: dict[str, Any]) -> bool:
        if parent is None or parent is child or id(parent) in hidden_ids or id(child) in hidden_ids:
            return False
        parent.setdefault("children", []).append(child)
        moved_ids.add(id(child))
        return True

    def attach_child(parent_name: str, child: dict[str, Any]) -> bool:
        return attach_child_to_parent(first_entry(parent_name), child)

    for child_name, parent_name in ARMORER_COMPONENT_PARENT_NAMES.items():
        child = first_entry(child_name)
        if child is not None:
            attach_child(parent_name, child)

    for entry in entries:
        if id(entry) in hidden_ids or id(entry) in moved_ids or entry.get("page_choice_display") or entry.get("suppressed_historical"):
            continue

        entry_name = normalize_feature_name(entry.get("name"))
        parent_feature_id = ""
        for candidate_key in FEATURE_PARENT_ID_KEYS:
            candidate_value = str(entry.get(candidate_key) or "").strip()
            if candidate_value:
                parent_feature_id = candidate_value
                break
        if parent_feature_id:
            parent_entry = entries_by_id.get(parent_feature_id)
            if attach_child_to_parent(parent_entry, entry):
                continue

        for prefix, parent_name in ARMORER_ARMOR_MODEL_PARENT_NAMES.items():
            if entry_name.startswith(prefix):
                attach_child(parent_name, entry)
                break
        else:
            if entry_name in ARTIFICER_INFUSION_CHILD_NAMES:
                parent = first_entry(ARTIFICER_INFUSIONS_PARENT_NAME)
                if parent is not None:
                    attach_child(ARTIFICER_INFUSIONS_PARENT_NAME, entry)

    for entry in entries:
        attach_replicate_magic_item_child(entry)

    if moved_ids or hidden_ids:
        entries[:] = [entry for entry in entries if id(entry) not in moved_ids and id(entry) not in hidden_ids]
    for entry in entries:
        entry.pop("page_choice_display", None)


def should_hide_empty_armorer_mode_component(
    entry: dict[str, Any],
    entries_by_name: dict[str, list[dict[str, Any]]],
) -> bool:
    if entry.get("page_choice_display") or entry.get("suppressed_historical"):
        return False
    name = str(entry.get("name") or "").strip()
    normalized_name = normalize_feature_name(name)
    if not any(normalized_name.startswith(prefix) for prefix in ARMORER_ARMOR_MODEL_PARENT_NAMES):
        return False
    base_name = ARMORER_EMPTY_MODE_SUFFIX_RE.sub("", name).strip()
    if not base_name or normalize_feature_name(base_name) == normalized_name:
        return False
    if normalize_feature_name(base_name) not in entries_by_name:
        return False
    if str(entry.get("href") or "").strip():
        return False
    if str(entry.get("description_html") or "").strip():
        return False
    metadata = [
        str(item).strip()
        for item in list(entry.get("metadata") or [])
        if str(item).strip() and normalize_feature_name(item) not in {"action", "bonus action", "reaction", "passive"}
    ]
    return not metadata


def normalize_feature_name(value: Any) -> str:
    return str(value or "").strip().lower()


def _is_artificer_infusions_parent(feature: dict[str, Any]) -> bool:
    return not (feature.get("page_choice_display") or feature.get("suppressed_historical") or blocks_page_companion_heuristics(feature)) and normalize_feature_name(feature.get("name")) == ARTIFICER_INFUSIONS_PARENT_NAME


def _is_replicate_magic_item_feature(feature: dict[str, Any]) -> bool:
    if feature.get("typed_recipe_mode"):
        from .character_infusion_recipes import REPLICATE
        return (not feature.get("suppressed_historical") and not feature.get("page_choice_display")
                and dict(feature.get("systems_ref") or {}).get("entry_key") == REPLICATE)
    return not (feature.get("page_choice_display") or feature.get("suppressed_historical") or blocks_page_companion_heuristics(feature)) and normalize_feature_name(feature.get("name")).startswith(
        REPLICATE_MAGIC_ITEM_FEATURE_NAME
    )


def _replicate_magic_item_selection_name(feature_name: Any) -> str:
    match = re.search(r"\(\s*([^)]+?)\s*\)\s*$", str(feature_name or "").strip())
    if match is None:
        return ""
    return match.group(1).strip()


def resolve_feature_presentation_systems_ref(
    campaign: Campaign,
    feature: dict[str, Any],
    *,
    systems_service: Any | None = None,
) -> dict[str, str]:
    if blocks_page_companion_heuristics(feature) or _suppressed_activated_feature(feature):
        return {}
    if _is_artificer_infusions_parent(feature):
        return resolve_systems_ref_by_exact_title(
            campaign,
            systems_service,
            ARTIFICER_INFUSIONS_SYSTEMS_TITLE,
            entry_type="classfeature",
            preferred_source_ids=("TCE",),
        )

    if _is_replicate_magic_item_feature(feature):
        return resolve_systems_ref_by_exact_title(
            campaign,
            systems_service,
            REPLICATE_MAGIC_ITEM_SYSTEMS_TITLE,
            entry_type="optionalfeature",
            preferred_source_ids=("TCE",),
        )

    feature_name = str(feature.get("name") or "").strip()
    if normalize_feature_name(feature_name) in ARTIFICER_INFUSION_CHILD_NAMES:
        return resolve_systems_ref_by_exact_title(
            campaign,
            systems_service,
            feature_name,
            entry_type="optionalfeature",
            preferred_source_ids=("TCE",),
        )

    return {}


def resolve_systems_ref_by_exact_title(
    campaign: Campaign | None,
    systems_service: Any | None,
    title: str,
    *,
    entry_type: str,
    preferred_source_ids: tuple[str, ...] = (),
) -> dict[str, str]:
    normalized_title = normalize_lookup(title)
    if (
        campaign is None
        or systems_service is None
        or not hasattr(systems_service, "search_entries_for_campaign")
        or not normalized_title
    ):
        return {}
    entries = list(
        systems_service.search_entries_for_campaign(
            campaign.slug,
            query=title,
            entry_type=entry_type,
            limit=20,
        )
        or []
    )
    exact_entries = [
        entry
        for entry in entries
        if normalize_lookup(str(getattr(entry, "title", "") or "")) == normalized_title
    ]
    if not exact_entries:
        return {}
    preferred_source_keys = [source_id.strip().upper() for source_id in preferred_source_ids if source_id.strip()]
    for source_id in preferred_source_keys:
        for entry in exact_entries:
            if str(getattr(entry, "source_id", "") or "").strip().upper() == source_id:
                return _systems_ref_for_entry(entry)
    return _systems_ref_for_entry(exact_entries[0])


def _suppress_artificer_infusions_summary_lines(description_html: str) -> str:
    if not description_html:
        return ""
    cleaned = str(description_html)
    for marker in ARTIFICER_INFUSIONS_SUMMARY_REMOVAL_MARKERS:
        escaped = re.escape(marker)
        cleaned = re.sub(
            rf"<(?:p|li)[^>]*>(?:(?!</(?:p|li)>).)*{escaped}.*?</(?:p|li)>",
            "",
            cleaned,
            flags=re.IGNORECASE | re.DOTALL,
        )
    return cleaned.strip()


def cleanup_feature_description_html(feature: dict[str, Any], description_html: str) -> str:
    if _is_artificer_infusions_parent(feature):
        description_html = _suppress_artificer_infusions_summary_lines(description_html)

    if _is_replicate_magic_item_feature(feature):
        return ""

    return description_html


def _dispose_campaign_markdown_renderer(renderer: markdown.Markdown) -> None:
    """Sever Python-Markdown 3.10 request-owned renderer/parser cycles."""

    parser = getattr(renderer, "parser", None)
    registries = [
        getattr(renderer, "preprocessors", None),
        getattr(renderer, "inlinePatterns", None),
        getattr(renderer, "treeprocessors", None),
        getattr(renderer, "postprocessors", None),
        getattr(parser, "blockprocessors", None) if parser is not None else None,
    ]
    live_registries = [registry for registry in registries if registry is not None]
    processors = [
        processor
        for registry in live_registries
        for processor in tuple(getattr(registry, "_data", {}).values())
    ]
    extensions = tuple(getattr(renderer, "registeredExtensions", ()))

    for processor in processors:
        processor.__dict__.clear()
    for extension in extensions:
        extension.__dict__.clear()
    for registry in live_registries:
        registry.__dict__.clear()
    if parser is not None:
        state = getattr(parser, "state", None)
        if state is not None:
            state.clear()
        parser.__dict__.clear()
    html_stash = getattr(renderer, "htmlStash", None)
    if html_stash is not None:
        html_stash.__dict__.clear()
    renderer.__dict__.clear()


def cleanup_request_campaign_markdown_resources() -> None:
    """Release request-local presentation caches without invoking cyclic GC."""

    if not has_request_context():
        return
    request_cache = g.pop("_campaign_markdown_html_cache", None)
    if isinstance(request_cache, dict):
        request_cache.clear()
    renderer_cache = g.pop("_campaign_markdown_renderer_cache", None)
    if not isinstance(renderer_cache, dict):
        return
    renderers = tuple(renderer_cache.values())
    renderer_cache.clear()
    for renderer in renderers:
        _dispose_campaign_markdown_renderer(renderer)


def _campaign_alias_identity(
    alias_index: WikiLinkIndex,
) -> tuple[tuple[str, str], ...]:
    return tuple(
        sorted(("canonical:" + route, route) for route in alias_index.canonical_routes)
        + sorted(("normalized:" + key, value) for key, value in alias_index.unique_targets.items())
    )


def _render_campaign_markdown_html(
    campaign: Campaign,
    markdown_text: str,
    *,
    _alias_index: WikiLinkIndex | None = None,
    _alias_identity: tuple[tuple[str, str], ...] | None = None,
) -> str:
    clean_text = markdown_text.strip()
    if not clean_text:
        return ""

    alias_index = (
        build_alias_index(campaign)
        if _alias_index is None
        else _alias_index
    )
    alias_identity = (
        _campaign_alias_identity(alias_index)
        if _alias_identity is None
        else _alias_identity
    )
    cache_key = (
        str(campaign.slug or ""),
        alias_identity,
        clean_text,
    )
    request_cache: dict[tuple[object, ...], str] | None = None
    if has_request_context():
        cached = getattr(g, "_campaign_markdown_html_cache", None)
        if isinstance(cached, dict):
            request_cache = cached
            if cache_key in request_cache:
                return request_cache[cache_key]
        else:
            request_cache = {}
            g._campaign_markdown_html_cache = request_cache

    renderer_key = (
        str(campaign.slug or ""),
        alias_identity,
        _CAMPAIGN_MARKDOWN_EXTENSIONS,
    )
    renderer_cache: dict[tuple[object, ...], markdown.Markdown] | None = None
    renderer: markdown.Markdown | None = None
    if has_request_context():
        cached_renderers = getattr(g, "_campaign_markdown_renderer_cache", None)
        if isinstance(cached_renderers, dict):
            renderer_cache = cached_renderers
            renderer = renderer_cache.get(renderer_key)
        else:
            renderer_cache = {}
            g._campaign_markdown_renderer_cache = renderer_cache
    if renderer is None:
        renderer = wiki_markdown_renderer(campaign.slug, alias_index)
        if (
            renderer_cache is not None
            and _CAMPAIGN_MARKDOWN_RENDERER_REQUEST_CACHE_MAX_ENTRIES > 0
        ):
            if (
                renderer_key not in renderer_cache
                and len(renderer_cache)
                >= _CAMPAIGN_MARKDOWN_RENDERER_REQUEST_CACHE_MAX_ENTRIES
            ):
                evicted_renderer = renderer_cache.pop(next(iter(renderer_cache)))
                _dispose_campaign_markdown_renderer(evicted_renderer)
            renderer_cache[renderer_key] = renderer
    try:
        renderer.reset()
        html = renderer.convert(clean_text)
    except BaseException:
        if renderer_cache is not None:
            renderer_cache.pop(renderer_key, None)
        try:
            _dispose_campaign_markdown_renderer(renderer)
        except Exception:
            pass
        raise
    if renderer_cache is None or renderer_key not in renderer_cache:
        _dispose_campaign_markdown_renderer(renderer)
    rendered = normalize_campaign_markdown_hrefs(sanitize_rich_html(html), campaign.slug)
    if (
        request_cache is not None
        and _CAMPAIGN_MARKDOWN_REQUEST_CACHE_MAX_ENTRIES > 0
    ):
        if (
            cache_key not in request_cache
            and len(request_cache) >= _CAMPAIGN_MARKDOWN_REQUEST_CACHE_MAX_ENTRIES
        ):
            request_cache.pop(next(iter(request_cache)))
        request_cache[cache_key] = rendered
    return rendered


def _campaign_markdown_has_rendered_output(
    campaign: Campaign,
    markdown_text: str,
) -> bool:
    return bool(_render_campaign_markdown_html(campaign, markdown_text))


def render_campaign_markdown(
    campaign: Campaign,
    markdown_text: str,
    *,
    _alias_index: WikiLinkIndex | None = None,
    _alias_identity: tuple[tuple[str, str], ...] | None = None,
) -> str:
    return _render_campaign_markdown_html(
        campaign,
        markdown_text,
        _alias_index=_alias_index,
        _alias_identity=_alias_identity,
    )


def summarize_resource_value(resource: dict[str, Any]) -> str:
    current = int(resource.get("current") or 0)
    max_value = resource.get("max")
    if max_value is None:
        return str(current)
    return f"{current} / {int(max_value)}"


def summarize_linked_resource(resource: dict[str, Any] | None) -> str:
    if resource is None:
        return ""
    label = str(resource.get("label") or "Resource")
    summary = summarize_resource_value(resource)
    reset_label = humanize_value(resource.get("reset_on"))
    if reset_label and reset_label not in {"Manual", "Never", "Other"}:
        return f"{label}: {summary} ({reset_label})"
    return f"{label}: {summary}"


def resolve_ability_score_payload(
    ability_scores: dict[str, Any],
    ability_key: str,
    legacy_key: str,
) -> dict[str, Any]:
    payload = ability_scores.get(ability_key)
    if isinstance(payload, dict):
        return dict(payload)
    legacy_payload = ability_scores.get(legacy_key)
    if isinstance(legacy_payload, dict):
        return dict(legacy_payload)
    return {}


def format_signed(value: Any) -> str:
    if value in (None, ""):
        return "--"
    return f"{int(value):+d}"


def humanize_value(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    return text.replace("_", " ").replace("-", " ").title()


def _coerce_int(value: Any, *, default: int = 0) -> int:
    if value is None or value == "":
        return int(default)
    try:
        return int(value)
    except (TypeError, ValueError):
        return int(default)


def spell_level_label(level: int) -> str:
    if level == 1:
        return "1st level"
    if level == 2:
        return "2nd level"
    if level == 3:
        return "3rd level"
    return f"{level}th level"


_ROSTER_CARD_RECIPE = _capture_function_recipe(_present_character_roster_card)
_CHARACTER_DETAIL_FORMATTER_RECIPE = _capture_function_recipe(_present_character_detail)
