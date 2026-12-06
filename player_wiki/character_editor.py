from __future__ import annotations

from .character_page_records import list_visible_character_page_records
from .character_ability_inputs import LABELS as ABILITY_LABELS
from .character_ability_inputs import mechanics_changed, recover_inputs, recovery_rows, require_resolved_ability_inputs
from .character_source_authority import build_reconciled_source_authority

from copy import deepcopy
import re
from typing import Any

from .auth_store import isoformat, utcnow
from .character_artificer_infusions import (
    ENHANCED_DEFENSE_INFUSION_KEY,
    active_infusion_payload,
    artificer_infusion_active_capacity,
    artificer_level_from_definition,
    has_artificer_infusion_feature,
    known_artificer_infusions,
)
from .character_adjustments import (
    RECOVERABLE_HP_APPLICATION_EFFECTIVE,
    apply_manual_stat_adjustments,
    apply_recoverable_stat_penalties,
    apply_stat_adjustments,
    normalize_manual_stat_adjustments,
    normalize_recoverable_penalties,
    strip_recoverable_stat_penalties,
    strip_manual_stat_adjustments,
)
from .character_builder import (
    CharacterBuildError,
    _background_instrument_payload,
    _background_instrument_saved_values,
    _build_background_choice_fields,
    current_background_entry,
    IMPORTED_CHARACTER_SOURCE_TYPES,
    LINKED_CAMPAIGN_PAGE_ALLOWED_KINDS_BY_FIELD_KIND,
    NATIVE_LEVEL_UP_READY,
    NATIVE_LEVEL_UP_REPAIRABLE,
    _add_bonus_known_spell_to_payloads,
    _add_spell_to_payloads,
    _ability_scores_from_definition,
    _apply_feat_ability_score_bonuses,
    _apply_campaign_feature_spell_manager_payloads,
    _campaign_page_option_allowed_for_linked_field,
    _campaign_option_feat_selections_from_features,
    _automatic_innate_spell_values,
    _automatic_known_spell_values,
    _automatic_prepared_spell_values,
    _automatic_campaign_feature_spell_manager_grants,
    _automatic_spell_support_grants,
    _build_feat_choice_fields_for_selection,
    _build_campaign_feature_spell_manager_fields,
    _build_campaign_page_entry,
    _build_additional_spell_filter_options,
    _build_feature_payload,
    _build_item_catalog,
    _build_spell_support_choice_fields,
    _build_spell_support_replacement_fields,
    _campaign_option_feat_selected_choices_from_features,
    _extract_additional_known_choice_specs,
    _extract_feat_armor_proficiencies,
    _extract_feat_innate_choice_specs,
    _extract_feat_language_proficiencies,
    _extract_feat_prepared_choice_specs,
    _extract_feat_saving_throw_proficiencies,
    _extract_feat_tool_proficiencies,
    _extract_feat_weapon_proficiencies,
    _feat_optionalfeature_sections,
    _merge_spell_mark,
    _prepared_spell_count_for_level,
    _resolve_builder_choices,
    _resolve_spell_entry,
    _resolve_spell_payload_entry,
    _spell_access_badge_label,
    _spell_entry_level,
    _spell_list_class_name_for_class,
    _spell_entry_matches_class_list,
    _load_phb_level_one_spell_lists,
    _spell_payload_management_row_id,
    _spell_payload_is_always_prepared,
    _spell_payload_identity_key,
    _spell_lookup_key,
    _spell_payload_key,
    _spell_payload_map_key,
    _spell_progression_value,
    _spell_selection_values_by_mark,
    _spell_options_are_cantrips,
    _spell_payload_support_kwargs,
    _spellcasting_mode_for_class,
    _systems_ref_from_entry,
    _strip_definition_campaign_feat_effects,
    _with_native_progression_event,
    describe_equipment_state_support,
    normalize_definition_to_native_model,
)
from .character_campaign_options import (
    build_campaign_page_character_option,
    campaign_option_spell_grant_flags,
    collect_campaign_option_proficiency_grants,
    collect_campaign_option_stat_adjustments,
    retain_page_feature_spell_flag_history,
)
from .character_importer import converge_imported_definition
from .character_builder_spells import _quarantine_reviewed_spell_entitlement
from .character_models import CharacterDefinition, CharacterImportMetadata
from .character_profile import ensure_profile_class_rows, profile_primary_class_name, profile_total_level
from .character_spell_slots import normalize_spell_slot_lane_id, spell_slot_lanes_from_spellcasting
from .repository import normalize_lookup
from .repository import slugify
from .systems_models import SystemsEntryRecord

CHARACTER_EDITOR_VERSION = "2026-04-21.01"
CUSTOM_FEATURE_CATEGORY = "custom_feature"
CUSTOM_EQUIPMENT_SOURCE_KIND = "manual_edit"
CUSTOM_FEATURE_TRACKER_PREFIX = "manual-feature-tracker"
CAMPAIGN_ITEMS_SECTION = "Items"
MIN_CUSTOM_FEATURE_ROWS = 3
MIN_CUSTOM_EQUIPMENT_ROWS = 3
MIN_RECOVERABLE_PENALTY_ROWS = 3
SPELL_MANAGEMENT_QUERY_MIN_LENGTH = 2
NATIVE_EDIT_PARENT_FEATURE_ID_KEY = "native_edit_parent_feature_id"
NATIVE_EDIT_OPTIONALFEATURE_SECTION_KEY = "native_edit_optionalfeature_section_index"
NATIVE_EDIT_OPTIONALFEATURE_CHOICE_KEY = "native_edit_optionalfeature_choice_index"
FEATURE_ACTIVATION_OPTIONS = (
    ("passive", "Passive"),
    ("action", "Action"),
    ("bonus_action", "Bonus Action"),
    ("reaction", "Reaction"),
    ("special", "Special"),
)
VALID_FEATURE_ACTIVATION_TYPES = {value for value, _ in FEATURE_ACTIVATION_OPTIONS}
FEATURE_RESOURCE_RESET_OPTIONS = (
    ("manual", "Manual"),
    ("short_rest", "Short Rest"),
    ("long_rest", "Long Rest"),
)
VALID_FEATURE_RESOURCE_RESET_TYPES = {value for value, _ in FEATURE_RESOURCE_RESET_OPTIONS}
STAT_ADJUSTMENT_FIELDS = (
    ("max_hp", "Max HP Adjustment", "Apply a persistent bonus or penalty to max HP."),
    ("armor_class", "Armor Class Adjustment", "Apply a persistent bonus or penalty to Armor Class."),
    ("initiative_bonus", "Initiative Adjustment", "Apply a persistent bonus or penalty to initiative."),
    ("speed", "Speed Adjustment (ft.)", "Apply a persistent speed change in feet."),
    ("passive_perception", "Passive Perception Adjustment", "Apply a persistent bonus or penalty to passive Perception."),
    ("passive_insight", "Passive Insight Adjustment", "Apply a persistent bonus or penalty to passive Insight."),
    ("passive_investigation", "Passive Investigation Adjustment", "Apply a persistent bonus or penalty to passive Investigation."),
)
RECOVERABLE_PENALTY_TARGET_OPTIONS = (
    ("max_hp", "Max HP"),
    ("ability_score:str", "Strength"),
    ("ability_score:dex", "Dexterity"),
    ("ability_score:con", "Constitution"),
    ("ability_score:int", "Intelligence"),
    ("ability_score:wis", "Wisdom"),
    ("ability_score:cha", "Charisma"),
)
IMPORTED_CHARACTER_LINKED_FEATURE_AUTHORING_REPAIR_MESSAGE = (
    "Finish imported progression repair before adding or reshaping linked custom features, page-backed feat choices, or retraining on this sheet."
)
IMPORTED_CHARACTER_LINKED_FEATURE_AUTHORING_UNSUPPORTED_MESSAGE = (
    "This imported character's current baseline is outside the shipped linked-feature authoring and retraining parity lane."
)


def _inventory_item_ref(item: dict[str, Any]) -> str:
    payload = dict(item or {})
    return str(payload.get("catalog_ref") or payload.get("id") or "").strip()


class CharacterEditValidationError(ValueError):
    pass


def prepare_native_editor_inventory_note_overrides(
    definition: CharacterDefinition, state: dict[str, Any], values: dict[str, str],
) -> dict[str, dict[str, str]]:
    """Bind existing editor note controls to their exact current physical rows."""
    from .character_service import prepare_inventory_note_overrides

    existing = _manual_equipment_entries(definition)
    submitted: dict[str, str] = {}
    seen: set[str] = set()
    indexes = sorted({int(match.group(1)) for key in values
                      if (match := re.fullmatch(r"manual_item_(?:id|notes)_(\d+)", str(key)))})
    for index in indexes:
        if index < 1:
            raise CharacterEditValidationError("Item note controls need a valid editor row.")
        item_id = str(values.get(f"manual_item_id_{index}") or "")
        if item_id != item_id.strip():
            raise CharacterEditValidationError("Item note controls need exact current row identities.")
        if not item_id:
            if f"manual_item_notes_{index}" in values and 1 <= index <= len(existing):
                raise CharacterEditValidationError("Item note controls are missing their current row identity.")
            continue  # A new manual row still seeds its note through normal creation.
        if item_id in seen:
            raise CharacterEditValidationError("Item note controls contain a duplicate identity.")
        seen.add(item_id)
        if index > len(existing) or existing[index - 1].get("id") != item_id:
            raise CharacterEditValidationError("Item note controls do not match the current editor rows.")
        field = f"manual_item_notes_{index}"
        if field not in values:
            continue
        submitted[item_id] = values[field]
    return prepare_inventory_note_overrides(definition, state, submitted)


def build_linked_feature_authoring_support(
    definition: CharacterDefinition,
    *,
    readiness: dict[str, Any] | None = None,
) -> dict[str, Any]:
    source_type = str((definition.source or {}).get("source_type") or "").strip()
    is_imported = source_type in IMPORTED_CHARACTER_SOURCE_TYPES
    if not is_imported:
        return {
            "supported": True,
            "is_imported": False,
            "message": "",
        }

    readiness_status = str((readiness or {}).get("status") or "").strip()
    if readiness_status == NATIVE_LEVEL_UP_READY:
        return {
            "supported": True,
            "is_imported": True,
            "message": "",
        }
    if readiness_status == NATIVE_LEVEL_UP_REPAIRABLE:
        return {
            "supported": False,
            "is_imported": True,
            "message": IMPORTED_CHARACTER_LINKED_FEATURE_AUTHORING_REPAIR_MESSAGE,
        }
    return {
        "supported": False,
        "is_imported": True,
        "message": IMPORTED_CHARACTER_LINKED_FEATURE_AUTHORING_UNSUPPORTED_MESSAGE,
    }


def build_character_spell_management_context(
    definition: CharacterDefinition,
    *,
    spell_catalog: dict[str, Any] | None = None,
    selected_class: Any | None = None,
    selected_class_rows: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    from .character_spell_grants import has_native_grants
    spellcasting = dict(definition.spellcasting or {})

    spell_catalog = dict(spell_catalog or {})
    class_row_payloads = _spell_management_class_rows(
        definition,
        spellcasting=spellcasting,
        selected_class=selected_class,
        selected_class_rows=selected_class_rows,
    )
    if not class_row_payloads:
        return None
    managed_class_rows = [
        row_payload
        for row_payload in class_row_payloads
        if str(row_payload.get("row_kind") or "class").strip() == "class"
    ]
    slot_lanes = spell_slot_lanes_from_spellcasting(spellcasting)
    slot_lanes_by_id = {
        normalize_spell_slot_lane_id(lane.get("id")): dict(lane or {})
        for lane in slot_lanes
    }
    sections = [
        _build_spell_management_section(
            definition,
            spell_catalog=spell_catalog,
            slot_lane=dict(slot_lanes_by_id.get(normalize_spell_slot_lane_id(row_payload.get("slot_lane_id"))) or {}),
            row_payload=row_payload,
            total_spell_rows=len(managed_class_rows),
        )
        for row_payload in class_row_payloads
    ]
    if has_native_grants(definition) and spellcasting.get("native_grant_projection") is not True:
        # The stored occurrence model is a claim. Only the common qualified
        # read projection can supply management counts and permissions.
        for section in sections:
            section["can_manage"] = False
            section["can_add_cantrip"] = False
            section["can_add_spell"] = False
            section["unavailable_message"] = "Refresh the qualified spell view before managing this spell list."
            for count in section["counts"]:
                count["value"] = "UNKNOWN"
            for row in section["rows"]:
                row["can_remove"] = False
                row["can_toggle_prepared"] = False
    from .character_spell_reconstruction import legacy_class_spell_adoption_required, LEGACY_SPELL_ADOPTION_MESSAGE
    for section in sections:
        if (section.get("row_kind") == "class"
                and legacy_class_spell_adoption_required(definition, section.get("class_row_id"))):
            section.update(can_manage=False, can_add_cantrip=False, can_add_spell=False,
                           unavailable_message=LEGACY_SPELL_ADOPTION_MESSAGE)
            for row in section["rows"]:
                row["can_remove"] = row["can_toggle_prepared"] = False
    return {
        "sections": sections,
        "is_multiclass": len(managed_class_rows) > 1,
        "shared_slot_label": (
            str((slot_lanes[0] or {}).get("title") or "Spell slots")
            if len(slot_lanes) == 1
            else "Spell slot pools"
        ),
        "slot_progression": list((slot_lanes[0] or {}).get("slot_progression") or []) if len(slot_lanes) == 1 else [],
        "slot_lanes": slot_lanes,
    }


def _feature_spell_management_rows(
    definition: CharacterDefinition,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    ability_scores = _spell_management_ability_scores(definition)
    proficiency_bonus = int((definition.stats or {}).get("proficiency_bonus") or 0)
    current_level = max(int(profile_total_level(definition.profile) or 0), 1)

    for feature in list(definition.features or []):
        spell_manager = dict(feature.get("spell_manager") or {})
        source_row_id = str(spell_manager.get("source_row_id") or "").strip()
        if not source_row_id:
            continue
        ability_key = normalize_lookup(str(spell_manager.get("spellcasting_ability_key") or "").strip())
        ability_score = int(ability_scores.get(ability_key, 10)) if ability_key else 10
        ability_modifier = (ability_score - 10) // 2 if ability_key else 0
        max_spell_level_override = None
        formula = str(spell_manager.get("max_spell_level_formula") or "").strip()
        if formula == "ritual_caster_half_level_rounded_up":
            max_spell_level_override = max((current_level + 1) // 2, 1)
        rows.append(
            {
                "class_row_id": source_row_id,
                "class_name": str(spell_manager.get("title") or feature.get("name") or "Feature spells").strip() or "Feature spells",
                "spell_list_class_name": str(spell_manager.get("spell_list_class_name") or "").strip(),
                "level": 0,
                "mode": str(spell_manager.get("mode") or "").strip(),
                "spellcasting_ability": str(spell_manager.get("spellcasting_ability") or "").strip(),
                "spellcasting_ability_key": ability_key,
                "spell_save_dc": 8 + proficiency_bonus + ability_modifier if ability_key else None,
                "spell_attack_bonus": proficiency_bonus + ability_modifier if ability_key else None,
                "selected_class": None,
                "selected_subclass": None,
                "slot_lane_id": "",
                "row_kind": str(spell_manager.get("source_row_kind") or "source").strip() or "source",
                "max_spell_level_override": max_spell_level_override,
            }
        )
    return rows


def _spell_management_ability_key(value: Any) -> str:
    key = normalize_lookup(str(value or ""))
    return {"strength": "str", "dexterity": "dex", "constitution": "con",
            "intelligence": "int", "wisdom": "wis", "charisma": "cha",
            "str": "str", "dex": "dex", "con": "con", "int": "int",
            "wis": "wis", "cha": "cha"}.get(key, "")


def _spell_management_class_rows(
    definition: CharacterDefinition,
    *,
    spellcasting: dict[str, Any],
    selected_class: Any | None = None,
    selected_class_rows: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    resolved_rows = {
        str(dict(row or {}).get("class_row_id") or dict(row or {}).get("row_id") or "").strip(): dict(row or {})
        for row in list(selected_class_rows or [])
        if str(dict(row or {}).get("class_row_id") or dict(row or {}).get("row_id") or "").strip()
    }
    results: list[dict[str, Any]] = []
    row_payloads = [dict(row or {}) for row in list(spellcasting.get("class_rows") or []) if isinstance(row, dict)]
    if row_payloads:
        for index, row in enumerate(row_payloads, start=1):
            row_id = str(row.get("class_row_id") or "").strip() or f"class-row-{index}"
            resolved_row = dict(resolved_rows.get(row_id) or {})
            resolved_class = resolved_row.get("selected_class")
            resolved_subclass = resolved_row.get("selected_subclass")
            row_level = int(row.get("level") or 0)
            results.append(
                {
                    "class_row_id": row_id,
                    "class_name": str(row.get("class_name") or "").strip(),
                    "spell_list_class_name": (
                        str(row.get("spell_list_class_name") or "").strip()
                        or _spell_list_class_name_for_class(
                            str(row.get("class_name") or "").strip(),
                            selected_class=resolved_class if isinstance(resolved_class, SystemsEntryRecord) else None,
                            selected_subclass=(
                                resolved_subclass if isinstance(resolved_subclass, SystemsEntryRecord) else None
                            ),
                            row_level=row_level,
                        )
                    ),
                    "level": int(row.get("level") or 0),
                    "mode": str(row.get("spell_mode") or "").strip(),
                    "spellcasting_ability": str(row.get("spellcasting_ability") or "").strip(),
                    "spellcasting_ability_key": _spell_management_ability_key(row.get("spellcasting_ability_key") or row.get("spellcasting_ability")),
                    "authority_status": row.get("authority_status"),
                    "spell_save_dc": row.get("spell_save_dc"),
                    "spell_attack_bonus": row.get("spell_attack_bonus"),
                    "selected_class": resolved_class,
                    "selected_subclass": resolved_subclass,
                    "slot_lane_id": normalize_spell_slot_lane_id(row.get("slot_lane_id")),
                    "row_kind": "class",
                }
            )
    else:
        class_name = _spell_management_class_name(definition, spellcasting=spellcasting)
        first_resolved_row = dict(next(iter(resolved_rows.values()), {}) or {})
        selected_subclass = (
            first_resolved_row.get("selected_subclass")
            if isinstance(first_resolved_row.get("selected_subclass"), SystemsEntryRecord)
            else None
        )
        current_level = _character_total_level(definition)
        mode = (
            _spellcasting_mode_for_class(
                class_name,
                selected_class=selected_class,
                selected_subclass=selected_subclass,
                row_level=current_level,
            )
            if class_name
            else ""
        )
        if class_name and mode:
            first_profile_row = dict((ensure_profile_class_rows(definition.profile) or [{}])[0] or {})
            results.append(
                {
                    "class_row_id": str(first_profile_row.get("row_id") or "class-row-1"),
                    "class_name": class_name,
                    "spell_list_class_name": _spell_list_class_name_for_class(
                        class_name,
                        selected_class=selected_class if isinstance(selected_class, SystemsEntryRecord) else None,
                        selected_subclass=selected_subclass,
                        row_level=current_level,
                    ),
                    "level": current_level,
                    "mode": mode,
                    "spellcasting_ability": str(spellcasting.get("spellcasting_ability") or "").strip(),
                    "spellcasting_ability_key": _spell_management_ability_key(spellcasting.get("spellcasting_ability_key") or spellcasting.get("spellcasting_ability")),
                    "spell_save_dc": spellcasting.get("spell_save_dc"),
                    "spell_attack_bonus": spellcasting.get("spell_attack_bonus"),
                    "selected_class": selected_class if isinstance(selected_class, SystemsEntryRecord) else None,
                    "selected_subclass": selected_subclass,
                    "slot_lane_id": "",
                    "row_kind": "class",
                }
            )

    for row in list(spellcasting.get("source_rows") or []):
        payload = dict(row or {})
        source_row_id = str(payload.get("source_row_id") or "").strip()
        if not source_row_id:
            continue
        results.append(
            {
                "class_row_id": source_row_id,
                "class_name": str(payload.get("title") or "").strip() or "Feature spells",
                "spell_list_class_name": str(payload.get("spell_list_class_name") or "").strip(),
                "level": 0,
                "mode": str(payload.get("spell_mode") or "").strip(),
                "spellcasting_ability": str(payload.get("spellcasting_ability") or "").strip(),
                "spellcasting_ability_key": _spell_management_ability_key(payload.get("spellcasting_ability_key") or payload.get("spellcasting_ability")),
                "authority_status": payload.get("authority_status"),
                "spell_save_dc": payload.get("spell_save_dc"),
                "spell_attack_bonus": payload.get("spell_attack_bonus"),
                "selected_class": None,
                "selected_subclass": None,
                "slot_lane_id": "",
                "row_kind": str(payload.get("source_row_kind") or "source").strip() or "source",
                "max_spell_level_override": payload.get("max_spell_level_override"),
            }
        )
    row_index_by_id = {
        str(row.get("class_row_id") or "").strip(): index
        for index, row in enumerate(results)
        if str(row.get("class_row_id") or "").strip()
    }
    for row_payload in _feature_spell_management_rows(definition):
        row_id = str(row_payload.get("class_row_id") or "").strip()
        if not row_id:
            continue
        existing_index = row_index_by_id.get(row_id)
        if existing_index is None:
            row_index_by_id[row_id] = len(results)
            results.append(row_payload)
            continue
        existing_payload = results[existing_index]
        if str(existing_payload.get("row_kind") or "source").strip() == "source" and str(
            row_payload.get("row_kind") or ""
        ).strip():
            existing_payload["row_kind"] = str(row_payload.get("row_kind") or "").strip()
        for key in (
            "class_name",
            "spell_list_class_name",
            "mode",
            "spellcasting_ability",
            "spellcasting_ability_key",
            "spell_save_dc",
            "spell_attack_bonus",
            "max_spell_level_override",
        ):
            if existing_payload.get(key) in {"", None} and row_payload.get(key) not in {"", None}:
                existing_payload[key] = row_payload.get(key)
    return results


def _build_spell_management_section(
    definition: CharacterDefinition,
    *,
    spell_catalog: dict[str, Any],
    slot_lane: dict[str, Any],
    row_payload: dict[str, Any],
    total_spell_rows: int,
) -> dict[str, Any]:
    from .character_spell_grants import has_native_grants
    migrated_grants = has_native_grants(definition)
    class_name = str(row_payload.get("class_name") or "").strip()
    spell_list_class_name = str(row_payload.get("spell_list_class_name") or class_name).strip()
    mode = str(row_payload.get("mode") or "").strip()
    row_kind = str(row_payload.get("row_kind") or "class").strip() or "class"
    qualified_class = migrated_grants and row_kind == "class"
    current_level = int(row_payload.get("level") or 0)
    selected_class = row_payload.get("selected_class")
    selected_subclass = row_payload.get("selected_subclass")
    class_row_id = str(row_payload.get("class_row_id") or "").strip()
    slot_progression = [dict(slot or {}) for slot in list(slot_lane.get("slot_progression") or [])]
    max_spell_level = int(row_payload.get("max_spell_level_override") or 0)
    if max_spell_level <= 0:
        max_spell_level = max((int(slot.get("level") or 0) for slot in slot_progression), default=0)
    unavailable_message = ""
    if mode == "ritual_book":
        if not spell_list_class_name:
            unavailable_message = "This ritual book does not currently have a valid class spell list to manage."
    elif row_kind != "class":
        unavailable_message = "Feat-granted spells stay read-only here in this slice."
    elif not class_name or not mode:
        unavailable_message = "This sheet does not currently have a supported class spellcasting model to edit here."

    rows = _build_spell_management_rows(
        definition,
        spell_catalog=spell_catalog,
        mode=mode,
        class_name=class_name,
        class_row_id=class_row_id,
        total_spell_rows=total_spell_rows,
        row_kind=row_kind,
    )

    def counted(field: str) -> int:
        # Origins are independent; compatible exact spells share one class
        # count. Unqualified legacy rows retain their existing adapter limits.
        return len({str(row.get("count_identity") or row["spell_key"])
                    for row in rows if row[field]})
    mutable_cantrip_count = None if qualified_class else counted("counts_against_cantrip_limit")
    mutable_known_count = None if qualified_class else counted("counts_against_known_limit")
    mutable_prepared_count = None if qualified_class else counted("counts_against_prepared_limit")
    mutable_spellbook_count = None if qualified_class else counted("counts_against_spellbook_total")
    mutable_ritual_book_count = counted("counts_against_ritual_book_total")
    fixed_spell_count = counted("is_fixed")

    ability_scores = _spell_management_ability_scores(definition)
    ability_key = str(row_payload.get("spellcasting_ability_key") or "")
    ability_row = dict(dict(definition.stats or {}).get("ability_scores") or {}).get(ability_key)
    ability_score = ability_row.get("score") if isinstance(ability_row, dict) else None
    preparation_input_unknown = bool(migrated_grants and mode in {"prepared", "wizard"}
                                     and (not ability_key or type(ability_score) is not int))
    target_cantrip_count = (
        _spell_progression_value(
            class_name,
            "cantrip_progression",
            current_level,
            selected_class=selected_class,
            selected_subclass=selected_subclass,
        )
        if class_name and mode and not qualified_class
        else 0
    )
    target_known_count = (
        _spell_progression_value(
            class_name,
            "spells_known_progression",
            current_level,
            selected_class=selected_class,
            selected_subclass=selected_subclass,
        )
        if mode == "known" and not qualified_class
        else 0
    )
    target_prepared_count = (
        _prepared_spell_count_for_level(
            class_name,
            ability_scores,
            current_level,
            selected_class=selected_class,
            selected_subclass=selected_subclass,
        )
        if mode in {"prepared", "wizard"} and not preparation_input_unknown and not qualified_class
        else 0
    )
    if preparation_input_unknown:
        target_prepared_count = None

    pools: dict[str, dict[str, Any] | None] = {}
    if migrated_grants and row_kind == "class":
        ledger = (definition.spellcasting or {}).get("native_choice_ledger")
        qualified = bool((definition.spellcasting or {}).get("native_grant_projection") is True
                         and isinstance(ledger, dict))
        for kind in ("cantrip", "known", "prepared", "spellbook"):
            matches = [pool for pool in (ledger.get("pools", []) if qualified else [])
                       if isinstance(pool, dict) and pool.get("class_row_id") == class_row_id
                       and pool.get("kind") == kind]
            pools[kind] = matches[0] if len(matches) == 1 else None

        def pool_value(kind: str, key: str) -> int | None:
            pool = pools.get(kind)
            value = pool.get(key) if pool is not None and pool.get("status") == "KNOWN" else None
            return value if type(value) is int else None

        # Complete qualified occupancy is independent of row display grouping.
        mutable_cantrip_count = pool_value("cantrip", "occupancy")
        mutable_known_count = pool_value("known", "occupancy")
        mutable_prepared_count = pool_value("prepared", "occupancy")
        mutable_spellbook_count = pool_value("spellbook", "occupancy")
        target_cantrip_count = pool_value("cantrip", "allowance")
        target_known_count = pool_value("known", "allowance")
        target_prepared_count = pool_value("prepared", "allowance")

    cantrip_capacity_known = type(mutable_cantrip_count) is int and type(target_cantrip_count) is int
    known_capacity_known = type(mutable_known_count) is int and type(target_known_count) is int
    prepared_capacity_known = type(mutable_prepared_count) is int and type(target_prepared_count) is int
    spellbook_capacity_known = (not migrated_grants or row_kind != "class"
                               or (pools.get("spellbook") or {}).get("status") == "KNOWN")

    counts: list[dict[str, str]] = []
    if target_cantrip_count or (migrated_grants and row_kind == "class" and not cantrip_capacity_known):
        counts.append({"label": "Cantrips", "value": f"{mutable_cantrip_count} / {target_cantrip_count}"})
        if not cantrip_capacity_known:
            counts[-1]["value"] = "UNKNOWN"
    if mode == "known":
        counts.append({"label": "Known spells", "value": f"{mutable_known_count} / {target_known_count}"})
        if not known_capacity_known:
            counts[-1]["value"] = "UNKNOWN"
    elif mode == "prepared":
        counts.append({"label": "Prepared spells", "value": f"{mutable_prepared_count} / {target_prepared_count}" if target_prepared_count is not None else "UNKNOWN"})
    elif mode == "wizard":
        counts.append({"label": "Prepared spells", "value": f"{mutable_prepared_count} / {target_prepared_count}" if target_prepared_count is not None else "UNKNOWN"})
        counts.append({"label": "Spellbook spells", "value": str(mutable_spellbook_count) if spellbook_capacity_known else "UNKNOWN"})
    elif mode == "ritual_book":
        counts.append({"label": "Ritual book spells", "value": str(mutable_ritual_book_count)})
    if fixed_spell_count:
        counts.append({"label": "Fixed feature spells", "value": str(fixed_spell_count)})

    can_manage = bool(
        mode
        and (class_name or spell_list_class_name)
        and not unavailable_message
        and list(spell_catalog.get("entries") or [])
        and (
            row_kind == "class"
            or mode == "ritual_book"
        )
    )
    if not can_manage and not unavailable_message and mode:
        unavailable_message = "Enable Systems spell entries in this campaign to manage spells from the character sheet."
    if not (migrated_grants and row_kind == "class") and (preparation_input_unknown or any(row.get("grant_count_unknown") for row in rows)
            or (migrated_grants and str(row_payload.get("authority_status") or "").upper() in {"NEEDS REPAIR", "NEEDS ATTENTION", "MANUAL"})):
        can_manage = False
        unavailable_message = "Spell counting needs source repair before this list can change."
        for count in counts:
            if count["label"] != "Fixed feature spells":
                count["value"] = "UNKNOWN"

    spell_add_label = {
        "known": "Add known spell",
        "prepared": "Prepare spell",
        "wizard": "Add spellbook spell",
        "ritual_book": "Add ritual spell",
    }.get(mode, "Add spell")
    rules_note = {
        "known": (
            "Classic known-spell casters keep a fixed list of leveled spells they know. "
            "Use this manager to maintain that durable list and its cantrips."
        ),
        "prepared": (
            "Classic prepared casters choose daily prepared spells from their class list. "
            "Always-prepared feature spells stay fixed and do not count against the prepared total shown here."
        ),
        "wizard": (
            "Wizards prepare spells from their spellbook. Add new spells to the spellbook here, "
            "then mark which spellbook spells are currently prepared."
        ),
        "ritual_book": (
            f"This ritual book draws from the {spell_list_class_name} ritual list. "
            f"Add ritual spells up through level {max_spell_level} as the character earns or finds them."
            if spell_list_class_name and max_spell_level > 0
            else "This ritual book holds ritual spells from one chosen class list."
        ),
    }.get(mode, "")
    if row_kind == "feat" and mode != "ritual_book":
        rules_note = "Feat-granted spell packages are preserved on the sheet here, but stay read-only in this slice."
    elif row_kind != "class" and mode != "ritual_book":
        rules_note = "Feature-granted spell packages are preserved on the sheet here, but stay read-only in this slice."

    return {
        "class_row_id": class_row_id,
        "class_name": class_name,
        "spell_list_class_name": spell_list_class_name,
        "mode": mode,
        "row_kind": row_kind,
        "mode_label": (
            "Ritual book"
            if mode == "ritual_book"
            else (
                "Feat spells"
                if row_kind == "feat"
                else (
                    "Feature spells"
                    if row_kind != "class"
                    else {
                        "known": "Known spells",
                        "prepared": "Prepared spells",
                        "wizard": "Wizard spellbook",
                    }.get(mode, "Spellcasting")
                )
            )
        ),
        "title": f"{class_name} {current_level}" if class_name and current_level > 0 else class_name or "Spellcasting",
        "current_level": current_level,
        "max_spell_level": max_spell_level,
        "target_cantrip_count": target_cantrip_count,
        "target_known_count": target_known_count,
        "target_prepared_count": target_prepared_count,
        "current_cantrip_count": mutable_cantrip_count,
        "current_known_count": mutable_known_count,
        "current_prepared_count": mutable_prepared_count,
        "current_spellbook_count": mutable_spellbook_count,
        "current_ritual_book_count": mutable_ritual_book_count,
        "counts": counts,
        "rows": rows,
        "can_manage": can_manage,
        "unavailable_message": unavailable_message,
        "rules_note": rules_note,
        "show_cantrip_form": bool(mode and (target_cantrip_count or not cantrip_capacity_known)),
        "can_add_cantrip": bool(can_manage and cantrip_capacity_known and mutable_cantrip_count < target_cantrip_count),
        "show_spell_form": bool(mode and max_spell_level > 0),
        "can_add_spell": bool(
            can_manage
            and max_spell_level > 0
            and (
                (mode == "wizard" and spellbook_capacity_known) or mode == "ritual_book"
                or (mode == "known" and known_capacity_known and mutable_known_count < target_known_count)
                or (mode == "prepared" and prepared_capacity_known and mutable_prepared_count < target_prepared_count)
            )
        ),
        "spell_add_kind": (
            "spellbook"
            if mode == "wizard"
            else ("ritual_book" if mode == "ritual_book" else "spell")
        ),
        "spell_add_label": spell_add_label,
        "selected_class": selected_class,
        "selected_subclass": selected_subclass,
        "spellcasting_ability": str(row_payload.get("spellcasting_ability") or "").strip(),
        "spellcasting_ability_key": str(row_payload.get("spellcasting_ability_key") or "").strip(),
        "spell_save_dc": row_payload.get("spell_save_dc"),
        "spell_attack_bonus": row_payload.get("spell_attack_bonus"),
    }


def _spell_management_catalog_key(entry: Any) -> str:
    return str(getattr(entry, "entry_key", "") or getattr(entry, "slug", "") or "").strip()


def search_character_spell_management_options(
    definition: CharacterDefinition,
    *,
    spell_catalog: dict[str, Any] | None = None,
    selected_class: Any | None = None,
    selected_class_rows: list[dict[str, Any]] | None = None,
    query: str,
    kind: str,
    target_class_row_id: str = "",
    limit: int = 20,
) -> tuple[list[dict[str, str]], str]:
    manager = build_character_spell_management_context(
        definition,
        spell_catalog=spell_catalog,
        selected_class=selected_class,
        selected_class_rows=selected_class_rows,
    )
    if manager is None:
        return [], "This sheet does not currently have spellcasting content."
    section = _resolve_spell_management_section(manager, target_class_row_id)
    if section is None:
        return [], "Choose a valid spellcasting class row."
    if not section.get("can_manage"):
        return [], str(section.get("unavailable_message") or "This sheet cannot manage spells here yet.")

    clean_kind = str(kind or "").strip().lower()
    if clean_kind not in {"cantrip", "spell", "spellbook", "ritual_book"}:
        return [], "Choose a valid spell search type."
    if clean_kind == "spellbook" and section.get("mode") != "wizard":
        return [], "Only wizard sheets use spellbook additions."
    if clean_kind == "ritual_book" and section.get("mode") != "ritual_book":
        return [], "Only ritual-book sheets use ritual spell additions."
    if not section.get("can_add_cantrip" if clean_kind == "cantrip" else "can_add_spell"):
        return [], "This spell pool has no proved available capacity."

    clean_query = normalize_lookup(query)
    if len(clean_query) < SPELL_MANAGEMENT_QUERY_MIN_LENGTH:
        return [], "Type at least 2 letters to search eligible spells."

    class_name = str(section.get("spell_list_class_name") or section.get("class_name") or "").strip()
    selected_class = section.get("selected_class")
    max_spell_level = int(section.get("max_spell_level") or 0)
    existing_keys = {
        str(row.get("catalog_key") or row.get("spell_key") or "").strip()
        for row in list(section.get("rows") or [])
        if not (section.get("row_kind") == "class"
            and ((clean_kind == "cantrip")
                 or (clean_kind == "spell" and section.get("mode") in {"known", "prepared"})
                 or (clean_kind == "spellbook" and section.get("mode") == "wizard"))
            and dict(row.get("payload") or {}).get("grant_class_choice_can_select") is True
            and row.get("class_list_available") is not True)
        if str(row.get("catalog_key") or row.get("spell_key") or "").strip()
    }
    results: list[dict[str, str]] = []
    catalog_entries = sorted(
        list((spell_catalog or {}).get("entries") or []),
        key=lambda entry: (int(_spell_entry_level(entry)), str(entry.title or "").lower()),
    )
    for entry in catalog_entries:
        if not _spell_entry_matches_management_class_list(
            entry,
            class_name,
            selected_class=selected_class,
            spell_list_class_name=str(section.get("spell_list_class_name") or "").strip(),
            spell_catalog=spell_catalog,
        ):
            continue
        level = _spell_entry_level(entry)
        if clean_kind == "cantrip":
            if level != 0:
                continue
        else:
            if level <= 0 or level > max_spell_level:
                continue
        if clean_kind == "ritual_book" and not bool(dict(getattr(entry, "metadata", {}) or {}).get("ritual")):
            continue
        selection_value = _spell_management_catalog_key(entry)
        if selection_value in existing_keys:
            continue
        searchable_text = normalize_lookup(f"{entry.title} {entry.search_text}")
        if clean_query not in searchable_text:
            continue
        level_label = _spell_management_level_label(level)
        subtitle = " - ".join(part for part in (level_label, str(entry.source_id or "").strip()) if part)
        select_label = f"{entry.title} - {subtitle}" if subtitle else entry.title
        results.append(
            {
                "selection_value": selection_value,
                "entry_slug": str(entry.slug or "").strip(),
                "title": str(entry.title or "").strip(),
                "level_label": level_label,
                "source_id": str(entry.source_id or "").strip(),
                "select_label": select_label,
            }
        )
        if len(results) >= limit:
            break

    if results:
        label = "cantrips" if clean_kind == "cantrip" else ("ritual spells" if clean_kind == "ritual_book" else "spells")
        return results, f"Found {len(results)} matching {label}."
    if clean_kind == "ritual_book":
        return [], "No eligible ritual spells matched that search."
    return [], "No eligible class spells matched that search."


def apply_character_spell_management_edit(
    campaign_slug: str,
    current_definition: CharacterDefinition,
    current_import_metadata: CharacterImportMetadata,
    *,
    spell_catalog: dict[str, Any] | None = None,
    selected_class: Any | None = None,
    selected_class_rows: list[dict[str, Any]] | None = None,
    systems_service: Any | None = None,
    source_authority: Any | None = None,
    eligibility_definition: CharacterDefinition | None = None,
    operation: str,
    spell_key: str = "",
    selected_value: str = "",
    kind: str = "",
    prepared_value: str = "",
    target_class_row_id: str = "",
) -> tuple[CharacterDefinition, CharacterImportMetadata, dict[str, int]]:
    from .character_spell_grants import has_native_grants
    migrated_grants = has_native_grants(current_definition)
    if migrated_grants and (source_authority is None or eligibility_definition is None):
        raise CharacterEditValidationError("Refresh the qualified spell view before managing this spell list.")
    manager = build_character_spell_management_context(
        eligibility_definition if migrated_grants else current_definition,
        spell_catalog=spell_catalog,
        selected_class=selected_class,
        selected_class_rows=selected_class_rows,
    )
    if manager is None:
        raise CharacterEditValidationError("This sheet does not currently have spellcasting content.")
    section = _resolve_spell_management_section(manager, target_class_row_id)
    if section is None:
        raise CharacterEditValidationError("Choose a valid spellcasting class row.")
    from .character_spell_reconstruction import legacy_class_spell_adoption_required, LEGACY_SPELL_ADOPTION_MESSAGE
    if (section.get("row_kind") == "class"
            and legacy_class_spell_adoption_required(current_definition, section.get("class_row_id"))):
        raise CharacterEditValidationError(LEGACY_SPELL_ADOPTION_MESSAGE)
    from .committed_publication import active
    activated = active()
    if activated and (source_authority is None or eligibility_definition is None):
        raise CharacterEditValidationError("Refresh this Character before changing its spell list.")
    row_id = str(section.get("class_row_id") or target_class_row_id or "").strip()
    if activated and not source_authority.source_row_is_effective(row_id, current_definition):
        raise CharacterEditValidationError("This spell source needs manager repair before its spell list can change.")
    safe_manager = build_character_spell_management_context(
        eligibility_definition,
        spell_catalog=spell_catalog,
        selected_class=selected_class,
        selected_class_rows=selected_class_rows,
    ) if activated else manager
    safe_section = _resolve_spell_management_section(safe_manager or {}, row_id)
    if safe_section is None or not safe_section.get("can_manage"):
        raise CharacterEditValidationError("This spell source needs manager repair before its spell list can change.")
    # Saved spell counts and capacities are historical. A mismatch makes
    # prepared/known limits ambiguous; the projected current source wins.
    count_fields = (
        "mode", "max_spell_level", "target_cantrip_count", "target_known_count",
        "target_prepared_count", "current_cantrip_count", "current_known_count",
        "current_prepared_count", "current_spellbook_count",
        "current_ritual_book_count",
    )
    if activated and any(section.get(key) != safe_section.get(key) for key in count_fields):
        raise CharacterEditValidationError("Spell counts need manager source repair before this edit.")
    ability = str(safe_section.get("spellcasting_ability_key") or "").strip().casefold()
    if activated and str(safe_section.get("mode") or "").strip() in {"prepared", "wizard"} and (
        not ability or not source_authority.field_status(
            f"stats.ability_scores.{ability}.score"
        ).is_effective
    ):
        raise CharacterEditValidationError("The spellcasting ability needs manager verification before this edit.")
    section = safe_section

    rows_by_key = {
        str(row.get("spell_key") or "").strip(): dict(row)
        for section_rows in [list(candidate.get("rows") or []) for candidate in list(manager.get("sections") or [])]
        for row in section_rows
        if str(row.get("spell_key") or "").strip()
    }
    spells_by_key = {
        key: deepcopy(dict(row.get("payload") or {}))
        for key, row in rows_by_key.items()
    }
    retained_spell_rows: list[dict[str, Any]] = []
    ambiguous_spell_keys: set[str] = set()
    if migrated_grants:
        # Presentation rows may contain derived flags and qualified origins.
        # Durable management changes only its original spell observation.
        spells_by_key = {}
        for raw in list((current_definition.spellcasting or {}).get("spells") or []):
            if not isinstance(raw, dict):
                raise CharacterEditValidationError("The stored spell list needs manager repair.")
            key = _spell_payload_map_key(raw)
            if not key or key in ambiguous_spell_keys:
                retained_spell_rows.append(deepcopy(raw))
            elif key in spells_by_key:
                ambiguous_spell_keys.add(key)
                retained_spell_rows.extend((spells_by_key.pop(key), deepcopy(raw)))
            else:
                spells_by_key[key] = deepcopy(raw)
    catalog_keys = {
        str(row.get("catalog_key") or row.get("spell_key") or "").strip()
        for row in list(section.get("rows") or [])
        if str(row.get("catalog_key") or row.get("spell_key") or "").strip()
    }
    clean_operation = str(operation or "").strip().lower()
    clean_kind = str(kind or "").strip().lower()
    clean_spell_key = str(spell_key or "").strip()
    clean_selected_value = str(selected_value or "").strip()
    clean_mode = str(section.get("mode") or "").strip()
    clean_target_class_row_id = str(section.get("class_row_id") or target_class_row_id or "").strip()
    support_kwargs = _spell_management_section_support_kwargs(section)
    ordinary_addition = bool(migrated_grants and section.get("row_kind") == "class" and (
        clean_kind == "cantrip" or clean_kind == "spell" and clean_mode in {"known", "prepared"}
        or clean_kind == "spellbook" and clean_mode == "wizard"))
    if clean_spell_key and clean_spell_key not in rows_by_key:
        legacy_candidates: set[str] = set()
        for candidate in list(section.get("rows") or []):
            candidate_row = dict(candidate or {})
            candidate_key = str(candidate_row.get("spell_key") or "").strip()
            candidate_legacy_key = _spell_payload_key(
                dict(candidate_row.get("payload") or {})
            )
            if not candidate_key or not candidate_legacy_key:
                continue
            candidate_aliases = {candidate_legacy_key}
            if "::" in candidate_key:
                candidate_aliases.add(
                    f"{candidate_key.rsplit('::', 1)[0]}::{candidate_legacy_key}"
                )
            if clean_spell_key in candidate_aliases:
                legacy_candidates.add(candidate_key)
        if len(legacy_candidates) == 1:
            clean_spell_key = next(iter(legacy_candidates))

    if clean_operation == "add":
        if not clean_selected_value:
            raise CharacterEditValidationError("Choose a spell to add.")
        resolved_entry = _resolve_spell_entry(clean_selected_value, dict(spell_catalog or {}))
        resolved_key = (
            _spell_management_catalog_key(resolved_entry)
            if resolved_entry is not None
            else _spell_lookup_key(clean_selected_value, dict(spell_catalog or {}))
        )
        selectable = [row for row in section.get("rows", [])
            if row.get("catalog_key") == resolved_key
            and dict(row.get("payload") or {}).get("grant_class_choice_can_select") is True
            and row.get("class_list_available") is not True
            and ordinary_addition]
        if resolved_key in catalog_keys and len(selectable) != 1:
            raise CharacterEditValidationError("That spell is already on this sheet.")
        _validate_spell_management_addition(
            resolved_entry,
            section=section,
            clean_kind=clean_kind,
            spell_catalog=dict(spell_catalog or {}),
        )
        if clean_kind == "cantrip":
            if not bool(section.get("can_add_cantrip")):
                raise CharacterEditValidationError("This sheet is already at its current cantrip count.")
            _add_spell_to_payloads(
                spells_by_key,
                selected_value=clean_selected_value,
                spell_catalog=dict(spell_catalog or {}),
                mark="Cantrip",
                class_row_id=clean_target_class_row_id,
            )
        elif clean_kind == "spell" and clean_mode == "known":
            if not bool(section.get("can_add_spell")):
                raise CharacterEditValidationError("This sheet is already at its current known-spell count.")
            existing_key = str(selectable[0].get("spell_key") or "") if selectable else ""
            if migrated_grants and existing_key in spells_by_key:
                payload = deepcopy(spells_by_key[existing_key])
                payload["native_class_choice_state"] = "active"
                spells_by_key[existing_key] = payload
            else:
                _add_spell_to_payloads(
                    spells_by_key,
                    selected_value=clean_selected_value,
                    spell_catalog=dict(spell_catalog or {}),
                    mark="Known",
                    class_row_id=clean_target_class_row_id,
                )
        elif clean_kind == "spell" and clean_mode == "prepared":
            if not bool(section.get("can_add_spell")):
                raise CharacterEditValidationError("This sheet is already at its current prepared-spell count.")
            _add_spell_to_payloads(
                spells_by_key,
                selected_value=clean_selected_value,
                spell_catalog=dict(spell_catalog or {}),
                mark="Prepared",
                class_row_id=clean_target_class_row_id,
            )
        elif clean_kind == "spellbook" and clean_mode == "wizard":
            if not bool(section.get("can_add_spell")):
                raise CharacterEditValidationError("Spellbook capacity needs source repair before adding spells.")
            _add_spell_to_payloads(
                spells_by_key,
                selected_value=clean_selected_value,
                spell_catalog=dict(spell_catalog or {}),
                mark="Spellbook",
                class_row_id=clean_target_class_row_id,
            )
        elif clean_kind == "ritual_book" and clean_mode == "ritual_book":
            if not bool(section.get("can_add_spell")):
                raise CharacterEditValidationError("This ritual book cannot add more spells right now.")
            _add_spell_to_payloads(
                spells_by_key,
                selected_value=clean_selected_value,
                spell_catalog=dict(spell_catalog or {}),
                mark="Ritual Book",
                is_ritual=True,
                class_row_id=clean_target_class_row_id,
                **support_kwargs,
            )
        else:
            raise CharacterEditValidationError("Choose a valid spell-management action.")
        if ordinary_addition:
            from .character_spell_grants import canonical_digest, native_class_choice_state, publication_identity
            from .character_source_authority import native_spell_choice_birth_is_absent
            # A virtual feature row has no stored ordinary observation. A
            # confirmed retirement instead reuses its exact original row.
            existing_key = str(selectable[0].get("spell_key") or "") if selectable else ""
            original_rows = [raw for raw in current_definition.spellcasting.get("spells", [])
                             if isinstance(raw, dict) and existing_key and _spell_payload_map_key(raw) == existing_key]
            if len(original_rows) > 1:
                raise CharacterEditValidationError("This spell needs an unambiguous stored choice before selection.")
            if original_rows:
                original = original_rows[0]
                if (native_class_choice_state(original) != "retired"
                        or original.get("id") not in source_authority.confirmed_retired_spell_choices):
                    raise CharacterEditValidationError("This stored spell needs confirmed ordinary retirement before reselection.")
                spells_by_key[existing_key] = deepcopy(original_rows[0])
                spells_by_key[existing_key]["native_class_choice_state"] = "active"
            else:
                added = [raw for raw in spells_by_key.values()
                         if _spell_payload_key(raw) == _spell_payload_key({"systems_ref": _systems_ref_from_entry(resolved_entry)})
                         and raw.get("class_row_id") == clean_target_class_row_id
                         and not raw.get("spell_source_row_id")]
                if len(added) != 1:
                    raise CharacterEditValidationError("This spell needs an exact class selection before it can be added.")
                new = added[0]
                new["id"] = "spell:" + canonical_digest([
                    new.get("class_row_id"), new.get("spell_source_row_id"),
                    publication_identity(new["systems_ref"]),
                ])
                new["native_class_choice_state"] = "active"
                if not native_spell_choice_birth_is_absent(current_definition, new):
                    raise CharacterEditValidationError("This spell has unresolved original choice history and cannot be added as new.")
    elif clean_operation == "remove":
        row = rows_by_key.get(clean_spell_key)
        if row is None:
            raise CharacterEditValidationError("Choose a valid spell to remove.")
        if migrated_grants and (clean_spell_key in ambiguous_spell_keys or clean_spell_key not in spells_by_key):
            raise CharacterEditValidationError("This spell needs an unambiguous stored choice before removal.")
        if activated and not any(str(candidate.get("spell_key") or "").strip() == clean_spell_key
                   and bool(candidate.get("can_remove"))
                   for candidate in list(safe_section.get("rows") or [])):
            raise CharacterEditValidationError("This spell needs manager source repair before removal.")
        if not bool(row.get("can_remove")):
            raise CharacterEditValidationError("That spell is fixed by class or feature rules and cannot be removed here.")
        if migrated_grants and dict(row.get("payload") or {}).get("grant_class_choice_can_remove") is True:
            payload = deepcopy(spells_by_key[clean_spell_key])
            payload["native_class_choice_state"] = "retired"
            spells_by_key[clean_spell_key] = payload
        else:
            spells_by_key.pop(clean_spell_key, None)
    elif clean_operation == "update":
        row = rows_by_key.get(clean_spell_key)
        if row is None:
            raise CharacterEditValidationError("Choose a valid spell to update.")
        if activated and not any(str(candidate.get("spell_key") or "").strip() == clean_spell_key
                   and bool(candidate.get("can_toggle_prepared"))
                   for candidate in list(safe_section.get("rows") or [])):
            raise CharacterEditValidationError("This spell needs manager source repair before preparation changes.")
        if not bool(row.get("can_toggle_prepared")):
            raise CharacterEditValidationError("That spell cannot have its prepared state changed here.")
        if migrated_grants and (clean_spell_key in ambiguous_spell_keys or clean_spell_key not in spells_by_key):
            raise CharacterEditValidationError("This spell needs an authenticated stored choice before preparation can change.")
        set_prepared = str(prepared_value or "").strip() in {"1", "true", "yes", "on"}
        if set_prepared and clean_mode in {"prepared", "wizard"}:
            spell_level = int(row.get("spell_level") or 0)
            max_spell_level = int(section.get("max_spell_level") or 0)
            if spell_level <= 0 or spell_level > max_spell_level:
                raise CharacterEditValidationError("That spell level is not eligible for this class row.")
        if (
            set_prepared
            and not bool(row.get("is_prepared"))
            and clean_mode in {"prepared", "wizard"}
            and int(section.get("current_prepared_count") or 0) >= int(section.get("target_prepared_count") or 0)
        ):
            raise CharacterEditValidationError("This caster is already at the current prepared-spell count.")
        payload = deepcopy(spells_by_key.get(clean_spell_key) or {})
        if migrated_grants and clean_mode == "prepared":
            from .character_spell_grants import native_class_choice_state
            state = native_class_choice_state(payload)
            if state not in (None, "active"):
                raise CharacterEditValidationError("A retired choice cannot be changed through preparation controls.")
            if set_prepared and state is None:
                ledger = source_authority.spell_choice_ledger
                available = [choice for choice in ledger.get("choices", [])
                    if isinstance(choice, dict) and choice.get("spell_id") == payload.get("id")
                    and choice.get("class_row_id") == clean_target_class_row_id
                    and choice.get("class_list_available") is True
                    and choice.get("current_reconstruction_role") == "available"
                    and choice.get("ordinary_eligible") is True and choice.get("current_usable") is True]
                if (section.get("row_kind") != "class" or len(available) != 1
                        or payload.get("class_row_id") != clean_target_class_row_id
                        or payload.get("spell_source_row_id")):
                    raise CharacterEditValidationError("This preparation needs a confirmed available class-list spell.")
                # This is a current preparation of an existing observation.
                # Publication records prepare_available, never a learned birth.
                payload["native_class_choice_state"] = "active"
        if clean_mode == "prepared":
            payload["mark"] = "Prepared" if set_prepared else ""
        else:
            payload["mark"] = "Prepared + Spellbook" if set_prepared else "Spellbook"
        if migrated_grants and clean_mode in {"prepared", "wizard"}:
            for field_name in ("is_prepared", "prepared"):
                if field_name in payload:
                    payload[field_name] = set_prepared
        spells_by_key[clean_spell_key] = payload
    else:
        raise CharacterEditValidationError("Choose a valid spell-management action.")

    payload = deepcopy(current_definition.to_dict())
    next_spellcasting = dict(payload.get("spellcasting") or {})
    next_spellcasting["spells"] = sorted(
        list(spells_by_key.values()) + retained_spell_rows,
        key=lambda value: _spell_management_payload_sort_key(value, dict(spell_catalog or {})),
    )
    payload["spellcasting"] = next_spellcasting

    definition = CharacterDefinition.from_dict(payload)
    source_type = str((current_definition.source or {}).get("source_type") or "").strip()
    if source_type and source_type != "native_character_builder" and not migrated_grants:
        definition = converge_imported_definition(
            definition,
            existing_definition=current_definition,
            spell_catalog=spell_catalog,
            systems_service=systems_service,
            resolved_class=selected_class if isinstance(selected_class, SystemsEntryRecord) else None,
        )
    else:
        definition = normalize_definition_to_native_model(
            definition,
            spell_catalog=spell_catalog,
            systems_service=systems_service,
            resolved_class=selected_class if isinstance(selected_class, SystemsEntryRecord) else None,
        )
    import_metadata = build_managed_character_import_metadata(
        campaign_slug,
        current_definition.character_slug,
        current_import_metadata,
    )
    return definition, import_metadata, {}


def _validate_spell_management_addition(
    spell_entry: Any | None,
    *,
    section: dict[str, Any],
    clean_kind: str,
    spell_catalog: dict[str, Any] | None = None,
) -> None:
    if spell_entry is None:
        raise CharacterEditValidationError("Choose an enabled Systems spell to add.")

    class_name = str(section.get("spell_list_class_name") or section.get("class_name") or "").strip()
    if not _spell_entry_matches_management_class_list(
        spell_entry,
        class_name,
        selected_class=section.get("selected_class"),
        spell_list_class_name=str(section.get("spell_list_class_name") or "").strip(),
        spell_catalog=spell_catalog,
    ):
        raise CharacterEditValidationError("That spell is not eligible for this class row.")

    spell_level = int(_spell_entry_level(spell_entry) or 0)
    max_spell_level = int(section.get("max_spell_level") or 0)
    if clean_kind == "cantrip":
        if spell_level != 0:
            raise CharacterEditValidationError("Choose an eligible cantrip for this class row.")
        return

    if spell_level <= 0 or spell_level > max_spell_level:
        raise CharacterEditValidationError("That spell level is not eligible for this class row.")

    if clean_kind == "ritual_book" and not bool(dict(getattr(spell_entry, "metadata", {}) or {}).get("ritual")):
        raise CharacterEditValidationError("Choose an eligible ritual spell for this ritual book.")


def _spell_management_section_support_kwargs(section: dict[str, Any]) -> dict[str, Any]:
    row_kind = str(section.get("row_kind") or "class").strip() or "class"
    if row_kind == "class":
        return {}
    source_row_id = str(section.get("class_row_id") or "").strip()
    if not source_row_id:
        return {}
    support_kwargs = {
        "spell_source_row_id": source_row_id,
        "spell_source_row_kind": row_kind,
        "spell_source_row_title": str(section.get("class_name") or "").strip(),
        "spell_source_ability_key": str(section.get("spellcasting_ability_key") or "").strip(),
        "spell_source_mode": str(section.get("mode") or "").strip(),
        "spell_source_spell_list_class_name": str(section.get("spell_list_class_name") or "").strip(),
        "grant_source_label": str(section.get("class_name") or "").strip(),
    }
    return {
        key: value
        for key, value in support_kwargs.items()
        if value not in {"", None}
    }


def _resolve_spell_management_section(
    manager: dict[str, Any],
    target_class_row_id: str,
) -> dict[str, Any] | None:
    sections = [dict(section or {}) for section in list(manager.get("sections") or []) if isinstance(section, dict)]
    if not sections:
        return None
    clean_target = str(target_class_row_id or "").strip()
    if clean_target:
        for section in sections:
            if str(section.get("class_row_id") or "").strip() == clean_target:
                return section
        return None
    return dict(sections[0] or {})


def _spell_management_class_name(
    definition: CharacterDefinition,
    *,
    spellcasting: dict[str, Any],
) -> str:
    clean_spellcasting_class = str(spellcasting.get("spellcasting_class") or "").strip()
    if clean_spellcasting_class:
        return clean_spellcasting_class

    return profile_primary_class_name(definition.profile)


def _spell_management_ability_scores(definition: CharacterDefinition) -> dict[str, int]:
    return _ability_scores_from_definition(definition)


def _build_spell_management_rows(
    definition: CharacterDefinition,
    *,
    spell_catalog: dict[str, Any],
    mode: str,
    class_name: str,
    class_row_id: str,
    total_spell_rows: int,
    row_kind: str = "class",
) -> list[dict[str, Any]]:
    from .character_spell_grants import has_native_grants
    migrated_grants = has_native_grants(definition)
    qualified_projection = (definition.spellcasting or {}).get("native_grant_projection") is True
    ledger = (definition.spellcasting or {}).get("native_choice_ledger")
    qualified_ledger = ledger if qualified_projection and isinstance(ledger, dict) else {}
    row_pools = {kind: [pool for pool in qualified_ledger.get("pools", [])
                       if isinstance(pool, dict) and pool.get("class_row_id") == class_row_id
                       and pool.get("kind") == kind]
                 for kind in ("cantrip", "known", "prepared", "spellbook")}

    def ledger_counted(kind: str, spell_id: str) -> bool:
        matches = row_pools[kind]
        return bool(len(matches) == 1 and matches[0].get("status") == "KNOWN"
                    and spell_id in matches[0].get("counted_spell_ids", []))
    rows: list[dict[str, Any]] = []
    for raw_spell_payload in list((definition.spellcasting or {}).get("spells") or []):
        payload_row_id = _spell_payload_management_row_id(dict(raw_spell_payload or {}))
        if class_row_id:
            if payload_row_id and payload_row_id != class_row_id:
                continue
            if not payload_row_id and total_spell_rows > 1:
                continue
        normalized_payload, spell_entry, spell_level = _normalize_spell_management_payload(
            raw_spell_payload,
            spell_catalog=spell_catalog,
            mode=mode,
            class_name=class_name,
            migrated_grants=migrated_grants,
            qualified_projection=qualified_projection,
        )
        if class_row_id and row_kind == "class" and not _spell_payload_management_row_id(normalized_payload):
            normalized_payload["class_row_id"] = class_row_id
        spell_key = _spell_payload_map_key(normalized_payload)
        if not spell_key:
            continue

        normalized_mark = normalize_lookup(str(normalized_payload.get("mark") or "").strip())
        choices = [choice for choice in qualified_ledger.get("choices", [])
                   if isinstance(choice, dict) and choice.get("spell_id") == normalized_payload.get("id")
                   and choice.get("class_row_id") == class_row_id]
        choice = choices[0] if len(choices) == 1 else {}
        class_list_available = bool(mode == "prepared" and row_kind == "class"
            and choice.get("class_list_available") is True)
        spell_id = str(normalized_payload.get("id") or "")
        review_only = bool(
            normalized_payload.get("item_spell_review_only")
            or normalized_payload.get("spell_source_review_only")
            or (migrated_grants and str(normalized_payload.get("authority_status") or "").upper() != "VERIFIED")
        )
        source_label = str(
            normalized_payload.get("grant_source_label")
            or normalized_payload.get("source")
            or ""
        ).strip()
        is_cantrip = spell_level == 0 and not review_only
        is_prepared = bool(
            not review_only and not is_cantrip
            and (
                bool(normalized_payload.get("is_always_prepared"))
                or "prepared" in normalized_mark
            )
        )
        in_spellbook = bool(not review_only and not is_cantrip and "spellbook" in normalized_mark)
        if migrated_grants and mode == "wizard" and row_kind == "class":
            # The exact qualified ledger owns current ordinary membership and
            # preparation, including retained aliases and Boolean-only marks.
            ordinary_book = bool(choice.get("pool") == "spellbook"
                and choice.get("ordinary_counted") is True and choice.get("current_usable") is True)
            in_spellbook = bool(not review_only and not is_cantrip and ordinary_book)
            is_prepared = bool(not review_only and not is_cantrip and (
                normalized_payload.get("is_always_prepared") is True
                or ordinary_book and choice.get("ordinary_prepared") is True))
        in_ritual_book = bool(
            not review_only and not is_cantrip
            and (
                "ritual book" in normalized_mark
                or mode == "ritual_book"
            )
        )
        is_fixed = bool(
            not review_only
            and (normalized_payload.get("grant_fixed") is True if migrated_grants else
                 normalized_payload.get("is_always_prepared") or normalized_payload.get("is_bonus_known"))
        )

        managed_group = ""
        if is_cantrip:
            managed_group = "cantrip"
        elif not review_only and mode == "known":
            managed_group = "known"
        elif not review_only and mode == "prepared":
            managed_group = "prepared"
        elif not review_only and mode == "wizard":
            managed_group = "spellbook"
        elif not review_only and mode == "ritual_book":
            managed_group = "ritual_book"

        badges: list[str] = []
        if is_cantrip:
            badges.append("Cantrip")
        elif mode == "wizard" and in_spellbook:
            badges.append("Spellbook")
        elif mode == "ritual_book" and in_ritual_book:
            badges.append("Ritual book")
        elif not review_only and mode == "known":
            badges.append("Known")
        elif is_prepared:
            badges.append("Prepared")
        elif not review_only and class_list_available:
            badges.append("Available")
        if bool(normalized_payload.get("is_always_prepared")):
            badges.append("Always prepared")
        elif bool(normalized_payload.get("is_bonus_known")):
            badges.append("Feature granted")
        access_badge = _spell_access_badge_label(normalized_payload)
        if access_badge and access_badge not in badges:
            badges.append(access_badge)
        mark = str(normalized_payload.get("mark") or "").strip()
        if mark and mark not in {"Cantrip", "Known", "Prepared", "Spellbook", "Prepared + Spellbook"} and mark not in badges:
            badges.append(mark)

        management_note = ""
        if bool(normalized_payload.get("is_always_prepared")) and source_label:
            management_note = f"Always prepared from {source_label}."
        elif bool(normalized_payload.get("is_bonus_known")) and source_label:
            management_note = f"Granted by {source_label}."

        rows.append(
            {
                "spell_key": spell_key,
                "catalog_key": _spell_management_catalog_key(spell_entry) if spell_entry is not None else spell_key,
                "name": str(normalized_payload.get("name") or spell_key).strip() or spell_key,
                "payload": normalized_payload,
                "spell_level": spell_level,
                "level_label": _spell_management_level_label(spell_level),
                "is_cantrip": is_cantrip,
                "is_fixed": is_fixed,
                "is_prepared": is_prepared,
                "class_list_available": class_list_available,
                "in_spellbook": in_spellbook,
                "managed_group": managed_group,
                "badges": badges,
                "management_note": management_note,
                "count_identity": (
                    class_row_id + "::" + str(dict(normalized_payload.get("systems_ref") or {}).get("entry_key") or spell_key)
                    if migrated_grants else spell_key
                ),
                "grant_count_unknown": bool(
                    migrated_grants and (choice.get("retained_obligation") is True or not review_only) and (
                        ((is_cantrip or mode == "known") and normalized_payload.get("grant_counts_against_known") is None)
                        or (is_prepared and mode in {"prepared", "wizard"}
                            and normalized_payload.get("grant_counts_against_prepared") is None)
                    )
                ),
                "counts_against_cantrip_limit": ledger_counted("cantrip", spell_id) if migrated_grants and row_kind == "class" else bool(is_cantrip and (
                    normalized_payload.get("grant_counts_against_known") is not False if migrated_grants
                    else not bool(normalized_payload.get("is_bonus_known"))
                )),
                "counts_against_known_limit": ledger_counted("known", spell_id) if migrated_grants and row_kind == "class" else bool(
                    not is_cantrip
                    and managed_group == "known"
                    and (normalized_payload.get("grant_counts_against_known") is not False if migrated_grants else
                         not bool(normalized_payload.get("is_bonus_known"))
                         and not bool(normalized_payload.get("is_always_prepared")))
                ),
                "counts_against_prepared_limit": ledger_counted("prepared", spell_id) if migrated_grants and row_kind == "class" else bool(
                    not is_cantrip
                    and is_prepared
                    and (normalized_payload.get("grant_counts_against_prepared") is not False if migrated_grants
                         else not bool(normalized_payload.get("is_always_prepared")))
                ),
                "counts_against_spellbook_total": ledger_counted("spellbook", spell_id) if migrated_grants and row_kind == "class" else bool(not is_cantrip and in_spellbook),
                "counts_against_ritual_book_total": bool(not is_cantrip and in_ritual_book),
                "can_remove": bool(
                    not review_only and not is_cantrip
                    and (row_kind == "class" or mode == "ritual_book")
                    and (not is_fixed or normalized_payload.get("grant_class_choice_can_remove") is True)
                    and (not migrated_grants or row_kind != "class"
                         or (choice.get("replaceable") is True if mode == "known"
                             else choice.get("ordinary_counted") is True and choice.get("current_usable") is True))
                    and mode != "prepared"
                ),
                "can_toggle_prepared": bool(
                    not review_only and row_kind == "class"
                    and mode in {"prepared", "wizard"}
                    and not is_cantrip
                    and (mode != "wizard" or in_spellbook)
                    and not bool(normalized_payload.get("is_always_prepared"))
                    and (not migrated_grants or mode != "wizard"
                         or type(choice.get("ordinary_prepared")) is bool)
                    and (not migrated_grants or len(row_pools["prepared"]) == 1
                         and row_pools["prepared"][0].get("status") == "KNOWN"
                         and choice.get("current_usable") is True
                         and (choice.get("ordinary_counted") is True
                              or class_list_available and choice.get("ordinary_eligible") is True)
                         and normalized_payload.get("native_class_choice_state") != "retired")
                ),
                "remove_label": "" if review_only else _spell_management_remove_label(
                    mode=mode,
                    is_cantrip=is_cantrip,
                    is_prepared=is_prepared,
                ),
            }
        )

    return sorted(
        rows,
        key=lambda row: _spell_management_payload_sort_key(dict(row.get("payload") or {}), spell_catalog),
    )


def _normalize_spell_management_payload(
    raw_spell_payload: dict[str, Any],
    *,
    spell_catalog: dict[str, Any],
    mode: str,
    class_name: str,
    migrated_grants: bool = False,
    qualified_projection: bool = False,
) -> tuple[dict[str, Any], Any | None, int]:
    payload = deepcopy(dict(raw_spell_payload or {}))
    spell_entry = _spell_management_entry_for_payload(payload, spell_catalog)
    if spell_entry is not None and not dict(payload.get("systems_ref") or {}):
        payload["systems_ref"] = {
            "entry_key": str(spell_entry.entry_key or "").strip(),
            "entry_type": str(spell_entry.entry_type or "").strip(),
            "title": str(spell_entry.title or "").strip(),
            "slug": str(spell_entry.slug or "").strip(),
            "source_id": str(spell_entry.source_id or "").strip(),
        }

    spell_level = _spell_entry_level(spell_entry) if spell_entry is not None else int(payload.get("level") or 0)
    if (payload.get("item_spell_review_only") or payload.get("spell_source_review_only")
            or (migrated_grants and not qualified_projection)):
        _quarantine_reviewed_spell_entitlement(payload)
        payload["spell_source_review_only"] = True
        return payload, spell_entry, spell_level
    if migrated_grants:
        # Current qualification supplies flags and actions. The historical
        # mark is an observation, including an admitted empty Known mark.
        return payload, spell_entry, spell_level
    source_label = str(payload.get("source") or "").strip()
    normalized_mark = normalize_lookup(str(payload.get("mark") or "").strip())
    always_prepared = (payload.get("is_always_prepared") is True if migrated_grants
                       else _spell_payload_is_always_prepared(payload))
    feature_grant = not migrated_grants and _spell_management_is_feature_grant_source(
        source_label,
        class_name=class_name,
        spell_payload=payload,
    )
    bonus_known = (payload.get("is_bonus_known") is True if migrated_grants
                   else bool(payload.get("is_bonus_known")) or feature_grant)

    payload["is_always_prepared"] = always_prepared
    payload["is_bonus_known"] = bonus_known

    if spell_level == 0:
        payload["mark"] = "Cantrip"
        return payload, spell_entry, spell_level

    if mode == "wizard":
        if "spellbook" in normalized_mark:
            payload["mark"] = "Prepared + Spellbook" if "prepared" in normalized_mark else "Spellbook"
        elif normalized_mark in {"o", "p", "po"} or not normalized_mark:
            payload["mark"] = "Prepared + Spellbook"
        elif "prepared" in normalized_mark:
            payload["mark"] = "Prepared + Spellbook"
        else:
            payload["mark"] = "Spellbook"
        if always_prepared and "prepared" not in normalize_lookup(str(payload.get("mark") or "")):
            payload["mark"] = "Prepared + Spellbook"
        return payload, spell_entry, spell_level

    if mode == "ritual_book":
        payload["mark"] = "Ritual Book"
        if spell_level > 0:
            payload["is_ritual"] = bool(payload.get("is_ritual") or dict((spell_entry.metadata if spell_entry is not None else {}) or {}).get("ritual"))
        return payload, spell_entry, spell_level

    if mode == "prepared":
        payload["mark"] = (
            "Prepared"
            if always_prepared
            or normalized_mark in {"p", "po"}
            or "prepared" in normalized_mark
            else ""
        )
        return payload, spell_entry, spell_level

    if mode == "known":
        payload["mark"] = "Known"
        return payload, spell_entry, spell_level

    if normalized_mark == "o":
        payload["mark"] = ""
    elif normalized_mark == "p":
        payload["mark"] = "Prepared"
    elif normalized_mark == "po":
        payload["mark"] = "Prepared"
    return payload, spell_entry, spell_level


def _spell_management_entry_for_payload(
    spell_payload: dict[str, Any],
    spell_catalog: dict[str, Any],
):
    return _resolve_spell_payload_entry(spell_payload, spell_catalog)


def _spell_management_is_feature_grant_source(
    source_label: str,
    *,
    class_name: str,
    spell_payload: dict[str, Any],
) -> bool:
    clean_source = normalize_lookup(source_label)
    clean_class_name = normalize_lookup(class_name)
    clean_systems_source = normalize_lookup(str(dict(spell_payload.get("systems_ref") or {}).get("source_id") or ""))
    if not clean_source or not clean_class_name:
        return False
    if clean_systems_source and clean_source == clean_systems_source:
        return False
    if clean_source == clean_class_name:
        return False
    if clean_source.startswith(f"{clean_class_name} "):
        return False
    return True


def _spell_entry_matches_management_class_list(
    entry,
    class_name: str,
    *,
    selected_class: Any | None = None,
    spell_list_class_name: str = "",
    spell_catalog: dict[str, Any] | None = None,
) -> bool:
    metadata = dict((getattr(entry, "metadata", {}) or {}))
    class_lists = dict(metadata.get("class_lists") or {})
    normalized_candidates: list[str] = []

    def _add_candidate(raw_candidate: str) -> None:
        candidate_text = str(raw_candidate or "").strip()
        candidate_values = [candidate_text]
        if "(" in candidate_text:
            candidate_values.append(candidate_text.split("(", 1)[0].strip())
        for candidate_value in candidate_values:
            clean_candidate = normalize_lookup(candidate_value)
            if clean_candidate and clean_candidate not in normalized_candidates:
                normalized_candidates.append(clean_candidate)

    for candidate in (
        spell_list_class_name,
        class_name,
        str(getattr(selected_class, "title", "") or "").strip(),
    ):
        if candidate:
            _add_candidate(candidate)

    for candidate in list(normalized_candidates):
        try:
            if isinstance(selected_class, SystemsEntryRecord) and _spell_entry_matches_class_list(
                entry,
                selected_class,
                class_list_name=candidate,
            ):
                return True
        except Exception:
            continue

    has_class_list_values = False
    for class_names in class_lists.values():
        class_name_candidates = [class_names] if isinstance(class_names, str) else list(class_names or [])
        for candidate in class_name_candidates:
            normalized_candidate = normalize_lookup(candidate)
            if not normalized_candidate:
                continue
            has_class_list_values = True
            if normalized_candidate and normalized_candidate in normalized_candidates:
                return True
    if has_class_list_values:
        return False

    source_id = str(getattr(entry, "source_id", "") or "").strip().upper()
    if source_id not in {"", "PHB"}:
        return False
    fallback_lists = dict((spell_catalog or {}).get("phb_level_one_lists") or _load_phb_level_one_spell_lists())
    spell_level = str(_spell_entry_level(entry))
    entry_title = normalize_lookup(str(getattr(entry, "title", "") or "").strip())
    if not entry_title:
        return False
    for fallback_class_name, levels in fallback_lists.items():
        if normalize_lookup(fallback_class_name) not in normalized_candidates:
            continue
        allowed_titles = {
            normalize_lookup(title)
            for title in list(dict(levels or {}).get(spell_level) or [])
            if str(title).strip()
        }
        if entry_title in allowed_titles:
            return True
    return False


def _spell_management_payload_sort_key(
    spell_payload: dict[str, Any],
    spell_catalog: dict[str, Any],
) -> tuple[int, str]:
    spell_entry = _spell_management_entry_for_payload(spell_payload, spell_catalog)
    spell_level = _spell_entry_level(spell_entry) if spell_entry is not None else int(spell_payload.get("level") or 0)
    spell_name = str((spell_entry.title if spell_entry is not None else spell_payload.get("name")) or "").strip()
    return spell_level, spell_name.lower(), spell_name


def _spell_management_level_label(level: int) -> str:
    clean_level = int(level or 0)
    if clean_level <= 0:
        return "Cantrip"
    if clean_level == 1:
        return "1st-level"
    if clean_level == 2:
        return "2nd-level"
    if clean_level == 3:
        return "3rd-level"
    return f"{clean_level}th-level"


def _spell_management_remove_label(*, mode: str, is_cantrip: bool, is_prepared: bool) -> str:
    if is_cantrip:
        return "Remove cantrip"
    if mode == "prepared" and is_prepared:
        return "Unprepare spell"
    if mode == "wizard":
        return "Remove from spellbook"
    if mode == "ritual_book":
        return "Remove from ritual book"
    return "Remove spell"


def build_managed_character_import_metadata(
    campaign_slug: str,
    character_slug: str,
    current_import_metadata: CharacterImportMetadata,
    *,
    parser_version: str = CHARACTER_EDITOR_VERSION,
) -> CharacterImportMetadata:
    return CharacterImportMetadata(
        campaign_slug=campaign_slug,
        character_slug=character_slug,
        source_path=str(
            current_import_metadata.source_path or f"managed://{campaign_slug}/{character_slug}"
        ),
        imported_at_utc=isoformat(utcnow()),
        parser_version=parser_version,
        import_status="managed",
        warnings=[],
    )


def normalize_custom_equipment_entry(
    *,
    name: str,
    quantity: str | int,
    weight: str = "",
    notes: str = "",
    existing_item: dict[str, Any] | None = None,
    raw_id: str = "",
    used_item_ids: set[str] | None = None,
    page_ref: str = "",
    campaign_option: dict[str, Any] | None = None,
    systems_ref: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], int]:
    clean_name = str(name or "").strip()
    if not clean_name:
        raise CharacterEditValidationError("Each custom equipment row needs an item name.")

    parsed_quantity = _parse_manual_item_quantity(str(quantity if quantity is not None else "").strip())
    normalized_page_ref = str(page_ref or "").strip()
    normalized_campaign_option = dict(campaign_option or {})
    existing = deepcopy(existing_item or {})
    selected_systems_ref = systems_ref
    if selected_systems_ref is None and not normalized_page_ref:
        selected_systems_ref = existing.get("systems_ref")
    normalized_systems_ref = {
        key: value
        for key, value in dict(selected_systems_ref or {}).items()
        if str(key or "").strip() and value not in (None, "", [], {})
    }

    existing.pop("campaign_option", None)
    existing.pop("systems_ref", None)
    existing.pop("page_ref", None)

    reserved_ids = set(used_item_ids or set())
    preserved_id = str(raw_id or existing.get("id") or "").strip()
    if preserved_id:
        reserved_ids.discard(preserved_id)
    item_id = preserved_id or _build_unique_manual_id("manual-item", clean_name.replace("/", " "), reserved_ids)
    reserved_ids.add(item_id)

    existing.update(
        {
            "id": item_id,
            "name": clean_name,
            "default_quantity": parsed_quantity,
            "weight": str(weight or "").strip(),
            "notes": str(notes or "").strip(),
            "source_kind": CUSTOM_EQUIPMENT_SOURCE_KIND,
            "campaign_option": normalized_campaign_option or None,
        }
    )
    if normalized_page_ref:
        existing["page_ref"] = normalized_page_ref
    if normalized_systems_ref:
        existing["systems_ref"] = normalized_systems_ref
    return existing, parsed_quantity


def apply_equipment_catalog_edit(
    campaign_slug: str,
    current_definition: CharacterDefinition,
    current_import_metadata: CharacterImportMetadata,
    *,
    item_catalog: dict[str, Any] | None = None,
    systems_service: Any | None = None,
    campaign_page_records: list[Any] | None = None,
    target_item_id: str | None = None,
    remove_item_id: str | None = None,
    name: str = "",
    quantity: str | int = "",
    weight: str = "",
    notes: str = "",
    page_ref: str = "",
    systems_ref: dict[str, Any] | None = None,
) -> tuple[CharacterDefinition, CharacterImportMetadata, dict[str, int]]:
    all_items = [
        dict(item)
        for item in list(current_definition.equipment_catalog or [])
    ]
    item_lookup = {
        str(item.get("id") or "").strip(): dict(item)
        for item in all_items
        if str(item.get("id") or "").strip()
    }
    manual_items = _manual_equipment_entries(current_definition)
    equipment_linked_page_refs = {
        _extract_page_ref_value(item.get("page_ref"))
        for item in manual_items
        if _extract_page_ref_value(item.get("page_ref"))
    }
    campaign_page_lookup = _build_campaign_page_lookup(
        campaign_page_records or [],
        field_kind="campaign_page_item",
        include_page_refs=equipment_linked_page_refs,
    )
    manual_item_lookup = {
        str(item.get("id") or "").strip(): dict(item)
        for item in manual_items
        if str(item.get("id") or "").strip()
    }

    normalized_remove_item_id = str(remove_item_id or "").strip()
    retired_item_id = normalized_remove_item_id
    if normalized_remove_item_id:
        if sum(str(item.get("id") or "").strip() == normalized_remove_item_id
               for item in all_items) != 1:
            raise CharacterEditValidationError("Choose a valid inventory entry to remove.")
        next_equipment_catalog = [
            dict(item)
            for item in all_items
            if str(item.get("id") or "").strip() != normalized_remove_item_id
        ]
        quantity_overrides: dict[str, int] = {}
    else:
        normalized_target_item_id = str(target_item_id or "").strip()
        existing_item = manual_item_lookup.get(normalized_target_item_id) if normalized_target_item_id else None
        if normalized_target_item_id and existing_item is None:
            raise CharacterEditValidationError("Choose a valid supplemental equipment entry to update.")

        normalized_page_ref = _normalize_selected_campaign_page_ref(page_ref, campaign_page_lookup)
        campaign_option = _editable_campaign_option_for_page_ref(
            normalized_page_ref,
            campaign_page_lookup,
            default_kind="item",
        )
        resolved_name = str(
            name
            or (campaign_option or {}).get("item_name")
            or (campaign_page_lookup.get(normalized_page_ref) or {}).get("title")
            or ""
        ).strip()
        used_item_ids = set(manual_item_lookup.keys())
        if normalized_target_item_id:
            used_item_ids.discard(normalized_target_item_id)
        next_item, parsed_quantity = normalize_custom_equipment_entry(
            name=resolved_name,
            quantity=quantity,
            weight=weight,
            notes=notes,
            existing_item=existing_item,
            raw_id=normalized_target_item_id,
            used_item_ids=used_item_ids,
            page_ref=normalized_page_ref,
            campaign_option=campaign_option,
            systems_ref=systems_ref,
        )
        if (existing_item is not None
                and dict(existing_item.get("systems_ref") or {})
                    != dict(next_item.get("systems_ref") or {})):
            retired_item_id = normalized_target_item_id
        next_manual_items = [
            dict(item)
            for item in manual_items
            if str(item.get("id") or "").strip() != str(next_item.get("id") or "").strip()
        ]
        next_manual_items.append(next_item)
        quantity_overrides = {str(next_item.get("id") or "").strip(): parsed_quantity}
        next_equipment_catalog = [
            dict(item)
            for item in list(current_definition.equipment_catalog or [])
            if str(item.get("source_kind") or "") != CUSTOM_EQUIPMENT_SOURCE_KIND
        ] + next_manual_items

    payload = deepcopy(current_definition.to_dict())
    payload["campaign_slug"] = campaign_slug
    payload["character_slug"] = current_definition.character_slug
    payload["equipment_catalog"] = next_equipment_catalog
    if retired_item_id:
        from .character_builder_equipment import _resolve_item_support_metadata
        from .item_spell_support import parse_item_spell_support

        removed_item = item_lookup[retired_item_id]
        metadata = _resolve_item_support_metadata(removed_item, item_catalog)
        parsed = parse_item_spell_support(metadata.get("spell_support"))
        removed_source_ids = {
            record.source_row_id for record in parsed.records if record.source_row_id
        }
        removed_source_ids.update(
            source_id for _, source_id, _, _ in parsed.source_declarations if source_id
        )
        remaining_source_ids: set[str] = set()
        compatible_source_owners: dict[str, list[str]] = {}
        for item in next_equipment_catalog:
            remaining_metadata = _resolve_item_support_metadata(item, item_catalog)
            remaining_parsed = parse_item_spell_support(remaining_metadata.get("spell_support"))
            item_source_ids = {record.source_row_id for record in remaining_parsed.records
                               if record.source_row_id}
            item_source_ids.update(source_id for _, source_id, _, _ in
                                   remaining_parsed.source_declarations if source_id)
            if item_source_ids & removed_source_ids:
                # A shared source row belongs to identical approved item
                # definitions. A colliding source ID from another item cannot
                # inherit a removed copy's saved spell choice or formula.
                if (not isinstance(item.get("systems_ref"), dict)
                        or not item["systems_ref"]
                        or item.get("systems_ref") != removed_item.get("systems_ref")):
                    raise CharacterEditValidationError(
                        "Item spell source ownership needs manager repair before removal."
                    )
                remaining_source_ids.update(item_source_ids)
                for source_id in item_source_ids & removed_source_ids:
                    compatible_source_owners.setdefault(source_id, []).append(
                        str(item.get("id") or "").strip()
                    )
        spellcasting = dict(payload.get("spellcasting") or {})
        kept_spells: list[dict[str, Any]] = []
        for raw_spell in list(spellcasting.get("spells") or []):
            spell = dict(raw_spell or {})
            owners = spell.get("item_owner_ids")
            source_id = str(spell.get("spell_source_row_id") or "").strip()
            item_row = (spell.get("spell_grant_origin") == "item_effect"
                        or str(spell.get("spell_source_row_kind") or "").strip() == "item")
            if isinstance(owners, list) and retired_item_id in owners:
                remaining_owners = [owner for owner in owners if owner != retired_item_id]
                if any(owner not in compatible_source_owners.get(source_id, [])
                       for owner in remaining_owners):
                    raise CharacterEditValidationError(
                        "Item spell owner identity needs manager repair before removal."
                    )
                if remaining_owners:
                    spell["item_owner_ids"] = remaining_owners
                    kept_spells.append(spell)
                continue
            if item_row and source_id in removed_source_ids:
                # Promote an older generated row only when a surviving copy
                # has the same exact Systems source. Retaining its stable ID
                # lets current source authority verify it on this generation.
                surviving = compatible_source_owners.get(source_id, [])
                if surviving and all(surviving) and len(surviving) == len(set(surviving)):
                    spell["item_owner_ids"] = sorted(surviving)
                    kept_spells.append(spell)
                continue
            if item_row and not owners and not source_id:
                raise CharacterEditValidationError(
                    "Legacy item spell ownership needs manager repair before removal."
                )
            kept_spells.append(spell)
        spellcasting["spells"] = kept_spells
        spellcasting["source_rows"] = [
            row for row in list(spellcasting.get("source_rows") or [])
            if str(dict(row or {}).get("source_row_id") or "").strip()
            not in (removed_source_ids - remaining_source_ids)
        ]
        payload["spellcasting"] = spellcasting
        retired_source_ids = removed_source_ids - remaining_source_ids
        if retired_source_ids:
            source = dict(payload.get("source") or {})
            source["source_authorizations"] = [
                marker for marker in list(source.get("source_authorizations") or [])
                if not (
                    isinstance(marker, dict)
                    and str(marker.get("target_id") or "").startswith(
                        tuple(f"spell_metric:source:{source_id}:" for source_id in retired_source_ids)
                    )
                )
            ]
            payload["source"] = source

        kept_attacks: list[dict[str, Any]] = []
        for raw_attack in list(payload.get("attacks") or []):
            attack = dict(raw_attack or {})
            refs = attack.get("equipment_refs", attack.get("equipment_ref"))
            refs = list(refs) if isinstance(refs, (list, tuple)) else [refs] if refs else []
            if retired_item_id in refs:
                remaining_refs = [ref for ref in refs if ref != retired_item_id]
                if not remaining_refs:
                    continue
                attack["equipment_refs"] = remaining_refs
                attack.pop("equipment_ref", None)
            kept_attacks.append(attack)
        payload["attacks"] = kept_attacks

    definition = CharacterDefinition.from_dict(payload)
    source_type = str((current_definition.source or {}).get("source_type") or "").strip()
    if source_type and source_type != "native_character_builder":
        definition = converge_imported_definition(
            definition,
            existing_definition=current_definition,
            item_catalog=item_catalog,
            systems_service=systems_service,
            campaign_page_records=campaign_page_records,
        )
    else:
        definition = normalize_definition_to_native_model(
            definition,
            item_catalog=item_catalog,
            systems_service=systems_service,
            campaign_page_records=campaign_page_records,
        )
    if retired_item_id and retired_source_ids:
        # Imported convergence can restore saved spell overrides after the
        # editor has removed the exact retired item source. Its old item rows
        # must not become current raw definition data on this generation.
        cleaned = deepcopy(definition.to_dict())
        current_spells = dict(cleaned.get("spellcasting") or {})
        current_spells["spells"] = [
            spell for spell in list(current_spells.get("spells") or [])
            if not (isinstance(spell, dict)
                    and (spell.get("spell_grant_origin") == "item_effect"
                         or spell.get("spell_source_row_kind") == "item")
                    and str(spell.get("spell_source_row_id") or "").strip()
                    in retired_source_ids)
        ]
        current_spells["source_rows"] = [
            row for row in list(current_spells.get("source_rows") or [])
            if not (isinstance(row, dict) and row.get("source_row_kind") == "item"
                    and str(row.get("source_row_id") or "").strip()
                    in retired_source_ids)
        ]
        cleaned["spellcasting"] = current_spells
        definition = CharacterDefinition.from_dict(cleaned)
    import_metadata = build_managed_character_import_metadata(
        campaign_slug,
        current_definition.character_slug,
        current_import_metadata,
    )
    return definition, import_metadata, quantity_overrides


def apply_artificer_infusion_state_edit(
    campaign_slug: str,
    current_definition: CharacterDefinition,
    current_import_metadata: CharacterImportMetadata,
    *,
    current_state: dict[str, Any],
    item_catalog: dict[str, Any] | None = None,
    systems_service: Any | None = None,
    active_entries: list[dict[str, Any]] | None = None,
) -> tuple[CharacterDefinition, CharacterImportMetadata, dict[str, int], dict[str, dict[str, Any]]]:
    from .character_infusion_recipes import typed_mode
    if typed_mode(current_definition):
        raise CharacterEditValidationError(
            "Typed recipe knowledge does not authorize active assignments. Preserve the existing assignments until their supported reconciliation.")
    artificer_level = artificer_level_from_definition(current_definition)
    active_capacity = artificer_infusion_active_capacity(artificer_level)
    known_infusions = known_artificer_infusions(current_definition)
    known_by_key = {str(entry.get("infusion_key") or "").strip(): dict(entry) for entry in known_infusions}
    if not active_capacity and not has_artificer_infusion_feature(current_definition):
        raise CharacterEditValidationError("Artificer infusions are only available for Artificer sheets with Infuse Item.")
    if not known_by_key:
        raise CharacterEditValidationError("This Artificer sheet does not have modeled known infusions yet.")

    inventory_by_ref = {
        _inventory_item_ref(item): dict(item)
        for item in list((current_state or {}).get("inventory") or [])
        if _inventory_item_ref(item)
    }
    definition_items_by_ref = {
        str(item.get("id") or "").strip(): dict(item)
        for item in list(current_definition.equipment_catalog or [])
        if str(item.get("id") or "").strip()
    }

    next_active_rows: list[dict[str, Any]] = []
    seen_infusion_keys: set[str] = set()
    seen_target_refs: set[str] = set()
    for raw_entry in list(active_entries or []):
        if not isinstance(raw_entry, dict):
            continue
        infusion_key = str(raw_entry.get("infusion_key") or raw_entry.get("key") or "").strip()
        target_item_ref = str(raw_entry.get("target_item_ref") or raw_entry.get("item_ref") or "").strip()
        if not infusion_key or not target_item_ref:
            continue
        known_entry = known_by_key.get(infusion_key)
        if known_entry is None:
            raise CharacterEditValidationError("Choose a known Artificer infusion.")
        if infusion_key in seen_infusion_keys:
            raise CharacterEditValidationError("Each known infusion can only be active once.")
        if target_item_ref in seen_target_refs:
            raise CharacterEditValidationError("Each item can only hold one active infusion.")
        inventory_item = inventory_by_ref.get(target_item_ref)
        definition_item = definition_items_by_ref.get(target_item_ref)
        if inventory_item is None or definition_item is None:
            raise CharacterEditValidationError("Choose a valid inventory target for that infusion.")
        support_item = {**definition_item, **inventory_item}
        support = describe_equipment_state_support(support_item, item_catalog=item_catalog)
        if bool(support.get("is_magic_item")):
            raise CharacterEditValidationError("Artificer infusions can only target nonmagical items.")
        if infusion_key == ENHANCED_DEFENSE_INFUSION_KEY and not bool(support.get("is_armor")):
            raise CharacterEditValidationError("Enhanced Defense can only target nonmagical armor or a shield.")
        seen_infusion_keys.add(infusion_key)
        seen_target_refs.add(target_item_ref)
        next_active_rows.append(
            {
                "infusion_key": infusion_key,
                "target_item_ref": target_item_ref,
                "payload": active_infusion_payload(
                    known_entry.get("name"),
                    feature_id=known_entry.get("source_feature_id"),
                ),
            }
        )

    if len(next_active_rows) > active_capacity:
        raise CharacterEditValidationError(
            f"This Artificer can keep {active_capacity} infusion"
            f"{'' if active_capacity == 1 else 's'} active."
        )

    active_by_target: dict[str, list[dict[str, Any]]] = {}
    for row in next_active_rows:
        active_by_target.setdefault(str(row["target_item_ref"]), []).append(dict(row["payload"]))

    next_equipment_catalog: list[dict[str, Any]] = []
    inventory_state_overrides: dict[str, dict[str, Any]] = {}
    for item in list(current_definition.equipment_catalog or []):
        item_payload = dict(item or {})
        item_ref = str(item_payload.get("id") or "").strip()
        active_infusions = active_by_target.get(item_ref, [])
        if active_infusions:
            item_payload["active_infusions"] = active_infusions
            inventory_state_overrides[item_ref] = {"active_infusions": active_infusions}
        else:
            item_payload.pop("active_infusions", None)
            if item_ref in inventory_by_ref:
                inventory_state_overrides[item_ref] = {"active_infusions": []}
        next_equipment_catalog.append(item_payload)

    payload = deepcopy(current_definition.to_dict())
    payload["campaign_slug"] = campaign_slug
    payload["character_slug"] = current_definition.character_slug
    payload["equipment_catalog"] = next_equipment_catalog

    definition = CharacterDefinition.from_dict(payload)
    source_type = str((current_definition.source or {}).get("source_type") or "").strip()
    if source_type and source_type != "native_character_builder":
        definition = converge_imported_definition(
            definition,
            existing_definition=current_definition,
            item_catalog=item_catalog,
            systems_service=systems_service,
        )
    else:
        definition = normalize_definition_to_native_model(
            definition,
            item_catalog=item_catalog,
            systems_service=systems_service,
        )
    import_metadata = build_managed_character_import_metadata(
        campaign_slug,
        current_definition.character_slug,
        current_import_metadata,
    )
    return definition, import_metadata, {}, inventory_state_overrides


def load_native_edit_catalogs(
    campaign_slug: str,
    campaign,
    *,
    page_store,
    get_systems_service,
    list_enabled_entries,
    build_spell_catalog,
    build_item_catalog,
):
    pages = list_visible_character_page_records(
        page_store, campaign_slug, campaign, include_body=False, excluded_sections={"Sessions"},
    )
    spells = build_spell_catalog(list_enabled_entries(get_systems_service(), campaign_slug, "spell"))
    optional_features = {
        str(entry.slug or "").strip(): entry
        for entry in list_enabled_entries(get_systems_service(), campaign_slug, "optionalfeature")
        if str(entry.slug or "").strip()
    }
    return pages, optional_features, spells, build_item_catalog(campaign_slug)


def _native_edit_background_fields(definition, values, item_catalog, systems_service):
    background_fields: list[dict[str, Any]] = []
    background_message = ""
    if systems_service is not None:
        background = current_background_entry(definition, systems_service)
        saved_values = _background_instrument_saved_values(definition, background, item_catalog)
        for name, value in saved_values.items():
            values.setdefault(name, value)
        background_fields = [field for field in _build_background_choice_fields(background, values, item_catalog=item_catalog)
                             if str(field.get("name") or "").startswith("background_instrument_")]
        if dict(definition.profile or {}).get("background_choices") and not saved_values:
            background_message = "The saved background instrument source changed. Review the affected choice before saving."
    elif dict(definition.profile or {}).get("background_choices"):
        background_message = "Refresh the editor to load current background instrument sources."
    return background_fields, background_message


def _native_edit_choice_rows(
    definition, campaign_page_records, values, optionalfeature_catalog,
    spell_catalog, item_catalog, *, inventory_notes=None,
):
    manual_features = _manual_custom_features(definition)
    manual_items = _manual_equipment_entries(definition)
    resource_template_lookup = {
        str(template.get("id") or "").strip(): dict(template)
        for template in list(definition.resource_templates or [])
        if str(template.get("id") or "").strip()
    }
    feature_linked_page_refs = {
        _extract_page_ref_value(feature.get("page_ref"))
        for feature in list(manual_features or [])
        if _extract_page_ref_value(feature.get("page_ref"))
    }
    campaign_page_lookup = _build_campaign_page_lookup(
        campaign_page_records or [],
        field_kind="campaign_page_feature",
        include_page_refs=feature_linked_page_refs,
    )
    generated_optionalfeature_selections = _native_edit_optionalfeature_selection_lookup(definition)
    equipment_linked_page_refs = {
        _extract_page_ref_value(item.get("page_ref"))
        for item in list(manual_items or [])
        if _extract_page_ref_value(item.get("page_ref"))
    }
    current_level = _character_total_level(definition)

    feature_rows = []
    for index in _editor_row_indices(values, "custom_feature", minimum=max(len(manual_features) + 1, MIN_CUSTOM_FEATURE_ROWS)):
        existing = manual_features[index - 1] if index - 1 < len(manual_features) else {}
        tracker = resource_template_lookup.get(str(existing.get("tracker_ref") or "").strip(), {})
        page_ref = str(
            values.get(f"custom_feature_page_ref_{index}")
            or _extract_page_ref_value(existing.get("page_ref"))
            or ""
        ).strip()
        campaign_option = dict(
            _editable_campaign_option_for_page_ref(
                page_ref,
                campaign_page_lookup,
                default_kind="feature",
            )
            or {}
        )
        stored_selected_choices = dict(dict(existing.get("campaign_option") or {}).get("selected_choices") or {})
        if stored_selected_choices:
            campaign_option["selected_choices"] = stored_selected_choices
        feature_rows.append(
            {
                "index": index,
                "id": str(values.get(f"custom_feature_id_{index}") or existing.get("id") or "").strip(),
                "name": str(values.get(f"custom_feature_name_{index}") or existing.get("name") or "").strip(),
                "page_ref": page_ref,
                "activation_type": _normalize_activation_type(
                    values.get(f"custom_feature_activation_type_{index}")
                    or existing.get("activation_type")
                    or "passive"
                ),
                "description_markdown": str(
                    values.get(f"custom_feature_description_{index}")
                    or existing.get("description_markdown")
                    or ""
                ),
                "resource_max": str(
                    values.get(f"custom_feature_resource_max_{index}")
                    or tracker.get("max")
                    or ""
                ).strip(),
                "resource_reset_on": _normalize_resource_reset_on(
                    values.get(f"custom_feature_resource_reset_on_{index}")
                    or tracker.get("reset_on")
                    or "manual"
                ),
                "spell_manager": dict(existing.get("spell_manager") or {}),
                "campaign_option": campaign_option,
            }
        )

    equipment_rows = []
    for index in _editor_row_indices(values, "manual_item", minimum=max(len(manual_items) + 1, MIN_CUSTOM_EQUIPMENT_ROWS)):
        existing = manual_items[index - 1] if index - 1 < len(manual_items) else {}
        equipment_rows.append(
            {
                "index": index,
                "id": str(values.get(f"manual_item_id_{index}") or existing.get("id") or "").strip(),
                "name": str(values.get(f"manual_item_name_{index}") or existing.get("name") or "").strip(),
                "page_ref": str(
                    values.get(f"manual_item_page_ref_{index}")
                    or _extract_page_ref_value(existing.get("page_ref"))
                    or ""
                ).strip(),
                "quantity": str(
                    values[f"manual_item_quantity_{index}"]
                    if f"manual_item_quantity_{index}" in values
                    else existing.get("default_quantity", "")
                ).strip(),
                "weight": str(values.get(f"manual_item_weight_{index}") or existing.get("weight") or "").strip(),
                "notes": str(
                    values[f"manual_item_notes_{index}"]
                    if f"manual_item_notes_{index}" in values
                    else dict(inventory_notes or {}).get(str(existing.get("id") or ""), existing.get("notes") or "")
                ),
                "campaign_option": dict(_editable_campaign_option_for_page_ref(
                    str(
                        values.get(f"manual_item_page_ref_{index}")
                        or _extract_page_ref_value(existing.get("page_ref"))
                        or ""
                    ).strip(),
                    campaign_page_lookup,
                    default_kind="item",
                ) or {}),
            }
        )

    feature_rows = _attach_spell_fields_to_feature_rows(
        feature_rows=feature_rows,
        equipment_rows=equipment_rows,
        current_spellcasting=definition.spellcasting,
        spell_catalog=spell_catalog,
        values=values,
        current_level=current_level,
    )
    for row in feature_rows:
        existing_selection_map = generated_optionalfeature_selections.get(str(row.get("id") or "").strip(), {})
        feat_choice_fields = _build_editor_feat_choice_fields_for_row(
            row=row,
            values=values,
            item_catalog=item_catalog,
        )
        optionalfeature_fields = _build_editor_optionalfeature_fields_for_row(
            row=row,
            campaign_page_lookup=campaign_page_lookup,
            optionalfeature_catalog=optionalfeature_catalog,
            values=values,
            selected_choices=existing_selection_map,
        )
        row["choice_fields"] = (
            feat_choice_fields
            + optionalfeature_fields
            + list(row.get("spell_fields") or [])
        )
    return feature_rows, equipment_rows, feature_linked_page_refs, equipment_linked_page_refs


def build_native_character_edit_context(
    definition: CharacterDefinition,
    *,
    campaign_page_records: list[Any] | None = None,
    form_values: dict[str, str] | None = None,
    state_notes: dict[str, Any] | None = None,
    inventory_notes: dict[str, str] | None = None,
    optionalfeature_catalog: dict[str, SystemsEntryRecord] | None = None,
    spell_catalog: dict[str, Any] | None = None,
    item_catalog: dict[str, Any] | None = None,
    linked_feature_authoring_support: dict[str, Any] | None = None,
    systems_service: Any | None = None,
) -> dict[str, Any]:
    definition = normalize_definition_to_native_model(
        definition, item_catalog=item_catalog, spell_catalog=spell_catalog,
        campaign_page_records=campaign_page_records,
    )
    values = dict(form_values or {})
    state_note_values = dict(state_notes or {})
    linked_feature_authoring = dict(linked_feature_authoring_support or {})
    linked_feature_authoring_supported = bool(linked_feature_authoring.get("supported", True))
    optionalfeature_catalog = dict(optionalfeature_catalog or {})
    spell_catalog = dict(spell_catalog or {})
    item_catalog = dict(item_catalog or _build_item_catalog([]))
    background_fields, background_message = _native_edit_background_fields(
        definition, values, item_catalog, systems_service,
    )
    proficiency_lists = _display_proficiency_lists_for_editor(definition)
    recoverable_penalties = normalize_recoverable_penalties((definition.stats or {}).get("recoverable_penalties"))
    stat_adjustments = normalize_manual_stat_adjustments((definition.stats or {}).get("manual_adjustments"))

    proficiency_fields = [
        {
            "name": "languages_text",
            "label": "Languages",
            "help_text": "One entry per line. Save the full list you want on the sheet.",
            "value": str(
                values.get("languages_text")
                or _join_multiline_values(proficiency_lists.get("languages") or [])
            ),
        },
        {
            "name": "armor_proficiencies_text",
            "label": "Armor Proficiencies",
            "help_text": "One entry per line. Use this for campaign-granted proficiencies or revisions.",
            "value": str(
                values.get("armor_proficiencies_text")
                or _join_multiline_values(proficiency_lists.get("armor") or [])
            ),
        },
        {
            "name": "weapon_proficiencies_text",
            "label": "Weapon Proficiencies",
            "help_text": "One entry per line. Use this for campaign-granted proficiencies or revisions.",
            "value": str(
                values.get("weapon_proficiencies_text")
                or _join_multiline_values(proficiency_lists.get("weapons") or [])
            ),
        },
        {
            "name": "tool_proficiencies_text",
            "label": "Tool Proficiencies",
            "help_text": "One entry per line. Use this for campaign-granted proficiencies or revisions.",
            "value": str(
                values.get("tool_proficiencies_text")
                or _join_multiline_values(proficiency_lists.get("tools") or [])
            ),
        },
    ]
    reference_fields = [
        {
            "name": "physical_description_markdown",
            "label": "Physical Description",
            "help_text": "Markdown shown on the Personal page for durable appearance notes.",
            "value": str(
                values["physical_description_markdown"]
                if "physical_description_markdown" in values
                else state_note_values.get("physical_description_markdown") or ""
            ),
        },
        {
            "name": "background_markdown",
            "label": "Background",
            "help_text": "Markdown shown on the Personal page for durable background notes.",
            "value": str(
                values["background_markdown"]
                if "background_markdown" in values
                else state_note_values.get("background_markdown") or ""
            ),
        },
        {
            "name": "biography_markdown",
            "label": "Biography",
            "help_text": "Markdown shown on the Notes page for reference-level character history.",
            "value": str(values.get("biography_markdown") or (definition.profile or {}).get("biography_markdown") or ""),
        },
        {
            "name": "personality_markdown",
            "label": "Personality",
            "help_text": "Markdown shown on the Notes page for personality traits, ideals, bonds, flaws, or similar notes.",
            "value": str(values.get("personality_markdown") or (definition.profile or {}).get("personality_markdown") or ""),
        },
        {
            "name": "additional_notes_markdown",
            "label": "Additional Notes",
            "help_text": "Markdown shown on the Notes page for other persistent reference material.",
            "value": str(
                values.get("additional_notes_markdown")
                or (definition.reference_notes or {}).get("additional_notes_markdown")
                or ""
            ),
        },
        {
            "name": "allies_and_organizations_markdown",
            "label": "Allies and Organizations",
            "help_text": "Markdown shown on the Notes page for friendly factions, patrons, allies, or affiliations.",
            "value": str(
                values.get("allies_and_organizations_markdown")
                or (definition.reference_notes or {}).get("allies_and_organizations_markdown")
                or ""
            ),
        },
    ]
    stat_adjustment_fields = [
        {
            "name": f"stat_adjustment_{key}",
            "label": label,
            "help_text": help_text,
            "value": str(values.get(f"stat_adjustment_{key}") or stat_adjustments.get(key) or "").strip(),
        }
        for key, label, help_text in STAT_ADJUSTMENT_FIELDS
    ]
    recoverable_penalty_rows = []
    for index in _editor_row_indices(values, "recoverable_penalty", minimum=max(len(recoverable_penalties) + 1, MIN_RECOVERABLE_PENALTY_ROWS)):
        existing = recoverable_penalties[index - 1] if index - 1 < len(recoverable_penalties) else {}
        recoverable_penalty_rows.append(
            {
                "index": index,
                "id": str(values.get(f"recoverable_penalty_id_{index}") or existing.get("id") or "").strip(),
                "source": str(values.get(f"recoverable_penalty_source_{index}") or existing.get("source") or "").strip(),
                "target": str(
                    values.get(f"recoverable_penalty_target_{index}")
                    or _recoverable_penalty_target_value(existing)
                    or ""
                ).strip(),
                "amount": str(
                    values.get(f"recoverable_penalty_amount_{index}")
                    or existing.get("amount")
                    or ""
                ).strip(),
                "notes": str(values.get(f"recoverable_penalty_notes_{index}") or existing.get("notes") or ""),
            }
        )

    feature_rows, equipment_rows, feature_refs, equipment_refs = _native_edit_choice_rows(
        definition, campaign_page_records, values, optionalfeature_catalog, spell_catalog,
        item_catalog, inventory_notes=inventory_notes,
    )
    campaign_page_options = _build_campaign_page_options(
        campaign_page_records or [], field_kind="campaign_page_feature", include_page_refs=feature_refs,
    )
    equipment_page_options = _build_campaign_page_options(
        campaign_page_records or [], field_kind="campaign_page_item", include_page_refs=equipment_refs,
    )

    return {
        "values": values,
        "proficiency_fields": proficiency_fields,
        "background_choice_fields": background_fields,
        "background_choice_message": background_message,
        "reference_fields": reference_fields,
        "stat_adjustment_fields": stat_adjustment_fields,
        "recoverable_penalty_rows": recoverable_penalty_rows,
        "ability_recovery_rows": recovery_rows(definition, values),
        "feature_rows": feature_rows,
        "equipment_rows": equipment_rows,
        "activation_options": [
            {"value": value, "label": label}
            for value, label in FEATURE_ACTIVATION_OPTIONS
        ],
        "resource_reset_options": [
            {"value": value, "label": label}
            for value, label in FEATURE_RESOURCE_RESET_OPTIONS
        ],
        "recoverable_penalty_target_options": [
            {"value": value, "label": label}
            for value, label in RECOVERABLE_PENALTY_TARGET_OPTIONS
        ],
        "campaign_page_options": campaign_page_options,
        "equipment_page_options": equipment_page_options,
        "linked_feature_authoring_supported": linked_feature_authoring_supported,
        "linked_feature_authoring_message": str(linked_feature_authoring.get("message") or "").strip(),
        "existing_managed_equipment": [
            {
                "name": str(item.get("name") or "Item"),
                "quantity": int(item.get("default_quantity") or 0),
                "weight": str(item.get("weight") or "").strip(),
            }
            for item in list(definition.equipment_catalog or [])
            if str(item.get("source_kind") or "") != CUSTOM_EQUIPMENT_SOURCE_KIND
        ],
    }


def build_native_character_retraining_context(
    definition: CharacterDefinition,
    *,
    campaign_page_records: list[Any] | None = None,
    form_values: dict[str, str] | None = None,
    optionalfeature_catalog: dict[str, SystemsEntryRecord] | None = None,
    spell_catalog: dict[str, Any] | None = None,
    item_catalog: dict[str, Any] | None = None,
    systems_service: Any | None = None,
) -> dict[str, Any]:
    # Retraining projects the saved feature controls and their linked spell
    # choices. The full replacement editor is only needed to apply a change.
    normalized = normalize_definition_to_native_model(
        definition, item_catalog=item_catalog, spell_catalog=spell_catalog,
        campaign_page_records=campaign_page_records,
    )
    values = dict(form_values or {})
    optionalfeature_catalog = dict(optionalfeature_catalog or {})
    spell_catalog = dict(spell_catalog or {})
    item_catalog = dict(item_catalog or _build_item_catalog([]))
    _native_edit_background_fields(normalized, values, item_catalog, systems_service)
    feature_rows, _, _, _ = _native_edit_choice_rows(
        normalized, campaign_page_records, values, optionalfeature_catalog, spell_catalog, item_catalog,
    )
    retraining_rows = _native_character_retraining_rows_from_edit_context({"feature_rows": feature_rows})
    from .character_retraining import restore_ritual_selections

    restore_ritual_selections(definition, retraining_rows, form_values or {})
    return {
        "values": values,
        "feature_rows": retraining_rows,
        "state_revision": None,
        "supported_scope": [
            "Linked custom features with persisted structured choices such as optional-feature swaps, granted spell selectors, explicit spell-support replacements, and supported feature spell-manager source choices.",
            "The route reuses the existing native edit derivation pass, so spells, attacks, resources, and other downstream sheet math are rebuilt through the normal shared path instead of a retraining-only side engine.",
            "Generic rebuilds, full respec, and freeform history rewrites remain out of scope for this first retraining slice.",
        ],
    }


def apply_native_character_retraining(
    campaign_slug: str,
    current_definition: CharacterDefinition,
    current_import_metadata: CharacterImportMetadata,
    *,
    campaign_page_records: list[Any] | None = None,
    form_values: dict[str, str] | None = None,
    optionalfeature_catalog: dict[str, SystemsEntryRecord] | None = None,
    spell_catalog: dict[str, Any] | None = None,
    item_catalog: dict[str, Any] | None = None,
    systems_service: Any | None = None,
    state: dict[str, Any] | None = None,
    state_revision: int | None = None,
    verified_manual_actions: tuple[Any, ...] = (),
    verified_numeric_actions: tuple[Any, ...] = (),
) -> tuple[CharacterDefinition, CharacterImportMetadata, dict[str, int]]:
    values = dict(form_values or {})
    base_edit_context = build_native_character_edit_context(
        current_definition,
        campaign_page_records=campaign_page_records,
        optionalfeature_catalog=optionalfeature_catalog,
        spell_catalog=spell_catalog,
        item_catalog=item_catalog,
        systems_service=systems_service,
    )
    retraining_field_names = {
        str(field["name"]).strip()
        for row in _native_character_retraining_rows_from_edit_context(base_edit_context)
        for field in row["choice_fields"]
    }
    if not retraining_field_names:
        raise CharacterEditValidationError(
            "This character does not currently have any supported structured retraining options."
        )

    merged_values = _native_character_edit_form_values_from_context(base_edit_context)
    for field_name in retraining_field_names:
        if field_name not in values:
            continue
        merged_values[field_name] = str(values.get(field_name) or "").strip()

    definition, import_metadata, inventory_quantity_overrides = apply_native_character_edits(
        campaign_slug,
        current_definition,
        current_import_metadata,
        campaign_page_records=campaign_page_records,
        form_values=merged_values,
        optionalfeature_catalog=optionalfeature_catalog,
        spell_catalog=spell_catalog,
        item_catalog=item_catalog,
        systems_service=systems_service,
        state=state,
        state_revision=state_revision,
        verified_manual_actions=verified_manual_actions,
        verified_numeric_actions=verified_numeric_actions,
    )
    if definition.to_dict() != current_definition.to_dict():
        payload = deepcopy(definition.to_dict())
        payload["source"] = _with_native_progression_event(
            payload.get("source"),
            kind="retrain",
            target_level=_character_total_level(definition),
            previous_level=_character_total_level(current_definition),
            action="retrain",
        )
        definition = CharacterDefinition.from_dict(payload)

    return definition, import_metadata, inventory_quantity_overrides


def _native_character_retraining_rows_from_edit_context(
    edit_context: dict[str, Any],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for row in list(edit_context.get("feature_rows") or []):
        feature_id = str(row.get("id") or "").strip()
        choice_fields = [
            dict(field)
            for field in list(row.get("choice_fields") or [])
            if str(field.get("name") or "").strip()
        ]
        if not feature_id or not choice_fields:
            continue
        campaign_option = dict(row.get("campaign_option") or {})
        rows.append(
            {
                "index": int(row.get("index") or 0),
                "id": feature_id,
                "name": str(
                    row.get("name")
                    or campaign_option.get("name")
                    or "Linked Feature"
                ).strip()
                or "Linked Feature",
                "page_ref": str(row.get("page_ref") or "").strip(),
                "activation_type": str(row.get("activation_type") or "").strip(),
                "summary": str(
                    campaign_option.get("description_markdown")
                    or row.get("description_markdown")
                    or ""
                ).strip(),
                "choice_fields": choice_fields,
            }
        )
    return rows


def _native_character_edit_form_values_from_context(edit_context: dict[str, Any]) -> dict[str, str]:
    values: dict[str, str] = {}
    for field_group in ("proficiency_fields", "reference_fields", "stat_adjustment_fields"):
        for field in list(edit_context.get(field_group) or []):
            field_name = str(field.get("name") or "").strip()
            if not field_name:
                continue
            values[field_name] = str(field.get("value") or "")
    for field in list(edit_context.get("background_choice_fields") or []):
        values[str(field["name"])] = str(field.get("selected") or "")

    for row in list(edit_context.get("recoverable_penalty_rows") or []):
        row_index = int(row.get("index") or 0)
        if row_index <= 0:
            continue
        values[f"recoverable_penalty_id_{row_index}"] = str(row.get("id") or "").strip()
        values[f"recoverable_penalty_source_{row_index}"] = str(row.get("source") or "").strip()
        values[f"recoverable_penalty_target_{row_index}"] = str(row.get("target") or "").strip()
        values[f"recoverable_penalty_amount_{row_index}"] = str(row.get("amount") or "").strip()
        values[f"recoverable_penalty_notes_{row_index}"] = str(row.get("notes") or "")

    for row in list(edit_context.get("feature_rows") or []):
        row_index = int(row.get("index") or 0)
        if row_index <= 0:
            continue
        values[f"custom_feature_id_{row_index}"] = str(row.get("id") or "").strip()
        values[f"custom_feature_name_{row_index}"] = str(row.get("name") or "").strip()
        values[f"custom_feature_page_ref_{row_index}"] = str(row.get("page_ref") or "").strip()
        values[f"custom_feature_activation_type_{row_index}"] = str(row.get("activation_type") or "").strip()
        values[f"custom_feature_description_{row_index}"] = str(row.get("description_markdown") or "")
        values[f"custom_feature_resource_max_{row_index}"] = str(row.get("resource_max") or "").strip()
        values[f"custom_feature_resource_reset_on_{row_index}"] = str(row.get("resource_reset_on") or "").strip()
        for field in list(row.get("choice_fields") or []):
            field_name = str(field.get("name") or "").strip()
            if not field_name:
                continue
            values[field_name] = str(field.get("selected") or "").strip()

    for row in list(edit_context.get("equipment_rows") or []):
        row_index = int(row.get("index") or 0)
        if row_index <= 0:
            continue
        values[f"manual_item_id_{row_index}"] = str(row.get("id") or "").strip()
        values[f"manual_item_name_{row_index}"] = str(row.get("name") or "").strip()
        values[f"manual_item_page_ref_{row_index}"] = str(row.get("page_ref") or "").strip()
        values[f"manual_item_quantity_{row_index}"] = str(row.get("quantity") or "").strip()
        values[f"manual_item_weight_{row_index}"] = str(row.get("weight") or "").strip()
        values[f"manual_item_notes_{row_index}"] = str(row.get("notes") or "")

    return values


def native_character_edit_recovery_fields(
    edit_context: dict[str, Any], submitted: dict[str, str],
) -> tuple[tuple[str, ...], bool]:
    """Select submitted visible controls from the ordinary editor form model."""
    if not edit_context.get("linked_feature_authoring_supported"):
        edit_context = {**edit_context, "feature_rows": ()}
    visible = set(_native_character_edit_form_values_from_context(edit_context))
    visible.update(f"recover_ability_{key}" for key in ABILITY_LABELS)
    drafts = []
    incomplete = False
    for name in submitted:
        if name in {"_csrf_token", "expected_revision", "expected_generation"} or re.fullmatch(
            r"(?:recoverable_penalty|custom_feature|manual_item)_id_[1-9][0-9]*", name,
        ):
            continue
        if name in visible:
            drafts.append(name)
        else:
            incomplete = True
    # Preserve useful text and selections before empty form controls exhaust the limit.
    drafts.sort(key=lambda name: not submitted[name].strip())
    return tuple(drafts), incomplete


def native_character_edit_comparison(
    saved_context: dict[str, Any], draft_context: dict[str, Any], submitted: dict[str, str],
) -> tuple[list[dict[str, Any]], bool]:
    """Compare visible draft controls against the latest form without rebasing them."""
    draft_names, incomplete = native_character_edit_recovery_fields(draft_context, submitted)
    saved_values = _native_character_edit_form_values_from_context(saved_context)
    saved_values.update({row["name"]: row["value"] for row in saved_context["ability_recovery_rows"]})
    labels = {
        field["name"]: field["label"]
        for group in ("proficiency_fields", "reference_fields", "stat_adjustment_fields", "background_choice_fields")
        for field in draft_context[group]
    }
    labels.update({f"recover_ability_{key}": f"Original {label} score" for key, label in ABILITY_LABELS.items()})
    linked_choices = {
        field["name"]: field["label"]
        for row in draft_context["feature_rows"]
        for field in row.get("choice_fields", ())
    }
    row_groups = {
        "recoverable_penalty": "recoverable_penalty_rows",
        "custom_feature": "feature_rows",
        "manual_item": "equipment_rows",
    }
    saved_row_indices = {
        prefix: {row["id"]: row["index"] for row in reversed(saved_context[group])}
        for prefix, group in row_groups.items()
    }
    if not saved_context.get("linked_feature_authoring_supported"):
        saved_row_indices["custom_feature"] = {}
    row_field = re.compile(r"(recoverable_penalty|custom_feature|manual_item)_[a-z_]+_([1-9][0-9]*)(?:_.*)?")
    comparisons = []
    for name in draft_names:
        draft = submitted[name]
        # Neither a row ID nor a choice's position proves that the old and
        # current linked page offered the same option. Keep the choice separate.
        if name in linked_choices:
            comparisons.append({"label": linked_choices[name], "saved": None, "draft": draft, "linked_choice": True})
            continue
        saved = saved_values.get(name)
        match = row_field.fullmatch(name)
        if match:
            prefix, index = match.groups()
            draft_id = submitted.get(f"{prefix}_id_{index}", "").strip()
            saved_index = saved_row_indices[prefix].get(draft_id)
            saved = None
            if saved_index is not None:
                start, end = match.span(2)
                saved_name = f"{name[:start]}{saved_index}{name[end:]}"
                saved = saved_values.get(saved_name)
        if draft.replace("\r\n", "\n") != (saved or "").replace("\r\n", "\n"):
            comparisons.append({
                "label": labels.get(name, name.replace("_", " ").capitalize()),
                "saved": saved,
                "draft": draft,
            })
    return comparisons, incomplete


def require_replacement_editor_values(
    context: dict[str, Any], submitted: dict[str, str],
) -> None:
    """Require explicit intent for the current populated controls."""
    retained = dict(context)
    for group in ("recoverable_penalty_rows", "equipment_rows", "feature_rows"):
        retained[group] = [row for row in context.get(group, ()) if row.get("id")]
    if not context.get("linked_feature_authoring_supported", True):
        retained["feature_rows"] = []
    current = _native_character_edit_form_values_from_context(retained)
    if any(value and field not in submitted for field, value in current.items()):
        raise CharacterEditValidationError(
            "Include the current populated Advanced Editor fields. Send an empty string to clear a field."
        )


def _is_inert_native_page_feature_addition(
    previous: CharacterDefinition, candidate: CharacterDefinition,
    campaign_page_lookup: dict[str, dict[str, Any]],
) -> bool:
    """Recognize only an additive current page reminder, not new numeric input."""
    if (previous.system != "DND-5E"
            or previous.source.get("source_type") != "native_character_builder"
            or any(getattr(previous, field) != getattr(candidate, field) for field in
                   ("profile", "stats", "skills", "proficiencies", "equipment_catalog", "resource_templates", "source"))):
        return False
    prior = {row.get("id"): row for row in previous.features}
    current = {row.get("id"): row for row in candidate.features}
    if (len(prior) != len(previous.features) or len(current) != len(candidate.features)
            or not all(key and current.get(key) == row for key, row in prior.items())):
        return False
    added = [row for key, row in current.items() if key not in prior]
    if not added:
        return False
    descriptive = {"kind", "title", "display_name", "feature_name", "page_ref", "summary",
                   "description_markdown", "activation_type", "proficiencies", "spells", "stat_adjustments"}
    for row in added:
        page_ref = row.get("page_ref")
        option = _editable_campaign_option_for_page_ref(page_ref, campaign_page_lookup, default_kind="feature")
        if (row.get("category") != CUSTOM_FEATURE_CATEGORY or not option
                or option.get("kind") != "feature" or set(option) - descriptive
                or row.get("campaign_option") != option
                or option.get("spells") or option.get("stat_adjustments")):
            return False
        grants = option.get("proficiencies") or {}
        if (not isinstance(grants, dict) or set(grants) - {"armor", "weapons", "tools", "languages", "skills"}
                or any(grants.values())):
            return False
    return True


def _retire_changed_native_manager_claims(
    previous: CharacterDefinition, candidate: CharacterDefinition, state: dict[str, Any],
) -> CharacterDefinition:
    """Withdraw stale copied claims; an ordinary edit never renews their proof."""
    if (previous.system != "DND-5E" or candidate.system != "DND-5E"
            or previous.source.get("source_type") != "native_character_builder"
            or candidate.source.get("source_type") != "native_character_builder"):
        return candidate
    from .character_source_authority import numeric_target_owner_digest, numeric_target_values

    prior = previous.source.get("source_authorizations", [])
    current = candidate.source.get("source_authorizations", [])
    if not isinstance(prior, list) or not isinstance(current, list):
        raise CharacterEditValidationError("Numeric source claims are malformed. Use Source Repair before editing this Character.")
    old_values = numeric_target_values(previous, state)
    new_values = numeric_target_values(candidate, state)
    retained = []
    for marker in current:
        if (isinstance(marker, dict) and marker.get("provenance") == "manager"
                and prior.count(marker) == 1):
            key = (marker.get("target_kind"), marker.get("target_id"), marker.get("metric"))
            if all(isinstance(value, str) and value for value in key):
                def matches(row: Any) -> bool:
                    return isinstance(row, dict) and (
                        row.get("target_kind"), row.get("target_id"), row.get("metric")) == key

                if sum(map(matches, prior)) != 1 or sum(map(matches, current)) != 1:
                    raise CharacterEditValidationError("Numeric source claims conflict. Use Source Repair before editing this Character.")
                old_owner = numeric_target_owner_digest(previous, state, *key)
                new_owner = numeric_target_owner_digest(candidate, state, *key)
                if (key not in old_values or key not in new_values or old_values[key] != new_values[key]
                        or old_owner is None or new_owner is None or old_owner != new_owner):
                    continue
        retained.append(deepcopy(marker))
    if retained == current:
        return candidate
    payload = deepcopy(candidate.to_dict())
    payload["source"]["source_authorizations"] = retained
    return CharacterDefinition.from_dict(payload)


def apply_native_character_edits(
    campaign_slug: str,
    current_definition: CharacterDefinition,
    current_import_metadata: CharacterImportMetadata,
    *,
    campaign_page_records: list[Any] | None = None,
    form_values: dict[str, str] | None = None,
    optionalfeature_catalog: dict[str, SystemsEntryRecord] | None = None,
    spell_catalog: dict[str, Any] | None = None,
    item_catalog: dict[str, Any] | None = None,
    systems_service: Any | None = None,
    linked_feature_authoring_support: dict[str, Any] | None = None,
    state: dict[str, Any] | None = None,
    state_revision: int | None = None,
    verified_manual_actions: tuple[Any, ...] = (),
    verified_numeric_actions: tuple[Any, ...] = (),
    inventory_note_overrides: dict[str, dict[str, str]] | None = None,
) -> tuple[CharacterDefinition, CharacterImportMetadata, dict[str, int]]:
    values = dict(form_values or {})
    # Seed legacy provenance before removing any penalty or feature metadata.
    raw_current_definition = current_definition
    if inventory_note_overrides is not None:
        from .character_service import prepare_inventory_note_overrides

        if state is None or any(set(row) != {"notes"} for row in inventory_note_overrides.values()):
            raise CharacterEditValidationError("Current inventory note intent is unavailable.")
        inventory_note_overrides = prepare_inventory_note_overrides(
            raw_current_definition, state,
            {item_id: row["notes"] for item_id, row in inventory_note_overrides.items()},
        )
    current_definition = normalize_definition_to_native_model(
        current_definition, item_catalog=item_catalog, spell_catalog=spell_catalog,
        systems_service=systems_service, campaign_page_records=campaign_page_records,
    )
    if isinstance(raw_current_definition.source.get("native_reconstruction_choices"), dict):
        from .character_reconstruction import retain_reconstruction_content
        current_definition = retain_reconstruction_content(raw_current_definition, current_definition)
    current_definition = recover_inputs(current_definition, values)
    require_resolved_ability_inputs(current_definition)
    from .committed_publication import active
    activated = active()
    current_authority = None
    if activated and state is not None and state_revision is not None and systems_service is not None:
        current_authority = build_reconciled_source_authority(
            definition=raw_current_definition, state=state,
            state_revision=state_revision, systems_service=systems_service,
            campaign_page_records=campaign_page_records,
            verified_manual_actions=verified_manual_actions,
            verified_numeric_actions=verified_numeric_actions,
        ).bind_current_numbers(
            raw_current_definition, state, systems_service=systems_service,
            campaign_page_records=campaign_page_records, item_catalog=item_catalog,
        )
    # Existing copied option payloads cannot be used to invert saved totals.
    # Only current source-approved options may contribute to editor arithmetic.
    current_effective_definition = (
        current_authority.effective_definition(current_definition)
        if current_authority is not None else current_definition
    )

    linked_feature_authoring = dict(linked_feature_authoring_support or {})
    linked_feature_authoring_supported = bool(linked_feature_authoring.get("supported", True))
    optionalfeature_catalog = dict(optionalfeature_catalog or {})
    item_catalog = dict(item_catalog or _build_item_catalog([]))
    if not linked_feature_authoring_supported:
        preserved_edit_context = build_native_character_edit_context(
            current_definition,
            campaign_page_records=campaign_page_records,
            optionalfeature_catalog=optionalfeature_catalog,
            spell_catalog=spell_catalog,
            item_catalog=item_catalog,
            systems_service=systems_service,
        )
        preserved_values = _native_character_edit_form_values_from_context(preserved_edit_context)
        custom_feature_field_names = {
            field_name
            for field_name in preserved_values
            if field_name.startswith("custom_feature_")
        }
        for field_name in values:
            if not field_name.startswith("custom_feature_"):
                continue
            if str(values.get(field_name) or "").strip() != str(preserved_values.get(field_name) or "").strip():
                raise CharacterEditValidationError(
                    str(
                        linked_feature_authoring.get("message")
                        or IMPORTED_CHARACTER_LINKED_FEATURE_AUTHORING_REPAIR_MESSAGE
                    )
                )
        for field_name in custom_feature_field_names:
            values[field_name] = str(preserved_values.get(field_name) or "")
    feature_linked_page_refs = {
        _extract_page_ref_value(feature.get("page_ref"))
        for feature in _manual_custom_features(current_definition)
        if _extract_page_ref_value(feature.get("page_ref"))
    }
    campaign_page_lookup = _build_campaign_page_lookup(
        campaign_page_records or [],
        field_kind="campaign_page_feature",
        include_page_refs=feature_linked_page_refs,
    )
    equipment_linked_page_refs = {
        _extract_page_ref_value(item.get("page_ref"))
        for item in _manual_equipment_entries(current_definition)
        if _extract_page_ref_value(item.get("page_ref"))
    }
    equipment_campaign_page_lookup = _build_campaign_page_lookup(
        campaign_page_records or [],
        field_kind="campaign_page_item",
        include_page_refs=equipment_linked_page_refs,
    )
    manual_feature_lookup = {
        str(feature.get("id") or "").strip(): dict(feature)
        for feature in _manual_custom_features(current_definition)
        if str(feature.get("id") or "").strip()
    }
    existing_manual_tracker_ids = {
        _manual_feature_tracker_id(str(feature.get("id") or "").strip())
        for feature in _manual_custom_features(current_definition)
        if str(feature.get("id") or "").strip()
    }
    resource_template_lookup = {
        str(template.get("id") or "").strip(): dict(template)
        for template in list(current_definition.resource_templates or [])
        if str(template.get("id") or "").strip()
    }
    manual_item_lookup = {
        str(item.get("id") or "").strip(): dict(item)
        for item in _manual_equipment_entries(current_definition)
        if str(item.get("id") or "").strip()
    }
    raw_manual_item_lookup = {
        str(item.get("id") or "").strip(): item
        for item in _manual_equipment_entries(raw_current_definition)
    }
    existing_campaign_option_payloads = _campaign_option_payloads_from_entries(
        _manual_custom_features(current_effective_definition),
        _manual_equipment_entries(current_effective_definition),
    )
    spell_catalog = dict(spell_catalog or {})
    current_level = _character_total_level(current_definition)
    stripped_definition = _strip_definition_campaign_feat_effects(
        current_effective_definition,
        selected_class=None,
    )

    manual_proficiencies = {
        "languages": _parse_multiline_values(values.get("languages_text", "")),
        "armor": _parse_multiline_values(values.get("armor_proficiencies_text", "")),
        "weapons": _parse_multiline_values(values.get("weapon_proficiencies_text", "")),
        "tools": _parse_multiline_values(values.get("tool_proficiencies_text", "")),
    }
    reference_notes = dict(current_definition.reference_notes or {})
    reference_notes["additional_notes_markdown"] = str(values.get("additional_notes_markdown") or "")
    reference_notes["allies_and_organizations_markdown"] = str(values.get("allies_and_organizations_markdown") or "")
    profile = dict(current_definition.profile or {})
    profile["biography_markdown"] = str(values.get("biography_markdown") or "")
    profile["personality_markdown"] = str(values.get("personality_markdown") or "")
    if systems_service is not None:
        background = current_background_entry(current_definition, systems_service)
        if background is None and profile.get("background_choices"):
            raise CharacterEditValidationError("The background instrument owner is unavailable or changed. Repair its source before saving.")
        saved_choices = _background_instrument_saved_values(current_definition, background, item_catalog)
        instrument_values = {**saved_choices, **{key: str(value) for key, value in values.items()
                                                if str(key).startswith("background_instrument_")}}
        try:
            choice, instrument_names = _background_instrument_payload(background, instrument_values, item_catalog, strict=True)
        except CharacterBuildError as exc:
            raise CharacterEditValidationError(str(exc)) from exc
        prior_choice = dict(current_definition.profile or {}).get("background_choices")
        old_names: set[str] = set()
        if (isinstance(prior_choice, dict) and prior_choice.get("owner") == dict(current_definition.profile or {}).get("background_ref")
                and isinstance(prior_choice.get("instrument"), dict)):
            refs = prior_choice["instrument"].get("entries")
            if isinstance(refs, list) and len(refs) <= 8:
                old_names = {normalize_lookup(str(ref.get("title") or "")) for ref in refs if isinstance(ref, dict)}
        manual_proficiencies["tools"] = [name for name in manual_proficiencies["tools"] if normalize_lookup(name) not in old_names]
        manual_proficiencies["tools"] += instrument_names
        if choice is not None:
            profile["background_choices"] = choice
        else:
            profile.pop("background_choices", None)
    elif any(str(key).startswith("background_instrument_") for key in values) or profile.get("background_choices"):
        raise CharacterEditValidationError("Refresh the Character before changing background instrument choices.")
    base_stats, _ = strip_manual_stat_adjustments(dict(stripped_definition.stats or {}))
    base_stats, existing_recoverable_penalties = strip_recoverable_stat_penalties(base_stats)
    existing_campaign_stat_adjustments = collect_campaign_option_stat_adjustments(existing_campaign_option_payloads)
    if existing_campaign_stat_adjustments:
        base_stats = apply_stat_adjustments(
            base_stats,
            {key: -int(value) for key, value in existing_campaign_stat_adjustments.items()},
        )
    stat_adjustments = _parse_stat_adjustments(values)
    recoverable_penalties = _parse_recoverable_penalties(values, existing_penalties=existing_recoverable_penalties)

    used_feature_ids = set(manual_feature_lookup.keys())
    manual_features: list[dict[str, Any]] = []
    manual_resource_templates: list[dict[str, Any]] = []
    generated_optionalfeature_features: list[dict[str, Any]] = []
    selected_additional_spell_entries: list[dict[str, Any]] = []
    selected_spell_support_entries: list[dict[str, Any]] = []
    selected_spell_manager_entries: list[dict[str, Any]] = []
    seen_feature_names: set[str] = set()
    feat_selected_choices: dict[str, list[str]] = {}
    for index in _editor_row_indices(values, "custom_feature"):
        raw_id = str(values.get(f"custom_feature_id_{index}") or "").strip()
        page_ref = _normalize_selected_campaign_page_ref(
            values.get(f"custom_feature_page_ref_{index}") or "",
            campaign_page_lookup,
        )
        campaign_option = _editable_campaign_option_for_page_ref(
            page_ref,
            campaign_page_lookup,
            default_kind="feature",
        )
        name = str(
            values.get(f"custom_feature_name_{index}")
            or (campaign_option or {}).get("feature_name")
            or (campaign_page_lookup.get(page_ref) or {}).get("title")
            or ""
        ).strip()
        description_markdown = str(
            values.get(f"custom_feature_description_{index}")
            or (campaign_option or {}).get("description_markdown")
            or ""
        )
        activation_type = _normalize_activation_type(
            values.get(f"custom_feature_activation_type_{index}")
            or (campaign_option or {}).get("activation_type")
            or "passive"
        )
        resource_max = _parse_optional_nonnegative_integer(
            values.get(f"custom_feature_resource_max_{index}")
            or ((campaign_option or {}).get("resource") or {}).get("max")
            or "",
            field_label=f"resource max for '{name or f'custom feature {index}'}'",
        )
        has_content = bool(name or page_ref or description_markdown.strip() or resource_max)
        if not has_content:
            continue
        if not name:
            raise CharacterEditValidationError("Each custom feature needs a name.")
        if activation_type not in VALID_FEATURE_ACTIVATION_TYPES:
            raise CharacterEditValidationError("Choose a valid activation type for each custom feature.")
        normalized_name = slugify(name)
        if normalized_name in seen_feature_names:
            raise CharacterEditValidationError(f"Custom feature '{name}' is listed more than once.")
        seen_feature_names.add(normalized_name)

        existing = deepcopy(manual_feature_lookup.get(raw_id) or {})
        existing.pop("campaign_option", None)
        existing.pop("systems_ref", None)
        existing.pop("page_ref", None)
        feature_id = raw_id or _build_unique_manual_id("custom-feature", name, used_feature_ids)
        used_feature_ids.add(feature_id)
        existing.update(
            {
                "id": feature_id,
                "name": name,
                "category": CUSTOM_FEATURE_CATEGORY,
                "source": str(existing.get("source") or "Campaign").strip() or "Campaign",
                "description_markdown": description_markdown.strip(),
                "activation_type": activation_type,
                "tracker_ref": None,
                "campaign_option": dict(campaign_option or {}) or None,
            }
        )
        feat_choice_fields = _build_editor_feat_choice_fields_for_row(
            row=existing,
            values=values,
            item_catalog=item_catalog,
        )
        if feat_choice_fields:
            _unused_fixed_proficiencies, selected_feat_choices = _resolve_builder_choices(
                [{"fields": feat_choice_fields}],
                values,
            )
            serialized_feat_choices = _serialize_editor_feat_selected_choices(
                selection=_editor_feat_choice_selection(existing),
                selected_choices=selected_feat_choices,
            )
            if dict(existing.get("campaign_option") or {}) is not None:
                campaign_option_payload = dict(existing.get("campaign_option") or {})
                if serialized_feat_choices:
                    campaign_option_payload["selected_choices"] = serialized_feat_choices
                else:
                    campaign_option_payload.pop("selected_choices", None)
                existing["campaign_option"] = campaign_option_payload or None
            feat_selected_choices.update(selected_feat_choices)
        resource_reset_on = _normalize_resource_reset_on(
            values.get(f"custom_feature_resource_reset_on_{index}")
            or ((campaign_option or {}).get("resource") or {}).get("reset_on")
            or "manual"
        )
        if page_ref:
            existing["page_ref"] = page_ref
        if dict(campaign_option or {}).get("additional_spells"):
            selected_additional_spell_entries.append(
                {
                    "field_prefix": _editor_additional_spell_field_prefix(index),
                    "campaign_option": dict(campaign_option or {}),
                    "source_ref": str(page_ref or (campaign_option or {}).get("title") or name).strip(),
                }
            )
        if dict(campaign_option or {}).get("spell_support"):
            selected_spell_support_entries.append(
                {
                    "field_prefix": f"custom_feature_spell_support_{index}",
                    "campaign_option": dict(campaign_option or {}),
                    "source_ref": str(page_ref or (campaign_option or {}).get("title") or name).strip(),
                }
            )
        if dict(campaign_option or {}).get("spell_manager"):
            selected_spell_manager_entries.append(
                {
                    "field_prefix": _editor_spell_manager_field_prefix(index),
                    "campaign_option": dict(campaign_option or {}),
                    "page_ref": page_ref,
                    "feature_name": name,
                    "source_ref": str(page_ref or (campaign_option or {}).get("title") or name).strip(),
                }
            )
            spell_manager_feature_entry = _apply_campaign_feature_spell_manager_payloads(
                [
                    {
                        "campaign_option": dict(campaign_option or {}),
                        "page_ref": page_ref,
                        "name": name,
                        "label": name,
                    }
                ],
                values=values,
                field_prefix_base=_editor_spell_manager_field_prefix(index),
            )
            spell_manager_payload = dict((spell_manager_feature_entry[0] if spell_manager_feature_entry else {}).get("spell_manager") or {})
            if spell_manager_payload:
                existing["spell_manager"] = spell_manager_payload
        if resource_max:
            tracker_id = _manual_feature_tracker_id(feature_id)
            existing["tracker_ref"] = tracker_id
            manual_resource_templates.append(
                _build_manual_feature_resource_template(
                    tracker_id=tracker_id,
                    feature_name=name,
                    max_value=resource_max,
                    reset_on=resource_reset_on,
                    existing_template=resource_template_lookup.get(tracker_id),
                    display_order=len(manual_resource_templates),
                )
            )
        manual_features.append(existing)
        generated_optionalfeature_features.extend(
            _build_editor_selected_optionalfeature_features(
                row_index=index,
                parent_feature_id=feature_id,
                campaign_page_lookup=campaign_page_lookup,
                optionalfeature_catalog=optionalfeature_catalog,
                values=values,
                page_ref=page_ref,
            )
        )

    used_item_ids = set(manual_item_lookup) | {
        str(item.get("id") or "").strip() for item in raw_current_definition.equipment_catalog
    }
    inventory_quantity_overrides: dict[str, int] = {}
    manual_items: list[dict[str, Any]] = []
    for index in _editor_row_indices(values, "manual_item"):
        raw_id = str(values.get(f"manual_item_id_{index}") or "").strip()
        page_ref = _normalize_selected_campaign_page_ref(
            values.get(f"manual_item_page_ref_{index}") or "",
            equipment_campaign_page_lookup,
        )
        campaign_option = _editable_campaign_option_for_page_ref(
            page_ref,
            equipment_campaign_page_lookup,
            default_kind="item",
        )
        name = str(
            values.get(f"manual_item_name_{index}")
            or (campaign_option or {}).get("item_name")
            or (equipment_campaign_page_lookup.get(page_ref) or {}).get("title")
            or ""
        ).strip()
        quantity_value = values.get(f"manual_item_quantity_{index}")
        if quantity_value is None:
            quantity_value = (campaign_option or {}).get("quantity")
        quantity_text = str(quantity_value if quantity_value is not None else "").strip()
        weight = str(
            values.get(f"manual_item_weight_{index}")
            or (campaign_option or {}).get("weight")
            or ""
        ).strip()
        notes = str(
            values.get(f"manual_item_notes_{index}")
            or (campaign_option or {}).get("notes")
            or ""
        )
        if inventory_note_overrides is not None and raw_id in raw_manual_item_lookup:
            notes = str(inventory_note_overrides.get(raw_id, {}).get(
                "notes", raw_manual_item_lookup[raw_id].get("notes", ""),
            ) or "")
        has_content = bool(name or page_ref or quantity_text or weight or notes.strip())
        if not has_content:
            continue
        next_item, quantity = normalize_custom_equipment_entry(
            name=name,
            quantity=quantity_text,
            weight=weight,
            notes=notes,
            existing_item=manual_item_lookup.get(raw_id),
            raw_id=raw_id,
            used_item_ids=used_item_ids,
            page_ref=page_ref,
            campaign_option=campaign_option,
        )
        existing_item = manual_item_lookup.get(raw_id)
        if (existing_item is not None
                and all(next_item.get(key) == existing_item.get(key)
                        for key in ("name", "default_quantity", "page_ref", "systems_ref", "campaign_option"))
                and all(str(next_item.get(key) or "") == str(existing_item.get(key) or "")
                        for key in ("weight", "notes"))):
            # An untouched manual row retains its exact physical/source data.
            next_item = deepcopy(existing_item)
        if (inventory_note_overrides is not None and raw_id in raw_manual_item_lookup
                and raw_id not in inventory_note_overrides):
            raw_item = raw_manual_item_lookup[raw_id]
            if "notes" in raw_item:
                next_item["notes"] = deepcopy(raw_item["notes"])
            else:
                next_item.pop("notes", None)
        used_item_ids.add(str(next_item.get("id") or "").strip())
        manual_items.append(next_item)
        # A saved definition default can differ from the current Inventory count.
        if existing_item is None or quantity != existing_item.get("default_quantity"):
            inventory_quantity_overrides[str(next_item.get("id") or "").strip()] = quantity

    selected_campaign_option_payloads = _campaign_option_payloads_from_entries(
        manual_features,
        manual_items,
    )
    campaign_feat_selections = _campaign_option_feat_selections_from_features(manual_features)
    proficiencies = _merge_editor_proficiencies(
        manual_proficiencies,
        selected_campaign_option_payloads,
        feat_selections=campaign_feat_selections,
        feat_selected_choices=feat_selected_choices,
    )
    proficiencies["tool_expertise"] = list((current_definition.proficiencies or {}).get("tool_expertise") or [])
    campaign_stat_adjustments = collect_campaign_option_stat_adjustments(selected_campaign_option_payloads)
    stats = dict(base_stats or {})
    if campaign_stat_adjustments:
        stats = apply_stat_adjustments(stats, campaign_stat_adjustments)
    updated_ability_scores = _apply_feat_ability_score_bonuses(
        _ability_scores_from_definition(stripped_definition, include_recoverable_penalties=False),
        feat_selections=campaign_feat_selections,
        selected_choices=feat_selected_choices,
        strict=False,
    )
    ability_payloads = dict(stats.get("ability_scores") or {})
    for ability_key, score in updated_ability_scores.items():
        ability_payload = dict(ability_payloads.get(ability_key) or {})
        modifier = (int(score) - 10) // 2
        ability_payload["score"] = int(score)
        ability_payload["modifier"] = modifier
        ability_payloads[ability_key] = ability_payload
    proficiency_bonus = int(stats.get("proficiency_bonus") or 0)
    for ability_key in _extract_feat_saving_throw_proficiencies(
        campaign_feat_selections,
        feat_selected_choices,
    ):
        ability_payload = dict(ability_payloads.get(ability_key) or {})
        modifier = int(ability_payload.get("modifier") or 0)
        try:
            current_save_bonus = int(ability_payload.get("save_bonus"))
        except (TypeError, ValueError):
            current_save_bonus = modifier
        if proficiency_bonus > 0 and current_save_bonus - modifier < proficiency_bonus:
            ability_payload["save_bonus"] = modifier + proficiency_bonus
        else:
            ability_payload["save_bonus"] = current_save_bonus
        ability_payloads[ability_key] = ability_payload
    if ability_payloads:
        stats["ability_scores"] = ability_payloads
    stats = apply_recoverable_stat_penalties(stats, recoverable_penalties)
    stats = apply_manual_stat_adjustments(stats, stat_adjustments)
    if (current_authority is not None
            and str((current_definition.source or {}).get("source_type") or "") == "native_character_builder"):
        # Derived ability layers are not new authoring inputs. Keep their exact
        # qualified baseline through candidate proof; the complete pass below
        # recomputes them from the retained typed inputs and current effects.
        stats["ability_scores"] = deepcopy(current_definition.stats.get("ability_scores") or {})
    spellcasting = _apply_campaign_option_spells_to_spellcasting(
        current_definition.spellcasting,
        existing_campaign_option_payloads=existing_campaign_option_payloads,
        selected_campaign_option_payloads=selected_campaign_option_payloads,
        spell_catalog=spell_catalog,
        values=values,
        current_level=current_level,
        selected_additional_spell_entries=selected_additional_spell_entries,
        selected_spell_support_entries=selected_spell_support_entries,
        selected_spell_manager_entries=selected_spell_manager_entries,
    )

    payload = deepcopy(current_definition.to_dict())
    payload["campaign_slug"] = campaign_slug
    payload["character_slug"] = current_definition.character_slug
    payload["profile"] = profile
    payload["stats"] = stats
    payload["proficiencies"] = proficiencies
    payload["skills"] = [dict(row or {}) for row in list(stripped_definition.skills or [])]
    payload["spellcasting"] = spellcasting
    payload["reference_notes"] = reference_notes
    payload["features"] = [
        dict(feature)
        for feature in list(current_definition.features or [])
        if str(feature.get("category") or "") != CUSTOM_FEATURE_CATEGORY
        and not _is_native_edit_generated_feature(feature)
    ] + manual_features + generated_optionalfeature_features
    payload["equipment_catalog"] = [
        dict(item)
        for item in list(current_definition.equipment_catalog or [])
        if str(item.get("source_kind") or "") != CUSTOM_EQUIPMENT_SOURCE_KIND
    ] + manual_items
    payload["resource_templates"] = [
        dict(template)
        for template in list(current_definition.resource_templates or [])
        if str(template.get("id") or "").strip() not in existing_manual_tracker_ids
    ] + manual_resource_templates

    if activated:
        payload["features"] = retain_page_feature_spell_flag_history(
            raw_current_definition.features, payload["features"], list(campaign_page_records or []),
        )
    definition = CharacterDefinition.from_dict(payload)
    inert_page_addition = _is_inert_native_page_feature_addition(
        current_definition, definition, campaign_page_lookup,
    )
    authority = None
    projection_state = state
    if activated and state is not None and state_revision is not None and systems_service is not None:
        from .character_service import prospective_inventory_projection_state

        projection_state = prospective_inventory_projection_state(
            raw_current_definition, definition, state,
            inventory_quantity_overrides=inventory_quantity_overrides,
        )
        if mechanics_changed(raw_current_definition, definition):
            try:
                current_authority.require_authoring_inputs()
            except ValueError as exc:
                raise CharacterEditValidationError(str(exc)) from exc
        authority = build_reconciled_source_authority(
            definition=definition, state=projection_state,
            state_revision=state_revision, systems_service=systems_service,
            campaign_page_records=campaign_page_records,
            verified_manual_actions=verified_manual_actions,
            verified_numeric_actions=verified_numeric_actions,
        )
    elif activated and mechanics_changed(raw_current_definition, definition):
        raise CharacterEditValidationError("Refresh the Character before changing its mechanics.")
    source_type = str((current_definition.source or {}).get("source_type") or "").strip()
    if source_type and source_type != "native_character_builder":
        definition = converge_imported_definition(
            definition,
            existing_definition=current_definition,
            spell_catalog=spell_catalog,
            systems_service=systems_service,
            campaign_page_records=campaign_page_records,
        )
    else:
        raw_equipment = deepcopy(definition.equipment_catalog)
        retained_resources = {row.get("id"): deepcopy(row) for row in definition.resource_templates}
        if authority is not None:
            from .character_equipment_activation import effective_definition as activation_definition

            definition, activation_warnings = activation_definition(definition, projection_state)
            if activation_warnings:
                raise CharacterEditValidationError("Equipment activation identity needs manager repair before editing this Character.")
        retained_reconstruction = definition
        definition = normalize_definition_to_native_model(
            definition,
            mode="authoring" if authority is not None else "historical",
            source_authority=authority,
            item_catalog=item_catalog,
            spell_catalog=spell_catalog,
            systems_service=systems_service,
            campaign_page_records=campaign_page_records,
        )
        if isinstance(raw_current_definition.source.get("native_reconstruction_choices"), dict):
            definition = retain_reconstruction_content(retained_reconstruction, definition)
        if authority is not None:
            # SQLite activation and refreshed source mechanics are derivation
            # inputs, not edits to existing physical equipment rows.
            definition.equipment_catalog = raw_equipment
            if isinstance(raw_current_definition.source.get("native_reconstruction"), dict):
                # Read projection owns current arithmetic. A normal editor Save
                # does not reissue the accepted HP recipe or skill-choice
                # witnesses merely because equipment changed a displayed total.
                definition.stats["max_hp"] = deepcopy(raw_current_definition.stats.get("max_hp"))
                definition.stats["ability_inputs"] = deepcopy(raw_current_definition.stats.get("ability_inputs"))
                definition.skills = deepcopy(raw_current_definition.skills)
            for template in definition.resource_templates:
                retained = retained_resources.get(template.get("id"))
                if (retained is None or "initial_current" not in retained
                        or any(template.get(key) != retained.get(key) for key in
                               ("class_row_id", "reset_on", "reset_to", "rest_behavior"))):
                    continue
                initial = retained["initial_current"]
                reconstructed = isinstance(raw_current_definition.source.get("native_reconstruction_choices"), dict)
                maximum = template.get("max")
                if ((not reconstructed and (type(initial) is not int or type(maximum) is not int))
                        or type(initial) is int and (initial < 0 or type(maximum) is int and initial > maximum)):
                    raise CharacterEditValidationError("A retained resource observation needs manager repair before editing this Character.")
                # An item capacity bonus is not a new historical observation.
                template["initial_current"] = deepcopy(initial)
            if source_type == "native_character_builder":
                ranks = {"none": 0, "half_proficient": 1, "proficient": 2, "expertise": 3}
                prior_skills = {normalize_lookup(row.get("name")): row for row in current_definition.skills}
                passives = {"perception": "passive_perception", "insight": "passive_insight",
                            "investigation": "passive_investigation"}
                for index, row in enumerate(definition.skills):
                    name = normalize_lookup(row.get("name"))
                    prior = prior_skills.get(name)
                    if prior is None or prior.get("proficiency_level") not in ranks:
                        continue
                    authority_path = f"skills.{str(prior.get('name') or '').strip().casefold()}"
                    status = authority.field_status(authority_path)
                    if status.status == "CONFLICT":
                        raise CharacterEditValidationError("A native skill choice has conflicting source owners. Use Source Repair before editing it.")
                    if (row.get("proficiency_level") in ranks
                            and ranks[row["proficiency_level"]] < ranks[prior["proficiency_level"]]):
                        passive = passives.get(name)
                        if (not inert_page_addition or status.status != "UNKNOWN"
                                or not current_authority.field_status(authority_path).is_effective
                                or (passive and not current_authority.field_status(f"stats.{passive}").is_effective)):
                            raise CharacterEditValidationError("This edit cannot preserve a native skill choice with its current source proof. Use Source Repair before changing this feature.")
                        # The editor has no skill-choice controls. Retain the
                        # qualified historical input/observation without issuing
                        # a witness for the changed feature-owner context.
                        definition.skills[index] = deepcopy(prior)
                        if passive:
                            definition.stats[passive] = deepcopy(current_definition.stats.get(passive))
                final_names = {normalize_lookup(row.get("name")) for row in definition.skills}
                if any(name not in final_names and ranks.get(row.get("proficiency_level"), 0) > 0
                       for name, row in prior_skills.items()):
                    raise CharacterEditValidationError("A native skill choice is missing after this edit. Use Source Repair before changing this feature.")
    if (activated and current_authority is not None and state is not None
            and state_revision is not None):
        definition = _retire_changed_native_manager_claims(raw_current_definition, definition, state)
    require_resolved_ability_inputs(definition)
    import_metadata = build_managed_character_import_metadata(
        campaign_slug,
        current_definition.character_slug,
        current_import_metadata,
    )
    return definition, import_metadata, inventory_quantity_overrides


def _manual_custom_features(definition: CharacterDefinition) -> list[dict[str, Any]]:
    return [
        dict(feature)
        for feature in list(definition.features or [])
        if str(feature.get("category") or "") == CUSTOM_FEATURE_CATEGORY
    ]


def _is_native_edit_generated_feature(feature: dict[str, Any]) -> bool:
    return bool(str(feature.get(NATIVE_EDIT_PARENT_FEATURE_ID_KEY) or "").strip())


def _native_edit_optionalfeature_selection_lookup(
    definition: CharacterDefinition,
) -> dict[str, dict[tuple[int, int], str]]:
    selections: dict[str, dict[tuple[int, int], str]] = {}
    for feature in list(definition.features or []):
        parent_feature_id = str(feature.get(NATIVE_EDIT_PARENT_FEATURE_ID_KEY) or "").strip()
        if not parent_feature_id:
            continue
        systems_ref = dict(feature.get("systems_ref") or {})
        selected_slug = str(systems_ref.get("slug") or "").strip()
        if not selected_slug:
            continue
        try:
            section_index = int(feature.get(NATIVE_EDIT_OPTIONALFEATURE_SECTION_KEY) or 0)
            choice_index = int(feature.get(NATIVE_EDIT_OPTIONALFEATURE_CHOICE_KEY) or 0)
        except (TypeError, ValueError):
            continue
        if section_index <= 0 or choice_index <= 0:
            continue
        selections.setdefault(parent_feature_id, {})[(section_index, choice_index)] = selected_slug
    return selections


def _manual_equipment_entries(definition: CharacterDefinition) -> list[dict[str, Any]]:
    return [
        dict(item)
        for item in list(definition.equipment_catalog or [])
        if str(item.get("source_kind") or "") == CUSTOM_EQUIPMENT_SOURCE_KIND
    ]


def _campaign_option_payloads_from_entries(
    features: list[dict[str, Any]],
    items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    payloads: list[dict[str, Any]] = []
    for entry in list(features or []) + list(items or []):
        option = dict(entry.get("campaign_option") or {})
        if option:
            payloads.append(option)
    return payloads


def _display_proficiency_lists_for_editor(definition: CharacterDefinition) -> dict[str, list[str]]:
    proficiencies = {
        key: list((definition.proficiencies or {}).get(key) or [])
        for key in ("languages", "armor", "weapons", "tools")
    }
    manual_features = _manual_custom_features(definition)
    campaign_grants = collect_campaign_option_proficiency_grants(
        _campaign_option_payloads_from_entries(
            manual_features,
            _manual_equipment_entries(definition),
        )
    )
    campaign_feat_selections = _campaign_option_feat_selections_from_features(manual_features)
    feat_selected_choices = _campaign_option_feat_selected_choices_from_features(manual_features)
    campaign_feat_proficiencies = {
        "armor": _extract_feat_armor_proficiencies(campaign_feat_selections, feat_selected_choices),
        "weapons": _extract_feat_weapon_proficiencies(campaign_feat_selections, feat_selected_choices),
        "tools": _extract_feat_tool_proficiencies(campaign_feat_selections, feat_selected_choices),
        "languages": _extract_feat_language_proficiencies(campaign_feat_selections, feat_selected_choices),
    }
    return {
        key: _subtract_casefold_values(
            _subtract_casefold_values(proficiencies[key], campaign_grants.get(key) or []),
            campaign_feat_proficiencies.get(key) or [],
        )
        for key in proficiencies
    }


def _editable_campaign_option_for_page_ref(
    page_ref: str,
    campaign_page_lookup: dict[str, dict[str, Any]],
    *,
    default_kind: str,
) -> dict[str, Any] | None:
    option = dict((campaign_page_lookup.get(page_ref) or {}).get("campaign_option") or {})
    if not option:
        return None
    kind = str(option.get("kind") or default_kind or "").strip().lower()
    field_kind = "campaign_page_feature" if default_kind == "feature" else "campaign_page_item"
    allowed_kinds = LINKED_CAMPAIGN_PAGE_ALLOWED_KINDS_BY_FIELD_KIND.get(field_kind, frozenset({default_kind}))
    if kind and kind not in allowed_kinds:
        return None
    return option


def _editable_campaign_feat_entry_for_page_ref(
    page_ref: str,
    campaign_page_lookup: dict[str, dict[str, Any]],
) -> SystemsEntryRecord | None:
    record = (campaign_page_lookup.get(page_ref) or {}).get("record")
    if record is None:
        return None
    entry = _build_campaign_page_entry(record, kind="feat")
    return entry if isinstance(entry, SystemsEntryRecord) else None


def _merge_editor_proficiencies(
    manual_proficiencies: dict[str, list[str]],
    option_payloads: list[dict[str, Any]],
    *,
    feat_selections: list[dict[str, Any]] | None = None,
    feat_selected_choices: dict[str, list[str]] | None = None,
) -> dict[str, list[str]]:
    campaign_grants = collect_campaign_option_proficiency_grants(option_payloads)
    campaign_feat_selections = list(feat_selections or [])
    selected_choices = dict(feat_selected_choices or {})
    campaign_feat_proficiencies = {
        "armor": _extract_feat_armor_proficiencies(campaign_feat_selections, selected_choices),
        "weapons": _extract_feat_weapon_proficiencies(campaign_feat_selections, selected_choices),
        "tools": _extract_feat_tool_proficiencies(campaign_feat_selections, selected_choices),
        "languages": _extract_feat_language_proficiencies(campaign_feat_selections, selected_choices),
    }
    return {
        key: _dedupe_casefold_values(
            list(manual_proficiencies.get(key) or [])
            + list(campaign_grants.get(key) or [])
            + list(campaign_feat_proficiencies.get(key) or [])
        )
        for key in ("languages", "armor", "weapons", "tools")
    }


def _attach_spell_fields_to_feature_rows(
    *,
    feature_rows: list[dict[str, Any]],
    equipment_rows: list[dict[str, Any]],
    current_spellcasting: dict[str, Any] | None,
    spell_catalog: dict[str, Any],
    values: dict[str, str],
    current_level: int,
) -> list[dict[str, Any]]:
    rows = [dict(row) for row in list(feature_rows or [])]
    if not rows or not spell_catalog:
        for row in rows:
            row["spell_fields"] = []
        return rows

    tracked_spell_payloads = [
        _normalize_spell_payload_for_campaign_option_tracking(payload)
        for payload in _campaign_option_tracked_spell_payloads(current_spellcasting)
    ]
    provisional_values = dict(values)
    for row in rows:
        additional_fields = _build_editor_additional_spell_choice_fields_for_row(
            row=row,
            tracked_spell_payloads=tracked_spell_payloads,
            spell_catalog=spell_catalog,
            values=provisional_values,
            current_level=current_level,
        )
        row["spell_fields"] = additional_fields
        for field in additional_fields:
            field_name = str(field.get("name") or "").strip()
            selected_value = str(field.get("selected") or "").strip()
            if field_name and selected_value and not str(provisional_values.get(field_name) or "").strip():
                provisional_values[field_name] = selected_value
        choice_fields = _build_editor_spell_support_choice_fields_for_row(
            row=row,
            tracked_spell_payloads=tracked_spell_payloads,
            spell_catalog=spell_catalog,
            values=provisional_values,
            current_level=current_level,
        )
        row["spell_fields"].extend(choice_fields)
        for field in choice_fields:
            field_name = str(field.get("name") or "").strip()
            selected_value = str(field.get("selected") or "").strip()
            if field_name and selected_value and not str(provisional_values.get(field_name) or "").strip():
                provisional_values[field_name] = selected_value
        manager_fields = _build_editor_spell_manager_choice_fields_for_row(
            row=row,
            tracked_spell_payloads=tracked_spell_payloads,
            spell_catalog=spell_catalog,
            values=provisional_values,
            current_level=current_level,
        )
        row["spell_fields"].extend(manager_fields)
        for field in manager_fields:
            field_name = str(field.get("name") or "").strip()
            selected_value = str(field.get("selected") or "").strip()
            if field_name and selected_value and not str(provisional_values.get(field_name) or "").strip():
                provisional_values[field_name] = selected_value

    provisional_spell_payloads = _build_provisional_editor_spell_payloads(
        current_spellcasting=current_spellcasting,
        feature_rows=rows,
        equipment_rows=equipment_rows,
        spell_catalog=spell_catalog,
        values=provisional_values,
        current_level=current_level,
    )
    for row in rows:
        replacement_fields = _build_editor_spell_support_replacement_fields_for_row(
            row=row,
            tracked_spell_payloads=tracked_spell_payloads,
            provisional_spell_payloads=provisional_spell_payloads,
            spell_catalog=spell_catalog,
            values=provisional_values,
            current_level=current_level,
        )
        row["spell_fields"].extend(replacement_fields)
    return rows


def _editor_optionalfeature_field_name(
    row_index: int,
    section_index: int,
    choice_index: int,
) -> str:
    return f"custom_feature_optionalfeature_{row_index}_{section_index}_{choice_index}"


def _editor_feat_choice_selection(row: dict[str, Any]) -> dict[str, Any] | None:
    feature_payload = dict(row or {})
    if not str(feature_payload.get("id") or "").strip():
        provisional_name = str(feature_payload.get("name") or "").strip()
        provisional_slug = slugify(provisional_name)
        if provisional_slug:
            feature_payload["id"] = f"custom-feature-{provisional_slug}"
    selections = _campaign_option_feat_selections_from_features([feature_payload])
    return dict(selections[0] or {}) if selections else None


def _build_editor_feat_choice_fields_for_row(
    *,
    row: dict[str, Any],
    values: dict[str, str],
    item_catalog: dict[str, Any],
) -> list[dict[str, Any]]:
    selection = _editor_feat_choice_selection(row)
    if not selection:
        return []
    stored_choice_map = _campaign_option_feat_selected_choices_from_features([dict(row or {})])
    raw_fields = _build_feat_choice_fields_for_selection(
        selection=selection,
        values={},
        optionalfeature_catalog={},
        item_catalog=item_catalog,
    )
    fields = [
        dict(field)
        for field in raw_fields
        if str(field.get("kind") or "").strip()
        not in {"feat_optionalfeature", "feat_spell_source"}
    ]
    group_positions: dict[str, int] = {}
    for field in fields:
        field_name = str(field.get("name") or "").strip()
        selected_value = str(values.get(field_name) or "").strip()
        if not selected_value:
            group_key = str(field.get("group_key") or field_name).strip()
            choice_index = int(group_positions.get(group_key) or 0)
            selected_values = list(stored_choice_map.get(group_key) or [])
            if choice_index < len(selected_values):
                selected_value = str(selected_values[choice_index] or "").strip()
            group_positions[group_key] = choice_index + 1
        field["selected"] = selected_value
    return fields


def _serialize_editor_feat_selected_choices(
    *,
    selection: dict[str, Any] | None,
    selected_choices: dict[str, list[str]],
) -> dict[str, list[str]]:
    instance_key = str((selection or {}).get("instance_key") or "").strip()
    if not instance_key:
        return {}
    prefix = f"feat:{instance_key}:"
    serialized: dict[str, list[str]] = {}
    for raw_group_key, raw_values in dict(selected_choices or {}).items():
        group_key = str(raw_group_key or "").strip()
        if not group_key.startswith(prefix):
            continue
        category = group_key[len(prefix) :].strip()
        values = [
            str(raw_value).strip()
            for raw_value in list(raw_values or [])
            if str(raw_value or "").strip()
        ]
        if category and values:
            serialized[category] = values
    return serialized


def _build_editor_optionalfeature_fields_for_row(
    *,
    row: dict[str, Any],
    campaign_page_lookup: dict[str, dict[str, Any]],
    optionalfeature_catalog: dict[str, SystemsEntryRecord],
    values: dict[str, str],
    selected_choices: dict[tuple[int, int], str] | None = None,
) -> list[dict[str, Any]]:
    page_ref = str(row.get("page_ref") or "").strip()
    if not page_ref or not optionalfeature_catalog:
        return []
    feat_entry = _editable_campaign_feat_entry_for_page_ref(page_ref, campaign_page_lookup)
    if not isinstance(feat_entry, SystemsEntryRecord):
        return []
    row_index = max(int(row.get("index") or 0), 0)
    if row_index <= 0:
        return []
    feature_title = str(row.get("name") or feat_entry.title or "Linked Feature").strip() or "Linked Feature"
    existing_selections = dict(selected_choices or {})
    fields: list[dict[str, Any]] = []
    for section in _feat_optionalfeature_sections(feat_entry, optionalfeature_catalog):
        section_index = int(section.get("index") or 0)
        options = [dict(option) for option in list(section.get("options") or []) if str(option.get("value") or "").strip()]
        choice_count = max(int(section.get("count") or 0), 0)
        if section_index <= 0 or choice_count <= 0 or not options:
            continue
        section_title = str(section.get("title") or "Optional Feature").strip() or "Optional Feature"
        for choice_index in range(1, choice_count + 1):
            field_name = _editor_optionalfeature_field_name(row_index, section_index, choice_index)
            selected_value = str(values.get(field_name) or existing_selections.get((section_index, choice_index)) or "").strip()
            label_suffix = f" {choice_index}" if choice_count > 1 else ""
            fields.append(
                {
                    "name": field_name,
                    "label": f"{feature_title} {section_title}{label_suffix}",
                    "help_text": f"Choose the {section_title.lower()} granted by {feature_title}.",
                    "options": options,
                    "selected": selected_value,
                    "group_key": field_name,
                    "kind": "feat_optionalfeature",
                }
            )
    return fields


def _build_editor_selected_optionalfeature_features(
    *,
    row_index: int,
    parent_feature_id: str,
    campaign_page_lookup: dict[str, dict[str, Any]],
    optionalfeature_catalog: dict[str, SystemsEntryRecord],
    values: dict[str, str],
    page_ref: str,
) -> list[dict[str, Any]]:
    feat_entry = _editable_campaign_feat_entry_for_page_ref(page_ref, campaign_page_lookup)
    if not isinstance(feat_entry, SystemsEntryRecord):
        return []
    features: list[dict[str, Any]] = []
    for section in _feat_optionalfeature_sections(feat_entry, optionalfeature_catalog):
        section_index = int(section.get("index") or 0)
        choice_count = max(int(section.get("count") or 0), 0)
        if section_index <= 0 or choice_count <= 0:
            continue
        section_title = str(section.get("title") or "optional feature").strip() or "optional feature"
        for choice_index in range(1, choice_count + 1):
            field_name = _editor_optionalfeature_field_name(row_index, section_index, choice_index)
            selected_slug = str(values.get(field_name) or "").strip()
            if not selected_slug:
                raise CharacterEditValidationError(
                    f"Choose an option for {feat_entry.title} {section_title}."
                )
            selected_entry = optionalfeature_catalog.get(selected_slug)
            if not isinstance(selected_entry, SystemsEntryRecord):
                raise CharacterEditValidationError(f"Choose a valid option for {feat_entry.title}.")
            feature_payload = _build_feature_payload(
                {
                    "kind": "optionalfeature",
                    "entry": selected_entry,
                    "name": selected_entry.title,
                    "label": selected_entry.title,
                    "slug": str(selected_entry.slug or "").strip(),
                },
                index=len(features) + 1,
            )
            if feature_payload is None:
                continue
            feature_payload[NATIVE_EDIT_PARENT_FEATURE_ID_KEY] = parent_feature_id
            feature_payload[NATIVE_EDIT_OPTIONALFEATURE_SECTION_KEY] = section_index
            feature_payload[NATIVE_EDIT_OPTIONALFEATURE_CHOICE_KEY] = choice_index
            features.append(feature_payload)
    return features


def _build_editor_additional_spell_choice_fields_for_row(
    *,
    row: dict[str, Any],
    tracked_spell_payloads: list[dict[str, Any]],
    spell_catalog: dict[str, Any],
    values: dict[str, str],
    current_level: int,
) -> list[dict[str, Any]]:
    option = dict(row.get("campaign_option") or {})
    additional_spells = list(option.get("additional_spells") or [])
    if not additional_spells:
        return []
    field_prefix = _editor_additional_spell_field_prefix(int(row.get("index") or 0))
    source_ref = str(option.get("page_ref") or row.get("page_ref") or option.get("title") or "").strip()
    fields = _build_editor_additional_spell_choice_fields(
        additional_spells=additional_spells,
        spell_catalog=spell_catalog,
        values=values,
        field_prefix=field_prefix,
        current_level=current_level,
    )
    for field in fields:
        field_name = str(field.get("name") or "").strip()
        if field_name and str(values.get(field_name) or "").strip():
            field["selected"] = str(values.get(field_name) or "").strip()
            continue
        field["selected"] = _infer_editor_additional_spell_choice_value(
            tracked_spell_payloads=tracked_spell_payloads,
            source_ref=source_ref,
            field_name=field_name,
            field_prefix=field_prefix,
        )
    return fields


def _build_editor_additional_spell_choice_fields(
    *,
    additional_spells: list[Any],
    spell_catalog: dict[str, Any],
    values: dict[str, str],
    field_prefix: str,
    current_level: int,
) -> list[dict[str, Any]]:
    fields: list[dict[str, Any]] = []
    known_specs = _extract_additional_known_choice_specs(
        selected_class=None,
        selected_subclass=None,
        target_level=current_level,
        feature_entries=[{"campaign_option": {"additional_spells": additional_spells}}],
    )
    prepared_specs: list[dict[str, Any]] = []
    granted_specs: list[dict[str, Any]] = []
    for block in additional_spells:
        if not isinstance(block, dict):
            continue
        prepared_specs.extend(_extract_feat_prepared_choice_specs(block, target_level=current_level))
        granted_specs.extend(_extract_feat_innate_choice_specs(block, target_level=current_level))
    fields.extend(
        _build_editor_additional_spell_fields_from_specs(
            specs=known_specs,
            spell_catalog=spell_catalog,
            values=values,
            field_prefix=field_prefix,
            category="known",
            default_help_text="Choose a feature-granted bonus spell.",
        )
    )
    fields.extend(
        _build_editor_additional_spell_fields_from_specs(
            specs=prepared_specs,
            spell_catalog=spell_catalog,
            values=values,
            field_prefix=field_prefix,
            category="prepared",
            default_help_text="Choose a feature-granted spell.",
        )
    )
    fields.extend(
        _build_editor_additional_spell_fields_from_specs(
            specs=granted_specs,
            spell_catalog=spell_catalog,
            values=values,
            field_prefix=field_prefix,
            category="granted",
            default_help_text="Choose a feature-granted spell.",
        )
    )
    return fields


def _build_editor_additional_spell_fields_from_specs(
    *,
    specs: list[dict[str, Any]],
    spell_catalog: dict[str, Any],
    values: dict[str, str],
    field_prefix: str,
    category: str,
    default_help_text: str,
) -> list[dict[str, Any]]:
    fields: list[dict[str, Any]] = []
    for spec_index, spec in enumerate(specs, start=1):
        options = _build_additional_spell_filter_options(str(spec.get("filter") or ""), spell_catalog)
        if not options:
            continue
        count = max(int(spec.get("count") or 1), 1)
        is_cantrip = _spell_options_are_cantrips(options, spell_catalog)
        label_prefix = str(spec.get("label_prefix") or "").strip() or (
            "Granted Cantrip" if is_cantrip else "Granted Spell"
        )
        help_text = str(spec.get("help_text") or "").strip() or (
            "Choose a feature-granted cantrip." if is_cantrip else default_help_text
        )
        group_key = f"{field_prefix}_{category}_{spec_index}"
        for choice_index in range(1, count + 1):
            field_name = f"{field_prefix}_{category}_{spec_index}_{choice_index}"
            fields.append(
                {
                    "name": field_name,
                    "label": f"{label_prefix} {choice_index}",
                    "help_text": help_text,
                    "options": options,
                    "selected": str(values.get(field_name) or "").strip(),
                    "group_key": group_key,
                    "kind": f"additional_spell_{category}",
                    "spell_mark": str(spec.get("spell_mark") or "").strip(),
                    "spell_is_always_prepared": bool(spec.get("spell_is_always_prepared")),
                    "spell_is_ritual": bool(spec.get("spell_is_ritual")),
                }
            )
    return fields


def _build_editor_spell_support_choice_fields_for_row(
    *,
    row: dict[str, Any],
    tracked_spell_payloads: list[dict[str, Any]],
    spell_catalog: dict[str, Any],
    values: dict[str, str],
    current_level: int,
) -> list[dict[str, Any]]:
    option = dict(row.get("campaign_option") or {})
    if not option.get("spell_support"):
        return []
    field_prefix = _editor_spell_support_field_prefix(int(row.get("index") or 0))
    fields = _build_spell_support_choice_fields(
        selected_class=None,
        selected_subclass=None,
        spell_catalog=spell_catalog,
        target_level=current_level,
        values=values,
        field_prefix=field_prefix,
        group_key_prefix=field_prefix,
        feature_entries=[{"campaign_option": option}],
    )
    source_ref = str(option.get("page_ref") or row.get("page_ref") or option.get("title") or "").strip()
    for field in fields:
        field_name = str(field.get("name") or "").strip()
        if field_name and str(values.get(field_name) or "").strip():
            field["selected"] = str(values.get(field_name) or "").strip()
            continue
        field["selected"] = _infer_editor_spell_support_choice_value(
            tracked_spell_payloads=tracked_spell_payloads,
            source_ref=source_ref,
            field_name=field_name,
            field_prefix=field_prefix,
        )
    return fields


def _build_editor_spell_support_replacement_fields_for_row(
    *,
    row: dict[str, Any],
    tracked_spell_payloads: list[dict[str, Any]],
    provisional_spell_payloads: list[dict[str, Any]],
    spell_catalog: dict[str, Any],
    values: dict[str, str],
    current_level: int,
) -> list[dict[str, Any]]:
    option = dict(row.get("campaign_option") or {})
    if not option.get("spell_support"):
        return []
    field_prefix = _editor_spell_support_field_prefix(int(row.get("index") or 0))
    fields = _build_spell_support_replacement_fields(
        existing_spells=provisional_spell_payloads,
        selected_class=None,
        selected_subclass=None,
        spell_catalog=spell_catalog,
        target_level=current_level,
        values=values,
        field_prefix=field_prefix,
        feature_entries=[{"campaign_option": option}],
    )
    source_ref = str(option.get("page_ref") or row.get("page_ref") or option.get("title") or "").strip()
    for field in fields:
        field_name = str(field.get("name") or "").strip()
        if field_name and str(values.get(field_name) or "").strip():
            field["selected"] = str(values.get(field_name) or "").strip()
            continue
        field["selected"] = _infer_editor_spell_support_replacement_value(
            tracked_spell_payloads=tracked_spell_payloads,
            spell_catalog=spell_catalog,
            source_ref=source_ref,
            field_name=field_name,
            field_prefix=field_prefix,
        )
    return fields


def _build_editor_spell_manager_choice_fields_for_row(
    *,
    row: dict[str, Any],
    tracked_spell_payloads: list[dict[str, Any]],
    spell_catalog: dict[str, Any],
    values: dict[str, str],
    current_level: int,
) -> list[dict[str, Any]]:
    option = dict(row.get("campaign_option") or {})
    if not option.get("spell_manager"):
        return []
    feature_entry = {
        "campaign_option": option,
        "page_ref": str(row.get("page_ref") or option.get("page_ref") or "").strip(),
        "name": str(row.get("name") or option.get("feature_name") or option.get("title") or "Feature").strip() or "Feature",
        "label": str(row.get("name") or option.get("feature_name") or option.get("title") or "Feature").strip() or "Feature",
    }
    field_prefix_base = _editor_spell_manager_field_prefix(int(row.get("index") or 0))
    manager_values = dict(values)
    fields = _build_campaign_feature_spell_manager_fields(
        feature_entries=[feature_entry],
        spell_catalog=spell_catalog,
        values=manager_values,
        field_prefix_base=field_prefix_base,
    )
    inferred_source = False
    for field in fields:
        if str(field.get("kind") or "").strip() != "campaign_spell_source":
            continue
        field_name = str(field.get("name") or "").strip()
        if field_name and not str(manager_values.get(field_name) or "").strip():
            selected_value = _infer_editor_spell_manager_source_value(row=row, field=field)
            if selected_value:
                manager_values[field_name] = selected_value
                inferred_source = True
    if inferred_source:
        fields = _build_campaign_feature_spell_manager_fields(
            feature_entries=[feature_entry],
            spell_catalog=spell_catalog,
            values=manager_values,
            field_prefix_base=field_prefix_base,
        )
    field_prefix = _editor_spell_manager_built_field_prefix(fields)
    source_ref = str(option.get("page_ref") or row.get("page_ref") or option.get("title") or "").strip()
    for field in fields:
        field_name = str(field.get("name") or "").strip()
        if field_name and str(values.get(field_name) or "").strip():
            field["selected"] = str(values.get(field_name) or "").strip()
            continue
        if field_name and str(manager_values.get(field_name) or "").strip():
            field["selected"] = str(manager_values.get(field_name) or "").strip()
            continue
        if str(field.get("kind") or "").strip() == "campaign_spell_source":
            field["selected"] = _infer_editor_spell_manager_source_value(
                row=row,
                field=field,
            )
            continue
        field["selected"] = _infer_editor_spell_manager_choice_value(
            tracked_spell_payloads=tracked_spell_payloads,
            source_ref=source_ref,
            field_name=field_name,
            field_prefix=field_prefix,
        )
    return fields


def _editor_spell_manager_feature_entry(entry: dict[str, Any]) -> dict[str, Any]:
    option = dict(entry.get("campaign_option") or {})
    feature_name = str(entry.get("feature_name") or option.get("feature_name") or option.get("title") or "Feature").strip() or "Feature"
    return {
        "campaign_option": option,
        "page_ref": str(entry.get("page_ref") or option.get("page_ref") or "").strip(),
        "name": feature_name,
        "label": feature_name,
    }


def _infer_editor_spell_manager_source_value(
    *,
    row: dict[str, Any],
    field: dict[str, Any],
) -> str:
    spell_manager = dict(row.get("spell_manager") or {})
    if not spell_manager:
        return ""
    spell_list_class_name = normalize_lookup(str(spell_manager.get("spell_list_class_name") or "").strip())
    title = normalize_lookup(str(spell_manager.get("title") or "").strip())
    for option in list(field.get("options") or []):
        option_value = str(option.get("value") or "").strip()
        option_label = normalize_lookup(str(option.get("label") or "").strip())
        if spell_list_class_name and spell_list_class_name in {normalize_lookup(option_value), option_label}:
            return option_value
        if title and title == option_label:
            return option_value
    return ""


def _editor_spell_manager_built_field_prefix(fields: list[dict[str, Any]]) -> str:
    for field in list(fields or []):
        field_name = str(field.get("name") or "").strip()
        if field_name.endswith("_source_1"):
            return field_name[: -len("_source_1")]
        parts = field_name.rsplit("_", 3)
        if len(parts) == 4:
            return parts[0]
    return ""


def _build_provisional_editor_spell_payloads(
    *,
    current_spellcasting: dict[str, Any] | None,
    feature_rows: list[dict[str, Any]],
    equipment_rows: list[dict[str, Any]],
    spell_catalog: dict[str, Any],
    values: dict[str, str],
    current_level: int,
) -> list[dict[str, Any]]:
    spells_by_key: dict[str, dict[str, Any]] = {}
    for spell in _campaign_option_tracked_spell_payloads(current_spellcasting):
        payload = _normalize_spell_payload_for_campaign_option_tracking(spell)
        payload_key = _campaign_option_spell_map_key(payload, spell_catalog)
        if payload_key:
            existing_payload = spells_by_key.get(payload_key)
            spells_by_key[payload_key] = (
                _merge_campaign_option_spell_payloads(existing_payload, payload)
                if existing_payload is not None
                else payload
            )
    for payload in spells_by_key.values():
        _reset_spell_payload_to_base(payload)

    selected_option_payloads = _campaign_option_payloads_from_entries(feature_rows, equipment_rows)
    _apply_editor_legacy_campaign_option_grants(
        spells_by_key,
        selected_campaign_option_payloads=selected_option_payloads,
        spell_catalog=spell_catalog,
    )
    for entry in _editor_additional_spell_entries_from_feature_rows(feature_rows):
        _apply_editor_additional_spell_grants_and_choices(
            spells_by_key,
            entry=entry,
            spell_catalog=spell_catalog,
            values=values,
            current_level=current_level,
        )
    for entry in _editor_spell_support_entries_from_feature_rows(feature_rows):
        _apply_editor_spell_support_grants_and_choices(
            spells_by_key,
            entry=entry,
            spell_catalog=spell_catalog,
            values=values,
            current_level=current_level,
        )
    for entry in _editor_spell_manager_entries_from_feature_rows(feature_rows):
        _apply_editor_spell_manager_grants_and_choices(
            spells_by_key,
            entry=entry,
            spell_catalog=spell_catalog,
            values=values,
            current_level=current_level,
        )
    return list(spells_by_key.values())


def _editor_additional_spell_entries_from_feature_rows(feature_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for row in list(feature_rows or []):
        option = dict(row.get("campaign_option") or {})
        if not option.get("additional_spells"):
            continue
        entries.append(
            {
                "field_prefix": _editor_additional_spell_field_prefix(int(row.get("index") or 0)),
                "campaign_option": option,
                "source_ref": str(option.get("page_ref") or row.get("page_ref") or option.get("title") or "").strip(),
            }
        )
    return entries


def _editor_additional_spell_field_prefix(row_index: int) -> str:
    return f"custom_feature_additional_spells_{row_index}"


def _editor_spell_support_entries_from_feature_rows(feature_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for row in list(feature_rows or []):
        option = dict(row.get("campaign_option") or {})
        if not option.get("spell_support"):
            continue
        entries.append(
            {
                "field_prefix": _editor_spell_support_field_prefix(int(row.get("index") or 0)),
                "campaign_option": option,
                "source_ref": str(option.get("page_ref") or row.get("page_ref") or option.get("title") or "").strip(),
            }
        )
    return entries


def _editor_spell_support_field_prefix(row_index: int) -> str:
    return f"custom_feature_spell_support_{row_index}"


def _editor_spell_manager_entries_from_feature_rows(feature_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for row in list(feature_rows or []):
        option = dict(row.get("campaign_option") or {})
        if not option.get("spell_manager"):
            continue
        entries.append(
            {
                "field_prefix": _editor_spell_manager_field_prefix(int(row.get("index") or 0)),
                "campaign_option": option,
                "page_ref": str(row.get("page_ref") or option.get("page_ref") or "").strip(),
                "feature_name": str(row.get("name") or option.get("feature_name") or option.get("title") or "Feature").strip() or "Feature",
                "source_ref": str(option.get("page_ref") or row.get("page_ref") or option.get("title") or "").strip(),
            }
        )
    return entries


def _editor_spell_manager_field_prefix(row_index: int) -> str:
    return f"custom_feature_spell_manager_{row_index}"


def _parse_editor_additional_spell_choice_field_identity(
    field_name: str,
    field_prefix: str,
) -> tuple[str, int, int] | None:
    prefix = f"{field_prefix}_"
    if not field_name.startswith(prefix):
        return None
    parts = field_name[len(prefix):].split("_")
    if len(parts) != 3:
        return None
    category, spec_index, choice_index = parts
    if not spec_index.isdigit() or not choice_index.isdigit():
        return None
    return category, int(spec_index), int(choice_index)


def _parse_editor_spell_support_choice_field_identity(
    field_name: str,
    field_prefix: str,
) -> tuple[str, int, int] | None:
    prefix = f"{field_prefix}_"
    if not field_name.startswith(prefix):
        return None
    parts = field_name[len(prefix):].split("_")
    if len(parts) != 3:
        return None
    category, spec_index, choice_index = parts
    if not spec_index.isdigit() or not choice_index.isdigit():
        return None
    return category, int(spec_index), int(choice_index)


def _parse_editor_spell_support_replacement_field_identity(
    field_name: str,
    field_prefix: str,
) -> tuple[str, int, str, int] | None:
    prefix = f"{field_prefix}_replace_"
    if not field_name.startswith(prefix):
        return None
    parts = field_name[len(prefix):].split("_")
    if len(parts) != 4:
        return None
    category, spec_index, part, choice_index = parts
    if not spec_index.isdigit() or not choice_index.isdigit():
        return None
    return category, int(spec_index), part, int(choice_index)


def _infer_editor_additional_spell_choice_value(
    *,
    tracked_spell_payloads: list[dict[str, Any]],
    source_ref: str,
    field_name: str,
    field_prefix: str,
) -> str:
    identity = _parse_editor_additional_spell_choice_field_identity(field_name, field_prefix)
    if identity is None:
        return ""
    category, spec_index, choice_index = identity
    for payload in tracked_spell_payloads:
        if _payload_has_campaign_option_annotation(
            payload,
            annotation_key="campaign_option_sources",
            source_ref=source_ref,
            mode="additional_spell_choice",
            category=category,
            spec_index=spec_index,
            choice_index=choice_index,
        ):
            return _spell_payload_key(payload)
    return ""


def _infer_editor_spell_support_choice_value(
    *,
    tracked_spell_payloads: list[dict[str, Any]],
    source_ref: str,
    field_name: str,
    field_prefix: str,
) -> str:
    identity = _parse_editor_spell_support_choice_field_identity(field_name, field_prefix)
    if identity is None:
        return ""
    category, spec_index, choice_index = identity
    for payload in tracked_spell_payloads:
        if _payload_has_campaign_option_annotation(
            payload,
            annotation_key="campaign_option_sources",
            source_ref=source_ref,
            mode="spell_support_choice",
            category=category,
            spec_index=spec_index,
            choice_index=choice_index,
        ):
            return _spell_payload_key(payload)
    return ""


def _infer_editor_spell_manager_choice_value(
    *,
    tracked_spell_payloads: list[dict[str, Any]],
    source_ref: str,
    field_name: str,
    field_prefix: str,
) -> str:
    identity = _parse_editor_additional_spell_choice_field_identity(field_name, field_prefix)
    if identity is None:
        return ""
    category, spec_index, choice_index = identity
    for payload in tracked_spell_payloads:
        if _payload_has_campaign_option_annotation(
            payload,
            annotation_key="campaign_option_sources",
            source_ref=source_ref,
            mode="spell_manager_choice",
            category=category,
            spec_index=spec_index,
            choice_index=choice_index,
        ):
            return _spell_payload_key(payload)
    return ""


def _infer_editor_spell_support_replacement_value(
    *,
    tracked_spell_payloads: list[dict[str, Any]],
    spell_catalog: dict[str, Any],
    source_ref: str,
    field_name: str,
    field_prefix: str,
) -> str:
    identity = _parse_editor_spell_support_replacement_field_identity(field_name, field_prefix)
    if identity is None:
        return ""
    category, spec_index, part, choice_index = identity
    annotation_key = "campaign_option_replaced_by" if part == "from" else "campaign_option_sources"
    mode = "spell_support_replacement"
    for payload in tracked_spell_payloads:
        if _payload_has_campaign_option_annotation(
            payload,
            annotation_key=annotation_key,
            source_ref=source_ref,
            mode=mode,
            category=category,
            spec_index=spec_index,
            choice_index=choice_index,
        ):
            if part == "from":
                entry = _resolve_spell_payload_entry(payload, spell_catalog)
                if entry is not None:
                    return str(entry.entry_key or "").strip()
            return _spell_payload_key(payload)
    return ""


def _payload_has_campaign_option_annotation(
    payload: dict[str, Any],
    *,
    annotation_key: str,
    source_ref: str,
    mode: str,
    category: str,
    spec_index: int,
    choice_index: int,
) -> bool:
    for annotation in list(payload.get(annotation_key) or []):
        if not isinstance(annotation, dict):
            continue
        if str(annotation.get("source_ref") or "").strip() != source_ref:
            continue
        if str(annotation.get("mode") or "").strip() != mode:
            continue
        if str(annotation.get("category") or "").strip() != category:
            continue
        if int(annotation.get("spec_index") or 0) != spec_index:
            continue
        if int(annotation.get("choice_index") or 0) != choice_index:
            continue
        return True
    return False


def _campaign_option_tracked_spell_payloads(current_spellcasting: dict[str, Any] | None) -> list[dict[str, Any]]:
    spellcasting = dict(current_spellcasting or {})
    return [
        dict(payload)
        for payload in list(spellcasting.get("spells") or []) + list(spellcasting.get("campaign_option_replacement_bases") or [])
        if isinstance(payload, dict)
    ]


def _campaign_option_spell_map_key(
    spell_payload: dict[str, Any],
    spell_catalog: dict[str, Any],
) -> str:
    resolved_entry = _resolve_spell_payload_entry(spell_payload, spell_catalog)
    if resolved_entry is None:
        return _spell_payload_identity_key(spell_payload)
    return _spell_payload_identity_key(
        {
            **dict(spell_payload or {}),
            "systems_ref": _systems_ref_from_entry(resolved_entry),
        }
    )


def _merge_campaign_option_spell_payloads(
    existing_payload: dict[str, Any],
    incoming_payload: dict[str, Any],
) -> dict[str, Any]:
    existing = dict(existing_payload or {})
    incoming = dict(incoming_payload or {})

    def _payload_priority(payload: dict[str, Any]) -> tuple[bool, bool, bool]:
        systems_ref = dict(payload.get("systems_ref") or {})
        return (
            bool(payload.get("has_base_spell")),
            bool(str(systems_ref.get("entry_key") or "").strip()),
            bool(str(payload.get("class_row_id") or "").strip()),
        )

    if _payload_priority(incoming) > _payload_priority(existing):
        merged = dict(incoming)
    else:
        merged = dict(existing)

    base_candidates = [
        payload
        for payload in (existing, incoming)
        if bool(payload.get("has_base_spell"))
    ]
    base_payload = max(base_candidates, key=_payload_priority) if base_candidates else None
    merged["has_base_spell"] = bool(base_candidates)
    if base_payload is not None:
        for field_name, field_value in base_payload.items():
            if str(field_name).startswith("base_"):
                merged[field_name] = field_value
        base_class_row_id = str(base_payload.get("class_row_id") or "").strip()
        if base_class_row_id:
            merged["class_row_id"] = base_class_row_id

    for annotation_key in (
        "campaign_option_sources",
        "campaign_option_replaced_by",
    ):
        annotations = [
            dict(annotation)
            for source_payload in (existing, incoming)
            for annotation in list(source_payload.get(annotation_key) or [])
            if isinstance(annotation, dict)
        ]
        merged[annotation_key] = []
        for annotation in annotations:
            _add_campaign_option_source_annotation(
                merged,
                annotation_key=annotation_key,
                annotation=annotation,
            )
    return merged


def _character_total_level(definition: CharacterDefinition) -> int:
    return profile_total_level(definition.profile, default=1)


def _apply_campaign_option_spells_to_spellcasting(
    current_spellcasting: dict[str, Any] | None,
    *,
    existing_campaign_option_payloads: list[dict[str, Any]],
    selected_campaign_option_payloads: list[dict[str, Any]],
    spell_catalog: dict[str, Any],
    values: dict[str, str],
    current_level: int,
    selected_additional_spell_entries: list[dict[str, Any]] | None = None,
    selected_spell_support_entries: list[dict[str, Any]] | None = None,
    selected_spell_manager_entries: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    spellcasting = dict(current_spellcasting or {})
    spells_by_key: dict[str, dict[str, Any]] = {}
    for spell in _campaign_option_tracked_spell_payloads(spellcasting):
        payload = _normalize_spell_payload_for_campaign_option_tracking(spell)
        payload_key = _campaign_option_spell_map_key(payload, spell_catalog)
        if payload_key:
            existing_payload = spells_by_key.get(payload_key)
            spells_by_key[payload_key] = (
                _merge_campaign_option_spell_payloads(existing_payload, payload)
                if existing_payload is not None
                else payload
            )
    for payload in spells_by_key.values():
        _reset_spell_payload_to_base(payload)

    _apply_editor_legacy_campaign_option_grants(
        spells_by_key,
        selected_campaign_option_payloads=selected_campaign_option_payloads,
        spell_catalog=spell_catalog,
    )

    choice_fields: list[dict[str, Any]] = []
    replacement_fields: list[dict[str, Any]] = []
    for entry in list(selected_additional_spell_entries or []):
        choice_fields.extend(
            _apply_editor_additional_spell_grants_and_choices(
                spells_by_key,
                entry=entry,
                spell_catalog=spell_catalog,
                values=values,
                current_level=current_level,
            )
        )
    for entry in list(selected_spell_support_entries or []):
        choice_fields.extend(
            _apply_editor_spell_support_grants_and_choices(
                spells_by_key,
                entry=entry,
                spell_catalog=spell_catalog,
                values=values,
                current_level=current_level,
            )
        )
    for entry in list(selected_spell_manager_entries or []):
        choice_fields.extend(
            _apply_editor_spell_manager_grants_and_choices(
                spells_by_key,
                entry=entry,
                spell_catalog=spell_catalog,
                values=values,
                current_level=current_level,
            )
        )
    provisional_spell_payloads = list(spells_by_key.values())
    for entry in list(selected_spell_support_entries or []):
        replacement_fields.extend(
            _build_editor_spell_support_replacement_fields_for_entry(
                entry=entry,
                existing_spells=provisional_spell_payloads,
                spell_catalog=spell_catalog,
                values=values,
                current_level=current_level,
            )
        )
    if choice_fields or replacement_fields:
        _resolve_builder_choices(
            [{"title": "Spell Choices", "fields": choice_fields + replacement_fields}],
            values,
            strict=True,
        )
    for entry in list(selected_spell_support_entries or []):
        _apply_editor_spell_support_replacements(
            spells_by_key,
            entry=entry,
            spell_catalog=spell_catalog,
            values=values,
            current_level=current_level,
        )

    visible_spells: list[dict[str, Any]] = []
    hidden_spells: list[dict[str, Any]] = []
    for payload in spells_by_key.values():
        if list(payload.get("campaign_option_replaced_by") or []):
            hidden_spells.append(payload)
            continue
        if bool(payload.get("has_base_spell")) or list(payload.get("campaign_option_sources") or []):
            visible_spells.append(payload)
    spellcasting["spells"] = visible_spells
    if hidden_spells:
        spellcasting["campaign_option_replacement_bases"] = hidden_spells
    else:
        spellcasting.pop("campaign_option_replacement_bases", None)
    if "native_spell_grants" in dict(current_spellcasting or {}):
        # Legacy replay validates the submitted feature choices, but its base
        # metadata and aggregate marks cannot rewrite audited native rows.
        # Material changes to an existing legacy source need their own source
        # repair; an ordinary Edit Save must preserve exact role evidence.
        retained = deepcopy(dict(current_spellcasting or {}))
        originals = _campaign_option_tracked_spell_payloads(retained)
        original_keys = set()
        for original in originals:
            key = _campaign_option_spell_map_key(original, spell_catalog)
            replayed = spells_by_key.get(key)
            if not key or key in original_keys or replayed is None:
                raise CharacterEditValidationError("An existing native spell needs unambiguous source repair before editing.")
            original_keys.add(key)
            if any(_normalize_campaign_option_source_annotations(original.get(field_name))
                   != _normalize_campaign_option_source_annotations(replayed.get(field_name))
                   for field_name in ("campaign_option_sources", "campaign_option_replaced_by")):
                raise CharacterEditValidationError("An existing native spell grant or replacement changed. Use Source Repair for that source change.")
        retained["spells"] = deepcopy(list(retained.get("spells") or [])) + [deepcopy(row)
            for row in visible_spells if _campaign_option_spell_map_key(row, spell_catalog) not in original_keys]
        new_hidden = [deepcopy(row) for row in hidden_spells
            if _campaign_option_spell_map_key(row, spell_catalog) not in original_keys]
        if new_hidden:
            prior_hidden = retained.get("campaign_option_replacement_bases", [])
            if not isinstance(prior_hidden, list):
                raise CharacterEditValidationError("An existing native replacement record needs source repair before editing.")
            retained["campaign_option_replacement_bases"] = deepcopy(prior_hidden) + new_hidden
        return retained
    return spellcasting


def _apply_editor_legacy_campaign_option_grants(
    spells_by_key: dict[str, dict[str, Any]],
    *,
    selected_campaign_option_payloads: list[dict[str, Any]],
    spell_catalog: dict[str, Any],
) -> None:
    for spell_grant in _iter_campaign_option_spell_grants(selected_campaign_option_payloads):
        _add_editor_campaign_option_spell(
            spells_by_key,
            selected_value=str(spell_grant.get("value") or "").strip(),
            spell_catalog=spell_catalog,
            annotation={
                "source_ref": str(spell_grant.get("source_ref") or "").strip(),
                "mode": "legacy_grant",
                "mark": str(spell_grant.get("mark") or "").strip(),
                "always_prepared": bool(spell_grant.get("always_prepared")),
                "ritual": bool(spell_grant.get("ritual")),
            },
            mark=str(spell_grant.get("mark") or "").strip(),
            is_always_prepared=bool(spell_grant.get("always_prepared")),
            is_ritual=bool(spell_grant.get("ritual")),
        )


def _apply_editor_additional_spell_grants_and_choices(
    spells_by_key: dict[str, dict[str, Any]],
    *,
    entry: dict[str, Any],
    spell_catalog: dict[str, Any],
    values: dict[str, str],
    current_level: int,
) -> list[dict[str, Any]]:
    feature_entries = [{"campaign_option": dict(entry.get("campaign_option") or {})}]
    source_ref = str(entry.get("source_ref") or "").strip()
    field_prefix = str(entry.get("field_prefix") or "").strip()
    for selected_value in _automatic_known_spell_values(
        selected_class=None,
        selected_subclass=None,
        target_level=current_level,
        feature_entries=feature_entries,
    ):
        _add_editor_campaign_option_spell(
            spells_by_key,
            selected_value=selected_value,
            spell_catalog=spell_catalog,
            annotation={
                "source_ref": source_ref,
                "mode": "additional_spell_grant",
                "category": "known",
            },
            bonus_known=True,
        )
    for selected_value in _automatic_prepared_spell_values(
        selected_class=None,
        selected_subclass=None,
        target_level=current_level,
        feature_entries=feature_entries,
    ):
        _add_editor_campaign_option_spell(
            spells_by_key,
            selected_value=selected_value,
            spell_catalog=spell_catalog,
            annotation={
                "source_ref": source_ref,
                "mode": "additional_spell_grant",
                "category": "prepared",
                "always_prepared": True,
            },
            is_always_prepared=True,
        )
    for spell_grant in _automatic_innate_spell_values(
        selected_class=None,
        selected_subclass=None,
        target_level=current_level,
        feature_entries=feature_entries,
    ):
        _add_editor_campaign_option_spell(
            spells_by_key,
            selected_value=str(spell_grant.get("name") or "").strip(),
            spell_catalog=spell_catalog,
            annotation={
                "source_ref": source_ref,
                "mode": "additional_spell_grant",
                "category": "granted",
                "mark": str(spell_grant.get("mark") or "").strip(),
                "ritual": bool(spell_grant.get("is_ritual")),
            },
            mark=str(spell_grant.get("mark") or "").strip(),
            is_ritual=bool(spell_grant.get("is_ritual")),
        )

    choice_fields = _build_editor_additional_spell_choice_fields_for_entry(
        entry=entry,
        spell_catalog=spell_catalog,
        values=values,
        current_level=current_level,
    )
    for field in choice_fields:
        selected_value = str(values.get(str(field.get("name") or "")) or "").strip()
        if not selected_value:
            continue
        identity = _parse_editor_additional_spell_choice_field_identity(
            str(field.get("name") or ""),
            field_prefix,
        )
        category, spec_index, choice_index = identity or ("", 0, 0)
        _add_editor_campaign_option_spell(
            spells_by_key,
            selected_value=selected_value,
            spell_catalog=spell_catalog,
            annotation={
                "source_ref": source_ref,
                "mode": "additional_spell_choice",
                "category": category,
                "spec_index": spec_index,
                "choice_index": choice_index,
                "mark": str(field.get("spell_mark") or "").strip(),
                "always_prepared": bool(field.get("spell_is_always_prepared")),
                "ritual": bool(field.get("spell_is_ritual")),
            },
            mark=str(field.get("spell_mark") or "").strip(),
            is_always_prepared=bool(field.get("spell_is_always_prepared")),
            is_ritual=bool(field.get("spell_is_ritual")),
            bonus_known=str(category or "").strip() == "known",
        )
    return choice_fields


def _build_editor_additional_spell_choice_fields_for_entry(
    *,
    entry: dict[str, Any],
    spell_catalog: dict[str, Any],
    values: dict[str, str],
    current_level: int,
) -> list[dict[str, Any]]:
    option = dict(entry.get("campaign_option") or {})
    return _build_editor_additional_spell_choice_fields(
        additional_spells=list(option.get("additional_spells") or []),
        spell_catalog=spell_catalog,
        values=values,
        field_prefix=str(entry.get("field_prefix") or "").strip(),
        current_level=current_level,
    )


def _apply_editor_spell_support_grants_and_choices(
    spells_by_key: dict[str, dict[str, Any]],
    *,
    entry: dict[str, Any],
    spell_catalog: dict[str, Any],
    values: dict[str, str],
    current_level: int,
) -> list[dict[str, Any]]:
    feature_entries = [{"campaign_option": dict(entry.get("campaign_option") or {})}]
    source_ref = str(entry.get("source_ref") or "").strip()
    field_prefix = str(entry.get("field_prefix") or "").strip()
    for grant in _automatic_spell_support_grants(
        selected_class=None,
        selected_subclass=None,
        target_level=current_level,
        feature_entries=feature_entries,
    ):
        _add_editor_campaign_option_spell(
            spells_by_key,
            selected_value=str(grant.get("value") or "").strip(),
            spell_catalog=spell_catalog,
            annotation={
                "source_ref": source_ref,
                "mode": "spell_support_grant",
                "mark": str(grant.get("mark") or "").strip(),
                "always_prepared": bool(grant.get("always_prepared")),
                "ritual": bool(grant.get("ritual")),
            },
            mark=str(grant.get("mark") or "").strip(),
            is_always_prepared=bool(grant.get("always_prepared")),
            is_ritual=bool(grant.get("ritual")),
            bonus_known=bool(grant.get("bonus_known")),
            support_kwargs=_spell_payload_support_kwargs(grant),
        )

    choice_fields = _build_spell_support_choice_fields(
        selected_class=None,
        selected_subclass=None,
        spell_catalog=spell_catalog,
        target_level=current_level,
        values=values,
        field_prefix=field_prefix,
        group_key_prefix=field_prefix,
        feature_entries=feature_entries,
    )
    for field in choice_fields:
        selected_value = str(values.get(str(field.get("name") or "")) or "").strip()
        if not selected_value:
            continue
        identity = _parse_editor_spell_support_choice_field_identity(str(field.get("name") or ""), field_prefix)
        category, spec_index, choice_index = identity or ("", 0, 0)
        _add_editor_campaign_option_spell(
            spells_by_key,
            selected_value=selected_value,
            spell_catalog=spell_catalog,
            annotation={
                "source_ref": source_ref,
                "mode": "spell_support_choice",
                "category": category,
                "spec_index": spec_index,
                "choice_index": choice_index,
                "mark": str(field.get("spell_mark") or "").strip(),
                "always_prepared": bool(field.get("spell_is_always_prepared")),
                "ritual": bool(field.get("spell_is_ritual")),
            },
            mark=str(field.get("spell_mark") or "").strip(),
            is_always_prepared=bool(field.get("spell_is_always_prepared")),
            is_ritual=bool(field.get("spell_is_ritual")),
            bonus_known=str(category or "").strip() == "known",
            support_kwargs=_spell_payload_support_kwargs(field),
        )
    return choice_fields


def _apply_editor_spell_manager_grants_and_choices(
    spells_by_key: dict[str, dict[str, Any]],
    *,
    entry: dict[str, Any],
    spell_catalog: dict[str, Any],
    values: dict[str, str],
    current_level: int,
) -> list[dict[str, Any]]:
    feature_entries = [_editor_spell_manager_feature_entry(entry)]
    source_ref = str(entry.get("source_ref") or "").strip()
    field_prefix_base = str(entry.get("field_prefix") or "").strip()
    for grant in _automatic_campaign_feature_spell_manager_grants(
        feature_entries=feature_entries,
        values=values,
        field_prefix_base=field_prefix_base,
    ):
        _add_editor_campaign_option_spell(
            spells_by_key,
            selected_value=str(grant.get("name") or "").strip(),
            spell_catalog=spell_catalog,
            annotation={
                "source_ref": source_ref,
                "mode": "spell_manager_grant",
            },
            bonus_known=True,
            support_kwargs=_spell_payload_support_kwargs(grant),
        )

    choice_fields = _build_campaign_feature_spell_manager_fields(
        feature_entries=feature_entries,
        spell_catalog=spell_catalog,
        values=values,
        field_prefix_base=field_prefix_base,
    )
    field_prefix = _editor_spell_manager_built_field_prefix(choice_fields)
    for field in choice_fields:
        if str(field.get("kind") or "").strip() == "campaign_spell_source":
            continue
        selected_value = str(values.get(str(field.get("name") or "")) or "").strip()
        if not selected_value:
            continue
        identity = _parse_editor_additional_spell_choice_field_identity(str(field.get("name") or ""), field_prefix)
        category, spec_index, choice_index = identity or ("", 0, 0)
        _add_editor_campaign_option_spell(
            spells_by_key,
            selected_value=selected_value,
            spell_catalog=spell_catalog,
            annotation={
                "source_ref": source_ref,
                "mode": "spell_manager_choice",
                "category": category,
                "spec_index": spec_index,
                "choice_index": choice_index,
                "mark": str(field.get("spell_mark") or "").strip(),
                "always_prepared": bool(field.get("spell_is_always_prepared")),
                "ritual": bool(field.get("spell_is_ritual")),
            },
            mark=str(field.get("spell_mark") or "").strip(),
            is_always_prepared=bool(field.get("spell_is_always_prepared")),
            is_ritual=bool(field.get("spell_is_ritual")),
            bonus_known=str(category or "").strip() == "known",
            support_kwargs=_spell_payload_support_kwargs(field),
        )
    return choice_fields


def _build_editor_spell_support_replacement_fields_for_entry(
    *,
    entry: dict[str, Any],
    existing_spells: list[dict[str, Any]],
    spell_catalog: dict[str, Any],
    values: dict[str, str],
    current_level: int,
) -> list[dict[str, Any]]:
    return _build_spell_support_replacement_fields(
        existing_spells=existing_spells,
        selected_class=None,
        selected_subclass=None,
        spell_catalog=spell_catalog,
        target_level=current_level,
        values=values,
        field_prefix=str(entry.get("field_prefix") or "").strip(),
        feature_entries=[{"campaign_option": dict(entry.get("campaign_option") or {})}],
    )


def _apply_editor_spell_support_replacements(
    spells_by_key: dict[str, dict[str, Any]],
    *,
    entry: dict[str, Any],
    spell_catalog: dict[str, Any],
    values: dict[str, str],
    current_level: int,
) -> None:
    replacement_fields = _build_editor_spell_support_replacement_fields_for_entry(
        entry=entry,
        existing_spells=list(spells_by_key.values()),
        spell_catalog=spell_catalog,
        values=values,
        current_level=current_level,
    )
    source_ref = str(entry.get("source_ref") or "").strip()
    field_prefix = str(entry.get("field_prefix") or "").strip()
    replacement_specs: dict[tuple[str, int, int], dict[str, Any]] = {}
    for field in replacement_fields:
        identity = _parse_editor_spell_support_replacement_field_identity(str(field.get("name") or ""), field_prefix)
        if identity is None:
            continue
        category, spec_index, _, choice_index = identity
        replacement_specs[(category, spec_index, choice_index)] = {
            "mark": str(field.get("spell_mark") or "").strip(),
            "always_prepared": bool(field.get("spell_is_always_prepared")),
            "ritual": bool(field.get("spell_is_ritual")),
        }
    for field in replacement_fields:
        field_name = str(field.get("name") or "").strip()
        identity = _parse_editor_spell_support_replacement_field_identity(field_name, field_prefix)
        if identity is None:
            continue
        category, spec_index, part, choice_index = identity
        if part != "from":
            continue
        replacement_from = str(values.get(field_name) or "").strip()
        to_field_name = str(field.get("paired_field_name") or "").strip()
        replacement_to = str(values.get(to_field_name) or "").strip()
        if not replacement_from or not replacement_to:
            continue
        replacement_entry = _resolve_spell_entry(replacement_from, spell_catalog)
        if replacement_entry is not None:
            payload_keys = [
                _campaign_option_spell_map_key(
                    {
                        "name": replacement_from,
                        "systems_ref": _systems_ref_from_entry(replacement_entry),
                    },
                    spell_catalog,
                )
            ]
        else:
            payload_keys = [
                _spell_payload_identity_key(
                    {"systems_ref": {"slug": replacement_from}}
                ),
                _spell_payload_identity_key({"name": replacement_from}),
            ]
        payload = next(
            (
                spells_by_key[payload_key]
                for payload_key in payload_keys
                if payload_key in spells_by_key
            ),
            None,
        )
        if payload is not None:
            _add_campaign_option_source_annotation(
                payload,
                annotation_key="campaign_option_replaced_by",
                annotation={
                    "source_ref": source_ref,
                    "mode": "spell_support_replacement",
                    "category": category,
                    "spec_index": spec_index,
                    "choice_index": choice_index,
                },
            )
        replacement_metadata = dict(replacement_specs.get((category, spec_index, choice_index)) or {})
        _add_editor_campaign_option_spell(
            spells_by_key,
            selected_value=replacement_to,
            spell_catalog=spell_catalog,
            annotation={
                "source_ref": source_ref,
                "mode": "spell_support_replacement",
                "category": category,
                "spec_index": spec_index,
                "choice_index": choice_index,
                "mark": str(replacement_metadata.get("mark") or "").strip(),
                "always_prepared": bool(replacement_metadata.get("always_prepared")),
                "ritual": bool(replacement_metadata.get("ritual")),
            },
            mark=str(replacement_metadata.get("mark") or "").strip(),
            is_always_prepared=bool(replacement_metadata.get("always_prepared")),
            is_ritual=bool(replacement_metadata.get("ritual")),
            bonus_known=category == "known",
        )


def _add_editor_campaign_option_spell(
    spells_by_key: dict[str, dict[str, Any]],
    *,
    selected_value: str,
    spell_catalog: dict[str, Any],
    annotation: dict[str, Any],
    mark: str = "",
    is_always_prepared: bool = False,
    is_ritual: bool = False,
    bonus_known: bool = False,
    support_kwargs: dict[str, Any] | None = None,
) -> None:
    clean_value = str(selected_value or "").strip()
    if not clean_value:
        return
    spell_entry = _resolve_spell_entry(clean_value, spell_catalog)
    normalized_support_kwargs = dict(support_kwargs or {})
    payload_key = _spell_payload_map_key(
        {
            "systems_ref": _systems_ref_from_entry(spell_entry),
            "name": clean_value,
            **normalized_support_kwargs,
        }
    )
    if not payload_key:
        return
    existed_before = payload_key in spells_by_key
    if bonus_known:
        _add_bonus_known_spell_to_payloads(
            spells_by_key,
            selected_value=clean_value,
            spell_catalog=spell_catalog,
            **normalized_support_kwargs,
        )
    else:
        _add_spell_to_payloads(
            spells_by_key,
            selected_value=clean_value,
            spell_catalog=spell_catalog,
            mark=mark,
            is_always_prepared=is_always_prepared,
            is_ritual=is_ritual,
            **normalized_support_kwargs,
        )
    payload = spells_by_key.get(payload_key)
    if payload is None:
        return
    if not existed_before:
        payload["base_mark"] = ""
        payload["base_is_always_prepared"] = False
        payload["base_is_bonus_known"] = False
        payload["base_is_ritual"] = bool(dict((spell_entry.metadata if spell_entry is not None else {}) or {}).get("ritual"))
        payload["has_base_spell"] = False
    _add_campaign_option_source_annotation(
        payload,
        annotation_key="campaign_option_sources",
        annotation=annotation,
    )


def _normalize_spell_payload_for_campaign_option_tracking(spell_payload: dict[str, Any]) -> dict[str, Any]:
    payload = dict(spell_payload or {})
    payload["base_mark"] = str(
        payload.get("base_mark")
        if "base_mark" in payload
        else payload.get("mark", "")
    ).strip()
    payload["base_is_always_prepared"] = bool(
        payload.get("base_is_always_prepared")
        if "base_is_always_prepared" in payload
        else payload.get("is_always_prepared")
    )
    payload["base_is_bonus_known"] = bool(
        payload.get("base_is_bonus_known")
        if "base_is_bonus_known" in payload
        else payload.get("is_bonus_known")
    )
    payload["base_is_ritual"] = bool(
        payload.get("base_is_ritual")
        if "base_is_ritual" in payload
        else payload.get("is_ritual")
    )
    payload["has_base_spell"] = bool(
        payload.get("has_base_spell")
        if "has_base_spell" in payload
        else True
    )
    payload["campaign_option_sources"] = [
        dict(source)
        for source in _normalize_campaign_option_source_annotations(payload.get("campaign_option_sources"))
    ]
    payload["campaign_option_replaced_by"] = [
        dict(source)
        for source in _normalize_campaign_option_source_annotations(payload.get("campaign_option_replaced_by"))
    ]
    return payload


def _reset_spell_payload_to_base(payload: dict[str, Any]) -> None:
    payload["mark"] = str(payload.get("base_mark") or "").strip()
    payload["is_always_prepared"] = bool(payload.get("base_is_always_prepared"))
    payload["is_bonus_known"] = bool(payload.get("base_is_bonus_known"))
    payload["is_ritual"] = bool(payload.get("base_is_ritual"))
    payload["campaign_option_sources"] = []
    payload["campaign_option_replaced_by"] = []
    if payload.get("item_spell_review_only") or payload.get("spell_source_review_only"):
        _quarantine_reviewed_spell_entitlement(payload)


def _normalize_campaign_option_source_annotations(value: Any) -> list[dict[str, Any]]:
    annotations: list[dict[str, Any]] = []
    for raw_annotation in list(value or []):
        if not isinstance(raw_annotation, dict):
            continue
        annotations.append(
            {
                "source_ref": str(raw_annotation.get("source_ref") or "").strip(),
                "mode": str(raw_annotation.get("mode") or "").strip(),
                "category": str(raw_annotation.get("category") or "").strip(),
                "spec_index": int(raw_annotation.get("spec_index") or 0),
                "choice_index": int(raw_annotation.get("choice_index") or 0),
                "mark": str(raw_annotation.get("mark") or "").strip(),
                "always_prepared": bool(raw_annotation.get("always_prepared")),
                "ritual": bool(raw_annotation.get("ritual")),
            }
        )
    return [annotation for annotation in annotations if annotation.get("source_ref")]


def _campaign_option_source_marker(annotation: dict[str, Any]) -> tuple[str, str, str, int, int, str, bool, bool]:
    return (
        str(annotation.get("source_ref") or "").strip(),
        str(annotation.get("mode") or "").strip(),
        str(annotation.get("category") or "").strip(),
        int(annotation.get("spec_index") or 0),
        int(annotation.get("choice_index") or 0),
        str(annotation.get("mark") or "").strip(),
        bool(annotation.get("always_prepared")),
        bool(annotation.get("ritual")),
    )


def _add_campaign_option_source_annotation(
    payload: dict[str, Any],
    *,
    annotation_key: str,
    annotation: dict[str, Any],
) -> None:
    normalized_entries = _normalize_campaign_option_source_annotations([annotation]) if annotation else []
    normalized_annotation = dict(normalized_entries[0]) if normalized_entries else {}
    if not normalized_annotation:
        return
    existing_annotations = [
        dict(source)
        for source in _normalize_campaign_option_source_annotations(payload.get(annotation_key))
    ]
    marker = _campaign_option_source_marker(normalized_annotation)
    seen = {_campaign_option_source_marker(source) for source in existing_annotations}
    if marker not in seen:
        existing_annotations.append(normalized_annotation)
    payload[annotation_key] = existing_annotations


def _iter_campaign_option_spell_grants(option_payloads: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grants: list[dict[str, Any]] = []
    for option in list(option_payloads or []):
        source_ref = str(option.get("page_ref") or option.get("title") or option.get("display_name") or "").strip()
        if not source_ref:
            continue
        for grant in list(option.get("spells") or []):
            payload = dict(grant or {})
            value = str(payload.get("value") or "").strip()
            if not value:
                continue
            always_prepared, ritual = campaign_option_spell_grant_flags(payload)
            grants.append(
                {
                    "source_ref": source_ref,
                    "value": value,
                    "mark": str(payload.get("mark") or "").strip(),
                    "always_prepared": always_prepared,
                    "ritual": ritual,
                    **_spell_payload_support_kwargs(payload),
                }
            )
    return grants


def _dedupe_casefold_values(values: list[str]) -> list[str]:
    deduped: list[str] = []
    seen: set[str] = set()
    for value in list(values or []):
        clean_value = str(value or "").strip()
        normalized_value = normalize_lookup(clean_value)
        if not clean_value or normalized_value in seen:
            continue
        seen.add(normalized_value)
        deduped.append(clean_value)
    return deduped


def _subtract_casefold_values(values: list[str], removals: list[str]) -> list[str]:
    removal_keys = {
        normalize_lookup(value)
        for value in list(removals or [])
        if str(value or "").strip()
    }
    return [
        str(value).strip()
        for value in list(values or [])
        if str(value or "").strip() and normalize_lookup(value) not in removal_keys
    ]


def _manual_feature_tracker_id(feature_id: str) -> str:
    return f"{CUSTOM_FEATURE_TRACKER_PREFIX}:{feature_id}"


def _build_manual_feature_resource_template(
    *,
    tracker_id: str,
    feature_name: str,
    max_value: int,
    reset_on: str,
    existing_template: dict[str, Any] | None,
    display_order: int,
) -> dict[str, Any]:
    current_template = dict(existing_template or {})
    clean_reset_on = _normalize_resource_reset_on(reset_on)
    return {
        "id": tracker_id,
        "label": feature_name,
        "category": "custom_feature",
        "initial_current": min(
            int(current_template.get("initial_current") or max_value),
            int(max_value),
        ),
        "max": int(max_value),
        "reset_on": clean_reset_on,
        "reset_to": "max" if clean_reset_on in {"short_rest", "long_rest"} else "unchanged",
        "rest_behavior": "confirm_before_reset" if clean_reset_on in {"short_rest", "long_rest"} else "manual_only",
        "notes": str(current_template.get("notes") or "").strip(),
        "display_order": int(display_order),
    }


def _build_campaign_page_options(
    campaign_page_records: list[Any],
    *,
    field_kind: str,
    include_page_refs: set[str] | None = None,
) -> list[dict[str, Any]]:
    normalized_include_page_refs = {
        (str(value.get("page_ref") or value.get("slug") or "").strip() if isinstance(value, dict) else str(value or "").strip())
        for value in set(include_page_refs or set())
        if (str(value.get("page_ref") or value.get("slug") or "").strip() if isinstance(value, dict) else str(value or "").strip())
    }
    options: list[dict[str, Any]] = []
    for record in list(campaign_page_records or []):
        page_ref = _extract_page_ref_value(getattr(record, "page_ref", ""))
        page = getattr(record, "page", None)
        if not page_ref or page is None:
            continue
        title = str(getattr(page, "title", "") or "").strip() or page_ref
        section = str(getattr(page, "section", "") or "").strip()
        subsection = str(getattr(page, "subsection", "") or "").strip()
        campaign_option = build_campaign_page_character_option(
            record,
            default_kind="item" if section == CAMPAIGN_ITEMS_SECTION else "feature",
        )
        if (
            page_ref not in normalized_include_page_refs
            and not _campaign_page_option_allowed_for_linked_field(
                record,
                field_kind=field_kind,
                campaign_option=campaign_option,
            )
        ):
            continue
        option_title = str((campaign_option or {}).get("display_name") or title).strip() or title
        label_parts = [option_title]
        if section:
            if subsection:
                label_parts.append(f"{section} / {subsection}")
            else:
                label_parts.append(section)
        options.append(
            {
                "value": page_ref,
                "label": " | ".join(label_parts),
                "title": option_title,
                "campaign_option": dict(campaign_option or {}) or None,
                "record": record,
            }
        )
    return options


def _build_campaign_page_lookup(
    campaign_page_records: list[Any],
    *,
    field_kind: str,
    include_page_refs: set[str] | None = None,
) -> dict[str, dict[str, Any]]:
    lookup: dict[str, dict[str, Any]] = {}
    for option in _build_campaign_page_options(
        campaign_page_records,
        field_kind=field_kind,
        include_page_refs=include_page_refs,
    ):
        page_ref = str(option.get("value") or "").strip()
        if not page_ref:
            continue
        lookup[page_ref] = {
            "page_ref": page_ref,
            "label": str(option.get("label") or page_ref),
            "title": str(option.get("title") or page_ref),
            "campaign_option": dict(option.get("campaign_option") or {}) or None,
            "record": option.get("record"),
        }
    return lookup


def _extract_page_ref_value(payload: Any) -> str:
    if isinstance(payload, dict):
        return str(payload.get("page_ref") or payload.get("slug") or "").strip()
    return str(payload or "").strip()


def _normalize_selected_campaign_page_ref(
    raw_value: Any,
    campaign_page_lookup: dict[str, dict[str, Any]],
) -> str:
    page_ref = _extract_page_ref_value(raw_value)
    if not page_ref:
        return ""
    if page_ref not in campaign_page_lookup:
        raise CharacterEditValidationError("Choose a valid linked campaign page.")
    return page_ref


def _join_multiline_values(values: list[str]) -> str:
    return "\n".join(str(value).strip() for value in list(values or []) if str(value).strip())


def _parse_multiline_values(raw_value: str) -> list[str]:
    values: list[str] = []
    seen: set[str] = set()
    for line in str(raw_value or "").replace("\r", "").split("\n"):
        for fragment in str(line).split(","):
            value = str(fragment).strip()
            normalized_value = value.casefold()
            if not value or normalized_value in seen:
                continue
            seen.add(normalized_value)
            values.append(value)
    return values


def _parse_manual_item_quantity(raw_value: str) -> int:
    if not str(raw_value or "").strip():
        return 1
    try:
        quantity = int(str(raw_value).strip())
    except ValueError as exc:
        raise CharacterEditValidationError("Custom equipment quantities must be whole numbers.") from exc
    if quantity < 0:
        raise CharacterEditValidationError("Custom equipment quantities cannot be negative.")
    return quantity


def _parse_optional_nonnegative_integer(raw_value: str, *, field_label: str) -> int | None:
    clean_value = str(raw_value or "").strip()
    if not clean_value:
        return None
    try:
        value = int(clean_value)
    except ValueError as exc:
        raise CharacterEditValidationError(f"The {field_label} must be a whole number.") from exc
    if value < 0:
        raise CharacterEditValidationError(f"The {field_label} cannot be negative.")
    return value


def _parse_optional_integer(raw_value: str, *, field_label: str) -> int | None:
    clean_value = str(raw_value or "").strip()
    if not clean_value:
        return None
    try:
        return int(clean_value)
    except ValueError as exc:
        raise CharacterEditValidationError(f"The {field_label} must be a whole number.") from exc


def _recoverable_penalty_target_value(penalty: dict[str, Any]) -> str:
    kind = str(penalty.get("kind") or "").strip()
    if kind == "max_hp":
        return "max_hp"
    if kind == "ability_score":
        ability_key = str(penalty.get("ability_key") or "").strip().lower()
        if ability_key:
            return f"ability_score:{ability_key}"
    return ""


def _parse_recoverable_penalty_target(raw_value: str) -> tuple[str, str]:
    clean_value = str(raw_value or "").strip().lower()
    if clean_value == "max_hp":
        return "max_hp", ""
    if clean_value.startswith("ability_score:"):
        ability_key = clean_value.split(":", 1)[1].strip()
        if ability_key in {"str", "dex", "con", "int", "wis", "cha"}:
            return "ability_score", ability_key
    raise CharacterEditValidationError("Choose a valid recoverable-penalty target.")


def _parse_recoverable_penalties(
    values: dict[str, str],
    *,
    existing_penalties: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    used_ids = {
        str(entry.get("id") or "").strip()
        for entry in list(existing_penalties or [])
        if str(entry.get("id") or "").strip()
    }
    embedded_hp_ids = {
        entry["id"] for entry in existing_penalties or []
        if entry["kind"] == "max_hp" and entry.get("application") != RECOVERABLE_HP_APPLICATION_EFFECTIVE
    }
    penalties: list[dict[str, Any]] = []
    for index in _editor_row_indices(values, "recoverable_penalty"):
        raw_id = str(values.get(f"recoverable_penalty_id_{index}") or "").strip()
        source = str(values.get(f"recoverable_penalty_source_{index}") or "").strip()
        target = str(values.get(f"recoverable_penalty_target_{index}") or "").strip()
        amount_text = str(values.get(f"recoverable_penalty_amount_{index}") or "").strip()
        notes = str(values.get(f"recoverable_penalty_notes_{index}") or "")
        # The hidden identity does not keep a visibly cleared penalty alive.
        has_content = bool(source or target or amount_text or notes.strip())
        if not has_content:
            continue
        if not source:
            raise CharacterEditValidationError("Each recoverable penalty needs a source label.")
        if not target:
            raise CharacterEditValidationError("Each recoverable penalty needs a target.")
        amount = _parse_optional_nonnegative_integer(
            amount_text,
            field_label=f"recoverable penalty amount for '{source}'",
        )
        if amount is None or amount <= 0:
            raise CharacterEditValidationError("Each recoverable penalty needs a positive amount.")
        kind, ability_key = _parse_recoverable_penalty_target(target)
        penalty_id = raw_id or _build_unique_manual_id("recoverable-penalty", source, used_ids)
        used_ids.add(penalty_id)
        penalty = {
            "id": penalty_id,
            "kind": kind,
            "amount": amount,
            "source": source,
            "notes": notes.strip(),
        }
        if ability_key:
            penalty["ability_key"] = ability_key
        if kind == "max_hp" and raw_id not in embedded_hp_ids:
            penalty["application"] = RECOVERABLE_HP_APPLICATION_EFFECTIVE
        penalties.append(penalty)
    return penalties


def _parse_stat_adjustments(values: dict[str, str]) -> dict[str, int]:
    adjustments: dict[str, int] = {}
    for key, label, _ in STAT_ADJUSTMENT_FIELDS:
        value = _parse_optional_integer(values.get(f"stat_adjustment_{key}") or "", field_label=label.lower())
        if value:
            adjustments[key] = value
    return adjustments


def _normalize_activation_type(raw_value: Any) -> str:
    value = str(raw_value or "passive").strip().lower()
    return value if value in VALID_FEATURE_ACTIVATION_TYPES else "passive"


def _normalize_resource_reset_on(raw_value: Any) -> str:
    value = str(raw_value or "manual").strip().lower()
    return value if value in VALID_FEATURE_RESOURCE_RESET_TYPES else "manual"


def _build_unique_manual_id(prefix: str, name: str, used_ids: set[str]) -> str:
    base = slugify(name) or prefix
    candidate = f"{prefix}-{base}"
    index = 2
    while candidate in used_ids:
        candidate = f"{prefix}-{base}-{index}"
        index += 1
    return candidate


def _editor_row_indices(values: dict[str, str], prefix: str, *, minimum: int = 0) -> list[int]:
    pattern = re.compile(rf"{re.escape(prefix)}_[a-z_]+_([1-9][0-9]*)")
    indices = set(range(1, minimum + 1))
    for name in values:
        match = pattern.fullmatch(str(name))
        if match is not None:
            try:
                indices.add(int(match[1]))
            except ValueError:
                continue
    return sorted(indices)
