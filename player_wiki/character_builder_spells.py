from __future__ import annotations

import re
from copy import deepcopy
from dataclasses import replace
from typing import Any, Callable

from .character_builder_choices import (
    _coerce_ability_scores,
    _feat_field_name,
    _resolve_builder_choices,
    CharacterBuildError,
)
from .character_builder_constants import (
    ABILITY_LABELS,
    DEFAULT_ABILITY_SCORE,
    SPELL_ACCESS_RESET_LABELS,
    SPELL_ACCESS_TYPE_AT_WILL,
    SPELL_ACCESS_TYPE_FREE_CAST,
    SUPPORTED_FREE_CAST_FEAT_SPELLS,
    SYSTEMS_OPTION_PREFIX,
)
from .character_builder_equipment import (
    _ability_modifier,
    _dedupe_preserve_order,
    _humanize_words,
    _MERGE_NAME_ALIASES,
    _merge_name_candidates,
    _normalize_explicit_link_identity,
    _normalize_page_ref_payload,
    _systems_ref_from_entry,
)
from .character_builder_foundation import (
    _choice_option,
    _clean_embedded_text,
    _entry_campaign_option,
    _entry_option_slug,
    _entry_option_source_id,
    _entry_page_ref,
    _spellcasting_mode_for_class,
)
from .character_builder_selected_choices import _selected_campaign_option_payloads
from .character_builder_spell_rules import (
    _load_phb_level_one_spell_lists,
    _prepared_spell_count_for_level,
    _prepared_spell_formula_ability_key,
    _spell_list_class_name_for_class,
    _spell_progression_value,
    _spell_slot_progression_for_class_level,
)
from .character_campaign_options import collect_campaign_option_spell_grants
from .character_catalog_operations import (
    catalog_aux,
    catalog_field,
    catalog_index,
    catalog_record,
    catalog_rows,
    catalog_snapshot,
)
from .character_source_matrix import PHB_SOURCE_ID
from .character_models import CharacterDefinition
from .character_spell_grants import (
    canonical_digest,
    GrantContractError,
    has_native_grants,
    publication_identity,
)
from .item_spell_support import parse_item_spell_support
from .repository import (
    normalize_lookup,
    slugify,
)
from .systems_models import SystemsEntryRecord

__all__ = [
    '_build_spell_options_for_class_level',
    '_spell_entry_matches_class_list',
    '_build_spell_options_for_class_levels',
    '_dedupe_campaign_spell_sources',
    "_assign_spell_payload_class_rows",
    "_derive_spell_source_rows",
    "_feat_spell_choice_field_name",
    "_feat_spell_block_options",
    "_structured_spell_manager_option_value",
    "_structured_spell_manager_source_options",
    "_selected_structured_spell_manager_config",
    "_structured_spell_manager_source_row_payload",
    "_structured_spell_manager_payload",
    "_build_feat_spell_source_field",
    "_selected_feat_additional_spell_blocks",
    "_supported_feat_spell_config",
    "_supported_feat_spell_source_options",
    "_selected_supported_feat_spell_config",
    "_supported_feat_spell_source_row_payload",
    "_supported_feat_spell_automatic_grants",
    "_supported_feat_spell_manager_payload",
    "_build_spell_choice_fields",
    "_build_level_one_spell_support_replacement_fields",
    "_build_level_up_spell_choice_fields",
    "_build_level_up_known_spell_replacement_fields",
    "_build_spell_options_from_payload_keys",
    "_build_level_up_spell_payloads",
    "_level_up_slot_progression_for_class",
    "_build_level_one_spell_payloads",
    "_spell_payload_key",
    "_spell_payload_identity_key",
    "_spell_payload_class_row_id",
    "_spell_payload_source_row_id",
    "_spell_payload_management_row",
    "_spell_payload_management_row_id",
    "_spell_payload_management_scope_key",
    "_spell_access_payload",
    "_spell_access_badge_label",
    "_spell_source_support_payload",
    "_merge_spell_support_kwargs",
    "_spell_support_support_kwargs",
    "_spell_payload_support_kwargs",
    "_apply_spell_payload_support_metadata",
    "_spell_payload_map_key",
    "_spell_lookup_key",
    "_spell_selection_values_by_mark",
    "_selected_additional_known_spell_values",
    "_selected_form_spell_values_by_field_prefix",
    "_values_from_selected_choices",
    "_selected_feat_spell_field_values",
    "_apply_selected_feat_spell_fields_to_payloads",
    "_apply_selected_campaign_option_spells_to_payloads",
    "_build_additional_known_spell_choice_fields",
    "_build_spell_support_choice_fields",
    "_build_spell_support_replacement_fields",
    "_build_spell_support_existing_options_from_replacement_spec",
    "_build_spell_support_options_from_spec",
    "_build_spell_options_from_existing_payloads",
    "_spell_payload_matches_replacement_filter",
    "_build_spell_options_from_references",
    "_apply_spell_support_grants_to_payloads",
    "_apply_selected_spell_support_fields_to_payloads",
    "_apply_selected_spell_support_replacements_to_payloads",
    "_build_feat_spell_choice_fields",
    "_build_feat_spell_choice_fields_for_selection",
    "_build_feat_spell_fields_from_spec",
    "_campaign_spell_manager_choice_field_name",
    "_build_structured_spell_choice_fields_from_spec",
    "_feature_entry_spell_manager_config",
    "_campaign_spell_manager_field_prefix",
    "_campaign_spell_manager_source_field_name",
    "_campaign_feature_spell_manager_entries",
    "_selected_campaign_feature_spell_manager_config",
    "_campaign_feature_spell_manager_source_row_payload",
    "_build_campaign_feature_spell_manager_fields",
    "_automatic_campaign_feature_spell_manager_grants",
    "_apply_campaign_feature_spell_manager_payloads",
    "_apply_selected_campaign_feature_spell_manager_fields_to_payloads",
    "_iter_unlocked_additional_spell_values",
    "_extract_feat_known_choice_specs",
    "_extract_feat_prepared_choice_specs",
    "_extract_feat_innate_choice_specs",
    "_extract_additional_known_choice_specs",
    "_extract_choose_additional_spell_specs",
    "_build_additional_spell_filter_options",
    "_parse_additional_spell_filter",
    "_additional_spell_filter_requires_ritual",
    "_spell_entry_matches_additional_filter",
    "_spell_options_are_cantrips",
    "_spell_entry_level",
    "_build_spell_options_from_titles",
    "_expanded_spell_titles_for_level",
    "_extract_expanded_additional_spell_values",
    "_additional_spell_metadata_entries",
    "_spell_support_metadata_entries",
    "_spell_metadata_value",
    "_spell_flag_is_truthy",
    "_raw_spell_grant_is_always_prepared",
    "_spell_payload_has_legacy_always_prepared_source_label",
    "_spell_payload_is_always_prepared",
    "_spell_mark_tokens",
    "_canonicalize_legacy_spell_mark",
    "_spell_payload_spell_level",
    "_canonicalize_legacy_spell_payload_marks",
    "_collect_entry_body_text_fragments",
    "_collect_entry_body_tables",
    "_normalized_entry_body_text",
    "_entry_body_has_self_contained_always_prepared_context",
    "_entry_body_has_domain_spell_grant_context",
    "_feature_entries_have_domain_spell_always_prepared_context",
    "_extract_spell_titles_from_table_cell",
    "_extract_prepared_spells_from_supported_table",
    "_inferred_always_prepared_additional_spell_blocks",
    "_spell_support_choice_field_name",
    "_spell_support_replacement_field_name",
    "_automatic_spell_support_grants",
    "_selected_item_spell_support_grants",
    "_automatic_spell_support_lookup_keys",
    "_extract_spell_support_grants",
    "_extract_spell_support_grants_from_value",
    "_dedupe_spell_support_grants",
    "_extract_spell_support_choice_specs",
    "_extract_spell_support_choice_specs_from_value",
    "_extract_spell_support_replacement_specs",
    "_extract_spell_support_replacement_specs_from_value",
    "_automatic_feat_known_spell_values",
    "_automatic_feat_prepared_spell_values",
    "_automatic_feat_innate_spell_values",
    "_automatic_known_spell_values",
    "_automatic_known_spell_lookup_keys",
    "_extract_known_additional_spell_values",
    "_automatic_prepared_spell_values",
    "_automatic_prepared_spell_lookup_keys",
    "_automatic_innate_spell_values",
    "_extract_prepared_additional_spell_values",
    "_extract_innate_additional_spell_values",
    "_format_innate_spell_mark",
    "_dedupe_innate_spell_values",
    "_parse_additional_spell_unlock_level",
    "_flatten_additional_spell_values",
    "_resolve_additional_spell_option_titles",
    "_normalize_additional_spell_reference",
    "_summarize_level_up_spell_choices",
    "_add_spell_to_payloads",
    "_add_bonus_known_spell_to_payloads",
    "_resolve_spell_entry",
    "_resolve_spell_payload_entry",
    "_build_spell_payload",
    "_merge_spell_mark",
    "_MERGE_NAME_ALIASES",
    "_merge_name_candidates",
    "_normalize_spell_payloads",
    "_format_spell_casting_time",
    "_format_spell_range",
    "_format_spell_duration",
    "_format_spell_components",
]


def _build_spell_options_for_class_level(
    class_name: str,
    level_key: str,
    spell_catalog: dict[str, Any],
    *,
    selected_class: SystemsEntryRecord | None = None,
    selected_subclass: SystemsEntryRecord | None = None,
    row_level: int = 0,
    feature_entries: list[dict[str, Any]] | None = None,
) -> list[dict[str, str]]:
    try:
        spell_level = int(str(level_key or "0").strip())
    except ValueError:
        spell_level = 0
    effective_row_level = max(int(row_level or 0), spell_level if spell_level > 0 else 0)
    spell_list_class_name = _spell_list_class_name_for_class(
        class_name,
        selected_class=selected_class,
        selected_subclass=selected_subclass,
        row_level=effective_row_level,
    )
    field = lambda entry, name: catalog_field(spell_catalog, entry, name)
    titles: list[str] = []
    if selected_class is not None:
        titles.extend(
            field(entry, "title")
            for entry in catalog_rows(spell_catalog)
            if int((field(entry, "metadata") or {}).get("level") if (field(entry, "metadata") or {}).get("level") is not None else -1) == spell_level
            and _spell_entry_matches_class_list(
                entry,
                selected_class,
                class_list_name=spell_list_class_name,
                _field=field,
            )
        )
    if not titles:
        titles.extend(
            dict(dict(catalog_aux(spell_catalog, "phb_level_one_lists") or {}).get(spell_list_class_name or class_name) or {}).get(
                str(level_key)
            )
            or []
        )
    titles.extend(
        _expanded_spell_titles_for_level(
            selected_class=selected_class,
            selected_subclass=selected_subclass,
            spell_catalog=spell_catalog,
            spell_level=spell_level,
            feature_entries=feature_entries,
        )
    )
    return _build_spell_options_from_titles(titles, spell_catalog)


def _spell_entry_matches_class_list(
    spell_entry: SystemsEntryRecord,
    selected_class: SystemsEntryRecord,
    *,
    class_list_name: str = "",
    _field=getattr,
) -> bool:
    class_lists = dict((_field(spell_entry, "metadata") or {}).get("class_lists") or {})
    selected_source_id = str(selected_class.source_id or "").strip().upper()
    selected_title = normalize_lookup(class_list_name or selected_class.title)
    if selected_source_id:
        source_titles = [
            normalize_lookup(title)
            for title in list(class_lists.get(selected_source_id) or [])
            if str(title).strip()
        ]
        if selected_title and selected_title in source_titles:
            return True
    for titles in class_lists.values():
        normalized_titles = [normalize_lookup(title) for title in list(titles or []) if str(title).strip()]
        if selected_title and selected_title in normalized_titles:
            return True
    return False


def _build_spell_options_for_class_levels(
    class_name: str,
    level_keys: range | list[int],
    spell_catalog: dict[str, Any],
    *,
    selected_class: SystemsEntryRecord | None = None,
    selected_subclass: SystemsEntryRecord | None = None,
    row_level: int = 0,
    feature_entries: list[dict[str, Any]] | None = None,
) -> list[dict[str, str]]:
    options: list[dict[str, str]] = []
    seen_values: set[str] = set()
    for level_key in level_keys:
        for option in _build_spell_options_for_class_level(
            class_name,
            str(level_key),
            spell_catalog,
            selected_class=selected_class,
            selected_subclass=selected_subclass,
            row_level=row_level,
            feature_entries=feature_entries,
        ):
            value = str(option.get("value") or "").strip()
            if not value or value in seen_values:
                continue
            seen_values.add(value)
            options.append(dict(option))
    return options


def _dedupe_campaign_spell_sources(sources: list[Any]) -> list[dict[str, Any]]:
    deduped: list[dict[str, Any]] = []
    seen: set[tuple[str, str, bool, bool]] = set()
    for source in list(sources or []):
        payload = dict(source or {})
        marker = (
            str(payload.get("source_ref") or "").strip(),
            str(payload.get("mark") or "").strip(),
            bool(payload.get("always_prepared")),
            bool(payload.get("ritual")),
        )
        if marker in seen:
            continue
        seen.add(marker)
        deduped.append(payload)
    return deduped


def _assign_spell_payload_class_rows(
    spell_payloads: list[dict[str, Any]],
    *,
    spellcasting_rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    normalized_rows = [dict(row or {}) for row in list(spellcasting_rows or []) if dict(row or {})]
    if not normalized_rows:
        return _normalize_spell_payloads(spell_payloads)
    if len(normalized_rows) == 1:
        default_row_id = str(normalized_rows[0].get("class_row_id") or "").strip()
        if default_row_id:
            assigned_payloads: list[dict[str, Any]] = []
            for payload in list(spell_payloads or []):
                spell_payload = dict(payload or {})
                if (
                    not str(spell_payload.get("class_row_id") or "").strip()
                    and not _spell_payload_source_row_id(spell_payload)
                ):
                    spell_payload["class_row_id"] = default_row_id
                assigned_payloads.append(spell_payload)
            return _normalize_spell_payloads(assigned_payloads)
    return _normalize_spell_payloads(spell_payloads)


def _derive_spell_source_rows(
    spell_payloads: list[dict[str, Any]],
    *,
    ability_scores: dict[str, int],
    proficiency_bonus: int,
) -> list[dict[str, Any]]:
    source_rows: list[dict[str, Any]] = []
    index_by_id: dict[str, int] = {}
    review_source_ids = {
        _spell_payload_source_row_id(payload)
        for payload in spell_payloads
        if (payload.get("item_spell_review_only") or payload.get("spell_source_review_only"))
        and _spell_payload_source_row_id(payload)
    }
    review_source_ids -= {
        _spell_payload_source_row_id(payload)
        for payload in spell_payloads
        if not (payload.get("item_spell_review_only") or payload.get("spell_source_review_only"))
        and _spell_payload_source_row_id(payload)
    }
    for spell_payload in list(spell_payloads or []):
        payload = dict(spell_payload or {})
        source_row_id = _spell_payload_source_row_id(payload)
        if not source_row_id:
            continue
        ability_key = (
            "" if source_row_id in review_source_ids else
            _prepared_spell_formula_ability_key(str(payload.get("spell_source_ability_key") or "").strip())
        )
        modifier = _ability_modifier(ability_scores.get(ability_key, DEFAULT_ABILITY_SCORE)) if ability_key else 0
        row_payload = {
            "source_row_id": source_row_id,
            "source_row_kind": str(payload.get("spell_source_row_kind") or "source").strip() or "source",
            "title": (
                str(payload.get("spell_source_row_title") or "").strip()
                or str(payload.get("grant_source_label") or "").strip()
                or "Feature spells"
            ),
            "spell_mode": str(payload.get("spell_source_mode") or "").strip(),
            "spell_list_class_name": str(payload.get("spell_source_spell_list_class_name") or "").strip(),
            "spellcasting_ability": str(ABILITY_LABELS.get(ability_key, "")).strip(),
            "spell_save_dc": 8 + proficiency_bonus + modifier if ability_key else None,
            "spell_attack_bonus": proficiency_bonus + modifier if ability_key else None,
        }
        existing_index = index_by_id.get(source_row_id)
        if existing_index is None:
            index_by_id[source_row_id] = len(source_rows)
            source_rows.append(row_payload)
            continue
        existing_payload = source_rows[existing_index]
        for key in (
            "source_row_kind",
            "title",
            "spell_mode",
            "spell_list_class_name",
            "spellcasting_ability",
            "spell_save_dc",
            "spell_attack_bonus",
        ):
            if existing_payload.get(key) in {"", None} and row_payload.get(key) not in {"", None}:
                existing_payload[key] = row_payload.get(key)
    return source_rows


def _feat_spell_choice_field_name(instance_key: str, category: str, spec_index: int, choice_index: int) -> str:
    return f"feat_{instance_key}_{category}_{spec_index}_{choice_index}"


def _feat_spell_block_options(feat_entry: SystemsEntryRecord) -> list[dict[str, str]]:
    metadata = dict(feat_entry.metadata or {})
    if "native_spell_grants" in metadata:
        return []
    blocks = [dict(block) for block in list(metadata.get("additional_spells") or []) if isinstance(block, dict)]
    if len(blocks) <= 1:
        return []
    labels: list[str] = []
    for index, block in enumerate(blocks, start=1):
        label = _clean_embedded_text(str(block.get("name") or "").strip()) or f"Spell List {index}"
        labels.append(label)
    if len(set(normalize_lookup(label) for label in labels if label)) != len(labels):
        return []
    return [_choice_option(label, str(index)) for index, label in enumerate(labels, start=1)]


def _structured_spell_manager_option_value(option: dict[str, Any], fallback_index: int) -> str:
    return str(
        option.get("value")
        or option.get("class_name")
        or option.get("source_title")
        or fallback_index
    ).strip()


def _structured_spell_manager_source_options(
    support_config: dict[str, Any],
) -> list[dict[str, str]]:
    options: list[dict[str, str]] = []
    for index, raw_option in enumerate(list(support_config.get("source_options") or []), start=1):
        option = dict(raw_option or {})
        value = _structured_spell_manager_option_value(option, index)
        label = str(
            option.get("label")
            or option.get("source_title")
            or option.get("class_name")
            or f"Spell List {index}"
        ).strip()
        if not value or not label:
            continue
        options.append(_choice_option(label, value))
    return options


def _selected_structured_spell_manager_config(
    *,
    support_config: dict[str, Any],
    values: dict[str, str],
    field_name: str,
) -> dict[str, Any]:
    source_options = [dict(option or {}) for option in list(support_config.get("source_options") or [])]
    if not source_options:
        return dict(support_config)
    selected_value = str(values.get(field_name) or "").strip()
    if not selected_value:
        return {}
    selected_option = next(
        (
            option
            for index, option in enumerate(source_options, start=1)
            if selected_value == _structured_spell_manager_option_value(option, index)
        ),
        None,
    )
    if selected_option is None:
        return {}
    return {
        **dict(support_config or {}),
        **selected_option,
    }


def _structured_spell_manager_source_row_payload(
    *,
    source_row_id_prefix: str,
    source_key: str,
    instance_key: str,
    support_config: dict[str, Any],
    source_title: str,
    default_row_kind: str,
) -> dict[str, str]:
    ability_key = _prepared_spell_formula_ability_key(str(support_config.get("ability_key") or "").strip())
    row_slug = slugify(source_key or source_title or default_row_kind or "spell-source")
    instance_slug = slugify(instance_key or row_slug)
    return {
        "spell_source_row_id": f"{source_row_id_prefix}:{row_slug}:{instance_slug}",
        "spell_source_row_kind": str(
            support_config.get("source_row_kind")
            or default_row_kind
            or "source"
        ).strip()
        or "source",
        "spell_source_row_title": source_title,
        "spell_source_ability_key": ability_key,
        "spell_source_mode": str(
            support_config.get("manager_mode")
            or support_config.get("mode")
            or ""
        ).strip(),
        "spell_source_spell_list_class_name": str(
            support_config.get("spell_list_class_name")
            or support_config.get("class_name")
            or ""
        ).strip(),
        "grant_source_label": source_title,
    }


def _structured_spell_manager_payload(
    *,
    support_config: dict[str, Any],
    source_row_payload: dict[str, str],
) -> dict[str, Any] | None:
    manager_mode = str(
        support_config.get("manager_mode")
        or support_config.get("mode")
        or ""
    ).strip()
    if not manager_mode:
        return None
    ability_key = _prepared_spell_formula_ability_key(str(support_config.get("ability_key") or "").strip())
    ability_label = str(ABILITY_LABELS.get(ability_key, "")).strip()
    return {
        "source_row_id": str(source_row_payload.get("spell_source_row_id") or "").strip(),
        "source_row_kind": str(source_row_payload.get("spell_source_row_kind") or "source").strip() or "source",
        "title": str(source_row_payload.get("spell_source_row_title") or "").strip(),
        "mode": manager_mode,
        "spell_list_class_name": str(
            support_config.get("spell_list_class_name")
            or support_config.get("class_name")
            or ""
        ).strip(),
        "spellcasting_ability": ability_label,
        "spellcasting_ability_key": ability_key,
        "max_spell_level_formula": str(support_config.get("max_spell_level_formula") or "").strip(),
    }


def _build_feat_spell_source_field(
    *,
    selection: dict[str, Any],
    values: dict[str, str],
) -> dict[str, Any] | None:
    feat_entry = selection.get("entry")
    instance_key = str(selection.get("instance_key") or "").strip()
    if not isinstance(feat_entry, SystemsEntryRecord) or not instance_key:
        return None
    support_config = _supported_feat_spell_config(selection)
    if support_config:
        options = _structured_spell_manager_source_options(support_config)
        if not options:
            return None
        field_name = _feat_field_name(instance_key, "spell_source", 1)
        return {
            "name": field_name,
            "label": str(support_config.get("source_field_label") or f"{feat_entry.title} Spell List").strip(),
            "help_text": str(
                support_config.get("source_field_help_text")
                or f"Choose the spell list used by {feat_entry.title}."
            ).strip(),
            "options": options,
            "selected": str(values.get(field_name) or "").strip(),
            "group_key": field_name,
            "kind": "feat_spell_source",
        }
    options = _feat_spell_block_options(feat_entry)
    if not options:
        return None
    field_name = _feat_field_name(instance_key, "spell_source", 1)
    return {
        "name": field_name,
        "label": f"{feat_entry.title} Spell List",
        "help_text": f"Choose the spell list used by {feat_entry.title}.",
        "options": options,
        "selected": str(values.get(field_name) or "").strip(),
        "group_key": field_name,
        "kind": "feat_spell_source",
    }


def _selected_feat_additional_spell_blocks(
    *,
    selection: dict[str, Any],
    values: dict[str, str],
    include_native_owners: bool = False,
    suppression_markers: list[bool] | None = None,
) -> list[dict[str, Any]]:
    feat_entry = selection.get("entry")
    instance_key = str(selection.get("instance_key") or "").strip()
    if not isinstance(feat_entry, SystemsEntryRecord) or not instance_key:
        return []
    if _supported_feat_spell_config(selection) and not include_native_owners:
        return []
    metadata = dict(feat_entry.metadata or {})
    if "native_spell_grants" in metadata:
        if suppression_markers is not None:
            suppression_markers.append(True)
        if not include_native_owners:
            return []
    blocks = [dict(block) for block in list(metadata.get("additional_spells") or []) if isinstance(block, dict)]
    options = _feat_spell_block_options(feat_entry)
    if not options:
        return blocks
    field_name = _feat_field_name(instance_key, "spell_source", 1)
    selected_value = str(values.get(field_name) or "").strip()
    if not selected_value:
        return []
    try:
        selected_index = int(selected_value)
    except ValueError:
        return []
    if 1 <= selected_index <= len(blocks):
        return [blocks[selected_index - 1]]
    return []


def _supported_feat_spell_config(selection: dict[str, Any], *, include_native_owners=False, suppression_markers=None) -> dict[str, Any]:
    source_entry = selection.get("entry") or selection.get("systems_entry")
    if isinstance(source_entry, SystemsEntryRecord) and "native_spell_grants" in source_entry.metadata:
        if suppression_markers is not None:
            suppression_markers.append(True)
        if not include_native_owners:
            return {}
    campaign_option = dict(selection.get("campaign_option") or {})
    structured_spell_manager = dict(campaign_option.get("spell_manager") or {})
    if structured_spell_manager:
        return structured_spell_manager
    feat_entry = selection.get("entry") or selection.get("systems_entry")
    feat_source_id = ""
    feat_slug = ""
    if isinstance(feat_entry, SystemsEntryRecord):
        feat_source_id = str(feat_entry.source_id or "").strip()
        feat_slug = str(feat_entry.slug or "").strip()
    else:
        feat_source_id = str(
            selection.get("source_id")
            or _entry_option_source_id(feat_entry)
            or ""
        ).strip()
        feat_slug = str(
            selection.get("slug")
            or selection.get("selection_value")
            or _entry_option_slug(feat_entry)
            or ""
        ).strip()
        if feat_slug.startswith(SYSTEMS_OPTION_PREFIX):
            feat_slug = feat_slug[len(SYSTEMS_OPTION_PREFIX):]
    if not feat_slug:
        return {}
    return dict(
        SUPPORTED_FREE_CAST_FEAT_SPELLS.get(
            (
                normalize_lookup(feat_source_id),
                normalize_lookup(feat_slug),
            ),
            {},
        )
    )


def _supported_feat_spell_source_options(
    support_config: dict[str, Any],
) -> list[dict[str, str]]:
    return _structured_spell_manager_source_options(support_config)


def _selected_supported_feat_spell_config(
    *,
    selection: dict[str, Any],
    support_config: dict[str, Any],
    values: dict[str, str],
) -> dict[str, Any]:
    instance_key = str(selection.get("instance_key") or "").strip()
    if not instance_key:
        return {}
    return _selected_structured_spell_manager_config(
        support_config=support_config,
        values=values,
        field_name=_feat_field_name(instance_key, "spell_source", 1),
    )


def _supported_feat_spell_source_row_payload(
    *,
    selection: dict[str, Any],
    support_config: dict[str, Any],
) -> dict[str, str]:
    feat_entry = selection.get("entry")
    instance_key = str(selection.get("instance_key") or "").strip()
    feat_slug = ""
    if isinstance(feat_entry, SystemsEntryRecord):
        feat_slug = str(feat_entry.slug or "").strip()
    if not feat_slug:
        feat_slug = str(selection.get("slug") or selection.get("selection_value") or "").strip()
    source_title = str(
        support_config.get("source_title")
        or (feat_entry.title if isinstance(feat_entry, SystemsEntryRecord) else selection.get("label") or "")
    ).strip()
    return _structured_spell_manager_source_row_payload(
        source_row_id_prefix="feat-spell-source",
        source_key=feat_slug or source_title or "feat",
        instance_key=instance_key or feat_slug or source_title,
        support_config=support_config,
        source_title=source_title,
        default_row_kind="feat",
    )


def _supported_feat_spell_automatic_grants(
    *,
    feat_selections: list[dict[str, Any]],
    output_contributors=None, spell_catalog=None, class_row_id="",
    include_native_owners=False,
) -> list[dict[str, Any]]:
    grants: list[dict[str, Any]] = []
    if output_contributors is not None:
        for selection in feat_selections:
            suppressed = []
            config = _supported_feat_spell_config(selection, include_native_owners=True, suppression_markers=suppressed)
            selected = _selected_supported_feat_spell_config(selection=selection, support_config=config, values={})
            if config.get("source_options") and not selected:
                continue
            effective = selected or config
            source = _supported_feat_spell_source_row_payload(selection=selection, support_config=effective)
            for raw_grant in list(effective.get("automatic_grants") or []):
                grant = dict(raw_grant or {})
                if str(grant.get("spell") or "").strip():
                    _capture_automatic_spell_output(output_contributors, value=grant["spell"], source_entry=selection.get("entry"),
                        was_suppressed=bool(suppressed), semantics_known=False,
                        spell_catalog=spell_catalog or {}, class_row_id=class_row_id, bonus_known=True,
                        support={**source, "spell_access_type": grant.get("access_type"),
                            "spell_access_uses": grant.get("access_uses"), "spell_access_reset_on": grant.get("access_reset_on")})
    seen: set[tuple[str, str]] = set()
    for selection in feat_selections:
        support_config = _supported_feat_spell_config(selection, include_native_owners=include_native_owners)
        if not support_config:
            continue
        resolved_support_config = _selected_supported_feat_spell_config(
            selection=selection,
            support_config=support_config,
            values={},
        )
        if list(support_config.get("source_options") or []) and not resolved_support_config:
            continue
        source_row_payload = _supported_feat_spell_source_row_payload(
            selection=selection,
            support_config=resolved_support_config or support_config,
        )
        source_row_id = str(source_row_payload.get("spell_source_row_id") or "").strip()
        for raw_grant in list((resolved_support_config or support_config).get("automatic_grants") or []):
            grant = dict(raw_grant or {})
            spell_name = str(grant.get("spell") or "").strip()
            if not spell_name:
                continue
            if output_contributors is not None:
                _capture_automatic_spell_output(output_contributors, value=spell_name, source_entry=None,
                    spell_catalog=spell_catalog or {}, class_row_id=class_row_id, bonus_known=True,
                    support={**source_row_payload, "spell_access_type": grant.get("access_type"),
                        "spell_access_uses": grant.get("access_uses"), "spell_access_reset_on": grant.get("access_reset_on")})
            marker = (source_row_id, normalize_lookup(spell_name))
            if marker in seen:
                continue
            seen.add(marker)
            grants.append(
                {
                    "name": spell_name,
                    "prefer_known_mark": bool(grant.get("prefer_known_mark", True)),
                    **source_row_payload,
                    "spell_access_type": str(grant.get("access_type") or "").strip(),
                    "spell_access_uses": grant.get("access_uses"),
                    "spell_access_reset_on": str(grant.get("access_reset_on") or "").strip(),
                }
            )
    return grants


def _supported_feat_spell_manager_payload(
    *,
    selection: dict[str, Any],
    values: dict[str, str],
) -> dict[str, Any] | None:
    support_config = _supported_feat_spell_config(selection)
    if not support_config:
        return None
    resolved_support_config = _selected_supported_feat_spell_config(
        selection=selection,
        support_config=support_config,
        values=values,
    )
    if list(support_config.get("source_options") or []) and not resolved_support_config:
        return None
    effective_support_config = resolved_support_config or support_config
    source_row_payload = _supported_feat_spell_source_row_payload(
        selection=selection,
        support_config=effective_support_config,
    )
    return _structured_spell_manager_payload(
        support_config=effective_support_config,
        source_row_payload=source_row_payload,
    )


def _build_spell_choice_fields(
    *,
    selected_class: SystemsEntryRecord | None,
    selected_subclass: SystemsEntryRecord | None,
    feat_selections: list[dict[str, Any]],
    spell_catalog: dict[str, Any],
    values: dict[str, str],
    feature_entries: list[dict[str, Any]] | None = None,
    campaign_option_payloads: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    feat_spell_fields = _build_feat_spell_choice_fields(
        feat_selections=feat_selections,
        spell_catalog=spell_catalog,
        values=values,
        target_level=1,
    )
    campaign_spell_manager_fields = _build_campaign_feature_spell_manager_fields(
        feature_entries=feature_entries,
        spell_catalog=spell_catalog,
        values=values,
        field_prefix_base="campaign_spell_manager",
    )
    spell_support_fields = _build_spell_support_choice_fields(
        selected_class=selected_class,
        selected_subclass=selected_subclass,
        spell_catalog=spell_catalog,
        target_level=1,
        values=values,
        field_prefix="spell_support",
        group_key_prefix="spell_support",
        feature_entries=feature_entries,
    )
    if selected_class is None:
        return spell_support_fields + campaign_spell_manager_fields + feat_spell_fields
    class_name = selected_class.title
    spell_mode = _spellcasting_mode_for_class(
        class_name,
        selected_class=selected_class,
        selected_subclass=selected_subclass,
        row_level=1,
    )
    cantrip_count = _spell_progression_value(
        class_name,
        "cantrip_progression",
        1,
        selected_class=selected_class,
        selected_subclass=selected_subclass,
    )
    spellbook_count = _spell_progression_value(
        class_name,
        "spells_known_progression_fixed",
        1,
        selected_class=selected_class,
        selected_subclass=selected_subclass,
    )
    level_one_count = _spell_progression_value(
        class_name,
        "spells_known_progression",
        1,
        selected_class=selected_class,
        selected_subclass=selected_subclass,
    )
    prepared_count = _prepared_spell_count_for_level(
        class_name,
        _coerce_ability_scores(values),
        1,
        selected_class=selected_class,
        selected_subclass=selected_subclass,
    )
    slot_progression = _spell_slot_progression_for_class_level(
        class_name,
        1,
        selected_class=selected_class,
        selected_subclass=selected_subclass,
    )
    has_level_one_spellcasting = bool(slot_progression) or cantrip_count > 0 or level_one_count > 0 or spellbook_count > 0
    fields: list[dict[str, Any]] = []
    if spell_mode and has_level_one_spellcasting:
        automatic_known_lookup_keys = _automatic_known_spell_lookup_keys(
            selected_class=selected_class,
            selected_subclass=selected_subclass,
            spell_catalog=spell_catalog,
            target_level=1,
            feature_entries=feature_entries,
        )
        automatic_spell_support_lookup_keys = _automatic_spell_support_lookup_keys(
            selected_class=selected_class,
            selected_subclass=selected_subclass,
            spell_catalog=spell_catalog,
            target_level=1,
            feature_entries=feature_entries,
        )
        automatic_campaign_spell_manager_lookup_keys = {
            _spell_lookup_key(str(spell_grant.get("name") or "").strip(), spell_catalog)
            for spell_grant in _automatic_campaign_feature_spell_manager_grants(
                feature_entries=feature_entries,
                values=values,
                field_prefix_base="campaign_spell_manager",
            )
            if _spell_lookup_key(str(spell_grant.get("name") or "").strip(), spell_catalog)
        }
        selected_bonus_known_values = _selected_form_spell_values_by_field_prefix(values, prefix="bonus_spell_known_")

        cantrip_options = [
            option
            for option in _build_spell_options_for_class_level(
                class_name,
                "0",
                spell_catalog,
                selected_class=selected_class,
                selected_subclass=selected_subclass,
                row_level=1,
                feature_entries=feature_entries,
            )
            if str(option.get("value") or "").strip()
            not in (
                automatic_known_lookup_keys
                | automatic_spell_support_lookup_keys
                | automatic_campaign_spell_manager_lookup_keys
                | selected_bonus_known_values
            )
        ]
        if cantrip_options:
            for index in range(cantrip_count):
                field_name = f"spell_cantrip_{index + 1}"
                fields.append(
                    {
                        "name": field_name,
                        "label": f"Cantrip {index + 1}",
                        "help_text": f"Choose a {class_name} cantrip.",
                        "options": cantrip_options,
                        "selected": str(values.get(field_name) or "").strip(),
                        "group_key": "spell_cantrips",
                        "kind": "spell",
                    }
                )

        fields.extend(
            _build_additional_known_spell_choice_fields(
                selected_class=selected_class,
                selected_subclass=selected_subclass,
                spell_catalog=spell_catalog,
                target_level=1,
                values=values,
                field_prefix="bonus_spell_known",
                group_key_prefix="bonus_spell_known",
                feature_entries=feature_entries,
            )
        )
        fields.extend(spell_support_fields)
        fields.extend(campaign_spell_manager_fields)
        candidates = (
            _build_spell_options_for_class_level(
                class_name,
                "1",
                spell_catalog,
                selected_class=selected_class,
                selected_subclass=selected_subclass,
                row_level=1,
                feature_entries=feature_entries,
            )
            if slot_progression else []
        )
        level_one_options = [
            option
            for option in candidates
            if str(option.get("value") or "").strip()
            not in (
                automatic_known_lookup_keys
                | automatic_spell_support_lookup_keys
                | automatic_campaign_spell_manager_lookup_keys
                | selected_bonus_known_values
            )
        ]
        automatic_prepared_lookup_keys = _automatic_prepared_spell_lookup_keys(
            selected_class=selected_class,
            selected_subclass=selected_subclass,
            spell_catalog=spell_catalog,
            target_level=1,
            feature_entries=feature_entries,
        )
        if spell_mode == "prepared" and automatic_prepared_lookup_keys:
            level_one_options = [
                option
                for option in level_one_options
                if str(option.get("value") or "").strip()
                not in (
                    automatic_prepared_lookup_keys
                    | automatic_spell_support_lookup_keys
                    | automatic_campaign_spell_manager_lookup_keys
                )
            ]
        if level_one_options:
            if spell_mode == "wizard":
                for index in range(spellbook_count):
                    field_name = f"wizard_spellbook_{index + 1}"
                    fields.append(
                        {
                            "name": field_name,
                            "label": f"Spellbook Spell {index + 1}",
                            "help_text": "Choose a 1st-level wizard spell for your spellbook.",
                            "options": level_one_options,
                            "selected": str(values.get(field_name) or "").strip(),
                            "group_key": "wizard_spellbook",
                            "kind": "spell",
                        }
                    )

                selected_spellbook_values = [
                    str(values.get(f"wizard_spellbook_{index + 1}") or "").strip()
                    for index in range(spellbook_count)
                    if str(values.get(f"wizard_spellbook_{index + 1}") or "").strip()
                ]
                prepared_options = (
                    [option for option in level_one_options if option["value"] in selected_spellbook_values]
                    if selected_spellbook_values
                    else level_one_options
                )
                for index in range(prepared_count):
                    field_name = f"wizard_prepared_{index + 1}"
                    fields.append(
                        {
                            "name": field_name,
                            "label": f"Prepared Spell {index + 1}",
                            "help_text": "Choose a prepared wizard spell from your selected spellbook spells.",
                            "options": prepared_options,
                            "selected": str(values.get(field_name) or "").strip(),
                            "group_key": "wizard_prepared",
                            "kind": "spell",
                        }
                    )
            else:
                selection_count = level_one_count if spell_mode == "known" else prepared_count
                label_prefix = "Known Spell" if spell_mode == "known" else "Prepared Spell"
                help_text = (
                    f"Choose a {class_name} spell you know."
                    if spell_mode == "known"
                    else f"Choose a {class_name} spell you have prepared."
                )
                for index in range(selection_count):
                    field_name = f"spell_level_one_{index + 1}"
                    fields.append(
                        {
                            "name": field_name,
                            "label": f"{label_prefix} {index + 1}",
                            "help_text": help_text,
                            "options": level_one_options,
                            "selected": str(values.get(field_name) or "").strip(),
                            "group_key": "spell_level_one",
                            "kind": "spell",
                        }
                    )
    else:
        fields.extend(spell_support_fields)
        fields.extend(campaign_spell_manager_fields)

    replacement_fields = _build_level_one_spell_support_replacement_fields(
        selected_class=selected_class,
        selected_subclass=selected_subclass,
        feat_selections=feat_selections,
        spell_catalog=spell_catalog,
        values=values,
        existing_fields=fields + feat_spell_fields,
        feature_entries=feature_entries,
        campaign_option_payloads=campaign_option_payloads,
    )
    return fields + replacement_fields + feat_spell_fields


def _build_level_one_spell_support_replacement_fields(
    *,
    selected_class: SystemsEntryRecord,
    selected_subclass: SystemsEntryRecord | None,
    feat_selections: list[dict[str, Any]],
    spell_catalog: dict[str, Any],
    values: dict[str, str],
    existing_fields: list[dict[str, Any]],
    feature_entries: list[dict[str, Any]] | None = None,
    campaign_option_payloads: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    provisional_choice_sections = [{"title": "Spell Choices", "fields": list(existing_fields or [])}]
    _, provisional_selected_choices = _resolve_builder_choices(provisional_choice_sections, values, strict=False)
    provisional_spell_payloads = _build_level_one_spell_payloads(
        selected_class=selected_class,
        selected_subclass=selected_subclass,
        feat_selections=feat_selections,
        choice_sections=provisional_choice_sections,
        selected_choices=provisional_selected_choices,
        spell_catalog=spell_catalog,
        feature_entries=feature_entries,
        campaign_option_payloads=campaign_option_payloads,
    )
    return _build_spell_support_replacement_fields(
        existing_spells=provisional_spell_payloads,
        selected_class=selected_class,
        selected_subclass=selected_subclass,
        spell_catalog=spell_catalog,
        target_level=1,
        values=values,
        field_prefix="spell_support",
        feature_entries=feature_entries,
    )


def _build_level_up_spell_choice_fields(
    *,
    definition: CharacterDefinition,
    selected_class: SystemsEntryRecord,
    selected_subclass: SystemsEntryRecord | None,
    feat_selections: list[dict[str, Any]],
    spell_catalog: dict[str, Any],
    target_level: int,
    ability_scores: dict[str, int],
    values: dict[str, str],
    feature_entries: list[dict[str, Any]] | None = None,
    automatic_prepared_feature_entries: list[dict[str, Any]] | None = None,
    class_row_id: str = "",
) -> list[dict[str, Any]]:
    class_name = selected_class.title
    spell_list_class_name = _spell_list_class_name_for_class(
        class_name,
        selected_class=selected_class,
        selected_subclass=selected_subclass,
        row_level=target_level,
    )
    spell_label_name = spell_list_class_name if spell_list_class_name and spell_list_class_name != class_name else class_name
    spell_mode = _spellcasting_mode_for_class(
        class_name,
        selected_class=selected_class,
        selected_subclass=selected_subclass,
        row_level=target_level,
    )
    feat_spell_fields = _build_feat_spell_choice_fields(
        feat_selections=feat_selections,
        spell_catalog=spell_catalog,
        values=values,
        target_level=target_level,
    )
    campaign_spell_manager_fields = _build_campaign_feature_spell_manager_fields(
        feature_entries=feature_entries,
        spell_catalog=spell_catalog,
        values=values,
        field_prefix_base="levelup_campaign_spell_manager",
    )
    slot_progression = _spell_slot_progression_for_class_level(
        class_name,
        target_level,
        selected_class=selected_class,
        selected_subclass=selected_subclass,
    )
    max_spell_level = max((int(slot.get("level") or 0) for slot in slot_progression), default=0)
    existing_spell_rows = [
        dict(row or {})
        for row in list((definition.spellcasting or {}).get("class_rows") or [])
        if isinstance(row, dict)
    ]
    if not existing_spell_rows and class_row_id:
        existing_spell_rows = [{"class_row_id": class_row_id}]
    existing_spells = _assign_spell_payload_class_rows(
        list((definition.spellcasting or {}).get("spells") or []),
        spellcasting_rows=existing_spell_rows,
    )
    existing_row_spells = [
        dict(spell_payload or {})
        for spell_payload in existing_spells
        if not class_row_id or _spell_payload_class_row_id(dict(spell_payload or {})) == class_row_id
    ]
    qualified_pools: dict[str, dict[str, Any] | None] = {}
    if has_native_grants(definition):
        from .character_source_authority import resolve_native_spell_pool_inception
        ledger = (definition.spellcasting or {}).get("native_choice_ledger")
        qualified = bool((definition.spellcasting or {}).get("native_grant_projection") is True
                         and isinstance(ledger, dict))
        for kind in ("cantrip", "known", "prepared", "spellbook"):
            matches = [dict(pool) for pool in (ledger.get("pools", []) if qualified else [])
                       if isinstance(pool, dict) and pool.get("class_row_id") == class_row_id
                       and pool.get("kind") == kind]
            pool = matches[0] if len(matches) == 1 else None
            inception = resolve_native_spell_pool_inception(
                definition, class_row_id=class_row_id, selected_class=selected_class,
                selected_subclass=selected_subclass, target_level=target_level, kind=kind,
            )
            if qualified and len(matches) <= 1 and inception.get("status") == "ABSENT":
                # Only positively proved inception supplies an empty baseline.
                # This local choice view is not a displayed current pool.
                pool = {"status": "KNOWN", "occupancy": 0, "counted_spell_ids": [],
                        "ordinary_spell_ids": []}
            qualified_pools[kind] = pool
    existing_cantrip_values = _spell_selection_values_by_mark(
        existing_row_spells,
        "Cantrip",
        exclude_bonus_known=True,
        class_row_id=class_row_id,
        qualified_pool=qualified_pools.get("cantrip"),
        require_qualified_pool=has_native_grants(definition),
    )
    existing_known_values = _spell_selection_values_by_mark(
        existing_row_spells,
        "Known",
        exclude_bonus_known=True,
        class_row_id=class_row_id,
        qualified_pool=qualified_pools.get("known"),
        require_qualified_pool=has_native_grants(definition),
    )
    existing_prepared_values = _spell_selection_values_by_mark(
        existing_row_spells,
        "Prepared",
        class_row_id=class_row_id,
        qualified_pool=qualified_pools.get("prepared"),
        require_qualified_pool=has_native_grants(definition),
    )
    existing_spellbook_values = _spell_selection_values_by_mark(
        existing_row_spells,
        "Spellbook",
        class_row_id=class_row_id,
        qualified_pool=qualified_pools.get("spellbook"),
        require_qualified_pool=has_native_grants(definition),
    )
    existing_cantrip_identities = _spell_payload_identity_keys_by_mark(
        existing_row_spells,
        "Cantrip",
        exclude_bonus_known=True,
        class_row_id=class_row_id,
        spell_catalog=spell_catalog,
        qualified_pool=qualified_pools.get("cantrip"),
        require_qualified_pool=has_native_grants(definition),
    )
    existing_known_identities = _spell_payload_identity_keys_by_mark(
        existing_row_spells,
        "Known",
        exclude_bonus_known=True,
        class_row_id=class_row_id,
        spell_catalog=spell_catalog,
        qualified_pool=qualified_pools.get("known"),
        require_qualified_pool=has_native_grants(definition),
    )
    existing_prepared_identities = _spell_payload_identity_keys_by_mark(
        existing_row_spells,
        "Prepared",
        class_row_id=class_row_id,
        spell_catalog=spell_catalog,
        qualified_pool=qualified_pools.get("prepared"),
        require_qualified_pool=has_native_grants(definition),
    )
    replaceable_known_identities = _spell_payload_identity_keys_by_mark(
        existing_row_spells, "Known", exclude_bonus_known=True,
        class_row_id=class_row_id, spell_catalog=spell_catalog,
        qualified_pool=qualified_pools.get("known"),
        require_qualified_pool=has_native_grants(definition), replaceable_only=True,
    )
    existing_always_prepared_values = {
        payload_key
        for spell_payload in existing_row_spells
        if bool(spell_payload.get("is_always_prepared")) and (payload_key := _spell_payload_key(spell_payload))
    }
    target_always_prepared_values = _automatic_prepared_spell_lookup_keys(
        selected_class=selected_class,
        selected_subclass=selected_subclass,
        spell_catalog=spell_catalog,
        target_level=target_level,
        feature_entries=automatic_prepared_feature_entries or feature_entries,
    )
    target_known_bonus_values = _automatic_known_spell_lookup_keys(
        selected_class=selected_class,
        selected_subclass=selected_subclass,
        spell_catalog=spell_catalog,
        target_level=target_level,
        feature_entries=feature_entries,
    )
    target_spell_support_lookup_keys = _automatic_spell_support_lookup_keys(
        selected_class=selected_class,
        selected_subclass=selected_subclass,
        spell_catalog=spell_catalog,
        target_level=target_level,
        exact_level=target_level,
        feature_entries=feature_entries,
    )
    target_campaign_spell_manager_lookup_keys = {
        _spell_lookup_key(str(spell_grant.get("name") or "").strip(), spell_catalog)
        for spell_grant in _automatic_campaign_feature_spell_manager_grants(
            feature_entries=feature_entries,
            values=values,
            field_prefix_base="levelup_campaign_spell_manager",
        )
        if _spell_lookup_key(str(spell_grant.get("name") or "").strip(), spell_catalog)
    }
    selected_bonus_known_values = _selected_form_spell_values_by_field_prefix(values, prefix="levelup_bonus_spell_known_")

    fields: list[dict[str, Any]] = []
    fields.extend(
        _build_spell_support_choice_fields(
            selected_class=selected_class,
            selected_subclass=selected_subclass,
            spell_catalog=spell_catalog,
            target_level=target_level,
            exact_level=target_level,
            values=values,
            field_prefix="levelup_spell_support",
            group_key_prefix="levelup_spell_support",
            feature_entries=feature_entries,
        )
    )
    fields.extend(campaign_spell_manager_fields)
    structured_replacement_fields = _build_spell_support_replacement_fields(
        existing_spells=existing_row_spells,
        selected_class=selected_class,
        selected_subclass=selected_subclass,
        spell_catalog=spell_catalog,
        target_level=target_level,
        values=values,
        field_prefix="levelup_spell_support",
        exact_level=target_level,
        feature_entries=feature_entries,
        qualified_known_pool=(qualified_pools.get("known") or {"status": "UNKNOWN"}) if has_native_grants(definition) else None,
        qualified_choices=ledger.get("choices", []) if has_native_grants(definition) and qualified else None,
        qualified_pool_views=qualified_pools if has_native_grants(definition) else None,
    )
    fields.extend(structured_replacement_fields)
    if not spell_mode:
        return fields + feat_spell_fields

    target_cantrip_count = _spell_progression_value(
        class_name,
        "cantrip_progression",
        target_level,
        selected_class=selected_class,
        selected_subclass=selected_subclass,
    )
    cantrip_occupancy = (qualified_pools.get("cantrip") or {}).get("occupancy") if has_native_grants(definition) else len(existing_cantrip_identities)
    additional_cantrips = (max(target_cantrip_count - cantrip_occupancy, 0)
                          if type(cantrip_occupancy) is int and existing_cantrip_values is not None else None)
    cantrip_options = [
        option
        for option in _build_spell_options_for_class_level(
            class_name,
            "0",
            spell_catalog,
            selected_class=selected_class,
            selected_subclass=selected_subclass,
            row_level=target_level,
            feature_entries=feature_entries,
        )
        if option["value"]
        not in (
            existing_cantrip_values
            | target_known_bonus_values
            | target_spell_support_lookup_keys
            | target_campaign_spell_manager_lookup_keys
            | selected_bonus_known_values
        )
    ] if existing_cantrip_values is not None else []
    if cantrip_options and additional_cantrips is not None:
        for index in range(additional_cantrips):
            field_name = f"levelup_spell_cantrip_{index + 1}"
            fields.append(
                {
                    "name": field_name,
                    "label": f"New Cantrip {index + 1}",
                    "help_text": f"Choose a new {spell_label_name} cantrip for level {target_level}.",
                    "options": cantrip_options,
                    "selected": str(values.get(field_name) or "").strip(),
                    "group_key": "levelup_spell_cantrips",
                    "kind": "spell",
                }
            )

    fields.extend(
        _build_additional_known_spell_choice_fields(
            selected_class=selected_class,
            selected_subclass=selected_subclass,
            spell_catalog=spell_catalog,
            target_level=target_level,
            exact_level=target_level,
            values=values,
            field_prefix="levelup_bonus_spell_known",
            group_key_prefix="levelup_bonus_spell_known",
            feature_entries=feature_entries,
        )
    )

    if max_spell_level <= 0:
        return fields + feat_spell_fields

    spell_level_options = _build_spell_options_for_class_levels(
        class_name,
        range(1, max_spell_level + 1),
        spell_catalog,
        selected_class=selected_class,
        selected_subclass=selected_subclass,
        row_level=target_level,
        feature_entries=feature_entries,
    )
    if not spell_level_options and spell_mode != "wizard":
        return fields + feat_spell_fields

    if spell_mode == "known":
        target_known_count = _spell_progression_value(
            class_name,
            "spells_known_progression",
            target_level,
            selected_class=selected_class,
            selected_subclass=selected_subclass,
        )
        known_occupancy = (qualified_pools.get("known") or {}).get("occupancy") if has_native_grants(definition) else len(existing_known_identities)
        if (type(known_occupancy) is not int or existing_known_values is None
                or replaceable_known_identities is None):
            return fields + feat_spell_fields
        additional_known = max(target_known_count - known_occupancy, 0)
        independent_fixed = bool(has_native_grants(definition)
            and definition.spellcasting.get("native_grant_projection") is True)
        options = [
            option
            for option in spell_level_options
            if option["value"]
            not in (
                existing_known_values
                | (set() if independent_fixed else target_known_bonus_values
                    | target_spell_support_lookup_keys | target_campaign_spell_manager_lookup_keys | selected_bonus_known_values)
            )
        ]
        if additional_known > 0 and not options:
            return fields + feat_spell_fields
        for index in range(additional_known):
            field_name = f"levelup_spell_known_{index + 1}"
            fields.append(
                {
                    "name": field_name,
                    "label": f"New Spell {index + 1}",
                    "help_text": f"Choose a new {spell_label_name} spell for level {target_level}.",
                    "options": options,
                    "selected": str(values.get(field_name) or "").strip(),
                    "group_key": "levelup_spell_known",
                    "kind": "spell",
                }
            )
        fields.extend(
            []
            if structured_replacement_fields
            else _build_level_up_known_spell_replacement_fields(
                existing_spells=existing_row_spells,
                existing_known_payload_keys=replaceable_known_identities,
                replacement_options=options,
                spell_catalog=spell_catalog,
                values=values,
            )
        )
        return fields + feat_spell_fields

    if spell_mode == "prepared":
        if existing_prepared_values is None or existing_prepared_identities is None:
            return fields + feat_spell_fields
        target_prepared_count = _prepared_spell_count_for_level(
            class_name,
            ability_scores,
            target_level,
            selected_class=selected_class,
            selected_subclass=selected_subclass,
        )
        prepared_occupancy = (qualified_pools.get("prepared") or {}).get("occupancy") if has_native_grants(definition) else len(existing_prepared_identities)
        if type(prepared_occupancy) is not int:
            return fields + feat_spell_fields
        # A completed event does not establish a later daily preparation
        # choice. Keep the existing legal selection; capacity may be unused.
        additional_prepared = (0 if values.get("advancement_record_type") == "completed"
                               else max(target_prepared_count - prepared_occupancy, 0))
        excluded_values = (
            existing_prepared_values
            | existing_always_prepared_values
            | target_always_prepared_values
            | target_spell_support_lookup_keys
            | target_campaign_spell_manager_lookup_keys
        )
        options = [option for option in spell_level_options if option["value"] not in excluded_values]
        if additional_prepared > 0 and not options:
            return fields + feat_spell_fields
        for index in range(additional_prepared):
            field_name = f"levelup_prepared_spell_{index + 1}"
            fields.append(
                {
                    "name": field_name,
                    "label": f"New Prepared Spell {index + 1}",
                    "help_text": f"Choose a new prepared {spell_label_name} spell for level {target_level}.",
                    "options": options,
                    "selected": str(values.get(field_name) or "").strip(),
                    "group_key": "levelup_prepared_spells",
                    "kind": "spell",
                }
            )
        return fields + feat_spell_fields

    if spell_mode == "wizard":
        if existing_spellbook_values is None:
            return fields + feat_spell_fields
        new_spellbook_spells = _spell_progression_value(
            class_name,
            "spells_known_progression_fixed",
            target_level,
            selected_class=selected_class,
            selected_subclass=selected_subclass,
        )
        spellbook_options = [option for option in spell_level_options if option["value"] not in existing_spellbook_values]
        if new_spellbook_spells > 0 and not spellbook_options:
            return fields + feat_spell_fields
        for index in range(new_spellbook_spells):
            field_name = f"levelup_wizard_spellbook_{index + 1}"
            fields.append(
                {
                    "name": field_name,
                    "label": f"New Spellbook Spell {index + 1}",
                    "help_text": f"Choose a wizard spell of 1st through level {max_spell_level} to add to your spellbook.",
                    "options": spellbook_options,
                    "selected": str(values.get(field_name) or "").strip(),
                    "group_key": "levelup_wizard_spellbook",
                    "kind": "spell",
                }
            )
        new_spellbook_values = [
            str(values.get(f"levelup_wizard_spellbook_{index + 1}") or "").strip()
            for index in range(new_spellbook_spells)
            if str(values.get(f"levelup_wizard_spellbook_{index + 1}") or "").strip()
        ]
        if existing_prepared_values is None or existing_prepared_identities is None:
            return fields + feat_spell_fields
        prepared_options = [
            option
            for option in spell_level_options
            if option["value"] in (existing_spellbook_values | set(new_spellbook_values))
            and option["value"] not in (
                existing_prepared_values
                | target_always_prepared_values
                | target_spell_support_lookup_keys
                | target_campaign_spell_manager_lookup_keys
            )
        ]
        target_prepared_count = _prepared_spell_count_for_level(
            class_name,
            ability_scores,
            target_level,
            selected_class=selected_class,
            selected_subclass=selected_subclass,
        )
        prepared_occupancy = (qualified_pools.get("prepared") or {}).get("occupancy") if has_native_grants(definition) else len(existing_prepared_identities)
        if type(prepared_occupancy) is not int:
            return fields + feat_spell_fields
        additional_prepared = (0 if values.get("advancement_record_type") == "completed"
                               else max(target_prepared_count - prepared_occupancy, 0))
        if additional_prepared > 0 and not prepared_options:
            return fields + feat_spell_fields
        for index in range(additional_prepared):
            field_name = f"levelup_wizard_prepared_{index + 1}"
            fields.append(
                {
                    "name": field_name,
                    "label": f"New Prepared Spell {index + 1}",
                    "help_text": "Choose an additional prepared wizard spell from your spellbook.",
                    "options": prepared_options,
                    "selected": str(values.get(field_name) or "").strip(),
                    "group_key": "levelup_wizard_prepared",
                    "kind": "spell",
                }
            )
        return fields + feat_spell_fields

    return fields + feat_spell_fields


def _build_level_up_known_spell_replacement_fields(
    *,
    existing_spells: list[dict[str, Any]],
    existing_known_payload_keys: set[str],
    replacement_options: list[dict[str, str]],
    spell_catalog: dict[str, Any],
    values: dict[str, str],
) -> list[dict[str, Any]]:
    if not existing_known_payload_keys or not replacement_options:
        return []
    replace_from_options = _build_spell_options_from_payload_keys(
        payload_keys=existing_known_payload_keys,
        existing_spells=existing_spells,
        spell_catalog=spell_catalog,
    )
    if not replace_from_options:
        return []
    return [
        {
            "name": "levelup_spell_replace_from_1",
            "label": "Replace Known Spell",
            "help_text": "Optionally choose a spell you are replacing this level.",
            "options": replace_from_options,
            "selected": str(values.get("levelup_spell_replace_from_1") or "").strip(),
            "group_key": "levelup_spell_replace_from_1",
            "kind": "spell",
            "required": False,
        },
        {
            "name": "levelup_spell_replace_to_1",
            "label": "Replacement Spell",
            "help_text": "Choose the new spell that replaces your selected known spell.",
            "options": replacement_options,
            "selected": str(values.get("levelup_spell_replace_to_1") or "").strip(),
            "group_key": "levelup_spell_replace_to_1",
            "kind": "spell",
            "required": False,
        },
    ]


def _build_spell_options_from_payload_keys(
    *,
    payload_keys: set[str],
    existing_spells: list[dict[str, Any]],
    spell_catalog: dict[str, Any],
) -> list[dict[str, str]]:
    options: list[dict[str, str]] = []
    seen_values: set[str] = set()
    remaining_keys = set(payload_keys)
    for spell_payload in existing_spells:
        payload_key = _spell_payload_catalog_identity_key(
            spell_payload,
            spell_catalog,
        )
        if not payload_key or payload_key not in remaining_keys:
            continue
        entry = _resolve_spell_payload_entry(spell_payload, spell_catalog)
        value = (
            entry.entry_key
            if entry is not None
            else _spell_payload_key(spell_payload)
        )
        label = entry.title if entry is not None else str(spell_payload.get("name") or value).strip()
        remaining_keys.discard(payload_key)
        if not value or value in seen_values:
            continue
        seen_values.add(value)
        options.append(_choice_option(label, value))
    for payload_key in sorted(remaining_keys):
        selected_value = payload_key.removeprefix("entry:")
        entry = _resolve_spell_entry(selected_value, spell_catalog)
        value = entry.entry_key if entry is not None else payload_key
        label = entry.title if entry is not None else payload_key
        if not value or value in seen_values:
            continue
        seen_values.add(value)
        options.append(_choice_option(label, value))
    return options


def _build_level_up_spell_payloads(
    *,
    current_definition: CharacterDefinition,
    selected_class: SystemsEntryRecord,
    selected_subclass: SystemsEntryRecord | None,
    feat_selections: list[dict[str, Any]],
    choice_sections: list[dict[str, Any]],
    selected_choices: dict[str, list[str]],
    spell_catalog: dict[str, Any],
    target_level: int,
    feature_entries: list[dict[str, Any]] | None = None,
    automatic_prepared_feature_entries: list[dict[str, Any]] | None = None,
    selected_campaign_option_payloads: list[dict[str, Any]] | None = None,
    class_row_id: str = "",
    source_authority: Any | None = None,
    output_contributors: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    class_name = selected_class.title
    spell_mode = _spellcasting_mode_for_class(
        class_name,
        selected_class=selected_class,
        selected_subclass=selected_subclass,
        row_level=target_level,
    )
    existing_spell_rows = [
        dict(row or {})
        for row in list((current_definition.spellcasting or {}).get("class_rows") or [])
        if isinstance(row, dict)
    ]
    if not existing_spell_rows and class_row_id:
        existing_spell_rows = [{"class_row_id": class_row_id}]
    raw_existing_spells = deepcopy(list((current_definition.spellcasting or {}).get("spells") or []))
    active_choice_ids = None
    preparable_choice_ids, available_choice_ids = set(), set()
    values = _values_from_selected_choices(choice_sections, selected_choices)
    if has_native_grants(current_definition):
        if source_authority is not None:
            ledger = source_authority.spell_choice_ledger
        elif current_definition.spellcasting.get("native_grant_projection") is True:
            ledger = current_definition.spellcasting.get("native_choice_ledger")
        else:
            raise ValueError("Refresh the qualified class choice view before advancing.")
        if not isinstance(ledger, dict):
            raise ValueError("Refresh the qualified class choice ledger before advancing.")
        active_choice_ids = {choice.get("spell_id") for choice in ledger.get("choices", [])
                             if isinstance(choice, dict) and choice.get("ordinary_counted") is True}
        if spell_mode == "prepared":
            preparable_choice_ids = {choice.get("spell_id") for choice in ledger.get("choices", [])
                if isinstance(choice, dict) and choice.get("class_row_id") == class_row_id
                and choice.get("class_list_available") is True
                and choice.get("ordinary_eligible") is True and choice.get("current_usable") is True}
            available_choice_ids = {choice.get("spell_id") for choice in ledger.get("choices", [])
                if isinstance(choice, dict) and choice.get("spell_id") in preparable_choice_ids
                and choice.get("current_reconstruction_role") == "available"}
        elif spell_mode == "wizard":
            preparable_choice_ids = {choice.get("spell_id") for choice in ledger.get("choices", [])
                if isinstance(choice, dict) and choice.get("class_row_id") == class_row_id
                and choice.get("pool") == "spellbook" and choice.get("historical_state") == "active"
                and choice.get("ordinary_counted") is True and choice.get("ordinary_eligible") is True
                and choice.get("current_usable") is True and type(choice.get("ordinary_prepared")) is bool}
        affected_kinds = set()
        if selected_choices.get("levelup_spell_cantrips"):
            affected_kinds.add("cantrip")
        if selected_choices.get("levelup_spell_known") or any(
                values.get(key) for key in ("levelup_spell_replace_from_1", "levelup_spell_replace_to_1")):
            affected_kinds.add("known")
        if selected_choices.get("levelup_prepared_spells") or selected_choices.get("levelup_wizard_prepared"):
            affected_kinds.add("prepared")
        if selected_choices.get("levelup_wizard_spellbook"):
            affected_kinds.add("spellbook")
        for field_name, replacement_from in values.items():
            if not (replacement_from and field_name.startswith("levelup_spell_support_replace_")
                    and "_from_" in field_name):
                continue
            from_key = _spell_payload_map_key_for_selection(
                replacement_from, spell_catalog, class_row_id=class_row_id,
            )
            from_ids = {row.get("id") for row in raw_existing_spells if isinstance(row, dict)
                        and _spell_payload_map_key(row) == from_key}
            for choice in ledger.get("choices", []):
                if (isinstance(choice, dict) and choice.get("spell_id") in from_ids
                        and choice.get("class_row_id") == class_row_id
                        and choice.get("retained_obligation") is True):
                    affected_kinds.add(choice.get("pool") or ("known" if spell_mode == "known" else "prepared"))
        from .character_source_authority import resolve_native_spell_pool_inception
        for kind in affected_kinds:
            pools = [pool for pool in ledger.get("pools", []) if isinstance(pool, dict)
                     and pool.get("class_row_id") == class_row_id and pool.get("kind") == kind]
            inception = resolve_native_spell_pool_inception(
                current_definition, prior_authority=source_authority,
                class_row_id=class_row_id, selected_class=selected_class,
                selected_subclass=selected_subclass, target_level=target_level, kind=kind,
            )
            if not (len(pools) == 1 and pools[0].get("status") == "KNOWN") and not (
                    len(pools) <= 1 and source_authority is not None and inception.get("status") == "ABSENT"):
                raise ValueError("An unresolved class spell pool cannot supply an advancement choice.")
    existing_spells = _assign_spell_payload_class_rows(
        raw_existing_spells,
        spellcasting_rows=existing_spell_rows,
    )
    spells_by_key: dict[str, dict[str, Any]] = {}
    for spell in existing_spells:
        payload_key = _spell_payload_map_key(spell)
        if payload_key:
            spells_by_key[payload_key] = dict(spell)
    initial_class_choices = {key: deepcopy(row) for key, row in spells_by_key.items()
        if active_choice_ids is None or row.get("id") in active_choice_ids}
    retained_by_key = {key: deepcopy(row) for key, row in spells_by_key.items()}

    for selected_value in selected_choices.get("levelup_spell_cantrips", []):
        _add_spell_to_payloads(
            spells_by_key,
            output_contributors=output_contributors,
            selected_value=selected_value,
            spell_catalog=spell_catalog,
            mark="Cantrip",
            class_row_id=class_row_id,
        )
    if not has_native_grants(current_definition):
        for selected_value in _selected_additional_known_spell_values(selected_choices, prefix="levelup_bonus_spell_known"):
            _add_bonus_known_spell_to_payloads(
                spells_by_key, selected_value=selected_value, spell_catalog=spell_catalog, output_contributors=output_contributors,
                class_row_id=class_row_id,
            )
    if spell_mode in {"known", "prepared"}:
        mark = "Known" if spell_mode == "known" else "Prepared"
        group_key = "levelup_spell_known" if spell_mode == "known" else "levelup_prepared_spells"
        if spell_mode == "known":
            replacement_from = str(values.get("levelup_spell_replace_from_1") or "").strip()
            replacement_to = str(values.get("levelup_spell_replace_to_1") or "").strip()
            if replacement_from and replacement_to:
                _remove_spell_payload_aliases_for_selection(
                    spells_by_key,
                    selected_value=replacement_from,
                    spell_catalog=spell_catalog,
                    class_row_id=class_row_id,
                )
                _add_spell_to_payloads(
                    spells_by_key,
                    output_contributors=output_contributors,
                    selected_value=replacement_to,
                    spell_catalog=spell_catalog,
                    mark="Known",
                    class_row_id=class_row_id,
                )
        for selected_value in selected_choices.get(group_key, []):
            _add_spell_to_payloads(
                spells_by_key,
                output_contributors=output_contributors,
                selected_value=selected_value,
                spell_catalog=spell_catalog,
                mark=mark,
                class_row_id=class_row_id,
            )
    elif spell_mode == "wizard":
        existing_prepared = _spell_selection_values_by_mark(
            existing_spells,
            "Prepared",
            class_row_id=class_row_id,
            qualified_pool=next((pool for pool in ledger.get("pools", [])
                if pool.get("class_row_id") == class_row_id and pool.get("kind") == "prepared"), None)
                if has_native_grants(current_definition) else None,
            require_qualified_pool=has_native_grants(current_definition),
        )
        if existing_prepared is None:
            raise CharacterBuildError(
                "The current source could not verify the Wizard's prior preparation. "
                "Review the Character's spell sources before advancing."
            )
        new_spellbook_values = list(selected_choices.get("levelup_wizard_spellbook", []))
        new_prepared_values = set(selected_choices.get("levelup_wizard_prepared", []))
        for selected_value in new_spellbook_values:
            _add_spell_to_payloads(
                spells_by_key,
                output_contributors=output_contributors,
                selected_value=selected_value,
                spell_catalog=spell_catalog,
                mark="Prepared + Spellbook" if selected_value in new_prepared_values else "Spellbook",
                class_row_id=class_row_id,
            )
        for selected_value in new_prepared_values:
            payload_key = _spell_payload_map_key_for_selection(
                selected_value,
                spell_catalog,
                class_row_id=class_row_id,
            )
            existing_payload = spells_by_key.get(payload_key)
            if existing_payload is None:
                _add_spell_to_payloads(
                    spells_by_key,
                    output_contributors=output_contributors,
                    selected_value=selected_value,
                    spell_catalog=spell_catalog,
                    mark="Prepared + Spellbook",
                    class_row_id=class_row_id,
                )
                continue
            if "Prepared" not in str(existing_payload.get("mark") or ""):
                existing_payload["mark"] = _merge_spell_mark(str(existing_payload.get("mark") or "").strip(), "Prepared")
        for selected_value in existing_prepared:
            payload_key = _spell_payload_map_key_for_selection(
                selected_value,
                spell_catalog,
                class_row_id=class_row_id,
            )
            existing_payload = spells_by_key.get(payload_key)
            if existing_payload is not None and "Prepared" not in str(existing_payload.get("mark") or ""):
                existing_payload["mark"] = _merge_spell_mark(str(existing_payload.get("mark") or "").strip(), "Prepared")

    explicit_class_choices = deepcopy(spells_by_key)
    ordinary_values = list(selected_choices.get("levelup_spell_cantrips", []))
    ordinary_group = {"known": "levelup_spell_known", "prepared": "levelup_prepared_spells",
                      "wizard": "levelup_wizard_spellbook"}.get(spell_mode)
    if ordinary_group:
        ordinary_values += list(selected_choices.get(ordinary_group, []))
    if spell_mode == "known" and values.get("levelup_spell_replace_to_1"):
        ordinary_values.append(values["levelup_spell_replace_to_1"])
    ordinary_keys = {_spell_payload_map_key_for_selection(value, spell_catalog, class_row_id=class_row_id)
                     for value in ordinary_values}
    prepared_selection_keys = ({_spell_payload_map_key_for_selection(value, spell_catalog, class_row_id=class_row_id)
        for value in selected_choices.get("levelup_wizard_prepared" if spell_mode == "wizard" else "levelup_prepared_spells", [])}
        if spell_mode in {"prepared", "wizard"} else set())
    if has_native_grants(current_definition):
        for key in ordinary_keys | prepared_selection_keys:
            if key in explicit_class_choices:
                if key in prepared_selection_keys and key in retained_by_key:
                    from .character_spell_grants import native_class_choice_state
                    retained = retained_by_key[key]
                    # Preparing a retained class-list observation cannot be
                    # disguised as a new choice or a feature-grant selection.
                    if (retained.get("id") not in preparable_choice_ids
                            or native_class_choice_state(retained) not in (None, "active")
                            or native_class_choice_state(retained) is None
                               and retained.get("id") not in available_choice_ids):
                        raise ValueError("Choose an independently qualified available class-list spell to prepare.")
                explicit_class_choices[key]["native_class_choice_state"] = "active"
                spells_by_key[key]["native_class_choice_state"] = "active"
    if has_native_grants(current_definition):
        for selected_value in _selected_additional_known_spell_values(selected_choices, prefix="levelup_bonus_spell_known"):
            _add_bonus_known_spell_to_payloads(
                spells_by_key, selected_value=selected_value, spell_catalog=spell_catalog, output_contributors=output_contributors,
                class_row_id=class_row_id,
            )
    for selected_value in _automatic_known_spell_values(
        selected_class=selected_class,
        selected_subclass=selected_subclass,
        target_level=target_level,
        feature_entries=feature_entries,
        output_contributors=output_contributors,
        spell_catalog=spell_catalog,
        class_row_id=class_row_id,
    ):
        _add_bonus_known_spell_to_payloads(
            spells_by_key,
            output_contributors=None,
            selected_value=selected_value,
            spell_catalog=spell_catalog,
            class_row_id=class_row_id,
        )
    for selected_value in _automatic_prepared_spell_values(
        selected_class=selected_class,
        selected_subclass=selected_subclass,
        target_level=target_level,
        feature_entries=automatic_prepared_feature_entries or feature_entries,
        output_contributors=output_contributors,
        spell_catalog=spell_catalog,
        class_row_id=class_row_id,
    ):
        _add_spell_to_payloads(
            spells_by_key,
            output_contributors=None,
            selected_value=selected_value,
            spell_catalog=spell_catalog,
            is_always_prepared=True,
            class_row_id=class_row_id,
        )
    _apply_spell_support_grants_to_payloads(
        spells_by_key,
        grants=_automatic_spell_support_grants(
            selected_class=selected_class,
            selected_subclass=selected_subclass,
            target_level=target_level,
            exact_level=target_level,
            feature_entries=feature_entries,
            output_contributors=output_contributors,
            spell_catalog=spell_catalog,
            class_row_id=class_row_id,
        ),
        spell_catalog=spell_catalog,
        class_row_id=class_row_id,
    )
    for spell_grant in _automatic_campaign_feature_spell_manager_grants(
        feature_entries=feature_entries,
        values=values,
        field_prefix_base="levelup_campaign_spell_manager",
        output_contributors=output_contributors,
        spell_catalog=spell_catalog,
        class_row_id=class_row_id,
    ):
        _add_bonus_known_spell_to_payloads(
            spells_by_key,
            output_contributors=output_contributors,
            selected_value=str(spell_grant.get("name") or "").strip(),
            spell_catalog=spell_catalog,
            class_row_id=class_row_id,
            prefer_known_mark=bool(spell_grant.get("prefer_known_mark", True)),
            **_spell_payload_support_kwargs(spell_grant),
        )
    _apply_selected_spell_support_fields_to_payloads(
        spells_by_key,
        output_contributors=output_contributors,
        selected_class=selected_class,
        selected_subclass=selected_subclass,
        spell_catalog=spell_catalog,
        target_level=target_level,
        values=values,
        field_prefix="levelup_spell_support",
        exact_level=target_level,
        feature_entries=feature_entries,
        class_row_id=class_row_id,
    )
    _apply_selected_campaign_feature_spell_manager_fields_to_payloads(
        spells_by_key,
        output_contributors=output_contributors,
        feature_entries=feature_entries,
        spell_catalog=spell_catalog,
        values=values,
        field_prefix_base="levelup_campaign_spell_manager",
        class_row_id=class_row_id,
    )
    _apply_selected_feat_spell_fields_to_payloads(
        spells_by_key,
        output_contributors=output_contributors,
        choice_sections=choice_sections,
        selected_choices=selected_choices,
        spell_catalog=spell_catalog,
        class_row_id=class_row_id,
    )
    _apply_selected_campaign_option_spells_to_payloads(
        spells_by_key,
        output_contributors=output_contributors,
        choice_sections=choice_sections,
        selected_choices=selected_choices,
        spell_catalog=spell_catalog,
        extra_option_payloads=selected_campaign_option_payloads,
        class_row_id=class_row_id,
    )
    for spell_grant in _supported_feat_spell_automatic_grants(feat_selections=feat_selections, output_contributors=output_contributors, spell_catalog=spell_catalog, class_row_id=class_row_id):
        _add_bonus_known_spell_to_payloads(
            spells_by_key,
            output_contributors=output_contributors,
            selected_value=str(spell_grant.get("name") or "").strip(),
            spell_catalog=spell_catalog,
            class_row_id=class_row_id,
            prefer_known_mark=bool(spell_grant.get("prefer_known_mark", True)),
            **_spell_payload_support_kwargs(spell_grant),
        )
    for spell_title in _automatic_feat_known_spell_values(
        feat_selections=feat_selections,
        values=values,
        target_level=target_level,
        output_contributors=output_contributors,
        spell_catalog=spell_catalog,
        class_row_id=class_row_id,
    ):
        _add_bonus_known_spell_to_payloads(
            spells_by_key,
            output_contributors=output_contributors,
            selected_value=spell_title,
            spell_catalog=spell_catalog,
            class_row_id=class_row_id,
        )
    for spell_title in _automatic_feat_prepared_spell_values(
        feat_selections=feat_selections,
        values=values,
        target_level=target_level,
        output_contributors=output_contributors,
        spell_catalog=spell_catalog,
        class_row_id=class_row_id,
    ):
        _add_spell_to_payloads(
            spells_by_key,
            output_contributors=output_contributors,
            selected_value=spell_title,
            spell_catalog=spell_catalog,
            is_always_prepared=True,
            class_row_id=class_row_id,
        )
    for spell_grant in _automatic_feat_innate_spell_values(
        feat_selections=feat_selections,
        values=values,
        target_level=target_level,
        output_contributors=output_contributors,
        spell_catalog=spell_catalog,
        class_row_id=class_row_id,
    ):
        _add_spell_to_payloads(
            spells_by_key,
            output_contributors=output_contributors,
            selected_value=str(spell_grant.get("name") or "").strip(),
            spell_catalog=spell_catalog,
            mark=str(spell_grant.get("mark") or "").strip(),
            is_ritual=bool(spell_grant.get("is_ritual")),
            class_row_id=class_row_id,
        )
    for spell_grant in _automatic_innate_spell_values(
        selected_class=selected_class,
        selected_subclass=selected_subclass,
        target_level=target_level,
        feature_entries=feature_entries,
        output_contributors=output_contributors,
        spell_catalog=spell_catalog,
        class_row_id=class_row_id,
    ):
        _add_spell_to_payloads(
            spells_by_key,
            output_contributors=output_contributors,
            selected_value=str(spell_grant.get("name") or "").strip(),
            spell_catalog=spell_catalog,
            mark=str(spell_grant.get("mark") or "").strip(),
            is_ritual=bool(spell_grant.get("is_ritual")),
            class_row_id=class_row_id,
        )
    _apply_selected_spell_support_replacements_to_payloads(
        spells_by_key,
        output_contributors=output_contributors,
        selected_class=selected_class,
        selected_subclass=selected_subclass,
        spell_catalog=spell_catalog,
        target_level=target_level,
        values=values,
        field_prefix="levelup_spell_support",
        exact_level=target_level,
        feature_entries=feature_entries,
        class_row_id=class_row_id,
    )

    structured_known_choices: list[str] = []
    if has_native_grants(current_definition):
        for field_name, replacement_from in values.items():
            if not field_name.startswith("levelup_spell_support_replace_known_") or "_from_" not in field_name:
                continue
            replacement_to = str(values.get(field_name.replace("_from_", "_to_")) or "").strip()
            if not replacement_from or not replacement_to:
                continue
            from_key = _spell_payload_map_key_for_selection(
                replacement_from, spell_catalog, class_row_id=class_row_id,
            )
            to_key = _spell_payload_map_key_for_selection(
                replacement_to, spell_catalog, class_row_id=class_row_id,
            )
            initial = initial_class_choices.get(from_key)
            if initial is None:
                # Existing nonordinary feature replacements keep their own
                # adapter; a category label cannot create ordinary ownership.
                continue
            if initial.get("id") not in active_choice_ids or to_key not in spells_by_key:
                raise ValueError("Choose an independently qualified ordinary spell to replace.")
            # Carry only the explicit ordinary replacement into the same raw
            # retention phase as the standard known-spell replacement.
            explicit_class_choices.pop(from_key, None)
            explicit_class_choices[to_key] = deepcopy(spells_by_key[to_key])
            explicit_class_choices[to_key]["native_class_choice_state"] = "active"
            spells_by_key[to_key]["native_class_choice_state"] = "active"
            structured_known_choices.append(replacement_to)
        # Legacy grant adapters are observations, not permission to rewrite an
        # existing migrated row. Only the validated class-choice phase above
        # may change a retained mark or remove a replaced class choice.
        from .character_spell_grants import native_grant_spell_ids, native_class_choice_state
        fixed_ids = native_grant_spell_ids(current_definition)
        chosen = ordinary_values + structured_known_choices
        replacement_to = str(values.get("levelup_spell_replace_to_1") or "").strip()
        if replacement_to:
            chosen.append(replacement_to)
        chosen_keys = {_spell_payload_map_key_for_selection(value, spell_catalog, class_row_id=class_row_id)
            for value in chosen}
        retained, raw_keys = [], set()
        for raw in raw_existing_spells:
            scoped = deepcopy(raw)
            if (len(existing_spell_rows) == 1 and not _spell_payload_class_row_id(scoped)
                    and not _spell_payload_source_row_id(scoped)):
                scoped["class_row_id"] = existing_spell_rows[0].get("class_row_id")
            key = _spell_payload_map_key(scoped)
            raw_keys.add(key)
            initial = initial_class_choices.get(key)
            explicit = explicit_class_choices.get(key)
            if initial is not None and explicit is None:
                if raw.get("id") in active_choice_ids:
                    preserved = deepcopy(raw)
                    preserved["native_class_choice_state"] = "retired"
                    retained.append(preserved)
                continue
            preserved = deepcopy(raw)
            preparing_retained = bool(key in prepared_selection_keys and explicit is not None
                and raw.get("id") in preparable_choice_ids)
            if preparing_retained and spell_mode == "wizard":
                from .character_spell_reconstruction import _marks as checkpoint_marks
                preparing_retained = checkpoint_marks(raw)[1] is False
            if preparing_retained:
                # Keep the exact original row, including its opaque ID and
                # feature/item metadata. Only present preparation flags and
                # the current selection state accompany the new preparation.
                preserved["native_class_choice_state"] = "active"
                preserved["mark"] = deepcopy(explicit.get("mark"))
                for field_name in ("is_prepared", "prepared"):
                    if field_name in preserved:
                        preserved[field_name] = True
            elif (key in chosen_keys and explicit is not None
                    and (raw.get("id") in active_choice_ids or raw.get("id") in fixed_ids
                         or native_class_choice_state(raw) == "retired")):
                preserved["native_class_choice_state"] = "active"
            if (initial is not None and explicit is not None and explicit.get("mark") != initial.get("mark")
                    and (spell_mode != "wizard" or preparing_retained)):
                preserved["mark"] = deepcopy(explicit.get("mark"))
            retained.append(preserved)
        additions = [deepcopy(row) for key, row in spells_by_key.items() if key not in raw_keys]
        for row in additions:
            if not row.get("id") and dict(row.get("systems_ref") or {}).get("entry_key"):
                row["id"] = "spell:" + canonical_digest([
                    row.get("class_row_id"), row.get("spell_source_row_id"),
                    publication_identity(row["systems_ref"]),
                ])
        return retained + additions
    return list(spells_by_key.values())


def _level_up_slot_progression_for_class(
    class_name: str,
    target_level: int,
    *,
    selected_class: SystemsEntryRecord | None = None,
    selected_subclass: SystemsEntryRecord | None = None,
) -> list[dict[str, Any]]:
    return _spell_slot_progression_for_class_level(
        class_name,
        target_level,
        selected_class=selected_class,
        selected_subclass=selected_subclass,
    )


def _build_level_one_spell_payloads(
    *,
    selected_class: SystemsEntryRecord,
    selected_subclass: SystemsEntryRecord | None,
    feat_selections: list[dict[str, Any]],
    choice_sections: list[dict[str, Any]],
    selected_choices: dict[str, list[str]],
    spell_catalog: dict[str, Any],
    feature_entries: list[dict[str, Any]] | None = None,
    campaign_option_payloads: list[dict[str, Any]] | None = None,
    canonical_activation: bool = False,
    acquisition_context: Any | None = None,
    output_contributors: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    from .character_spell_grants import AcquisitionContext
    mark_ordinary = bool(canonical_activation and isinstance(acquisition_context, AcquisitionContext)
                         and acquisition_context.mode == "create")
    class_name = selected_class.title
    spell_mode = _spellcasting_mode_for_class(
        class_name,
        selected_class=selected_class,
        selected_subclass=selected_subclass,
        row_level=1,
    )
    spells_by_key: dict[str, dict[str, Any]] = {}
    values = _values_from_selected_choices(choice_sections, selected_choices)
    for selected_value in selected_choices.get("spell_cantrips", []):
        _add_spell_to_payloads(
            spells_by_key,
            output_contributors=output_contributors,
            selected_value=selected_value,
            spell_catalog=spell_catalog,
            mark="Cantrip",
        )
    if not mark_ordinary:
        for selected_value in _selected_additional_known_spell_values(selected_choices, prefix="bonus_spell_known"):
            _add_bonus_known_spell_to_payloads(
                spells_by_key, selected_value=selected_value, spell_catalog=spell_catalog, output_contributors=output_contributors,
            )
    if spell_mode == "known":
        for selected_value in selected_choices.get("spell_level_one", []):
            _add_spell_to_payloads(
                spells_by_key,
                output_contributors=output_contributors,
                selected_value=selected_value,
                spell_catalog=spell_catalog,
                mark="Known",
            )
    elif spell_mode == "prepared":
        for selected_value in selected_choices.get("spell_level_one", []):
            _add_spell_to_payloads(
                spells_by_key,
                output_contributors=output_contributors,
                selected_value=selected_value,
                spell_catalog=spell_catalog,
                mark="Prepared",
            )
    elif spell_mode == "wizard":
        prepared_values = set(selected_choices.get("wizard_prepared", []))
        for selected_value in selected_choices.get("wizard_spellbook", []):
            _add_spell_to_payloads(
                spells_by_key,
                output_contributors=output_contributors,
                selected_value=selected_value,
                spell_catalog=spell_catalog,
                mark="Prepared + Spellbook" if selected_value in prepared_values else "Spellbook",
            )

    # This partition is captured before bonus/support/feat/innate/campaign
    # adapters merge their independently granted spell observations.
    if mark_ordinary:
        ordinary_values = list(selected_choices.get("spell_cantrips", []))
        if spell_mode in {"known", "prepared"}:
            ordinary_values += list(selected_choices.get("spell_level_one", []))
        elif spell_mode == "wizard":
            ordinary_values += list(selected_choices.get("wizard_spellbook", []))
        for value in ordinary_values:
            key = _spell_payload_map_key_for_selection(value, spell_catalog)
            if key in spells_by_key:
                spells_by_key[key]["native_class_choice_state"] = "active"
        for selected_value in _selected_additional_known_spell_values(selected_choices, prefix="bonus_spell_known"):
            _add_bonus_known_spell_to_payloads(
                spells_by_key, selected_value=selected_value, spell_catalog=spell_catalog, output_contributors=output_contributors,
            )

    for spell_title in _automatic_known_spell_values(
        selected_class=selected_class,
        selected_subclass=selected_subclass,
        target_level=1,
        feature_entries=feature_entries,
        output_contributors=output_contributors,
        spell_catalog=spell_catalog,
        class_row_id="",
    ):
        _add_bonus_known_spell_to_payloads(
            spells_by_key,
            output_contributors=None,
            selected_value=spell_title,
            spell_catalog=spell_catalog,
        )

    for spell_title in _automatic_prepared_spell_values(
        selected_class=selected_class,
        selected_subclass=selected_subclass,
        target_level=1,
        feature_entries=feature_entries,
        output_contributors=output_contributors,
        spell_catalog=spell_catalog,
        class_row_id="",
    ):
        _add_spell_to_payloads(
            spells_by_key,
            output_contributors=None,
            selected_value=spell_title,
            spell_catalog=spell_catalog,
            is_always_prepared=True,
        )

    _apply_spell_support_grants_to_payloads(
        spells_by_key,
        grants=_automatic_spell_support_grants(
            selected_class=selected_class,
            selected_subclass=selected_subclass,
            target_level=1,
            feature_entries=feature_entries,
            output_contributors=output_contributors,
            spell_catalog=spell_catalog,
            class_row_id="",
        ),
        spell_catalog=spell_catalog,
    )
    for spell_grant in _automatic_campaign_feature_spell_manager_grants(
        feature_entries=feature_entries,
        values=values,
        field_prefix_base="campaign_spell_manager",
        output_contributors=output_contributors,
        spell_catalog=spell_catalog,
        class_row_id="",
    ):
        _add_bonus_known_spell_to_payloads(
            spells_by_key,
            output_contributors=output_contributors,
            selected_value=str(spell_grant.get("name") or "").strip(),
            spell_catalog=spell_catalog,
            prefer_known_mark=bool(spell_grant.get("prefer_known_mark", True)),
            **_spell_payload_support_kwargs(spell_grant),
        )
    _apply_selected_spell_support_fields_to_payloads(
        spells_by_key,
        output_contributors=output_contributors,
        selected_class=selected_class,
        selected_subclass=selected_subclass,
        spell_catalog=spell_catalog,
        target_level=1,
        values=values,
        field_prefix="spell_support",
        feature_entries=feature_entries,
    )
    _apply_selected_campaign_feature_spell_manager_fields_to_payloads(
        spells_by_key,
        output_contributors=output_contributors,
        feature_entries=feature_entries,
        spell_catalog=spell_catalog,
        values=values,
        field_prefix_base="campaign_spell_manager",
    )
    for spell_title in _automatic_feat_known_spell_values(
        feat_selections=feat_selections,
        values=values,
        target_level=1,
        output_contributors=output_contributors,
        spell_catalog=spell_catalog,
        class_row_id="",
    ):
        _add_bonus_known_spell_to_payloads(
            spells_by_key,
            output_contributors=output_contributors,
            selected_value=spell_title,
            spell_catalog=spell_catalog,
        )
    for spell_title in _automatic_feat_prepared_spell_values(
        feat_selections=feat_selections,
        values=values,
        target_level=1,
        output_contributors=output_contributors,
        spell_catalog=spell_catalog,
        class_row_id="",
    ):
        _add_spell_to_payloads(
            spells_by_key,
            output_contributors=output_contributors,
            selected_value=spell_title,
            spell_catalog=spell_catalog,
            is_always_prepared=True,
        )
    for spell_grant in _automatic_feat_innate_spell_values(
        feat_selections=feat_selections,
        values=values,
        target_level=1,
        output_contributors=output_contributors,
        spell_catalog=spell_catalog,
        class_row_id="",
    ):
        _add_spell_to_payloads(
            spells_by_key,
            output_contributors=output_contributors,
            selected_value=str(spell_grant.get("name") or "").strip(),
            spell_catalog=spell_catalog,
            mark=str(spell_grant.get("mark") or "").strip(),
            is_ritual=bool(spell_grant.get("is_ritual")),
        )
    for spell_grant in _automatic_innate_spell_values(
        selected_class=selected_class,
        selected_subclass=selected_subclass,
        target_level=1,
        feature_entries=feature_entries,
        output_contributors=output_contributors,
        spell_catalog=spell_catalog,
        class_row_id="",
    ):
        _add_spell_to_payloads(
            spells_by_key,
            output_contributors=output_contributors,
            selected_value=str(spell_grant.get("name") or "").strip(),
            spell_catalog=spell_catalog,
            mark=str(spell_grant.get("mark") or "").strip(),
            is_ritual=bool(spell_grant.get("is_ritual")),
        )
    _apply_selected_feat_spell_fields_to_payloads(
        spells_by_key,
        output_contributors=output_contributors,
        choice_sections=choice_sections,
        selected_choices=selected_choices,
        spell_catalog=spell_catalog,
    )
    for spell_grant in _supported_feat_spell_automatic_grants(feat_selections=feat_selections, output_contributors=output_contributors, spell_catalog=spell_catalog, class_row_id=""):
        _add_bonus_known_spell_to_payloads(
            spells_by_key,
            output_contributors=output_contributors,
            selected_value=str(spell_grant.get("name") or "").strip(),
            spell_catalog=spell_catalog,
            prefer_known_mark=bool(spell_grant.get("prefer_known_mark", True)),
            **_spell_payload_support_kwargs(spell_grant),
        )
    _apply_selected_campaign_option_spells_to_payloads(
        spells_by_key,
        output_contributors=output_contributors,
        choice_sections=choice_sections,
        selected_choices=selected_choices,
        spell_catalog=spell_catalog,
        extra_option_payloads=campaign_option_payloads,
    )
    _apply_selected_spell_support_replacements_to_payloads(
        spells_by_key,
        output_contributors=output_contributors,
        selected_class=selected_class,
        selected_subclass=selected_subclass,
        spell_catalog=spell_catalog,
        target_level=1,
        values=values,
        field_prefix="spell_support",
        feature_entries=feature_entries,
    )

    return list(spells_by_key.values())


def _spell_payload_key(spell_payload: dict[str, Any]) -> str:
    systems_ref = dict(spell_payload.get("systems_ref") or {})
    return str(systems_ref.get("slug") or spell_payload.get("name") or "").strip()


def _spell_payload_identity_key(spell_payload: dict[str, Any]) -> str:
    """Return durable stored identity without changing slug-based form values."""
    if spell_payload.get("item_spell_review_placeholder"):
        return f"item-review:{spell_payload['item_spell_review_placeholder']}"
    systems_ref = dict(spell_payload.get("systems_ref") or {})
    entry_key = str(systems_ref.get("entry_key") or "").strip()
    if entry_key:
        return f"entry:{entry_key}"
    entry_slug = str(systems_ref.get("slug") or "").strip()
    if entry_slug:
        return f"slug:{entry_slug}"
    spell_name = str(spell_payload.get("name") or "").strip()
    return f"name:{normalize_lookup(spell_name)}" if spell_name else ""


def _spell_payload_normalization_identity(spell_payload: dict[str, Any]) -> str:
    systems_ref = dict(spell_payload.get("systems_ref") or {})
    if str(systems_ref.get("entry_key") or systems_ref.get("slug") or "").strip():
        return _spell_payload_identity_key(spell_payload)
    page_ref = _normalize_page_ref_payload(spell_payload.get("page_ref"))
    if page_ref is not None:
        page_identity = _normalize_explicit_link_identity(
            systems_ref={},
            page_ref=page_ref,
        )
        if page_identity:
            return page_identity
    return _spell_payload_identity_key(spell_payload)


def _spell_payload_class_row_id(spell_payload: dict[str, Any]) -> str:
    return str(spell_payload.get("class_row_id") or "").strip()


def _spell_payload_source_row_id(spell_payload: dict[str, Any]) -> str:
    return str(spell_payload.get("spell_source_row_id") or "").strip()


def _spell_payload_management_row(spell_payload: dict[str, Any]) -> tuple[str, str]:
    class_row_id = _spell_payload_class_row_id(spell_payload)
    if class_row_id:
        return "class", class_row_id
    source_row_id = _spell_payload_source_row_id(spell_payload)
    if source_row_id:
        return str(spell_payload.get("spell_source_row_kind") or "source").strip() or "source", source_row_id
    return "", ""


def _spell_payload_management_row_id(spell_payload: dict[str, Any]) -> str:
    return _spell_payload_management_row(spell_payload)[1]


def _spell_payload_management_scope_key(spell_payload: dict[str, Any]) -> str:
    row_kind, row_id = _spell_payload_management_row(spell_payload)
    if not row_id:
        return ""
    if row_kind == "class":
        return row_id
    return f"{row_kind}:{row_id}"


def _spell_access_payload(raw_value: Any) -> dict[str, Any]:
    payload = dict(raw_value or {}) if isinstance(raw_value, dict) else {}
    if payload.get("spell_access_needs_review"):
        return {}
    access_type = str(payload.get("spell_access_type") or payload.get("access_type") or "").strip()
    if access_type not in {SPELL_ACCESS_TYPE_AT_WILL, SPELL_ACCESS_TYPE_FREE_CAST}:
        return {}
    normalized = {"spell_access_type": access_type}
    if access_type == SPELL_ACCESS_TYPE_FREE_CAST:
        try:
            uses = int(payload.get("spell_access_uses", payload.get("access_uses")) or 0)
        except (TypeError, ValueError):
            uses = 0
        if uses > 0:
            normalized["spell_access_uses"] = uses
        reset_on = str(payload.get("spell_access_reset_on") or payload.get("access_reset_on") or "").strip()
        if reset_on:
            normalized["spell_access_reset_on"] = reset_on
    return normalized


def _spell_access_badge_label(raw_value: Any) -> str:
    if isinstance(raw_value, dict) and raw_value.get("spell_access_needs_review"):
        return "Spell access needs review"
    access_payload = _spell_access_payload(raw_value)
    access_type = str(access_payload.get("spell_access_type") or "").strip()
    if access_type == SPELL_ACCESS_TYPE_AT_WILL:
        return "At will"
    if access_type != SPELL_ACCESS_TYPE_FREE_CAST:
        return ""
    reset_on = str(access_payload.get("spell_access_reset_on") or "").strip()
    reset_label = SPELL_ACCESS_RESET_LABELS.get(reset_on, _humanize_words(reset_on))
    try:
        uses = int(access_payload.get("spell_access_uses") or 0)
    except (TypeError, ValueError):
        uses = 0
    if uses > 0 and reset_label:
        return f"{uses} / {reset_label}"
    if reset_label:
        return f"Free cast ({reset_label})"
    return "Free cast"


def _spell_source_support_payload(raw_value: Any) -> dict[str, Any]:
    payload = dict(raw_value or {}) if isinstance(raw_value, dict) else {}
    raw_source = payload.get("spell_source", payload.get("source"))
    source_payload = dict(raw_source or {}) if isinstance(raw_source, dict) else {}
    source_row_id = str(
        payload.get("spell_source_row_id")
        or source_payload.get("row_id")
        or source_payload.get("id")
        or ""
    ).strip()
    source_row_title = str(
        payload.get("spell_source_row_title")
        or source_payload.get("title")
        or source_payload.get("label")
        or ""
    ).strip()
    if not source_row_id and source_row_title:
        source_row_id = f"spell-source:{slugify(source_row_title)}"

    grant_source_label = str(
        payload.get("grant_source_label")
        or source_payload.get("grant_source_label")
        or source_row_title
        or ""
    ).strip()
    if not source_row_id:
        return {"grant_source_label": grant_source_label} if grant_source_label else {}

    support_payload: dict[str, Any] = {
        "spell_source_row_id": source_row_id,
        "spell_source_row_kind": str(
            payload.get("spell_source_row_kind")
            or source_payload.get("row_kind")
            or source_payload.get("kind")
            or "source"
        ).strip()
        or "source",
    }
    if source_row_title:
        support_payload["spell_source_row_title"] = source_row_title
    ability_key = _prepared_spell_formula_ability_key(
        str(
            payload.get("spell_source_ability_key")
            or source_payload.get("ability_key")
            or source_payload.get("spellcasting_ability_key")
            or ""
        ).strip()
    )
    if ability_key:
        support_payload["spell_source_ability_key"] = ability_key
    source_mode = str(
        payload.get("spell_source_mode")
        or source_payload.get("mode")
        or ""
    ).strip()
    if source_mode:
        support_payload["spell_source_mode"] = source_mode
    spell_list_class_name = str(
        payload.get("spell_source_spell_list_class_name")
        or source_payload.get("spell_list_class_name")
        or source_payload.get("class_name")
        or ""
    ).strip()
    if spell_list_class_name:
        support_payload["spell_source_spell_list_class_name"] = spell_list_class_name
    if grant_source_label:
        support_payload["grant_source_label"] = grant_source_label
    return support_payload


def _merge_spell_support_kwargs(
    base: dict[str, Any] | None,
    overrides: dict[str, Any] | None,
) -> dict[str, Any]:
    merged = dict(base or {})
    for key, value in dict(overrides or {}).items():
        if value in {"", None}:
            continue
        merged[key] = value
    return merged


def _spell_support_support_kwargs(
    raw_value: Any,
    *,
    inherited_support_kwargs: dict[str, Any] | None = None,
) -> dict[str, Any]:
    support_kwargs = _merge_spell_support_kwargs(
        inherited_support_kwargs,
        _spell_source_support_payload(raw_value),
    )
    return _merge_spell_support_kwargs(support_kwargs, _spell_access_payload(raw_value))


def _spell_payload_support_kwargs(raw_value: Any) -> dict[str, Any]:
    payload = dict(raw_value or {}) if isinstance(raw_value, dict) else {}
    support_kwargs: dict[str, Any] = {}
    source_row_id = _spell_payload_source_row_id(payload)
    if source_row_id:
        support_kwargs["spell_source_row_id"] = source_row_id
        support_kwargs["spell_source_row_kind"] = (
            str(payload.get("spell_source_row_kind") or "source").strip() or "source"
        )
        support_kwargs["spell_source_row_title"] = str(payload.get("spell_source_row_title") or "").strip()
        support_kwargs["spell_source_ability_key"] = str(payload.get("spell_source_ability_key") or "").strip()
        support_kwargs["spell_source_mode"] = str(payload.get("spell_source_mode") or "").strip()
        support_kwargs["spell_source_spell_list_class_name"] = str(
            payload.get("spell_source_spell_list_class_name") or ""
        ).strip()
    grant_source_label = str(payload.get("grant_source_label") or "").strip()
    if grant_source_label:
        support_kwargs["grant_source_label"] = grant_source_label
    support_kwargs.update(_spell_access_payload(payload))
    if payload.get("spell_access_needs_review"):
        support_kwargs["spell_access_needs_review"] = True
    return support_kwargs


def _apply_spell_payload_support_metadata(
    spell_payload: dict[str, Any],
    support_payload: dict[str, Any],
) -> None:
    source_row_id = str(support_payload.get("spell_source_row_id") or "").strip()
    if source_row_id:
        spell_payload["spell_source_row_id"] = source_row_id
        spell_payload["spell_source_row_kind"] = (
            str(support_payload.get("spell_source_row_kind") or "source").strip() or "source"
        )
        spell_source_row_title = str(support_payload.get("spell_source_row_title") or "").strip()
        if spell_source_row_title:
            spell_payload["spell_source_row_title"] = spell_source_row_title
        spell_source_ability_key = _prepared_spell_formula_ability_key(
            str(support_payload.get("spell_source_ability_key") or "").strip()
        )
        if spell_source_ability_key:
            spell_payload["spell_source_ability_key"] = spell_source_ability_key
        spell_source_mode = str(support_payload.get("spell_source_mode") or "").strip()
        if spell_source_mode:
            spell_payload["spell_source_mode"] = spell_source_mode
        spell_source_spell_list_class_name = str(
            support_payload.get("spell_source_spell_list_class_name") or ""
        ).strip()
        if spell_source_spell_list_class_name:
            spell_payload["spell_source_spell_list_class_name"] = spell_source_spell_list_class_name
        spell_payload.pop("class_row_id", None)
    grant_source_label = str(support_payload.get("grant_source_label") or "").strip()
    if grant_source_label:
        spell_payload["grant_source_label"] = grant_source_label
    if support_payload.get("spell_access_needs_review"):
        _quarantine_spell_access(spell_payload)
        return
    if spell_payload.get("spell_access_needs_review"):
        return
    access_payload = _spell_access_payload(support_payload)
    if access_payload:
        spell_payload.update(access_payload)


def _quarantine_spell_access(payload: dict[str, Any]) -> None:
    for key in (
        "spell_access_type", "spell_access_uses", "spell_access_reset_on",
        "access_type", "access_uses", "access_reset_on",
    ):
        payload.pop(key, None)
    payload["spell_access_needs_review"] = True


def _quarantine_item_spell_entitlement(payload: dict[str, Any]) -> None:
    """Keep item review rows visible without grant-derived entitlement."""
    payload["item_spell_review_only"] = True
    _quarantine_reviewed_spell_entitlement(payload)


def _quarantine_conflicting_source_spell_entitlement(payload: dict[str, Any]) -> None:
    """Withhold a non-item claim sharing an ambiguous effective source ID."""
    if "spell_source_collision_original" not in payload:
        payload["spell_source_collision_original"] = {
            key: payload[key] for key in _SPELL_SOURCE_COLLISION_CLAIM_KEYS if key in payload
        }
    payload["spell_source_review_only"] = True
    _quarantine_reviewed_spell_entitlement(payload)


_SPELL_SOURCE_COLLISION_CLAIM_KEYS = (
    "mark", "is_always_prepared", "is_bonus_known", "is_ritual", "catalog_is_ritual",
    "spell_access_type", "spell_access_uses", "spell_access_reset_on",
    "access_type", "access_uses", "access_reset_on", "spell_access_needs_review",
    "base_mark", "base_is_always_prepared", "base_is_bonus_known", "base_is_ritual",
)


def _restore_conflicting_source_spell_entitlement(payload: dict[str, Any]) -> None:
    """Restore the owner's original choice/claim before current item inventory runs."""
    original = payload.get("spell_source_collision_original")
    if not payload.get("spell_source_review_only") or not isinstance(original, dict):
        return
    payload.pop("spell_source_collision_original", None)
    payload.pop("spell_source_review_only", None)
    for key in _SPELL_SOURCE_COLLISION_CLAIM_KEYS:
        payload.pop(key, None)
    payload.update({key: value for key, value in original.items() if key in _SPELL_SOURCE_COLLISION_CLAIM_KEYS})


def _quarantine_reviewed_spell_entitlement(payload: dict[str, Any]) -> None:
    _quarantine_spell_access(payload)
    payload["mark"] = ""
    payload["is_always_prepared"] = False
    payload["is_bonus_known"] = False
    # The editor resets campaign choices from these durable base fields.
    for key, empty in (
        ("base_mark", ""),
        ("base_is_always_prepared", False),
        ("base_is_bonus_known", False),
        ("base_is_ritual", False),
    ):
        if key in payload:
            payload[key] = empty
    # Retain the catalog fact separately from grant-derived action eligibility.
    if payload.get("is_ritual"):
        payload["catalog_is_ritual"] = True
    payload["is_ritual"] = False


def _spell_access_claim(payload: dict[str, Any]) -> tuple[str, int, str] | None:
    access = _spell_access_payload(payload)
    if not access:
        return None
    return (
        str(access.get("spell_access_type") or ""),
        int(access.get("spell_access_uses") or 0),
        str(access.get("spell_access_reset_on") or ""),
    )


def _spell_payload_map_key(spell_payload: dict[str, Any]) -> str:
    payload_key = _spell_payload_identity_key(spell_payload)
    if not payload_key:
        return ""
    scope_key = _spell_payload_management_scope_key(spell_payload)
    return f"{scope_key}::{payload_key}" if scope_key else payload_key


def _spell_lookup_key(selected_value: str, spell_catalog: dict[str, Any]) -> str:
    spell_entry = _resolve_spell_entry(selected_value, spell_catalog)
    if spell_entry is not None:
        return spell_entry.slug
    if str(selected_value).startswith("source-spell:"):
        return ""  # A missing exact tagged owner is not an unknown spell grant.
    return str(selected_value or "").strip()


def _spell_payload_map_key_for_selection(
    selected_value: str,
    spell_catalog: dict[str, Any],
    *,
    class_row_id: str = "",
) -> str:
    spell_entry = _resolve_spell_entry(selected_value, spell_catalog)
    return _spell_payload_map_key(
        {
            "systems_ref": _systems_ref_from_entry(spell_entry),
            "name": selected_value,
            "class_row_id": class_row_id,
        }
    )


def _remove_spell_payload_aliases_for_selection(
    spells_by_key: dict[str, dict[str, Any]],
    *,
    selected_value: str,
    spell_catalog: dict[str, Any],
    class_row_id: str = "",
) -> None:
    selected_entry = _resolve_spell_entry(selected_value, spell_catalog)
    selected_entry_key = (
        str(selected_entry.entry_key or "").strip()
        if selected_entry is not None
        else ""
    )
    if not selected_entry_key:
        spells_by_key.pop(
            _spell_payload_map_key(
                {
                    "systems_ref": {"slug": selected_value},
                    "class_row_id": class_row_id,
                }
            ),
            None,
        )
        spells_by_key.pop(
            _spell_payload_map_key(
                {
                    "name": selected_value,
                    "class_row_id": class_row_id,
                }
            ),
            None,
        )
        return

    selected_identity = f"entry:{selected_entry_key}"
    selected_scope = str(class_row_id or "").strip()
    for payload_map_key, spell_payload in list(spells_by_key.items()):
        if _spell_payload_management_scope_key(spell_payload) != selected_scope:
            continue
        if (
            _spell_payload_catalog_identity_key(spell_payload, spell_catalog)
            != selected_identity
        ):
            continue
        spells_by_key.pop(payload_map_key, None)


def _spell_selection_values_by_mark(
    spell_payloads: list[dict[str, Any]],
    mark_fragment: str,
    *,
    exclude_bonus_known: bool = False,
    class_row_id: str = "",
    qualified_pool: dict[str, Any] | None = None,
    require_qualified_pool: bool = False,
    replaceable_only: bool = False,
) -> set[str] | None:
    if require_qualified_pool and (qualified_pool is None or qualified_pool.get("status") != "KNOWN"):
        return None
    qualified_ids = (set(qualified_pool.get("ordinary_spell_ids" if replaceable_only else "counted_spell_ids") or [])
                     if qualified_pool is not None else None)
    values: set[str] = set()
    normalized_mark = normalize_lookup(mark_fragment)
    clean_class_row_id = str(class_row_id or "").strip()
    for spell_payload in spell_payloads:
        if qualified_ids is not None:
            if spell_payload.get("id") not in qualified_ids:
                continue
        elif exclude_bonus_known and bool(spell_payload.get("is_bonus_known")):
            continue
        if clean_class_row_id and _spell_payload_class_row_id(dict(spell_payload or {})) != clean_class_row_id:
            continue
        if qualified_ids is None and normalized_mark not in normalize_lookup(str(spell_payload.get("mark") or "")):
            continue
        payload_key = _spell_payload_key(spell_payload)
        if payload_key:
            values.add(payload_key)
    return values


def _spell_payload_identity_keys_by_mark(
    spell_payloads: list[dict[str, Any]],
    mark_fragment: str,
    *,
    exclude_bonus_known: bool = False,
    class_row_id: str = "",
    spell_catalog: dict[str, Any] | None = None,
    qualified_pool: dict[str, Any] | None = None,
    require_qualified_pool: bool = False,
    replaceable_only: bool = False,
) -> set[str] | None:
    if require_qualified_pool and (qualified_pool is None or qualified_pool.get("status") != "KNOWN"):
        return None
    qualified_ids = (set(qualified_pool.get("ordinary_spell_ids" if replaceable_only else "counted_spell_ids") or [])
                     if qualified_pool is not None else None)
    values: set[str] = set()
    normalized_mark = normalize_lookup(mark_fragment)
    clean_class_row_id = str(class_row_id or "").strip()
    for spell_payload in spell_payloads:
        if qualified_ids is not None:
            if spell_payload.get("id") not in qualified_ids:
                continue
        elif exclude_bonus_known and bool(spell_payload.get("is_bonus_known")):
            continue
        if (
            clean_class_row_id
            and _spell_payload_class_row_id(dict(spell_payload or {}))
            != clean_class_row_id
        ):
            continue
        if qualified_ids is None and normalized_mark not in normalize_lookup(
            str(spell_payload.get("mark") or "")
        ):
            continue
        payload_key = (
            _spell_payload_catalog_identity_key(spell_payload, spell_catalog)
            if spell_catalog is not None
            else _spell_payload_identity_key(spell_payload)
        )
        if payload_key:
            values.add(payload_key)
    return values


def _spell_payload_catalog_identity_key(
    spell_payload: dict[str, Any],
    spell_catalog: dict[str, Any],
) -> str:
    entry = _resolve_spell_payload_entry(spell_payload, spell_catalog)
    if entry is not None and str(entry.entry_key or "").strip():
        return f"entry:{str(entry.entry_key).strip()}"
    return _spell_payload_identity_key(spell_payload)


def _selected_additional_known_spell_values(
    selected_choices: dict[str, list[str]],
    *,
    prefix: str,
) -> list[str]:
    values: list[str] = []
    for group_key, group_values in selected_choices.items():
        if not str(group_key).startswith(prefix):
            continue
        values.extend(str(value).strip() for value in group_values if str(value).strip())
    return _dedupe_preserve_order(values)


def _selected_form_spell_values_by_field_prefix(
    values: dict[str, str],
    *,
    prefix: str,
) -> set[str]:
    return {
        str(value).strip()
        for key, value in dict(values or {}).items()
        if str(key).startswith(prefix) and str(value).strip()
    }


def _values_from_selected_choices(
    choice_sections: list[dict[str, Any]],
    selected_choices: dict[str, list[str]],
) -> dict[str, str]:
    values: dict[str, str] = {}
    for section in choice_sections:
        for field in list(section.get("fields") or []):
            field_name = str(field.get("name") or "").strip()
            group_key = str(field.get("group_key") or field_name).strip()
            selected_value = next((value for value in list(selected_choices.get(group_key) or []) if str(value).strip()), "")
            if field_name and selected_value:
                values[field_name] = str(selected_value).strip()
    return values


def _selected_feat_spell_field_values(
    choice_sections: list[dict[str, Any]],
    selected_choices: dict[str, list[str]],
) -> list[tuple[dict[str, Any], str]]:
    values: list[tuple[dict[str, Any], str]] = []
    for section in choice_sections:
        for field in list(section.get("fields") or []):
            kind = str(field.get("kind") or "").strip()
            if kind not in {"feat_spell_known", "feat_spell_prepared", "feat_spell_granted", "feat_spell_managed"}:
                continue
            group_key = str(field.get("group_key") or field.get("name") or "").strip()
            for selected_value in list(selected_choices.get(group_key) or []):
                clean_value = str(selected_value).strip()
                if clean_value:
                    values.append((dict(field), clean_value))
    return values


def _apply_selected_feat_spell_fields_to_payloads(
    spells_by_key: dict[str, dict[str, Any]],
    *,
    choice_sections: list[dict[str, Any]],
    selected_choices: dict[str, list[str]],
    spell_catalog: dict[str, Any],
    class_row_id: str = "",
    output_contributors: list[dict[str, Any]] | None = None,
) -> None:
    for field, selected_value in _selected_feat_spell_field_values(choice_sections, selected_choices):
        kind = str(field.get("kind") or "").strip()
        support_kwargs = _spell_payload_support_kwargs(field)
        if kind == "feat_spell_known":
            _add_bonus_known_spell_to_payloads(
                spells_by_key,
                output_contributors=output_contributors,
                selected_value=selected_value,
                spell_catalog=spell_catalog,
                class_row_id=class_row_id,
                prefer_known_mark=bool(field.get("prefer_known_mark", True)),
                **support_kwargs,
            )
            continue
        _add_spell_to_payloads(
            spells_by_key,
            output_contributors=output_contributors,
            selected_value=selected_value,
            spell_catalog=spell_catalog,
            mark=str(field.get("spell_mark") or "").strip(),
            is_always_prepared=bool(field.get("spell_is_always_prepared")),
            is_ritual=bool(field.get("spell_is_ritual")),
            class_row_id=class_row_id,
            **support_kwargs,
        )


def _apply_selected_campaign_option_spells_to_payloads(
    spells_by_key: dict[str, dict[str, Any]],
    *,
    choice_sections: list[dict[str, Any]],
    selected_choices: dict[str, list[str]],
    spell_catalog: dict[str, Any],
    extra_option_payloads: list[dict[str, Any]] | None = None,
    class_row_id: str = "",
    output_contributors: list[dict[str, Any]] | None = None,
) -> None:
    if output_contributors is not None:
        for option in _selected_campaign_option_payloads(choice_sections=choice_sections,
                selected_choices=selected_choices, extra_option_payloads=extra_option_payloads):
            for grant in collect_campaign_option_spell_grants([option]):
                _capture_automatic_spell_output(output_contributors, value=str(grant.get("value") or ""),
                    source_entry=None, spell_catalog=spell_catalog, class_row_id=class_row_id,
                    always_prepared=bool(grant.get("always_prepared")),
                    support={"mark": grant.get("mark"), "ritual": grant.get("ritual")})
    for spell_grant in collect_campaign_option_spell_grants(
        _selected_campaign_option_payloads(
            choice_sections=choice_sections,
            selected_choices=selected_choices,
            extra_option_payloads=extra_option_payloads,
        )
    ):
        _add_spell_to_payloads(
            spells_by_key,
            output_contributors=output_contributors,
            selected_value=str(spell_grant.get("value") or "").strip(),
            spell_catalog=spell_catalog,
            mark=str(spell_grant.get("mark") or "").strip(),
            is_always_prepared=bool(spell_grant.get("always_prepared")),
            is_ritual=bool(spell_grant.get("ritual")),
            class_row_id=class_row_id,
        )


def _build_additional_known_spell_choice_fields(
    *,
    selected_class: SystemsEntryRecord | None,
    selected_subclass: SystemsEntryRecord | None,
    spell_catalog: dict[str, Any],
    target_level: int,
    values: dict[str, str],
    field_prefix: str,
    group_key_prefix: str,
    exact_level: int | None = None,
    feature_entries: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    fields: list[dict[str, Any]] = []
    specs = _extract_additional_known_choice_specs(
        selected_class=selected_class,
        selected_subclass=selected_subclass,
        target_level=target_level,
        exact_level=exact_level,
        feature_entries=feature_entries,
    )
    for spec_index, spec in enumerate(specs, start=1):
        options = _build_additional_spell_filter_options(str(spec.get("filter") or ""), spell_catalog)
        if not options:
            continue
        count = max(int(spec.get("count") or 1), 1)
        is_cantrip = _spell_options_are_cantrips(options, spell_catalog)
        label_prefix = "Granted Cantrip" if is_cantrip else "Granted Spell"
        help_text = (
            "Choose a feature-granted bonus cantrip."
            if is_cantrip
            else "Choose a feature-granted bonus spell."
        )
        group_key = f"{group_key_prefix}_{spec_index}"
        for choice_index in range(count):
            field_name = f"{field_prefix}_{spec_index}_{choice_index + 1}"
            fields.append(
                {
                    "name": field_name,
                    "label": f"{label_prefix} {choice_index + 1}",
                    "help_text": help_text,
                    "options": options,
                    "selected": str(values.get(field_name) or "").strip(),
                    "group_key": group_key,
                    "kind": "spell",
                }
            )
    return fields


def _build_spell_support_choice_fields(
    *,
    selected_class: SystemsEntryRecord | None,
    selected_subclass: SystemsEntryRecord | None,
    spell_catalog: dict[str, Any],
    target_level: int,
    values: dict[str, str],
    field_prefix: str,
    group_key_prefix: str,
    exact_level: int | None = None,
    feature_entries: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    fields: list[dict[str, Any]] = []
    specs = _extract_spell_support_choice_specs(
        selected_class=selected_class,
        selected_subclass=selected_subclass,
        target_level=target_level,
        exact_level=exact_level,
        feature_entries=feature_entries,
    )
    for spec_index, spec in enumerate(specs, start=1):
        options = _build_spell_support_options_from_spec(spec, spell_catalog)
        if not options:
            continue
        category = str(spec.get("category") or "").strip()
        count = max(int(spec.get("count") or 1), 1)
        is_cantrip = _spell_options_are_cantrips(options, spell_catalog)
        label_prefix = str(spec.get("label_prefix") or "").strip()
        if not label_prefix:
            label_prefix = "Granted Cantrip" if is_cantrip else "Granted Spell"
        help_text = str(spec.get("help_text") or "").strip()
        if not help_text:
            help_text = (
                "Choose a feature-granted cantrip."
                if is_cantrip
                else "Choose a feature-granted spell."
            )
        group_key = f"{group_key_prefix}_{category}_{spec_index}"
        for choice_index in range(1, count + 1):
            field_name = _spell_support_choice_field_name(field_prefix, category, spec_index, choice_index)
            fields.append(
                {
                    "name": field_name,
                    "label": f"{label_prefix} {choice_index}",
                    "help_text": help_text,
                    "options": options,
                    "selected": str(values.get(field_name) or "").strip(),
                    "group_key": group_key,
                    "kind": f"spell_support_{category}",
                    "spell_mark": str(spec.get("mark") or "").strip(),
                    "spell_is_always_prepared": bool(spec.get("always_prepared")),
                    "spell_is_ritual": bool(spec.get("ritual")),
                    "spell_source_row_id": str(spec.get("spell_source_row_id") or "").strip(),
                    "spell_source_row_kind": str(spec.get("spell_source_row_kind") or "").strip(),
                    "spell_source_row_title": str(spec.get("spell_source_row_title") or "").strip(),
                    "spell_source_ability_key": str(spec.get("spell_source_ability_key") or "").strip(),
                    "spell_source_mode": str(spec.get("spell_source_mode") or "").strip(),
                    "spell_source_spell_list_class_name": str(
                        spec.get("spell_source_spell_list_class_name") or ""
                    ).strip(),
                    "grant_source_label": str(spec.get("grant_source_label") or "").strip(),
                    "spell_access_type": str(spec.get("spell_access_type") or "").strip(),
                    "spell_access_uses": spec.get("spell_access_uses"),
                    "spell_access_reset_on": str(spec.get("spell_access_reset_on") or "").strip(),
                }
            )
    return fields


def _build_spell_support_replacement_fields(
    *,
    existing_spells: list[dict[str, Any]],
    selected_class: SystemsEntryRecord | None,
    selected_subclass: SystemsEntryRecord | None,
    spell_catalog: dict[str, Any],
    target_level: int,
    values: dict[str, str],
    field_prefix: str,
    exact_level: int | None = None,
    feature_entries: list[dict[str, Any]] | None = None,
    qualified_known_pool: dict[str, Any] | None = None,
    qualified_choices: list[dict[str, Any]] | None = None,
    qualified_pool_views: dict[str, dict[str, Any] | None] | None = None,
) -> list[dict[str, Any]]:
    fields: list[dict[str, Any]] = []
    specs = _extract_spell_support_replacement_specs(
        selected_class=selected_class,
        selected_subclass=selected_subclass,
        target_level=target_level,
        exact_level=exact_level,
        feature_entries=feature_entries,
    )
    for spec_index, spec in enumerate(specs, start=1):
        ordinary_known_spec = normalize_lookup(str(spec.get("from_mark") or "")) == "known"
        if (ordinary_known_spec and qualified_known_pool is not None
                and qualified_known_pool.get("status") != "KNOWN"):
            continue
        replacement_spells = existing_spells
        if qualified_choices is not None:
            choices_by_id = {choice.get("spell_id"): choice for choice in qualified_choices
                             if isinstance(choice, dict)}
            replacement_spells = [row for row in existing_spells
                                  if not choices_by_id.get(row.get("id"), {}).get("retained_obligation")
                                  or (choices_by_id[row.get("id")].get("ordinary_counted") is True
                                      and choices_by_id[row.get("id")].get("current_usable") is True
                                      and ((qualified_pool_views or {}).get(
                                          choices_by_id[row.get("id")].get("pool")) or {}).get("status") == "KNOWN")]
        to_options = _build_spell_support_options_from_spec(
            {
                "filter": str(spec.get("to_filter") or "").strip(),
                "options": list(spec.get("to_options") or []),
            },
            spell_catalog,
        )
        from_options = _build_spell_support_existing_options_from_replacement_spec(
            existing_spells=replacement_spells,
            spell_catalog=spell_catalog,
            spec=spec,
            qualified_known_pool=qualified_known_pool if ordinary_known_spec else None,
        )
        if not from_options or not to_options:
            continue
        category = str(spec.get("category") or "known").strip() or "known"
        count = max(int(spec.get("count") or 1), 1)
        from_group_key = f"{field_prefix}_replace_{category}_{spec_index}_from"
        to_group_key = f"{field_prefix}_replace_{category}_{spec_index}_to"
        from_help_text = str(spec.get("help_text_from") or "").strip() or "Choose the spell you are replacing."
        to_help_text = str(spec.get("help_text_to") or "").strip() or "Choose the replacement spell."
        for choice_index in range(1, count + 1):
            from_name = _spell_support_replacement_field_name(
                field_prefix,
                category,
                spec_index,
                choice_index,
                "from",
            )
            to_name = _spell_support_replacement_field_name(
                field_prefix,
                category,
                spec_index,
                choice_index,
                "to",
            )
            fields.append(
                {
                    "name": from_name,
                    "label": f"Replace Spell {choice_index}",
                    "help_text": from_help_text,
                    "options": from_options,
                    "selected": str(values.get(from_name) or "").strip(),
                    "group_key": from_group_key,
                    "kind": "spell_support_replace_from",
                    "required": False,
                    "paired_field_name": to_name,
                    "paired_field_label": f"Replacement Spell {choice_index}",
                    "spell_mark": str(spec.get("mark") or "").strip(),
                    "spell_is_always_prepared": bool(spec.get("always_prepared")),
                    "spell_is_ritual": bool(spec.get("ritual")),
                }
            )
            fields.append(
                {
                    "name": to_name,
                    "label": f"Replacement Spell {choice_index}",
                    "help_text": to_help_text,
                    "options": to_options,
                    "selected": str(values.get(to_name) or "").strip(),
                    "group_key": to_group_key,
                    "kind": "spell_support_replace_to",
                    "required": False,
                    "paired_field_name": from_name,
                    "paired_field_label": f"Replace Spell {choice_index}",
                    "spell_mark": str(spec.get("mark") or "").strip(),
                    "spell_is_always_prepared": bool(spec.get("always_prepared")),
                    "spell_is_ritual": bool(spec.get("ritual")),
                }
            )
    return fields


def _build_spell_support_existing_options_from_replacement_spec(
    *,
    existing_spells: list[dict[str, Any]],
    spell_catalog: dict[str, Any],
    spec: dict[str, Any],
    qualified_known_pool: dict[str, Any] | None = None,
) -> list[dict[str, str]]:
    allowed_payload_keys: set[str] = set()
    if list(spec.get("from_options") or []) or str(spec.get("from_filter") or "").strip():
        allowed_payload_keys = {
            str(option.get("value") or "").strip()
            for option in _build_spell_support_options_from_spec(
                {
                    "filter": str(spec.get("from_filter") or "").strip(),
                    "options": list(spec.get("from_options") or []),
                },
                spell_catalog,
            )
            if str(option.get("value") or "").strip()
        }
    return _build_spell_options_from_existing_payloads(
        existing_spells=existing_spells,
        spell_catalog=spell_catalog,
        filter_spec={
            "mark": str(spec.get("from_mark") or "").strip(),
            "level": int(spec.get("from_level") or 0),
            "payload_keys": allowed_payload_keys,
            "qualified_ordinary_ids": (
                set(qualified_known_pool.get("ordinary_spell_ids") or [])
                if qualified_known_pool is not None and str(spec.get("category") or "known") == "known"
                else None
            ),
        },
    )


def _build_spell_support_options_from_spec(
    spec: dict[str, Any],
    spell_catalog: dict[str, Any],
) -> list[dict[str, str]]:
    option_values = list(spec.get("options") or [])
    filter_expression = str(spec.get("filter") or "").strip()
    options = _build_spell_options_from_references(option_values, spell_catalog)
    if filter_expression:
        options.extend(_build_additional_spell_filter_options(filter_expression, spell_catalog))
    deduped_options: list[dict[str, str]] = []
    seen_values: set[str] = set()
    for option in options:
        value = str(option.get("value") or "").strip()
        if not value or value in seen_values:
            continue
        seen_values.add(value)
        deduped_options.append(dict(option))
    return deduped_options


def _build_spell_options_from_existing_payloads(
    *,
    existing_spells: list[dict[str, Any]],
    spell_catalog: dict[str, Any],
    filter_spec: dict[str, Any],
) -> list[dict[str, str]]:
    payload_keys: set[str] = set()
    for spell_payload in list(existing_spells or []):
        payload_key = _spell_payload_catalog_identity_key(
            spell_payload,
            spell_catalog,
        )
        if not payload_key:
            continue
        spell_entry = _resolve_spell_payload_entry(spell_payload, spell_catalog)
        if not _spell_payload_matches_replacement_filter(
            spell_payload,
            spell_entry=spell_entry,
            filter_spec=filter_spec,
        ):
            continue
        payload_keys.add(payload_key)
    return _build_spell_options_from_payload_keys(
        payload_keys=payload_keys,
        existing_spells=existing_spells,
        spell_catalog=spell_catalog,
    )


def _spell_payload_matches_replacement_filter(
    spell_payload: dict[str, Any],
    *,
    spell_entry: SystemsEntryRecord | None,
    filter_spec: dict[str, Any],
) -> bool:
    allowed_payload_keys = {
        str(payload_key or "").strip()
        for payload_key in list(filter_spec.get("payload_keys") or [])
        if str(payload_key or "").strip()
    }
    payload_key = str((spell_entry.slug if spell_entry is not None else _spell_payload_key(spell_payload)) or "").strip()
    if allowed_payload_keys and payload_key not in allowed_payload_keys:
        return False
    mark_filter = normalize_lookup(str(filter_spec.get("mark") or "").strip())
    qualified_ordinary_ids = filter_spec.get("qualified_ordinary_ids")
    if qualified_ordinary_ids is not None and spell_payload.get("id") not in qualified_ordinary_ids:
        return False
    if (mark_filter and not (mark_filter == "known" and qualified_ordinary_ids is not None)
            and mark_filter not in normalize_lookup(str(spell_payload.get("mark") or "").strip())):
        return False
    spell_level = int(filter_spec.get("level") or 0)
    if spell_level > 0 and (spell_entry is None or _spell_entry_level(spell_entry) != spell_level):
        return False
    return True


def _build_spell_options_from_references(
    values: list[str],
    spell_catalog: dict[str, Any],
) -> list[dict[str, str]]:
    options: list[dict[str, str]] = []
    seen_values: set[str] = set()
    for raw_value in list(values or []):
        clean_value = str(raw_value or "").strip()
        if not clean_value:
            continue
        entry = _resolve_spell_entry(clean_value, spell_catalog)
        value = entry.slug if entry is not None else _normalize_additional_spell_reference(clean_value)
        label = entry.title if entry is not None else _normalize_additional_spell_reference(clean_value)
        if not value or not label or value in seen_values:
            continue
        seen_values.add(value)
        options.append(_choice_option(label, value))
    return options


def _apply_spell_support_grants_to_payloads(
    spells_by_key: dict[str, dict[str, Any]],
    *,
    grants: list[dict[str, Any]],
    spell_catalog: dict[str, Any],
    class_row_id: str = "",
    output_contributors: list[dict[str, Any]] | None = None,
) -> None:
    for grant in _quarantine_conflicting_spell_support_grants(list(grants or [])):
        selected_value = str(grant.get("value") or "").strip()
        if not selected_value:
            continue
        support_kwargs = _spell_payload_support_kwargs(grant)
        if bool(grant.get("bonus_known")):
            _add_bonus_known_spell_to_payloads(
                spells_by_key,
                output_contributors=output_contributors,
                selected_value=selected_value,
                spell_catalog=spell_catalog,
                class_row_id=class_row_id,
                **support_kwargs,
            )
            continue
        _add_spell_to_payloads(
            spells_by_key,
            output_contributors=output_contributors,
            selected_value=selected_value,
            spell_catalog=spell_catalog,
            mark=str(grant.get("mark") or "").strip(),
            is_always_prepared=bool(grant.get("always_prepared")),
            is_ritual=bool(grant.get("ritual")),
            class_row_id=class_row_id,
            **support_kwargs,
        )


def _apply_selected_spell_support_fields_to_payloads(
    spells_by_key: dict[str, dict[str, Any]],
    *,
    selected_class: SystemsEntryRecord | None,
    selected_subclass: SystemsEntryRecord | None,
    spell_catalog: dict[str, Any],
    target_level: int,
    values: dict[str, str],
    field_prefix: str,
    exact_level: int | None = None,
    feature_entries: list[dict[str, Any]] | None = None,
    class_row_id: str = "",
    output_contributors: list[dict[str, Any]] | None = None,
) -> None:
    specs = _extract_spell_support_choice_specs(
        selected_class=selected_class,
        selected_subclass=selected_subclass,
        target_level=target_level,
        exact_level=exact_level,
        feature_entries=feature_entries,
    )
    for spec_index, spec in enumerate(specs, start=1):
        category = str(spec.get("category") or "").strip()
        count = max(int(spec.get("count") or 1), 1)
        for choice_index in range(1, count + 1):
            field_name = _spell_support_choice_field_name(field_prefix, category, spec_index, choice_index)
            selected_value = str(values.get(field_name) or "").strip()
            if not selected_value:
                continue
            if category == "known":
                _add_bonus_known_spell_to_payloads(
                    spells_by_key,
                    output_contributors=output_contributors,
                    selected_value=selected_value,
                    spell_catalog=spell_catalog,
                    class_row_id=class_row_id,
                    spell_source_row_id=str(spec.get("spell_source_row_id") or "").strip(),
                    spell_source_row_kind=str(spec.get("spell_source_row_kind") or "").strip(),
                    spell_source_row_title=str(spec.get("spell_source_row_title") or "").strip(),
                    spell_source_ability_key=str(spec.get("spell_source_ability_key") or "").strip(),
                    spell_source_mode=str(spec.get("spell_source_mode") or "").strip(),
                    spell_source_spell_list_class_name=str(
                        spec.get("spell_source_spell_list_class_name") or ""
                    ).strip(),
                    grant_source_label=str(spec.get("grant_source_label") or "").strip(),
                    spell_access_type=str(spec.get("spell_access_type") or "").strip(),
                    spell_access_uses=spec.get("spell_access_uses"),
                    spell_access_reset_on=str(spec.get("spell_access_reset_on") or "").strip(),
                )
                continue
            _add_spell_to_payloads(
                spells_by_key,
                output_contributors=output_contributors,
                selected_value=selected_value,
                spell_catalog=spell_catalog,
                mark=str(spec.get("mark") or "").strip(),
                is_always_prepared=bool(spec.get("always_prepared")),
                is_ritual=bool(spec.get("ritual")),
                class_row_id=class_row_id,
                spell_source_row_id=str(spec.get("spell_source_row_id") or "").strip(),
                spell_source_row_kind=str(spec.get("spell_source_row_kind") or "").strip(),
                spell_source_row_title=str(spec.get("spell_source_row_title") or "").strip(),
                spell_source_ability_key=str(spec.get("spell_source_ability_key") or "").strip(),
                spell_source_mode=str(spec.get("spell_source_mode") or "").strip(),
                spell_source_spell_list_class_name=str(
                    spec.get("spell_source_spell_list_class_name") or ""
                ).strip(),
                grant_source_label=str(spec.get("grant_source_label") or "").strip(),
                spell_access_type=str(spec.get("spell_access_type") or "").strip(),
                spell_access_uses=spec.get("spell_access_uses"),
                spell_access_reset_on=str(spec.get("spell_access_reset_on") or "").strip(),
            )


def _apply_selected_spell_support_replacements_to_payloads(
    spells_by_key: dict[str, dict[str, Any]],
    *,
    selected_class: SystemsEntryRecord | None,
    selected_subclass: SystemsEntryRecord | None,
    spell_catalog: dict[str, Any],
    target_level: int,
    values: dict[str, str],
    field_prefix: str,
    exact_level: int | None = None,
    feature_entries: list[dict[str, Any]] | None = None,
    class_row_id: str = "",
    output_contributors: list[dict[str, Any]] | None = None,
) -> None:
    specs = _extract_spell_support_replacement_specs(
        selected_class=selected_class,
        selected_subclass=selected_subclass,
        target_level=target_level,
        exact_level=exact_level,
        feature_entries=feature_entries,
    )
    for spec_index, spec in enumerate(specs, start=1):
        category = str(spec.get("category") or "known").strip() or "known"
        count = max(int(spec.get("count") or 1), 1)
        for choice_index in range(1, count + 1):
            from_name = _spell_support_replacement_field_name(
                field_prefix,
                category,
                spec_index,
                choice_index,
                "from",
            )
            to_name = _spell_support_replacement_field_name(
                field_prefix,
                category,
                spec_index,
                choice_index,
                "to",
            )
            replacement_from = str(values.get(from_name) or "").strip()
            replacement_to = str(values.get(to_name) or "").strip()
            if not replacement_from or not replacement_to:
                continue
            _remove_spell_payload_aliases_for_selection(
                spells_by_key,
                selected_value=replacement_from,
                spell_catalog=spell_catalog,
                class_row_id=class_row_id,
            )
            if category == "known":
                _add_bonus_known_spell_to_payloads(
                    spells_by_key,
                    output_contributors=output_contributors,
                    selected_value=replacement_to,
                    spell_catalog=spell_catalog,
                    class_row_id=class_row_id,
                )
                continue
            _add_spell_to_payloads(
                spells_by_key,
                output_contributors=output_contributors,
                selected_value=replacement_to,
                spell_catalog=spell_catalog,
                mark=str(spec.get("mark") or "").strip(),
                is_always_prepared=bool(spec.get("always_prepared")),
                is_ritual=bool(spec.get("ritual")),
                class_row_id=class_row_id,
            )


def _build_feat_spell_choice_fields(
    *,
    feat_selections: list[dict[str, Any]],
    spell_catalog: dict[str, Any],
    values: dict[str, str],
    target_level: int,
) -> list[dict[str, Any]]:
    fields: list[dict[str, Any]] = []
    for selection in feat_selections:
        fields.extend(
            _build_feat_spell_choice_fields_for_selection(
                selection=selection,
                spell_catalog=spell_catalog,
                values=values,
                target_level=target_level,
            )
        )
    return fields


def _build_feat_spell_choice_fields_for_selection(
    *,
    selection: dict[str, Any],
    spell_catalog: dict[str, Any],
    values: dict[str, str],
    target_level: int,
) -> list[dict[str, Any]]:
    feat_entry = selection.get("entry")
    instance_key = str(selection.get("instance_key") or "").strip()
    if not isinstance(feat_entry, SystemsEntryRecord) or not instance_key:
        return []

    fields: list[dict[str, Any]] = []
    support_config = _supported_feat_spell_config(selection)
    if support_config:
        resolved_support_config = _selected_supported_feat_spell_config(
            selection=selection,
            support_config=support_config,
            values=values,
        )
        if list(support_config.get("source_options") or []) and not resolved_support_config:
            return []
        source_row_payload = _supported_feat_spell_source_row_payload(
            selection=selection,
            support_config=resolved_support_config or support_config,
        )
        for spec_index, raw_spec in enumerate(list((resolved_support_config or support_config).get("choice_fields") or []), start=1):
            spec = dict(raw_spec or {})
            filter_expression = str(spec.get("filter") or "").strip()
            if filter_expression and "{" in filter_expression:
                try:
                    spec["filter"] = filter_expression.format(**(resolved_support_config or support_config))
                except (IndexError, KeyError, ValueError):
                    spec["filter"] = filter_expression
            fields.extend(
                _build_feat_spell_fields_from_spec(
                    feat_title=feat_entry.title,
                    instance_key=instance_key,
                    category=str(spec.get("category") or "spell_known").strip() or "spell_known",
                    spec_index=spec_index,
                    spec={
                        **spec,
                        **source_row_payload,
                        "spell_access_type": str(spec.get("access_type") or "").strip(),
                        "spell_access_uses": spec.get("access_uses"),
                        "spell_access_reset_on": str(spec.get("access_reset_on") or "").strip(),
                    },
                    spell_catalog=spell_catalog,
                    values=values,
                    default_label_prefix="Granted Spell",
                    default_help_text="Choose a feat-granted spell.",
                    kind=str(spec.get("kind") or "feat_spell_known").strip() or "feat_spell_known",
                )
            )
        return fields

    known_specs: list[dict[str, Any]] = []
    prepared_specs: list[dict[str, Any]] = []
    granted_specs: list[dict[str, Any]] = []
    for block in _selected_feat_additional_spell_blocks(selection=selection, values=values):
        known_specs.extend(_extract_feat_known_choice_specs(block, target_level=target_level))
        prepared_specs.extend(_extract_feat_prepared_choice_specs(block, target_level=target_level))
        granted_specs.extend(_extract_feat_innate_choice_specs(block, target_level=target_level))

    for spec_index, spec in enumerate(known_specs, start=1):
        fields.extend(
            _build_feat_spell_fields_from_spec(
                feat_title=feat_entry.title,
                instance_key=instance_key,
                category="spell_known",
                spec_index=spec_index,
                spec=spec,
                spell_catalog=spell_catalog,
                values=values,
                default_label_prefix="Granted Spell",
                default_help_text="Choose a feat-granted spell.",
                kind="feat_spell_known",
            )
        )
    for spec_index, spec in enumerate(prepared_specs, start=1):
        spec = {
            **spec,
            "spell_mark": str(spec.get("spell_mark") or "").strip(),
            "spell_is_always_prepared": bool(spec.get("spell_is_always_prepared", True)),
        }
        fields.extend(
            _build_feat_spell_fields_from_spec(
                feat_title=feat_entry.title,
                instance_key=instance_key,
                category="spell_prepared",
                spec_index=spec_index,
                spec=spec,
                spell_catalog=spell_catalog,
                values=values,
                default_label_prefix="Granted Spell",
                default_help_text="Choose a feat-granted spell.",
                kind="feat_spell_prepared",
            )
        )
    for spec_index, spec in enumerate(granted_specs, start=1):
        fields.extend(
            _build_feat_spell_fields_from_spec(
                feat_title=feat_entry.title,
                instance_key=instance_key,
                category="spell_granted",
                spec_index=spec_index,
                spec=spec,
                spell_catalog=spell_catalog,
                values=values,
                default_label_prefix="Granted Spell",
                default_help_text="Choose a feat-granted spell.",
                kind="feat_spell_granted",
            )
        )
    return fields


def _build_feat_spell_fields_from_spec(
    *,
    feat_title: str,
    instance_key: str,
    category: str,
    spec_index: int,
    spec: dict[str, Any],
    spell_catalog: dict[str, Any],
    values: dict[str, str],
    default_label_prefix: str,
    default_help_text: str,
    kind: str,
) -> list[dict[str, Any]]:
    return _build_structured_spell_choice_fields_from_spec(
        title=feat_title,
        category=category,
        spec_index=spec_index,
        spec=spec,
        spell_catalog=spell_catalog,
        values=values,
        default_label_prefix=default_label_prefix,
        default_help_text=default_help_text,
        kind=kind,
        field_name_builder=lambda field_category, current_spec_index, choice_index: _feat_spell_choice_field_name(
            instance_key,
            field_category,
            current_spec_index,
            choice_index,
        ),
    )


def _campaign_spell_manager_choice_field_name(field_prefix: str, category: str, spec_index: int, choice_index: int) -> str:
    return f"{field_prefix}_{category}_{spec_index}_{choice_index}"


def _build_structured_spell_choice_fields_from_spec(
    *,
    title: str,
    category: str,
    spec_index: int,
    spec: dict[str, Any],
    spell_catalog: dict[str, Any],
    values: dict[str, str],
    default_label_prefix: str,
    default_help_text: str,
    kind: str,
    field_name_builder: Callable[[str, int, int], str],
) -> list[dict[str, Any]]:
    options = _build_additional_spell_filter_options(str(spec.get("filter") or ""), spell_catalog)
    if not options:
        return []
    count = max(int(spec.get("count") or 1), 1)
    is_cantrip = _spell_options_are_cantrips(options, spell_catalog)
    label_prefix = str(spec.get("label_prefix") or "").strip() or ("Granted Cantrip" if is_cantrip else default_label_prefix)
    help_text = str(spec.get("help_text") or "").strip() or (
        "Choose a feat-granted cantrip." if is_cantrip else default_help_text
    )
    fields: list[dict[str, Any]] = []
    for choice_index in range(1, count + 1):
        field_name = field_name_builder(category, spec_index, choice_index)
        fields.append(
            {
                "name": field_name,
                "label": f"{title} {label_prefix} {choice_index}",
                "help_text": help_text,
                "options": options,
                "selected": str(values.get(field_name) or "").strip(),
                "group_key": field_name,
                "kind": kind,
                "spell_mark": str(spec.get("spell_mark") or spec.get("mark") or "").strip(),
                "spell_is_always_prepared": bool(
                    spec.get("spell_is_always_prepared", spec.get("always_prepared"))
                ),
                "spell_is_ritual": bool(spec.get("spell_is_ritual", spec.get("ritual"))),
                "prefer_known_mark": bool(spec.get("prefer_known_mark", True)),
                "spell_source_row_id": str(spec.get("spell_source_row_id") or "").strip(),
                "spell_source_row_kind": str(spec.get("spell_source_row_kind") or "").strip(),
                "spell_source_row_title": str(spec.get("spell_source_row_title") or "").strip(),
                "spell_source_ability_key": str(spec.get("spell_source_ability_key") or "").strip(),
                "spell_source_mode": str(spec.get("spell_source_mode") or "").strip(),
                "spell_source_spell_list_class_name": str(
                    spec.get("spell_source_spell_list_class_name") or ""
                ).strip(),
                "grant_source_label": str(spec.get("grant_source_label") or "").strip(),
                "spell_access_type": str(
                    spec.get("spell_access_type")
                    or spec.get("access_type")
                    or ""
                ).strip(),
                "spell_access_uses": spec.get("spell_access_uses", spec.get("access_uses")),
                "spell_access_reset_on": str(
                    spec.get("spell_access_reset_on")
                    or spec.get("access_reset_on")
                    or ""
                ).strip(),
            }
        )
    return fields


def _feature_entry_spell_manager_config(
    feature_entry: dict[str, Any],
) -> dict[str, Any]:
    if normalize_lookup(str(feature_entry.get("kind") or "").strip()) == "feat":
        return {}
    campaign_option = dict(feature_entry.get("campaign_option") or {})
    if not campaign_option:
        entry = feature_entry.get("entry")
        if isinstance(entry, SystemsEntryRecord):
            campaign_option = dict(_entry_campaign_option(entry) or {})
    return dict(campaign_option.get("spell_manager") or {})


def _campaign_spell_manager_field_prefix(field_prefix_base: str, manager_index: int) -> str:
    if int(manager_index or 0) <= 1:
        return str(field_prefix_base or "").strip()
    return f"{field_prefix_base}_{manager_index}"


def _campaign_spell_manager_source_field_name(field_prefix: str) -> str:
    return f"{field_prefix}_source_1"


def _campaign_feature_spell_manager_entries(
    feature_entries: list[dict[str, Any]] | None,
    *,
    field_prefix_base: str,
) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    seen_identities: set[tuple[str, str, str]] = set()
    manager_index = 0
    for feature_index, feature_entry in enumerate(list(feature_entries or [])):
        support_config = _feature_entry_spell_manager_config(dict(feature_entry or {}))
        if not support_config:
            continue
        entry = feature_entry.get("entry")
        page_ref = str(feature_entry.get("page_ref") or _entry_page_ref(entry)).strip()
        title = str(
            feature_entry.get("title")
            or feature_entry.get("label")
            or feature_entry.get("name")
            or (entry.title if isinstance(entry, SystemsEntryRecord) else "")
            or page_ref
            or "Feature spells"
        ).strip() or "Feature spells"
        source_key = (
            page_ref
            or str(feature_entry.get("slug") or "").strip()
            or (str(entry.slug or "").strip() if isinstance(entry, SystemsEntryRecord) else "")
            or title
        )
        instance_key = (
            str(feature_entry.get("instance_key") or "").strip()
            or (str(entry.entry_key or entry.slug or "").strip() if isinstance(entry, SystemsEntryRecord) else "")
            or page_ref
            or title
        )
        source_ref = page_ref or title
        identity = (
            normalize_lookup(source_key),
            normalize_lookup(instance_key),
            normalize_lookup(title),
        )
        if not source_key or identity in seen_identities:
            continue
        seen_identities.add(identity)
        manager_index += 1
        entries.append(
            {
                "feature_index": feature_index,
                "feature_entry": dict(feature_entry or {}),
                "support_config": support_config,
                "title": title,
                "source_key": source_key,
                "instance_key": instance_key,
                "source_ref": source_ref,
                "field_prefix": _campaign_spell_manager_field_prefix(field_prefix_base, manager_index),
                "default_row_kind": str(support_config.get("source_row_kind") or "feature").strip() or "feature",
            }
        )
    return entries


def _selected_campaign_feature_spell_manager_config(
    manager_entry: dict[str, Any],
    values: dict[str, str],
) -> dict[str, Any]:
    return _selected_structured_spell_manager_config(
        support_config=dict(manager_entry.get("support_config") or {}),
        values=values,
        field_name=_campaign_spell_manager_source_field_name(str(manager_entry.get("field_prefix") or "").strip()),
    )


def _campaign_feature_spell_manager_source_row_payload(
    manager_entry: dict[str, Any],
    *,
    support_config: dict[str, Any],
) -> dict[str, str]:
    return _structured_spell_manager_source_row_payload(
        source_row_id_prefix="feature-spell-source",
        source_key=str(manager_entry.get("source_key") or "").strip(),
        instance_key=str(manager_entry.get("instance_key") or "").strip(),
        support_config=support_config,
        source_title=str(
            support_config.get("source_title")
            or manager_entry.get("title")
            or "Feature spells"
        ).strip()
        or "Feature spells",
        default_row_kind=str(manager_entry.get("default_row_kind") or "feature").strip() or "feature",
    )


def _build_campaign_feature_spell_manager_fields(
    *,
    feature_entries: list[dict[str, Any]] | None,
    spell_catalog: dict[str, Any],
    values: dict[str, str],
    field_prefix_base: str,
) -> list[dict[str, Any]]:
    fields: list[dict[str, Any]] = []
    for manager_entry in _campaign_feature_spell_manager_entries(
        feature_entries,
        field_prefix_base=field_prefix_base,
    ):
        support_config = dict(manager_entry.get("support_config") or {})
        field_prefix = str(manager_entry.get("field_prefix") or "").strip()
        source_options = _structured_spell_manager_source_options(support_config)
        if source_options:
            field_name = _campaign_spell_manager_source_field_name(field_prefix)
            fields.append(
                {
                    "name": field_name,
                    "label": str(
                        support_config.get("source_field_label")
                        or f"{manager_entry.get('title') or 'Feature'} Spell List"
                    ).strip(),
                    "help_text": str(
                        support_config.get("source_field_help_text")
                        or f"Choose the spell list used by {manager_entry.get('title') or 'this feature'}."
                    ).strip(),
                    "options": source_options,
                    "selected": str(values.get(field_name) or "").strip(),
                    "group_key": field_name,
                    "kind": "campaign_spell_source",
                }
            )
        resolved_support_config = _selected_campaign_feature_spell_manager_config(manager_entry, values)
        if list(support_config.get("source_options") or []) and not resolved_support_config:
            continue
        effective_support_config = resolved_support_config or support_config
        source_row_payload = _campaign_feature_spell_manager_source_row_payload(
            manager_entry,
            support_config=effective_support_config,
        )
        for spec_index, raw_spec in enumerate(list(effective_support_config.get("choice_fields") or []), start=1):
            spec = dict(raw_spec or {})
            filter_expression = str(spec.get("filter") or "").strip()
            if filter_expression and "{" in filter_expression:
                try:
                    spec["filter"] = filter_expression.format(**effective_support_config)
                except (IndexError, KeyError, ValueError):
                    spec["filter"] = filter_expression
            category = str(spec.get("category") or "spell_known").strip() or "spell_known"
            fields.extend(
                _build_structured_spell_choice_fields_from_spec(
                    title=str(manager_entry.get("title") or "Feature").strip() or "Feature",
                    category=category,
                    spec_index=spec_index,
                    spec={
                        **spec,
                        **source_row_payload,
                        "spell_access_type": str(spec.get("access_type") or "").strip(),
                        "spell_access_uses": spec.get("access_uses"),
                        "spell_access_reset_on": str(spec.get("access_reset_on") or "").strip(),
                    },
                    spell_catalog=spell_catalog,
                    values=values,
                    default_label_prefix="Granted Spell",
                    default_help_text="Choose a feature-granted spell.",
                    kind=str(
                        spec.get("kind")
                        or ("campaign_spell_managed" if category == "spell_managed" else f"campaign_spell_{category}")
                    ).strip()
                    or ("campaign_spell_managed" if category == "spell_managed" else f"campaign_spell_{category}"),
                    field_name_builder=lambda field_category, current_spec_index, choice_index, field_prefix=field_prefix: _campaign_spell_manager_choice_field_name(
                        field_prefix,
                        field_category,
                        current_spec_index,
                        choice_index,
                    ),
                )
            )
    return fields


def _automatic_campaign_feature_spell_manager_grants(
    *,
    feature_entries: list[dict[str, Any]] | None,
    values: dict[str, str],
    field_prefix_base: str,
    output_contributors=None, spell_catalog=None, class_row_id="",
) -> list[dict[str, Any]]:
    grants: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for manager_entry in _campaign_feature_spell_manager_entries(
        feature_entries,
        field_prefix_base=field_prefix_base,
    ):
        support_config = dict(manager_entry.get("support_config") or {})
        resolved_support_config = _selected_campaign_feature_spell_manager_config(manager_entry, values)
        if list(support_config.get("source_options") or []) and not resolved_support_config:
            continue
        effective_support_config = resolved_support_config or support_config
        source_row_payload = _campaign_feature_spell_manager_source_row_payload(
            manager_entry,
            support_config=effective_support_config,
        )
        source_row_id = str(source_row_payload.get("spell_source_row_id") or "").strip()
        for raw_grant in list(effective_support_config.get("automatic_grants") or []):
            grant = dict(raw_grant or {})
            spell_name = str(grant.get("spell") or "").strip()
            if not spell_name:
                continue
            if output_contributors is not None:
                _capture_automatic_spell_output(output_contributors, value=spell_name, source_entry=None,
                    spell_catalog=spell_catalog or {}, class_row_id=class_row_id, bonus_known=True,
                    support={**source_row_payload, "spell_access_type": grant.get("access_type"),
                        "spell_access_uses": grant.get("access_uses"), "spell_access_reset_on": grant.get("access_reset_on")})
            marker = (source_row_id, normalize_lookup(spell_name))
            if marker in seen:
                continue
            seen.add(marker)
            grants.append(
                {
                    "name": spell_name,
                    "prefer_known_mark": bool(grant.get("prefer_known_mark", True)),
                    **source_row_payload,
                    "spell_access_type": str(grant.get("access_type") or "").strip(),
                    "spell_access_uses": grant.get("access_uses"),
                    "spell_access_reset_on": str(grant.get("access_reset_on") or "").strip(),
                }
            )
    return grants


def _apply_campaign_feature_spell_manager_payloads(
    feature_entries: list[dict[str, Any]] | None,
    *,
    values: dict[str, str],
    field_prefix_base: str,
) -> list[dict[str, Any]]:
    next_entries = [dict(feature_entry or {}) for feature_entry in list(feature_entries or [])]
    for manager_entry in _campaign_feature_spell_manager_entries(
        next_entries,
        field_prefix_base=field_prefix_base,
    ):
        support_config = dict(manager_entry.get("support_config") or {})
        resolved_support_config = _selected_campaign_feature_spell_manager_config(manager_entry, values)
        if list(support_config.get("source_options") or []) and not resolved_support_config:
            continue
        effective_support_config = resolved_support_config or support_config
        spell_manager = _structured_spell_manager_payload(
            support_config=effective_support_config,
            source_row_payload=_campaign_feature_spell_manager_source_row_payload(
                manager_entry,
                support_config=effective_support_config,
            ),
        )
        if not spell_manager:
            continue
        feature_index = int(manager_entry.get("feature_index") or 0)
        if 0 <= feature_index < len(next_entries):
            next_entries[feature_index]["spell_manager"] = spell_manager
    return next_entries


def _apply_selected_campaign_feature_spell_manager_fields_to_payloads(
    spells_by_key: dict[str, dict[str, Any]],
    *,
    feature_entries: list[dict[str, Any]] | None,
    spell_catalog: dict[str, Any],
    values: dict[str, str],
    field_prefix_base: str,
    class_row_id: str = "",
    output_contributors: list[dict[str, Any]] | None = None,
) -> None:
    for manager_entry in _campaign_feature_spell_manager_entries(
        feature_entries,
        field_prefix_base=field_prefix_base,
    ):
        support_config = dict(manager_entry.get("support_config") or {})
        resolved_support_config = _selected_campaign_feature_spell_manager_config(manager_entry, values)
        if list(support_config.get("source_options") or []) and not resolved_support_config:
            continue
        effective_support_config = resolved_support_config or support_config
        source_row_payload = _campaign_feature_spell_manager_source_row_payload(
            manager_entry,
            support_config=effective_support_config,
        )
        field_prefix = str(manager_entry.get("field_prefix") or "").strip()
        for spec_index, raw_spec in enumerate(list(effective_support_config.get("choice_fields") or []), start=1):
            spec = dict(raw_spec or {})
            filter_expression = str(spec.get("filter") or "").strip()
            if filter_expression and "{" in filter_expression:
                try:
                    spec["filter"] = filter_expression.format(**effective_support_config)
                except (IndexError, KeyError, ValueError):
                    spec["filter"] = filter_expression
            category = str(spec.get("category") or "spell_known").strip() or "spell_known"
            count = max(int(spec.get("count") or 1), 1)
            for choice_index in range(1, count + 1):
                field_name = _campaign_spell_manager_choice_field_name(
                    field_prefix,
                    category,
                    spec_index,
                    choice_index,
                )
                selected_value = str(values.get(field_name) or "").strip()
                if not selected_value:
                    continue
                support_kwargs = {
                    **source_row_payload,
                    "spell_access_type": str(spec.get("access_type") or "").strip(),
                    "spell_access_uses": spec.get("access_uses"),
                    "spell_access_reset_on": str(spec.get("access_reset_on") or "").strip(),
                }
                if category == "known":
                    _add_bonus_known_spell_to_payloads(
                        spells_by_key,
                        output_contributors=output_contributors,
                        selected_value=selected_value,
                        spell_catalog=spell_catalog,
                        class_row_id=class_row_id,
                        prefer_known_mark=bool(spec.get("prefer_known_mark", True)),
                        **_spell_payload_support_kwargs(support_kwargs),
                    )
                    continue
                _add_spell_to_payloads(
                    spells_by_key,
                    output_contributors=output_contributors,
                    selected_value=selected_value,
                    spell_catalog=spell_catalog,
                    mark=str(spec.get("spell_mark") or spec.get("mark") or "").strip(),
                    is_always_prepared=bool(
                        spec.get("spell_is_always_prepared", spec.get("always_prepared"))
                    ),
                    is_ritual=bool(spec.get("spell_is_ritual", spec.get("ritual"))),
                    class_row_id=class_row_id,
                    **_spell_payload_support_kwargs(support_kwargs),
                )


def _iter_unlocked_additional_spell_values(
    raw_map: Any,
    *,
    target_level: int,
    exact_level: int | None = None,
) -> list[Any]:
    values: list[Any] = []
    for raw_unlock_level, raw_value in dict(raw_map or {}).items():
        if str(raw_unlock_level).strip() == "_":
            values.append(raw_value)
            continue
        unlock_level = _parse_additional_spell_unlock_level(raw_unlock_level)
        if unlock_level is None:
            continue
        if exact_level is not None:
            if unlock_level != exact_level:
                continue
        elif unlock_level > target_level:
            continue
        values.append(raw_value)
    return values


def _extract_feat_known_choice_specs(block: dict[str, Any], *, target_level: int) -> list[dict[str, Any]]:
    specs: list[dict[str, Any]] = []
    for raw_value in _iter_unlocked_additional_spell_values(block.get("known"), target_level=target_level):
        specs.extend(_extract_choose_additional_spell_specs(raw_value))
    return specs


def _extract_feat_prepared_choice_specs(block: dict[str, Any], *, target_level: int) -> list[dict[str, Any]]:
    specs: list[dict[str, Any]] = []
    for raw_value in _iter_unlocked_additional_spell_values(block.get("prepared"), target_level=target_level):
        for spec in _extract_choose_additional_spell_specs(raw_value):
            specs.append({**spec, "spell_is_always_prepared": True})
    return specs


def _extract_feat_innate_choice_specs(block: dict[str, Any], *, target_level: int) -> list[dict[str, Any]]:
    specs: list[dict[str, Any]] = []
    for raw_value in _iter_unlocked_additional_spell_values(block.get("innate"), target_level=target_level):
        innate_block = dict(raw_value or {})
        daily_map = dict(innate_block.get("daily") or {})
        for raw_daily_uses, daily_values in daily_map.items():
            ritual_filter = False
            for spec in _extract_choose_additional_spell_specs(daily_values):
                ritual_filter = _additional_spell_filter_requires_ritual(str(spec.get("filter") or ""))
                specs.append(
                    {
                        **spec,
                        "spell_mark": _format_innate_spell_mark(raw_daily_uses, is_ritual=ritual_filter),
                        "spell_is_ritual": ritual_filter,
                    }
                )
    return specs


def _extract_additional_known_choice_specs(
    *,
    selected_class: SystemsEntryRecord | None,
    selected_subclass: SystemsEntryRecord | None,
    target_level: int,
    exact_level: int | None = None,
    feature_entries: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    specs: list[dict[str, Any]] = []
    for additional_spells in _additional_spell_metadata_entries(
        selected_class,
        selected_subclass,
        feature_entries=feature_entries,
    ):
        for block in list(additional_spells or []):
            if not isinstance(block, dict):
                continue
            known_map = dict(block.get("known") or {})
            for raw_unlock_level, known_values in known_map.items():
                unlock_level = _parse_additional_spell_unlock_level(raw_unlock_level)
                if unlock_level is None:
                    continue
                if exact_level is not None:
                    if unlock_level != exact_level:
                        continue
                elif unlock_level > target_level:
                    continue
                specs.extend(_extract_choose_additional_spell_specs(known_values))
    return specs


def _extract_choose_additional_spell_specs(raw_value: Any) -> list[dict[str, Any]]:
    if isinstance(raw_value, list):
        specs: list[dict[str, Any]] = []
        for item in raw_value:
            specs.extend(_extract_choose_additional_spell_specs(item))
        return specs
    if not isinstance(raw_value, dict):
        return []
    specs: list[dict[str, Any]] = []
    choose_filter = str(raw_value.get("choose") or "").strip()
    if choose_filter:
        specs.append({"filter": choose_filter, "count": max(int(raw_value.get("count") or 1), 1)})
    if "_" in raw_value:
        specs.extend(_extract_choose_additional_spell_specs(raw_value.get("_")))
    return specs


def _build_additional_spell_filter_options(
    filter_expression: str,
    spell_catalog: dict[str, Any],
) -> list[dict[str, str]]:
    criteria = _parse_additional_spell_filter(filter_expression)
    if not criteria:
        return []
    entries = catalog_rows(spell_catalog)
    field = lambda entry, name: catalog_field(spell_catalog, entry, name)
    class_name = str(criteria.get("class_name") or "").strip()
    level = criteria.get("level")
    if class_name and level is not None:
        titles = list(
            dict(dict(catalog_aux(spell_catalog, "phb_level_one_lists") or {}).get(class_name) or {}).get(str(level)) or []
        )
        options = (
            _build_spell_options_from_titles(titles, spell_catalog)
            if titles
            else [
                _choice_option(field(entry, "title"), field(entry, "slug") or field(entry, "title"))
                for entry in entries
                if _spell_entry_matches_additional_filter(entry, criteria, _field=field)
            ]
        )
    else:
        options = [
            _choice_option(field(entry, "title"), field(entry, "slug") or field(entry, "title"))
            for entry in entries
            if _spell_entry_matches_additional_filter(entry, criteria, _field=field)
        ]
    seen_values: set[str] = set()
    filtered_options: list[dict[str, str]] = []
    for option in options:
        value = str(option.get("value") or "").strip()
        if not value:
            continue
        entry = _resolve_spell_entry(value, spell_catalog)
        if entry is None:
            entry = _resolve_spell_entry(str(option.get("label") or "").strip(), spell_catalog)
        if entry is None:
            continue
        if entry is not None and not _spell_entry_matches_additional_filter(entry, criteria):
            continue
        if value in seen_values:
            continue
        seen_values.add(value)
        filtered_options.append(dict(option))
    return filtered_options


def _parse_additional_spell_filter(filter_expression: str) -> dict[str, Any]:
    criteria: dict[str, Any] = {}
    for fragment in str(filter_expression or "").split("|"):
        key, _, value = fragment.partition("=")
        normalized_key = normalize_lookup(key).replace(" ", "_")
        clean_value = str(value or "").strip()
        if not normalized_key or not clean_value:
            continue
        if normalized_key == "level":
            try:
                criteria["level"] = int(clean_value)
            except ValueError:
                continue
        elif normalized_key == "class":
            criteria["class_name"] = _humanize_words(clean_value)
        elif normalized_key == "school":
            criteria["school"] = clean_value.upper()
        elif normalized_key in {"components_miscellaneous", "miscellaneous"} and normalize_lookup(clean_value) == "ritual":
            criteria["ritual"] = True
    return criteria


def _additional_spell_filter_requires_ritual(filter_expression: str) -> bool:
    return bool(_parse_additional_spell_filter(filter_expression).get("ritual"))


def _spell_entry_matches_additional_filter(entry: SystemsEntryRecord, criteria: dict[str, Any], *, _field=getattr) -> bool:
    metadata = dict(_field(entry, "metadata") or {})
    level = criteria.get("level")
    if level is not None and _spell_entry_level(entry, _field=_field) != int(level):
        return False
    school = str(criteria.get("school") or "").strip().upper()
    if school and str(metadata.get("school") or "").strip().upper() != school:
        return False
    if bool(criteria.get("ritual")) and not bool(metadata.get("ritual")):
        return False
    class_name = str(criteria.get("class_name") or "").strip()
    if class_name:
        normalized_class_name = normalize_lookup(class_name)
        class_lists = dict(metadata.get("class_lists") or {})
        has_dynamic_match = any(
            normalized_class_name in {normalize_lookup(title) for title in list(titles or []) if str(title).strip()}
            for titles in class_lists.values()
        )
        if not has_dynamic_match:
            allowed_titles = set(
                dict(dict(_load_phb_level_one_spell_lists() or {}).get(class_name) or {}).get(str(_spell_entry_level(entry, _field=_field))) or []
            )
            if _field(entry, "title") not in allowed_titles:
                return False
    return True


def _spell_options_are_cantrips(options: list[dict[str, str]], spell_catalog: dict[str, Any]) -> bool:
    if not options:
        return False
    for option in options:
        entry = _resolve_spell_entry(str(option.get("value") or "").strip(), spell_catalog)
        if entry is None or _spell_entry_level(entry) != 0:
            return False
    return True


def _spell_entry_level(entry: SystemsEntryRecord, *, _field=getattr) -> int:
    return int(dict(_field(entry, "metadata") or {}).get("level") or 0)


def _build_spell_options_from_titles(
    titles: list[str],
    spell_catalog: dict[str, Any],
) -> list[dict[str, str]]:
    by_title = catalog_index(spell_catalog, "by_title", copy=True)
    options: list[dict[str, str]] = []
    seen_values: set[str] = set()
    for title in titles:
        entry = by_title.get(normalize_lookup(title))
        value = entry.slug if entry is not None else title
        label = entry.title if entry is not None else title
        if value in seen_values:
            continue
        seen_values.add(value)
        options.append(_choice_option(label, value))
    return options


def _expanded_spell_titles_for_level(
    *,
    selected_class: SystemsEntryRecord | None,
    selected_subclass: SystemsEntryRecord | None,
    spell_catalog: dict[str, Any],
    spell_level: int,
    feature_entries: list[dict[str, Any]] | None = None,
) -> list[str]:
    titles: list[str] = []
    for additional_spells in _additional_spell_metadata_entries(
        selected_class,
        selected_subclass,
        feature_entries=feature_entries,
    ):
        titles.extend(
            _extract_expanded_additional_spell_values(
                additional_spells,
                spell_catalog=spell_catalog,
                spell_level=spell_level,
            )
        )
    return _dedupe_preserve_order(titles)


def _extract_expanded_additional_spell_values(
    additional_spells: Any,
    *,
    spell_catalog: dict[str, Any],
    spell_level: int,
) -> list[str]:
    values: list[str] = []
    for block in list(additional_spells or []):
        if not isinstance(block, dict):
            continue
        expanded_map = dict(block.get("expanded") or {})
        for raw_spell_level, expanded_values in expanded_map.items():
            unlock_level = _parse_additional_spell_unlock_level(raw_spell_level)
            if unlock_level != spell_level:
                continue
            values.extend(_resolve_additional_spell_option_titles(expanded_values, spell_catalog))
    return _dedupe_preserve_order(values)


def _additional_spell_metadata_entries(
    selected_class: SystemsEntryRecord | None,
    selected_subclass: SystemsEntryRecord | None,
    *,
    feature_entries: list[dict[str, Any]] | None = None,
    output_sources: list[dict[str, Any]] | None = None,
) -> list[Any]:
    values: list[Any] = []
    seen_entries: set[str] = set()
    for entry in (selected_class, selected_subclass):
        metadata = dict((entry.metadata if entry is not None else {}) or {})
        if output_sources is not None:
            output_sources.append({"entry": entry, "blocks": _spell_metadata_value(metadata, "additional_spells", "additionalSpells")})
        if "native_spell_grants" in metadata:
            # A curated owner is decoded by the occurrence producer. A missing
            # or invalid leaf never falls back to an aggregate legacy grant.
            if output_sources is not None:
                output_sources[-1]["was_suppressed"] = True
            continue
        additional_spells = _spell_metadata_value(metadata, "additional_spells", "additionalSpells")
        if additional_spells:
            values.append(additional_spells)
        if isinstance(entry, SystemsEntryRecord):
            seen_entries.add(str(entry.entry_key or entry.slug or entry.title or ""))
    for feature_entry in list(feature_entries or []):
        entry = feature_entry.get("entry")
        if not isinstance(entry, SystemsEntryRecord):
            campaign_option = dict(feature_entry.get("campaign_option") or {})
            additional_spells = _spell_metadata_value(campaign_option, "additional_spells", "additionalSpells")
            if output_sources is not None:
                output_sources.append({"entry": None, "blocks": additional_spells})
            if additional_spells:
                values.append(additional_spells)
            continue
        entry_key = str(entry.entry_key or entry.slug or entry.title or "").strip()
        if output_sources is not None:
            output_sources.append({"entry": entry, "blocks": _spell_metadata_value(dict(entry.metadata or {}), "additional_spells", "additionalSpells")})
        if not entry_key or entry_key in seen_entries:
            continue
        if "native_spell_grants" in dict(entry.metadata or {}):
            if output_sources is not None:
                output_sources[-1]["was_suppressed"] = True
            continue
        additional_spells = _spell_metadata_value(dict(entry.metadata or {}), "additional_spells", "additionalSpells")
        if not additional_spells:
            continue
        values.append(additional_spells)
        seen_entries.add(entry_key)
    inferred_blocks = _inferred_always_prepared_additional_spell_blocks(feature_entries)
    if inferred_blocks:
        values.append(inferred_blocks)
    if output_sources is not None:
        for evidence in _inferred_always_prepared_spell_evidence(feature_entries, include_native_owners=True):
            for owner in evidence["owners"]:
                output_sources.append({"entry": owner, "blocks": [evidence["block"]],
                                       "was_suppressed": evidence["was_suppressed"]})
    bonus_blocks = _inferred_bonus_cantrip_spell_evidence(feature_entries, selected_class=selected_class)
    if bonus_blocks:
        values.append([row["block"] for row in bonus_blocks])
    if output_sources is not None:
        for evidence in _inferred_bonus_cantrip_spell_evidence(feature_entries, selected_class=selected_class, include_native_owners=True):
            for owner in evidence["owners"]:
                output_sources.append({"entry": owner, "blocks": [evidence["block"]],
                    "was_suppressed": evidence["was_suppressed"], "cantrip_only": True})
    return values


def _spell_support_metadata_entries(
    selected_class: SystemsEntryRecord | None,
    selected_subclass: SystemsEntryRecord | None,
    *,
    feature_entries: list[dict[str, Any]] | None = None,
    output_sources: list[dict[str, Any]] | None = None,
) -> list[Any]:
    values: list[Any] = []
    seen_entries: set[str] = set()
    for entry in (selected_class, selected_subclass):
        metadata = dict((entry.metadata if entry is not None else {}) or {})
        if output_sources is not None:
            output_sources.append({"entry": entry, "blocks": _spell_metadata_value(metadata, "spell_support", "spellSupport")})
        if "native_spell_grants" in metadata:
            if output_sources is not None:
                output_sources[-1]["was_suppressed"] = True
            continue
        spell_support = _spell_metadata_value(metadata, "spell_support", "spellSupport")
        if spell_support:
            values.append(spell_support)
        if isinstance(entry, SystemsEntryRecord):
            seen_entries.add(str(entry.entry_key or entry.slug or entry.title or ""))
    for feature_entry in list(feature_entries or []):
        entry = feature_entry.get("entry")
        if not isinstance(entry, SystemsEntryRecord):
            campaign_option = dict(feature_entry.get("campaign_option") or {})
            spell_support = _spell_metadata_value(campaign_option, "spell_support", "spellSupport")
            if output_sources is not None:
                output_sources.append({"entry": None, "blocks": spell_support})
            if spell_support:
                values.append(spell_support)
            continue
        entry_key = str(entry.entry_key or entry.slug or entry.title or "").strip()
        if output_sources is not None:
            output_sources.append({"entry": entry, "blocks": _spell_metadata_value(dict(entry.metadata or {}), "spell_support", "spellSupport")})
        if entry_key and entry_key not in seen_entries:
            if "native_spell_grants" in dict(entry.metadata or {}):
                if output_sources is not None:
                    output_sources[-1]["was_suppressed"] = True
                continue
            spell_support = _spell_metadata_value(dict(entry.metadata or {}), "spell_support", "spellSupport")
            if spell_support:
                values.append(spell_support)
                seen_entries.add(entry_key)
    return values


def _spell_metadata_value(payload: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in payload and payload.get(key) is not None:
            return payload.get(key)
    return None


def _spell_flag_is_truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in {0, 1}:
        return bool(value)
    if isinstance(value, str):
        return normalize_lookup(value) in {"1", "true", "yes", "always", "prepared", "always prepared"}
    return False


def _raw_spell_grant_is_always_prepared(raw_value: Any, *, category: str = "") -> bool:
    payload = dict(raw_value or {}) if isinstance(raw_value, dict) else {}
    if not payload:
        return normalize_lookup(category) == "prepared"
    for key in (
        "is_always_prepared",
        "always_prepared",
        "isAlwaysPrepared",
        "alwaysPrepared",
        "prepared",
    ):
        if _spell_flag_is_truthy(payload.get(key)):
            return True
    return normalize_lookup(category) == "prepared"


def _spell_payload_has_legacy_always_prepared_source_label(spell_payload: dict[str, Any]) -> bool:
    source_label = str(
        spell_payload.get("grant_source_label")
        or spell_payload.get("source")
        or ""
    ).strip()
    return normalize_lookup("always prepared") in normalize_lookup(source_label)


def _spell_payload_is_always_prepared(spell_payload: dict[str, Any]) -> bool:
    if spell_payload.get("native_grant_projection") is True:
        return spell_payload.get("is_always_prepared") is True
    if spell_payload.get("item_spell_review_only") or spell_payload.get("spell_source_review_only"):
        return False
    if str(spell_payload.get("authority_status") or "") in {"NEEDS REPAIR", "NEEDS ATTENTION", "MANUAL"}:
        return False
    return bool(spell_payload.get("is_always_prepared")) or _spell_payload_has_legacy_always_prepared_source_label(
        spell_payload
    )


def _spell_mark_tokens(mark: str) -> set[str]:
    tokens: set[str] = set()
    for part in re.split(r"\+", str(mark or "")):
        normalized_part = normalize_lookup(part)
        if normalized_part:
            tokens.add(normalized_part)
    return tokens


def _canonicalize_legacy_spell_mark(
    *,
    mark: str,
    spell_level: int | None,
    spell_mode: str = "",
) -> str:
    clean_mark = str(mark or "").strip()
    tokens = _spell_mark_tokens(clean_mark)
    if "granted" in tokens:
        return "Granted"
    if spell_level == 0 or "cantrip" in tokens:
        return "Cantrip"
    if spell_mode == "ritual_book":
        return "Ritual Book"
    if not clean_mark:
        return ""
    if spell_mode == "wizard":
        if "spellbook" in tokens:
            return "Prepared + Spellbook" if "prepared" in tokens else "Spellbook"
        if tokens & {"o", "p", "po", "prepared"}:
            return "Prepared + Spellbook"
        return "Spellbook"
    if spell_mode == "prepared":
        if "known" in tokens:
            return "Known"
        if tokens & {"o", "p", "po", "prepared"}:
            return "Prepared"
        return clean_mark
    if spell_mode == "known":
        return "Known"
    if spell_mode == "ritual_book":
        return "Ritual Book"
    if "spellbook" in tokens:
        return "Prepared + Spellbook" if "prepared" in tokens else "Spellbook"
    if "ritual book" in tokens:
        return "Ritual Book"
    if "known" in tokens:
        return "Known"
    if tokens == {"o"}:
        return ""
    if tokens & {"p", "po", "prepared"}:
        return "Prepared"
    return clean_mark


def _spell_payload_spell_level(
    spell_payload: dict[str, Any],
    *,
    spell_catalog: dict[str, Any] | None = None,
) -> int | None:
    spell_entry = _resolve_spell_payload_entry(spell_payload, catalog_snapshot(spell_catalog))
    if spell_entry is None:
        spell_name = str(spell_payload.get("name") or "").strip()
        if spell_name:
            spell_entry = _resolve_spell_entry(spell_name, catalog_snapshot(spell_catalog))
    if spell_entry is not None:
        metadata = dict(spell_entry.metadata or {})
        if "level" in metadata:
            try:
                return int(metadata.get("level") or 0)
            except (TypeError, ValueError):
                return None
    for key in ("spell_level", "level"):
        if key not in spell_payload:
            continue
        raw_level = spell_payload.get(key)
        if raw_level in {"", None}:
            return None
        try:
            return int(raw_level)
        except (TypeError, ValueError):
            return None
    return None


def _canonicalize_legacy_spell_payload_marks(
    spell_payloads: list[dict[str, Any]] | None,
    *,
    spell_catalog: dict[str, Any] | None = None,
    spellcasting_rows: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    row_modes_by_id = {
        str(row.get("class_row_id") or "").strip(): str(row.get("spell_mode") or "").strip()
        for row in list(spellcasting_rows or [])
        if str(row.get("class_row_id") or "").strip()
    }
    canonicalized_payloads: list[dict[str, Any]] = []
    for raw_payload in list(spell_payloads or []):
        spell_payload = dict(raw_payload or {})
        if spell_payload.get("item_spell_review_only") or spell_payload.get("spell_source_review_only"):
            _quarantine_reviewed_spell_entitlement(spell_payload)
        class_row_id = _spell_payload_class_row_id(spell_payload)
        spell_mode = str(
            spell_payload.get("spell_source_mode")
            or row_modes_by_id.get(class_row_id)
            or ""
        ).strip()
        canonical_mark = _canonicalize_legacy_spell_mark(
            mark=str(spell_payload.get("mark") or "").strip(),
            spell_level=_spell_payload_spell_level(spell_payload, spell_catalog=spell_catalog),
            spell_mode=spell_mode,
        )
        if canonical_mark or "mark" in spell_payload:
            spell_payload["mark"] = canonical_mark
        if spell_payload.get("item_spell_review_only") or spell_payload.get("spell_source_review_only"):
            _quarantine_reviewed_spell_entitlement(spell_payload)
        canonicalized_payloads.append(spell_payload)
    return _normalize_spell_payloads(canonicalized_payloads)


def _collect_entry_body_text_fragments(raw_value: Any) -> list[str]:
    if isinstance(raw_value, str):
        cleaned = _clean_embedded_text(raw_value)
        return [cleaned] if cleaned else []
    if isinstance(raw_value, list):
        values: list[str] = []
        for item in raw_value:
            values.extend(_collect_entry_body_text_fragments(item))
        return values
    if not isinstance(raw_value, dict):
        return []
    values: list[str] = []
    for key in ("name", "caption"):
        cleaned = _clean_embedded_text(str(raw_value.get(key) or ""))
        if cleaned:
            values.append(cleaned)
    for key in ("entries", "entry", "items"):
        if key in raw_value:
            values.extend(_collect_entry_body_text_fragments(raw_value.get(key)))
    return values


def _collect_entry_body_tables(raw_value: Any) -> list[dict[str, Any]]:
    if isinstance(raw_value, list):
        tables: list[dict[str, Any]] = []
        for item in raw_value:
            tables.extend(_collect_entry_body_tables(item))
        return tables
    if not isinstance(raw_value, dict):
        return []
    tables: list[dict[str, Any]] = []
    if normalize_lookup(str(raw_value.get("type") or "")) == "table":
        tables.append(dict(raw_value))
    for key in ("entries", "entry", "items"):
        if key in raw_value:
            tables.extend(_collect_entry_body_tables(raw_value.get(key)))
    return tables


def _normalized_entry_body_text(entry: SystemsEntryRecord | None) -> str:
    if not isinstance(entry, SystemsEntryRecord):
        return ""
    return normalize_lookup(" ".join(_collect_entry_body_text_fragments((entry.body or {}).get("entries"))))


def _entry_body_has_self_contained_always_prepared_context(entry: SystemsEntryRecord | None) -> bool:
    body_text = _normalized_entry_body_text(entry)
    if not body_text:
        return False
    return normalize_lookup("always have it prepared") in body_text or (
        normalize_lookup("always have") in body_text
        and normalize_lookup("prepared") in body_text
        and normalize_lookup("spell") in body_text
    )


def _entry_body_has_domain_spell_grant_context(entry: SystemsEntryRecord | None) -> bool:
    body_text = _normalized_entry_body_text(entry)
    if normalize_lookup("domain spell") not in body_text:
        return False
    return (
        normalize_lookup("add the listed spells to your spells prepared") in body_text
        or normalize_lookup("you gain domain spells") in body_text
        or normalize_lookup("see the divine domain class feature") in body_text
    )


def _feature_entries_have_domain_spell_always_prepared_context(
    feature_entries: list[dict[str, Any]] | None,
    *,
    excluded_entry_key: str = "",
) -> bool:
    excluded_key = str(excluded_entry_key or "").strip()
    for feature_entry in list(feature_entries or []):
        entry = feature_entry.get("entry")
        if not isinstance(entry, SystemsEntryRecord):
            continue
        entry_key = str(entry.entry_key or entry.slug or entry.title or "").strip()
        if entry_key and entry_key == excluded_key:
            continue
        body_text = _normalized_entry_body_text(entry)
        if normalize_lookup("domain spell") not in body_text:
            continue
        if normalize_lookup("always have it prepared") in body_text or (
            normalize_lookup("always have") in body_text and normalize_lookup("prepared") in body_text
        ):
            return True
    return False


def _extract_spell_titles_from_table_cell(raw_value: Any) -> list[str]:
    if isinstance(raw_value, list):
        values: list[str] = []
        for item in raw_value:
            values.extend(_extract_spell_titles_from_table_cell(item))
        return _dedupe_preserve_order(values)
    if isinstance(raw_value, dict):
        values: list[str] = []
        for key in ("_", "entries", "entry", "items"):
            if key in raw_value:
                values.extend(_extract_spell_titles_from_table_cell(raw_value.get(key)))
        return _dedupe_preserve_order(values)
    clean_value = str(raw_value or "").strip()
    if not clean_value:
        return []
    matches = re.findall(r"\{@spell ([^}]+)\}", clean_value)
    if matches:
        return _dedupe_preserve_order([_normalize_additional_spell_reference(match) for match in matches])
    cleaned = _clean_embedded_text(clean_value)
    if not cleaned:
        return []
    return _dedupe_preserve_order([part.strip() for part in re.split(r"[,;]", cleaned) if part.strip()])


def _extract_prepared_spells_from_supported_table(raw_table: dict[str, Any] | None) -> dict[str, list[str]]:
    table = dict(raw_table or {})
    if normalize_lookup(str(table.get("type") or "")) != "table":
        return {}
    labels = [
        normalize_lookup(_clean_embedded_text(str(label or "")))
        for label in list(table.get("colLabels") or [])
    ]
    level_index = next((index for index, label in enumerate(labels) if "level" in label), -1)
    spell_indices = [index for index, label in enumerate(labels) if label in {"spell", "spells"} or "spell" in label]
    if level_index < 0 or not spell_indices:
        return {}
    prepared: dict[str, list[str]] = {}
    for raw_row in list(table.get("rows") or []):
        if not isinstance(raw_row, (list, tuple)):
            continue
        row = list(raw_row)
        if level_index >= len(row):
            continue
        unlock_level = _parse_additional_spell_unlock_level(row[level_index])
        if unlock_level is None:
            continue
        values: list[str] = []
        for spell_index in spell_indices:
            if spell_index >= len(row):
                continue
            values.extend(_extract_spell_titles_from_table_cell(row[spell_index]))
        if not values:
            continue
        prepared.setdefault(str(unlock_level), [])
        prepared[str(unlock_level)].extend(values)
    return {level: _dedupe_preserve_order(values) for level, values in prepared.items() if values}


def _inferred_always_prepared_spell_evidence(
    feature_entries: list[dict[str, Any]] | None,
    *, include_native_owners: bool = False,
) -> list[dict[str, Any]]:
    """Return inferred grants with the exact table/context owners used."""
    inferred_blocks: list[dict[str, Any]] = []
    seen_entries: set[str] = set()
    for feature_entry in list(feature_entries or []):
        entry = feature_entry.get("entry")
        if not isinstance(entry, SystemsEntryRecord):
            continue
        if normalize_lookup(entry.entry_type) not in {
            normalize_lookup("classfeature"),
            normalize_lookup("subclassfeature"),
        }:
            continue
        entry_key = str(entry.entry_key or entry.slug or entry.title or "").strip()
        if not entry_key or entry_key in seen_entries:
            continue
        seen_entries.add(entry_key)
        metadata = dict(entry.metadata or {})
        was_suppressed = False
        if "native_spell_grants" in metadata:
            if not include_native_owners:
                continue
            was_suppressed = True
        if _spell_metadata_value(metadata, "additional_spells", "additionalSpells") or _spell_metadata_value(
            metadata,
            "spell_support",
            "spellSupport",
        ):
            continue
        prepared: dict[str, list[str]] = {}
        tables = _collect_entry_body_tables((entry.body or {}).get("entries"))
        for table in tables:
            for level, values in _extract_prepared_spells_from_supported_table(table).items():
                prepared.setdefault(level, [])
                prepared[level].extend(values)
        prepared = {level: _dedupe_preserve_order(values) for level, values in prepared.items() if values}
        if not prepared:
            continue
        contexts = []
        exact_contexts = []
        for candidate in list(feature_entries or []):
            context = candidate.get("entry")
            if not isinstance(context, SystemsEntryRecord) or context.entry_key == entry.entry_key:
                continue
            text = _normalized_entry_body_text(context)
            if (normalize_lookup("domain spell") not in text
                    or not _entry_body_has_self_contained_always_prepared_context(context)):
                continue
            contexts.append(context)
            if (metadata.get("class_name") and metadata.get("class_source")
                    and all(context.metadata.get(key) == metadata[key] for key in ("class_name", "class_source"))
                    and context.entry_type == "classfeature"):
                exact_contexts.append(context)
        # A genuine named domain table may delegate its rule to its exact
        # attained parent class. Do not borrow context from another class.
        caption_tables = [table for table in tables
                          if normalize_lookup(str(table.get("caption") or "")).endswith("domainspells")
                          and _extract_prepared_spells_from_supported_table(table)
                          and all(re.search(r"\{@spell [^}]+\}", str(cell))
                                  for raw_row in table.get("rows", []) if isinstance(raw_row, (list, tuple))
                                  for index, cell in enumerate(raw_row)
                                  if index < len(table.get("colLabels", []))
                                  and "spell" in normalize_lookup(str(table["colLabels"][index])))]
        self_contained = _entry_body_has_self_contained_always_prepared_context(entry)
        legacy_domain = _entry_body_has_domain_spell_grant_context(entry) and bool(contexts)
        structured_domain = bool(caption_tables and exact_contexts)
        if not (self_contained or legacy_domain or structured_domain):
            continue
        if structured_domain and not (self_contained or legacy_domain):
            # Unrelated tables in the same entry do not inherit the caption.
            prepared = {}
            for table in caption_tables:
                exact_table = deepcopy(table)
                def exact_cell(value):
                    if isinstance(value, str):
                        return re.sub(r"\{@spell ([^}]+)\}", lambda match: _literal_spell_reference(match.group(1)), value)
                    if isinstance(value, list):
                        return [exact_cell(child) for child in value]
                    if isinstance(value, dict):
                        return {key: exact_cell(child) for key, child in value.items()}
                    return value
                exact_table["rows"] = exact_cell(exact_table.get("rows", []))
                for level, values in _extract_prepared_spells_from_supported_table(exact_table).items():
                    prepared.setdefault(level, []).extend(values)
            prepared = {level: _dedupe_preserve_order(values) for level, values in prepared.items()}
        owners = [entry] + ([] if self_contained else exact_contexts if structured_domain else contexts)
        inferred_blocks.append({"block": {"prepared": prepared}, "owners": owners,
                                "was_suppressed": was_suppressed})
    return inferred_blocks


def _inferred_always_prepared_additional_spell_blocks(
    feature_entries: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    return [row["block"] for row in _inferred_always_prepared_spell_evidence(feature_entries)]


def _inferred_bonus_cantrip_spell_evidence(feature_entries, *, selected_class=None, include_native_owners=False):
    """Recognize an explicit learned cantrip/count exemption, not its actions.

    Only literal spell refs and the source's declared parent class are used.
    Range, casting time and other prose remain outside this grant adapter.
    """
    result = []
    seen = set()
    pattern = re.compile(r"\byou learn (?:the )?\{@spell ([^}]+)\} cantrip,\s*which (?:doesn't|does not|doesn’t) count against the number of ([a-z ]+) cantrips you know\b", re.IGNORECASE)
    for row in list(feature_entries or []):
        entry = row.get("entry")
        if not isinstance(entry, SystemsEntryRecord) or entry.entry_key in seen or entry.entry_type not in {"classfeature", "subclassfeature"}:
            continue
        metadata = entry.metadata
        was_suppressed = False
        if "native_spell_grants" in metadata:
            if not include_native_owners:
                continue
            was_suppressed = True
        level = metadata.get("level")
        if (type(level) is not int or not 1 <= level <= 20
                or not metadata.get("class_name") or not metadata.get("class_source")
                or _spell_metadata_value(metadata, "additional_spells", "additionalSpells")
                or _spell_metadata_value(metadata, "spell_support", "spellSupport")):
            continue
        if selected_class is not None and (metadata["class_name"] != selected_class.title or metadata["class_source"] != selected_class.source_id):
            continue
        references = []
        def strings(value):
            if isinstance(value, str):
                return [value]
            if isinstance(value, list):
                return [text for child in value for text in strings(child)]
            if isinstance(value, dict):
                return [text for key in ("entries", "entry", "items") for text in strings(value.get(key))]
            return []
        for text in strings((entry.body or {}).get("entries")):
            for reference, class_name in pattern.findall(text):
                if normalize_lookup(class_name) == normalize_lookup(metadata["class_name"]):
                    references.append(_literal_spell_reference(reference))
        if references:
            result.append({"block": {"known": {str(level): _dedupe_preserve_order(references)}}, "owners": [entry],
                           "was_suppressed": was_suppressed})
            seen.add(entry.entry_key)
    return result


def _literal_spell_reference(reference):
    """Keep the spell tag's declared/default source through native lookup."""
    parts = str(reference).split("|")
    title = parts[0].strip()
    source = parts[1].strip() if len(parts) > 1 and parts[1].strip() else PHB_SOURCE_ID
    return f"source-spell:{source}:{title}"


def _spell_support_choice_field_name(
    field_prefix: str,
    category: str,
    spec_index: int,
    choice_index: int,
) -> str:
    return f"{field_prefix}_{category}_{spec_index}_{choice_index}"


def _spell_support_replacement_field_name(
    field_prefix: str,
    category: str,
    spec_index: int,
    choice_index: int,
    part: str,
) -> str:
    return f"{field_prefix}_replace_{category}_{spec_index}_{part}_{choice_index}"


def _automatic_spell_support_grants(
    *,
    selected_class: SystemsEntryRecord | None,
    selected_subclass: SystemsEntryRecord | None,
    target_level: int,
    exact_level: int | None = None,
    feature_entries: list[dict[str, Any]] | None = None,
    output_contributors: list[dict[str, Any]] | None = None,
    spell_catalog: dict[str, Any] | None = None,
    class_row_id: str = "",
    prepared_projection: bool = False,
) -> list[dict[str, Any]]:
    grants: list[dict[str, Any]] = []
    sources = [] if output_contributors is not None else None
    for spell_support in _spell_support_metadata_entries(
        selected_class,
        selected_subclass,
        feature_entries=feature_entries,
        output_sources=sources,
    ):
        grants.extend(
            _extract_spell_support_grants(
                spell_support,
                target_level=target_level,
                exact_level=exact_level,
            )
        )
    for source in sources or []:
        _validate_suppressed_spell_metadata(source, "support", target_level=target_level, exact_level=exact_level)
        for block in list(source["blocks"] or []):
            for grant in _extract_spell_support_grants([block], target_level=target_level, exact_level=exact_level):
                if prepared_projection and not grant.get("always_prepared"):
                    continue
                _capture_automatic_spell_output(output_contributors, value=str(grant.get("value") or ""),
                    source_entry=source["entry"], was_suppressed=source.get("was_suppressed", False),
                    semantics_known=_simple_automatic_support_block(block, target_level=target_level, exact_level=exact_level),
                    spell_catalog=spell_catalog or {}, class_row_id=class_row_id,
                    bonus_known=False if prepared_projection else bool(grant.get("bonus_known")),
                    always_prepared=bool(grant.get("always_prepared")), support={} if prepared_projection else grant)
    return _quarantine_conflicting_spell_support_grants(_dedupe_spell_support_grants(grants))


def _selected_item_spell_support_grants(
    item_effect_entries: list[dict[str, Any]] | None,
    *,
    target_level: int,
) -> list[dict[str, Any]]:
    """Choose one current rule per effective item source and spell."""
    records_by_key: dict[tuple[str, str, str], list[Any]] = {}
    owners_by_key: dict[tuple[str, str, str], set[str]] = {}
    behavior_by_source: dict[str, set[tuple[str, str, str, str, str]]] = {}
    review_placeholders: list[dict[str, Any]] = []
    for entry_index, entry in enumerate(list(item_effect_entries or [])):
        blocks = entry.get("spell_support") if isinstance(entry, dict) else None
        parsed = parse_item_spell_support(blocks, origin=f"active_item_{entry_index}")
        # Saved historical syntax is item-wide: a good sibling block cannot
        # regain automation through the same malformed exact item definition.
        item_invalid = bool(parsed.diagnostics) or any(record.invalid for record in parsed.records)
        for original_record in parsed.records:
            record = replace(original_record, invalid=True) if item_invalid else original_record
            key = (record.source_row_kind, record.source_row_id, record.spell_key)
            records_by_key.setdefault(key, []).append(record)
            owner_id = str(entry.get("item_id") or "").strip()
            if owner_id:
                owners_by_key.setdefault(key, set()).add(owner_id)
            if record.source_row_id:
                behavior_by_source.setdefault(record.source_row_id, set()).add((
                    record.source_row_kind, record.source_row_title,
                    record.source_ability_key, record.source_mode,
                    record.spell_list_class_name,
                ))
        # A broken historical block with no recognizable leaf still needs a
        # visible review indication. It cannot imply any spell entitlement.
        if parsed.diagnostics and not parsed.records:
            declarations = {
                source_id: (source_kind, source_title)
                for _, source_id, source_kind, source_title in parsed.source_declarations
            } or {"": ("item", "")}
            for source_index, (source_id, (source_kind, source_title)) in enumerate(declarations.items()):
                review_placeholders.append({
                    "value": "Spell access needs review",
                    "mark": "",
                    "spell_source_row_id": source_id or f"spell-source:item:review:{entry_index}",
                    "spell_source_row_kind": source_kind or "item",
                    "spell_source_row_title": source_title or str(entry.get("item_name") or "Item spells").strip(),
                    "item_spell_review_placeholder": f"{entry_index}:{source_index}",
                    "spell_access_needs_review": True,
                })

    grants: list[dict[str, Any]] = []
    for key, records in records_by_key.items():
        eligible = [
            record for record in records
            if not record.invalid
            and (record.availability is None or 0 <= record.availability <= max(int(target_level or 0), 0))
        ]
        if not eligible and not any(record.invalid for record in records):
            continue
        numeric_levels = [record.availability for record in eligible if record.availability is not None]
        selected_level = max(numeric_levels) if numeric_levels else None
        selected = [record for record in eligible if record.availability == selected_level]
        representative = sorted(selected or records, key=lambda record: (record.field_path, record.origin))[0]
        semantic_claims = {
            (
                record.source_row_title, record.source_ability_key, record.source_mode,
                record.spell_list_class_name, record.grant_source_label,
                record.access_type, record.access_uses, record.access_reset_on, record.mark,
                record.always_prepared, record.ritual, record.bonus_known, record.details,
            )
            for record in selected
        }
        review = (
            any(record.invalid for record in records)
            or len(semantic_claims) > 1
            or len(behavior_by_source.get(representative.source_row_id, set())) > 1
        )
        grant: dict[str, Any] = {
            "value": representative.spell_selector,
            "mark": representative.mark if not review else "",
            "always_prepared": representative.always_prepared and not review,
            "ritual": representative.ritual and not review,
            "bonus_known": representative.bonus_known and not review,
            "spell_source_row_id": representative.source_row_id,
            "spell_source_row_kind": representative.source_row_kind,
            "spell_source_row_title": representative.source_row_title,
            "spell_source_ability_key": representative.source_ability_key,
            "spell_source_mode": representative.source_mode,
            "spell_source_spell_list_class_name": representative.spell_list_class_name,
            "grant_source_label": representative.grant_source_label,
            "item_owner_ids": sorted(owners_by_key.get(key, set())),
        }
        if review or not representative.source_row_id:
            grant["spell_access_needs_review"] = True
        else:
            grant.update({
                "spell_access_type": representative.access_type,
                "spell_access_uses": representative.access_uses,
                "spell_access_reset_on": representative.access_reset_on,
            })
        grants.append(grant)
    return grants + review_placeholders


def _resolve_item_spell_selector(
    selector: str, spell_catalog: dict[str, Any],
) -> SystemsEntryRecord | None:
    """An item claim may select only one current title/source pair."""
    raw = str(selector or "").strip()
    if not raw:
        return None
    if "|" in raw:
        title, source_id = (part.strip() for part in raw.split("|", 1))
        source_id = source_id.split("|", 1)[0].strip()
    elif "#" in raw:
        title, source_id = (part.strip() for part in raw.split("#", 1))
    else:
        title, source_id = raw, ""
    if not title or (any(mark in raw for mark in "|#") and not source_id):
        return None
    matches = [
        entry for entry in catalog_rows(spell_catalog)
        if (
            normalize_lookup(catalog_field(spell_catalog, entry, "title")) == normalize_lookup(title)
            if source_id else (
                normalize_lookup(catalog_field(spell_catalog, entry, "title")) == normalize_lookup(title)
                or str(catalog_field(spell_catalog, entry, "slug") or "").strip() == title
                or str(catalog_field(spell_catalog, entry, "entry_key") or "").strip() == title
            )
        )
        and (not source_id or str(catalog_field(spell_catalog, entry, "source_id") or "").strip().casefold() == source_id.casefold())
    ]
    return catalog_record(spell_catalog, matches[0]) if len(matches) == 1 else None


def _quarantine_conflicting_spell_support_grants(grants: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Remove ambiguous access before any spell map can overwrite a claim."""
    claims: dict[tuple[str, str, str], set[tuple[str, int, str] | None]] = {}
    for grant in grants:
        source_id = str(grant.get("spell_source_row_id") or "").strip()
        if not source_id:
            continue
        key = (
            str(grant.get("spell_source_row_kind") or "source").strip() or "source",
            source_id,
            normalize_lookup(str(grant.get("value") or "")),
        )
        claims.setdefault(key, set()).add(_spell_access_claim(grant))
    result: list[dict[str, Any]] = []
    for grant in grants:
        payload = dict(grant)
        source_id = str(payload.get("spell_source_row_id") or "").strip()
        key = (
            str(payload.get("spell_source_row_kind") or "source").strip() or "source",
            source_id,
            normalize_lookup(str(payload.get("value") or "")),
        )
        if source_id and len(claims.get(key, set())) > 1:
            _quarantine_spell_access(payload)
        result.append(payload)
    return result


def _automatic_spell_support_lookup_keys(
    *,
    selected_class: SystemsEntryRecord | None,
    selected_subclass: SystemsEntryRecord | None,
    spell_catalog: dict[str, Any],
    target_level: int,
    exact_level: int | None = None,
    feature_entries: list[dict[str, Any]] | None = None,
) -> set[str]:
    payload_keys: set[str] = set()
    for grant in _automatic_spell_support_grants(
        selected_class=selected_class,
        selected_subclass=selected_subclass,
        target_level=target_level,
        exact_level=exact_level,
        feature_entries=feature_entries,
    ):
        payload_key = _spell_lookup_key(str(grant.get("value") or "").strip(), spell_catalog)
        if payload_key:
            payload_keys.add(payload_key)
    return payload_keys


def _extract_spell_support_grants(
    spell_support: Any,
    *,
    target_level: int,
    exact_level: int | None = None,
) -> list[dict[str, Any]]:
    grants: list[dict[str, Any]] = []
    for block in list(spell_support or []):
        if not isinstance(block, dict):
            continue
        block_support_kwargs = _spell_support_support_kwargs(block)
        for raw_value in _iter_unlocked_additional_spell_values(
            block.get("grants", block.get("fixed")),
            target_level=target_level,
            exact_level=exact_level,
        ):
            grants.extend(
                _extract_spell_support_grants_from_value(
                    raw_value,
                    inherited_support_kwargs=block_support_kwargs,
                )
            )
    return grants


def _extract_spell_support_grants_from_value(
    raw_value: Any,
    *,
    inherited_support_kwargs: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    if isinstance(raw_value, list):
        grants: list[dict[str, Any]] = []
        for item in raw_value:
            grants.extend(
                _extract_spell_support_grants_from_value(
                    item,
                    inherited_support_kwargs=inherited_support_kwargs,
                )
            )
        return grants
    if isinstance(raw_value, str):
        clean_value = _normalize_additional_spell_reference(raw_value)
        return (
            [
                {
                    "value": clean_value,
                    "mark": "Granted",
                    "always_prepared": False,
                    "ritual": False,
                    "bonus_known": False,
                    **dict(inherited_support_kwargs or {}),
                }
            ]
            if clean_value
            else []
        )
    if not isinstance(raw_value, dict):
        return []

    grants: list[dict[str, Any]] = []
    if "_" in raw_value:
        grants.extend(
            _extract_spell_support_grants_from_value(
                raw_value.get("_"),
                inherited_support_kwargs=inherited_support_kwargs,
            )
        )
    clean_value = _normalize_additional_spell_reference(
        str(
            raw_value.get("spell")
            or raw_value.get("value")
            or raw_value.get("title")
            or raw_value.get("slug")
            or ""
        )
    )
    if not clean_value:
        return grants
    normalized_mark = str(raw_value.get("mark") or "").strip()
    bonus_known = bool(raw_value.get("bonus_known") or raw_value.get("is_bonus_known"))
    grant_category = normalize_lookup(str(raw_value.get("category") or raw_value.get("kind") or "").strip())
    if not bonus_known and normalize_lookup(normalized_mark) in {"known", "cantrip"}:
        bonus_known = True
        normalized_mark = ""
    support_kwargs = _spell_support_support_kwargs(
        raw_value,
        inherited_support_kwargs=inherited_support_kwargs,
    )
    grants.append(
        {
            "value": clean_value,
            "mark": normalized_mark,
            "always_prepared": _raw_spell_grant_is_always_prepared(raw_value, category=grant_category),
            "ritual": bool(raw_value.get("ritual") or raw_value.get("is_ritual")),
            "bonus_known": bonus_known,
            **support_kwargs,
        }
    )
    return grants


def _dedupe_spell_support_grants(grants: list[dict[str, Any]]) -> list[dict[str, Any]]:
    deduped: list[dict[str, Any]] = []
    seen: set[tuple[str, str, bool, bool, bool, str, str, str, str, str, str, str, str, int, str]] = set()
    for grant in list(grants or []):
        payload = dict(grant or {})
        value = str(payload.get("value") or "").strip()
        if not value:
            continue
        support_payload = _spell_payload_support_kwargs(payload)
        marker = (
            value.casefold(),
            str(payload.get("mark") or "").strip().casefold(),
            bool(payload.get("always_prepared")),
            bool(payload.get("ritual")),
            bool(payload.get("bonus_known")),
            str(support_payload.get("spell_source_row_id") or "").strip(),
            str(support_payload.get("spell_source_row_kind") or "").strip(),
            str(support_payload.get("spell_source_row_title") or "").strip(),
            str(support_payload.get("spell_source_ability_key") or "").strip(),
            str(support_payload.get("spell_source_mode") or "").strip(),
            str(support_payload.get("spell_source_spell_list_class_name") or "").strip(),
            str(support_payload.get("grant_source_label") or "").strip(),
            str(support_payload.get("spell_access_type") or "").strip(),
            int(support_payload.get("spell_access_uses") or 0),
            str(support_payload.get("spell_access_reset_on") or "").strip(),
        )
        if marker in seen:
            continue
        seen.add(marker)
        deduped.append(payload)
    return deduped


def _extract_spell_support_choice_specs(
    *,
    selected_class: SystemsEntryRecord | None,
    selected_subclass: SystemsEntryRecord | None,
    target_level: int,
    exact_level: int | None = None,
    feature_entries: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    specs: list[dict[str, Any]] = []
    for spell_support in _spell_support_metadata_entries(
        selected_class,
        selected_subclass,
        feature_entries=feature_entries,
    ):
        for block in list(spell_support or []):
            if not isinstance(block, dict):
                continue
            block_support_kwargs = _spell_support_support_kwargs(block)
            for raw_value in _iter_unlocked_additional_spell_values(
                block.get("choices", block.get("select")),
                target_level=target_level,
                exact_level=exact_level,
            ):
                specs.extend(
                    _extract_spell_support_choice_specs_from_value(
                        raw_value,
                        inherited_support_kwargs=block_support_kwargs,
                    )
                )
    return specs


def _extract_spell_support_choice_specs_from_value(
    raw_value: Any,
    *,
    inherited_support_kwargs: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    if isinstance(raw_value, list):
        specs: list[dict[str, Any]] = []
        for item in raw_value:
            specs.extend(
                _extract_spell_support_choice_specs_from_value(
                    item,
                    inherited_support_kwargs=inherited_support_kwargs,
                )
            )
        return specs
    if not isinstance(raw_value, dict):
        return []

    specs: list[dict[str, Any]] = []
    if "_" in raw_value:
        specs.extend(
            _extract_spell_support_choice_specs_from_value(
                raw_value.get("_"),
                inherited_support_kwargs=inherited_support_kwargs,
            )
        )
    category = normalize_lookup(str(raw_value.get("category") or raw_value.get("kind") or "").strip())
    if category not in {"known", "prepared", "granted"}:
        return specs
    filter_expression = str(raw_value.get("filter") or raw_value.get("choose") or "").strip()
    option_values = _flatten_additional_spell_values(raw_value.get("options", raw_value.get("spells")))
    if not filter_expression and not option_values:
        return specs
    support_kwargs = _spell_support_support_kwargs(
        raw_value,
        inherited_support_kwargs=inherited_support_kwargs,
    )
    specs.append(
        {
            "category": category,
            "filter": filter_expression,
            "options": option_values,
            "count": max(int(raw_value.get("count") or 1), 1),
            "label_prefix": str(raw_value.get("label_prefix") or "").strip(),
            "help_text": str(raw_value.get("help_text") or "").strip(),
            "always_prepared": _raw_spell_grant_is_always_prepared(raw_value, category=category),
            "ritual": bool(raw_value.get("ritual") or raw_value.get("is_ritual")),
            "mark": str(raw_value.get("mark") or ("Granted" if category == "granted" else "")).strip(),
            "spell_source_row_id": str(support_kwargs.get("spell_source_row_id") or "").strip(),
            "spell_source_row_kind": str(support_kwargs.get("spell_source_row_kind") or "").strip(),
            "spell_source_row_title": str(support_kwargs.get("spell_source_row_title") or "").strip(),
            "spell_source_ability_key": str(support_kwargs.get("spell_source_ability_key") or "").strip(),
            "spell_source_mode": str(support_kwargs.get("spell_source_mode") or "").strip(),
            "spell_source_spell_list_class_name": str(
                support_kwargs.get("spell_source_spell_list_class_name") or ""
            ).strip(),
            "grant_source_label": str(support_kwargs.get("grant_source_label") or "").strip(),
            "spell_access_type": str(support_kwargs.get("spell_access_type") or "").strip(),
            "spell_access_uses": support_kwargs.get("spell_access_uses"),
            "spell_access_reset_on": str(support_kwargs.get("spell_access_reset_on") or "").strip(),
        }
    )
    return specs


def _extract_spell_support_replacement_specs(
    *,
    selected_class: SystemsEntryRecord | None,
    selected_subclass: SystemsEntryRecord | None,
    target_level: int,
    exact_level: int | None = None,
    feature_entries: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    specs: list[dict[str, Any]] = []
    for spell_support in _spell_support_metadata_entries(
        selected_class,
        selected_subclass,
        feature_entries=feature_entries,
    ):
        for block in list(spell_support or []):
            if not isinstance(block, dict):
                continue
            for raw_value in _iter_unlocked_additional_spell_values(
                block.get("replacement", block.get("replacements")),
                target_level=target_level,
                exact_level=exact_level,
            ):
                specs.extend(_extract_spell_support_replacement_specs_from_value(raw_value))
    return specs


def _extract_spell_support_replacement_specs_from_value(raw_value: Any) -> list[dict[str, Any]]:
    if isinstance(raw_value, list):
        specs: list[dict[str, Any]] = []
        for item in raw_value:
            specs.extend(_extract_spell_support_replacement_specs_from_value(item))
        return specs
    if not isinstance(raw_value, dict):
        return []

    specs: list[dict[str, Any]] = []
    if "_" in raw_value:
        specs.extend(_extract_spell_support_replacement_specs_from_value(raw_value.get("_")))
    category = normalize_lookup(str(raw_value.get("category") or raw_value.get("kind") or "known").strip()) or "known"
    if category not in {"known", "prepared", "granted"}:
        return specs
    to_payload = dict(raw_value.get("to") or {}) if isinstance(raw_value.get("to"), dict) else {}
    if not to_payload:
        to_payload = dict(raw_value)
    from_payload = dict(raw_value.get("from") or {}) if isinstance(raw_value.get("from"), dict) else {}
    from_filter = str(from_payload.get("filter") or from_payload.get("choose") or "").strip()
    from_options = _flatten_additional_spell_values(from_payload.get("options", from_payload.get("spells")))
    to_filter = str(to_payload.get("filter") or to_payload.get("choose") or "").strip()
    to_options = _flatten_additional_spell_values(to_payload.get("options", to_payload.get("spells")))
    if not to_filter and not to_options:
        return specs
    specs.append(
        {
            "category": category,
            "count": max(int(raw_value.get("count") or 1), 1),
            "from_mark": str(from_payload.get("mark") or "").strip(),
            "from_level": int(from_payload.get("level") or 0),
            "from_filter": from_filter,
            "from_options": from_options,
            "to_filter": to_filter,
            "to_options": to_options,
            "mark": str(raw_value.get("mark") or to_payload.get("mark") or "").strip(),
            "always_prepared": (
                _raw_spell_grant_is_always_prepared(raw_value, category=category)
                or _raw_spell_grant_is_always_prepared(to_payload, category=category)
            ),
            "ritual": bool(raw_value.get("ritual") or to_payload.get("ritual")),
            "help_text_from": str(raw_value.get("help_text_from") or "").strip(),
            "help_text_to": str(raw_value.get("help_text_to") or "").strip(),
        }
    )
    return specs


def _automatic_feat_known_spell_values(
    *,
    feat_selections: list[dict[str, Any]],
    values: dict[str, str],
    target_level: int,
    output_contributors=None, spell_catalog=None, class_row_id="",
) -> list[str]:
    spell_values: list[str] = []
    for selection in feat_selections:
        if output_contributors is not None:
            suppressed = []
            blocks = _selected_feat_additional_spell_blocks(selection=selection, values=values,
                include_native_owners=True, suppression_markers=suppressed)
            _validate_suppressed_spell_metadata({"blocks": dict(getattr(selection.get("entry"), "metadata", {}) or {}).get("additional_spells"), "was_suppressed": bool(suppressed)},
                                               "additional", target_level=target_level)
            for block in blocks:
                for value in _extract_known_additional_spell_values([block], target_level=target_level):
                    _capture_automatic_spell_output(output_contributors, value=value,
                        source_entry=selection.get("entry"), was_suppressed=bool(suppressed),
                        semantics_known=_simple_automatic_additional_block(block, target_level=target_level),
                        spell_catalog=spell_catalog or {}, class_row_id=class_row_id, bonus_known=True)
        for block in _selected_feat_additional_spell_blocks(selection=selection, values=values):
            spell_values.extend(_extract_known_additional_spell_values([block], target_level=target_level))
    return _dedupe_preserve_order(spell_values)


def _automatic_feat_prepared_spell_values(
    *,
    feat_selections: list[dict[str, Any]],
    values: dict[str, str],
    target_level: int,
    output_contributors=None, spell_catalog=None, class_row_id="",
) -> list[str]:
    spell_values: list[str] = []
    for selection in feat_selections:
        if output_contributors is not None:
            suppressed = []
            blocks = _selected_feat_additional_spell_blocks(selection=selection, values=values,
                include_native_owners=True, suppression_markers=suppressed)
            _validate_suppressed_spell_metadata({"blocks": dict(getattr(selection.get("entry"), "metadata", {}) or {}).get("additional_spells"), "was_suppressed": bool(suppressed)},
                                               "additional", target_level=target_level)
            for block in blocks:
                for value in _extract_prepared_additional_spell_values([block], target_level=target_level):
                    _capture_automatic_spell_output(output_contributors, value=value,
                        source_entry=selection.get("entry"), was_suppressed=bool(suppressed),
                        semantics_known=_simple_automatic_additional_block(block, target_level=target_level),
                        spell_catalog=spell_catalog or {}, class_row_id=class_row_id, always_prepared=True)
        for block in _selected_feat_additional_spell_blocks(selection=selection, values=values):
            spell_values.extend(_extract_prepared_additional_spell_values([block], target_level=target_level))
    return _dedupe_preserve_order(spell_values)


def _automatic_feat_innate_spell_values(
    *,
    feat_selections: list[dict[str, Any]],
    values: dict[str, str],
    target_level: int,
    output_contributors=None, spell_catalog=None, class_row_id="",
) -> list[dict[str, Any]]:
    spell_values: list[dict[str, Any]] = []
    for selection in feat_selections:
        if output_contributors is not None:
            suppressed = []
            blocks = _selected_feat_additional_spell_blocks(selection=selection, values=values,
                include_native_owners=True, suppression_markers=suppressed)
            _validate_suppressed_spell_metadata({"blocks": dict(getattr(selection.get("entry"), "metadata", {}) or {}).get("additional_spells"), "was_suppressed": bool(suppressed)},
                                               "additional", target_level=target_level)
            for block in blocks:
                for grant in _extract_innate_additional_spell_values([block], target_level=target_level):
                    _capture_automatic_spell_output(output_contributors, value=grant["name"], source_entry=selection.get("entry"),
                        was_suppressed=bool(suppressed), semantics_known=False,
                        spell_catalog=spell_catalog or {}, class_row_id=class_row_id,
                        support={"mark": grant.get("mark"), "ritual": grant.get("is_ritual")})
        for block in _selected_feat_additional_spell_blocks(selection=selection, values=values):
            spell_values.extend(_extract_innate_additional_spell_values([block], target_level=target_level))
    return _dedupe_innate_spell_values(spell_values)


def _admit_suppressed_spell_map(raw_map):
    """Admit every unlock without filtering out any source portion."""
    if raw_map == {} or raw_map == []:
        return []
    if not isinstance(raw_map, dict):
        raise GrantContractError("A suppressed spell adapter has an incomplete grant map.")
    admitted = []
    for unlock, raw in raw_map.items():
        unconditional = str(unlock).strip() == "_"
        level = None if unconditional else _parse_additional_spell_unlock_level(unlock)
        if not unconditional and level is None:
            raise GrantContractError("A suppressed spell adapter has an unsupported unlock.")
        admitted.append((unconditional, level, raw))
    return admitted


def _validate_suppressed_support_value(raw):
    """Do not let a successful child hide an unrepresented current sibling."""
    if raw == {} or raw == []:
        return
    if not _simple_automatic_support_block({"grants": {"_": raw}}):
        raise GrantContractError("A suppressed spell support clause cannot be represented.")
    if isinstance(raw, list):
        for child in raw:
            _validate_suppressed_support_value(child)
        return
    if isinstance(raw, dict):
        selectors = [raw[key] for key in ("spell", "value", "title", "slug") if key in raw]
        if (not selectors or any(not isinstance(value, str) or not value.strip() for value in selectors)
                or any(type(value) not in (str, bool, int, float) for value in raw.values())
                or len({value.strip() for value in selectors}) != 1):
            raise GrantContractError("A suppressed spell support clause has unresolved values.")
    if not _extract_spell_support_grants_from_value(raw):
        raise GrantContractError("A suppressed spell support clause cannot be represented.")


def _validate_suppressed_spell_metadata(source, family, *, target_level, exact_level=None):
    if not source.get("was_suppressed"):
        return
    blocks = source["blocks"]
    if blocks is None or blocks == {} or blocks == []:
        return  # No legacy automatic declaration was supplied.
    automatic_keys = {"grants", "fixed"} if family == "support" else {"known", "prepared", "innate"}
    allowed = {"grants", "fixed"} if family == "support" else {"known", "prepared", "innate", "expanded", "name"}
    if not isinstance(blocks, list):
        if isinstance(blocks, dict) and not (set(blocks) & automatic_keys):
            return  # Metadata without an automatic declaration is not a grant.
        raise GrantContractError("A suppressed automatic spell portion has malformed source blocks.")
    admitted_blocks = []
    for block in blocks:
        if not isinstance(block, dict):
            raise GrantContractError("A suppressed automatic spell portion has malformed source blocks.")
        # Complete both aliases/innate before current detection or extraction.
        # The shared legacy iterator intentionally remains permissive elsewhere.
        admitted_maps = {
            key: _admit_suppressed_spell_map(block[key])
            for key in (("grants", "fixed") if family == "support" else ("innate",))
            if key in block
        }
        admitted_blocks.append((block, admitted_maps))
    for block, admitted_maps in admitted_blocks:
        current_maps = {
            key: [raw for unconditional, level, raw in admitted if unconditional or (
                level == exact_level if exact_level is not None else level <= target_level)]
            for key, admitted in admitted_maps.items()
        }
        for key, current_values in current_maps.items():
            for raw in current_values:
                if family == "support":
                    _validate_suppressed_support_value(raw)
                elif raw != {} and raw != []:
                    # Innate contributors already have unknown casting/usage
                    # semantics. Refuse even when extraction would yield none.
                    raise GrantContractError("A suppressed innate clause lacks complete native replacement.")
            if (family == "support" and key == "fixed" and "grants" in block
                    and any(raw != {} and raw != [] for raw in current_values)):
                raise GrantContractError("A suppressed support alias lacks complete native replacement.")
        if not any(
                key in block and block[key] != {} and block[key] != [] for key in automatic_keys):
            continue
        current_portion = False
        for key in automatic_keys & set(block):
            raw_map = block[key]
            if raw_map == {} or raw_map == []:
                continue
            if not isinstance(raw_map, dict):
                current_portion = True
                break
            if key in {"known", "prepared"}:
                current_portion = any(
                    (level := _parse_additional_spell_unlock_level(unlock)) is None
                    or level <= target_level and (exact_level is None or level == exact_level)
                    and value != {} and value != []
                    for unlock, value in raw_map.items())
            else:
                current_portion = bool(current_maps[key])
            if current_portion:
                break
        if not current_portion:
            continue
        if set(block) - allowed:
            raise GrantContractError("A suppressed automatic spell portion has an unsupported source clause.")
        for kind in (("known", "prepared") if family != "support" else ()):
            values = block.get(kind, {})
            if not isinstance(values, dict):
                raise GrantContractError("A suppressed spell adapter has an incomplete grant map.")
            for unlock, raw in values.items():
                level = _parse_additional_spell_unlock_level(unlock)
                if level is None:
                    raise GrantContractError("A suppressed spell adapter has an unsupported unlock.")
                if (level <= target_level and (exact_level is None or level == exact_level)
                        and (raw is None or raw and not _flatten_additional_spell_values(raw))):
                    raise GrantContractError("A suppressed spell adapter has an unresolved spell selection.")


def _simple_automatic_support_block(block, *, target_level=None, exact_level=None):
    if not isinstance(block, dict) or set(block) - {"grants", "fixed"}:
        return False
    def literal(value):
        if isinstance(value, str):
            return True
        if isinstance(value, list):
            return all(literal(child) for child in value)
        return bool(isinstance(value, dict) and not set(value) - {
            "spell", "value", "title", "slug", "category", "kind", "mark", "bonus_known", "bonusKnown",
            "always_prepared", "is_always_prepared", "alwaysPrepared", "isAlwaysPrepared", "prepared", "ritual", "is_ritual"})
    def supported(level, value):
        if str(level).strip() == "_":
            return literal(value)
        unlock = _parse_additional_spell_unlock_level(level)
        if unlock is None:
            return False
        if target_level is not None and (unlock > target_level or exact_level is not None and unlock != exact_level):
            return True
        return literal(value)
    return all(isinstance(raw, dict) and all(supported(level, value)
        for level, value in raw.items()) for raw in block.values())


def _simple_automatic_additional_block(block, *, target_level=None, exact_level=None):
    if (not isinstance(block, dict) or set(block) - {"known", "prepared", "innate", "expanded", "name"}
            or "name" in block and not isinstance(block["name"], str)):
        return False
    def literals(value):
        return isinstance(value, str) or isinstance(value, list) and all(literals(child) for child in value)
    return all(isinstance(block.get(kind, {}), dict) and all(
        (unlock := _parse_additional_spell_unlock_level(level)) is not None and (
            target_level is not None and (unlock > target_level or exact_level is not None and unlock != exact_level)
            or literals(values))
        for level, values in block.get(kind, {}).items()) for kind in ("known", "prepared"))


def _record_spell_output_contribution(collector, payload, *, source_entry=None, semantics=None, was_suppressed=False):
    """Request-local producer evidence; never serialized into a Character."""
    collector.append({"class_row_id": str(payload.get("class_row_id") or ""),
        "spell_ref": deepcopy(payload.get("systems_ref")),
        "origin_kind": "automatic_class" if isinstance(source_entry, SystemsEntryRecord) and semantics is not None else "unsupported",
        "source_ref": _systems_ref_from_entry(source_entry) if isinstance(source_entry, SystemsEntryRecord) else None,
        "semantics": deepcopy(semantics), "payload": deepcopy(payload), "was_suppressed": was_suppressed})


def _capture_automatic_spell_output(collector, *, value, source_entry, spell_catalog,
        class_row_id, bonus_known=False, always_prepared=False, support=None,
        was_suppressed=False, semantics_known=True, cantrip_only=False):
    if collector is None:
        return
    support = dict(support or {})
    temporary = {}
    kwargs = dict(selected_value=value, spell_catalog=spell_catalog, class_row_id=class_row_id,
                  **_spell_payload_support_kwargs(support))
    if bonus_known:
        _add_bonus_known_spell_to_payloads(temporary, **kwargs)
    else:
        _add_spell_to_payloads(temporary, is_always_prepared=always_prepared,
            mark=str(support.get("mark") or ""), is_ritual=bool(support.get("ritual")), **kwargs)
    if was_suppressed and not temporary:
        raise GrantContractError("A suppressed spell output has no exact current publication.")
    # Only the recognized learned/count-exempt component is understood here.
    # Its literal reference must resolve to a real cantrip; other clauses stay opaque.
    semantics = None
    spell_entry = _resolve_spell_entry(value, spell_catalog)
    spell_level = spell_entry.metadata.get("level") if spell_entry is not None else None
    explicit_ritual = support.get("ritual") is True
    if (semantics_known and isinstance(source_entry, SystemsEntryRecord) and (bonus_known or always_prepared or explicit_ritual)
            and type(spell_level) is int and 0 <= spell_level <= 9
            and (not cantrip_only or spell_level == 0)
            and not _spell_payload_support_kwargs(support)
            and str(support.get("mark") or "") in {"", "Known", "Cantrip", "Prepared"}):
        contributions = {}
        if bonus_known:
            contributions.update(bonus_known=True, counts_against_known=False)
        if always_prepared and not bonus_known:
            contributions.update(always_prepared=True, counts_against_prepared=False)
        if explicit_ritual:
            contributions["ritual"] = True
        class_casting = bonus_known or always_prepared
        semantics = {"contributions": contributions, "casting": {"kind": "owning_class"} if class_casting else None,
                     "usage_ref": {"kind": "class_slots"} if class_casting and spell_level > 0 else None, "conditions": []}
    for payload in temporary.values():
        _record_spell_output_contribution(collector, payload, source_entry=source_entry, semantics=semantics,
                                          was_suppressed=was_suppressed)


def _automatic_known_spell_values(
    *,
    selected_class: SystemsEntryRecord | None,
    selected_subclass: SystemsEntryRecord | None,
    target_level: int,
    exact_level: int | None = None,
    feature_entries: list[dict[str, Any]] | None = None,
    output_contributors: list[dict[str, Any]] | None = None,
    spell_catalog: dict[str, Any] | None = None,
    class_row_id: str = "",
) -> list[str]:
    values: list[str] = []
    sources = [] if output_contributors is not None else None
    for additional_spells in _additional_spell_metadata_entries(
        selected_class,
        selected_subclass,
        feature_entries=feature_entries,
        output_sources=sources,
    ):
        values.extend(
            _extract_known_additional_spell_values(
                additional_spells,
                target_level=target_level,
                exact_level=exact_level,
            )
        )
    for source in sources or []:
        _validate_suppressed_spell_metadata(source, "additional", target_level=target_level, exact_level=exact_level)
        for block in list(source["blocks"] or []):
            for value in _extract_known_additional_spell_values([block], target_level=target_level, exact_level=exact_level):
                _capture_automatic_spell_output(output_contributors, value=value,
                    source_entry=source["entry"], was_suppressed=source.get("was_suppressed", False),
                    semantics_known=source.get("semantics_known", True) and _simple_automatic_additional_block(
                        block, target_level=target_level, exact_level=exact_level),
                    cantrip_only=source.get("cantrip_only", False),
                    spell_catalog=spell_catalog or {}, class_row_id=class_row_id, bonus_known=True)
    return _dedupe_preserve_order(values)


def _automatic_known_spell_lookup_keys(
    *,
    selected_class: SystemsEntryRecord | None,
    selected_subclass: SystemsEntryRecord | None,
    spell_catalog: dict[str, Any],
    target_level: int,
    exact_level: int | None = None,
    feature_entries: list[dict[str, Any]] | None = None,
) -> set[str]:
    payload_keys: set[str] = set()
    for selected_value in _automatic_known_spell_values(
        selected_class=selected_class,
        selected_subclass=selected_subclass,
        target_level=target_level,
        exact_level=exact_level,
        feature_entries=feature_entries,
    ):
        payload_key = _spell_lookup_key(selected_value, spell_catalog)
        if payload_key:
            payload_keys.add(payload_key)
    return payload_keys


def _extract_known_additional_spell_values(
    additional_spells: Any,
    *,
    target_level: int,
    exact_level: int | None = None,
) -> list[str]:
    values: list[str] = []
    for block in list(additional_spells or []):
        if not isinstance(block, dict):
            continue
        known_map = dict(block.get("known") or {})
        for raw_unlock_level, known_values in known_map.items():
            unlock_level = _parse_additional_spell_unlock_level(raw_unlock_level)
            if unlock_level is None:
                continue
            if exact_level is not None:
                if unlock_level != exact_level:
                    continue
            elif unlock_level > target_level:
                continue
            values.extend(_flatten_additional_spell_values(known_values))
    return _dedupe_preserve_order(values)


def _automatic_prepared_spell_values(
    *,
    selected_class: SystemsEntryRecord | None,
    selected_subclass: SystemsEntryRecord | None,
    target_level: int,
    exact_level: int | None = None,
    feature_entries: list[dict[str, Any]] | None = None,
    output_contributors: list[dict[str, Any]] | None = None,
    spell_catalog: dict[str, Any] | None = None,
    class_row_id: str = "",
) -> list[str]:
    values: list[str] = []
    sources = [] if output_contributors is not None else None
    for additional_spells in _additional_spell_metadata_entries(
        selected_class,
        selected_subclass,
        feature_entries=feature_entries,
        output_sources=sources,
    ):
        values.extend(
            _extract_prepared_additional_spell_values(
                additional_spells,
                target_level=target_level,
                exact_level=exact_level,
            )
        )
    for grant in _automatic_spell_support_grants(
        selected_class=selected_class,
        selected_subclass=selected_subclass,
        target_level=target_level,
        exact_level=exact_level,
        feature_entries=feature_entries,
        output_contributors=output_contributors,
        spell_catalog=spell_catalog,
        class_row_id=class_row_id,
        prepared_projection=True,
    ):
        if not bool(grant.get("always_prepared")):
            continue
        grant_value = str(grant.get("value") or "").strip()
        if grant_value:
            values.append(grant_value)
    for source in sources or []:
        _validate_suppressed_spell_metadata(source, "additional", target_level=target_level, exact_level=exact_level)
        for block in list(source["blocks"] or []):
            for value in _extract_prepared_additional_spell_values([block], target_level=target_level, exact_level=exact_level):
                _capture_automatic_spell_output(output_contributors, value=value,
                    source_entry=source["entry"], was_suppressed=source.get("was_suppressed", False),
                    semantics_known=source.get("semantics_known", True) and _simple_automatic_additional_block(
                        block, target_level=target_level, exact_level=exact_level),
                    spell_catalog=spell_catalog or {}, class_row_id=class_row_id, always_prepared=True)
    return _dedupe_preserve_order(values)


def _automatic_prepared_spell_lookup_keys(
    *,
    selected_class: SystemsEntryRecord | None,
    selected_subclass: SystemsEntryRecord | None,
    spell_catalog: dict[str, Any],
    target_level: int,
    exact_level: int | None = None,
    feature_entries: list[dict[str, Any]] | None = None,
) -> set[str]:
    payload_keys: set[str] = set()
    for selected_value in _automatic_prepared_spell_values(
        selected_class=selected_class,
        selected_subclass=selected_subclass,
        target_level=target_level,
        exact_level=exact_level,
        feature_entries=feature_entries,
    ):
        payload_key = _spell_lookup_key(selected_value, spell_catalog)
        if payload_key:
            payload_keys.add(payload_key)
    return payload_keys


def _automatic_innate_spell_values(
    *,
    selected_class: SystemsEntryRecord | None,
    selected_subclass: SystemsEntryRecord | None,
    target_level: int,
    exact_level: int | None = None,
    feature_entries: list[dict[str, Any]] | None = None,
    output_contributors=None, spell_catalog=None, class_row_id="",
) -> list[dict[str, Any]]:
    values: list[dict[str, Any]] = []
    sources = [] if output_contributors is not None else None
    for additional_spells in _additional_spell_metadata_entries(
        selected_class,
        selected_subclass,
        feature_entries=feature_entries,
        output_sources=sources,
    ):
        values.extend(
            _extract_innate_additional_spell_values(
                additional_spells,
                target_level=target_level,
                exact_level=exact_level,
            )
        )
    for source in sources or []:
        _validate_suppressed_spell_metadata(source, "additional", target_level=target_level, exact_level=exact_level)
        for grant in _extract_innate_additional_spell_values(source["blocks"], target_level=target_level, exact_level=exact_level):
            _capture_automatic_spell_output(output_contributors, value=grant["name"], source_entry=source["entry"],
                was_suppressed=source.get("was_suppressed", False), semantics_known=False,
                spell_catalog=spell_catalog or {}, class_row_id=class_row_id,
                support={"mark": grant.get("mark"), "ritual": grant.get("is_ritual")})
    return _dedupe_innate_spell_values(values)


def _extract_prepared_additional_spell_values(
    additional_spells: Any,
    *,
    target_level: int,
    exact_level: int | None = None,
) -> list[str]:
    values: list[str] = []
    for block in list(additional_spells or []):
        if not isinstance(block, dict):
            continue
        prepared_map = dict(block.get("prepared") or {})
        for raw_unlock_level, prepared_values in prepared_map.items():
            unlock_level = _parse_additional_spell_unlock_level(raw_unlock_level)
            if unlock_level is None:
                continue
            if exact_level is not None:
                if unlock_level != exact_level:
                    continue
            elif unlock_level > target_level:
                continue
            values.extend(_flatten_additional_spell_values(prepared_values))
    return _dedupe_preserve_order(values)


def _extract_innate_additional_spell_values(
    additional_spells: Any,
    *,
    target_level: int,
    exact_level: int | None = None,
) -> list[dict[str, Any]]:
    values: list[dict[str, Any]] = []
    for block in list(additional_spells or []):
        if not isinstance(block, dict):
            continue
        for raw_value in _iter_unlocked_additional_spell_values(
            block.get("innate"),
            target_level=target_level,
            exact_level=exact_level,
        ):
            innate_block = dict(raw_value or {})
            for raw_daily_uses, daily_values in dict(innate_block.get("daily") or {}).items():
                ritual = False
                for spec in _extract_choose_additional_spell_specs(daily_values):
                    ritual = ritual or _additional_spell_filter_requires_ritual(str(spec.get("filter") or ""))
                for spell_name in _flatten_additional_spell_values(daily_values):
                    values.append(
                        {
                            "name": spell_name,
                            "mark": _format_innate_spell_mark(raw_daily_uses, is_ritual=ritual),
                            "is_ritual": ritual,
                        }
                    )
    return _dedupe_innate_spell_values(values)


def _format_innate_spell_mark(raw_daily_uses: Any, *, is_ritual: bool) -> str:
    if is_ritual:
        return "Ritual"
    uses_match = re.search(r"(\d+)", str(raw_daily_uses or "").strip())
    if uses_match is not None:
        return f"{int(uses_match.group(1))} / Long Rest"
    clean_uses = str(raw_daily_uses or "").strip()
    if clean_uses:
        return f"{clean_uses} / Long Rest"
    return "Granted"


def _dedupe_innate_spell_values(values: list[dict[str, Any]]) -> list[dict[str, Any]]:
    deduped: list[dict[str, Any]] = []
    seen: set[tuple[str, str, bool]] = set()
    for spell_payload in list(values or []):
        payload = dict(spell_payload or {})
        spell_name = str(payload.get("name") or "").strip()
        mark = str(payload.get("mark") or "").strip()
        is_ritual = bool(payload.get("is_ritual"))
        marker = (normalize_lookup(spell_name), mark, is_ritual)
        if not spell_name or marker in seen:
            continue
        seen.add(marker)
        deduped.append(
            {
                "name": spell_name,
                "mark": mark,
                "is_ritual": is_ritual,
            }
        )
    return deduped


def _parse_additional_spell_unlock_level(raw_value: Any) -> int | None:
    if isinstance(raw_value, int):
        return raw_value
    match = re.search(r"(\d+)", str(raw_value or "").strip())
    if match is None:
        return None
    return int(match.group(1))


def _flatten_additional_spell_values(raw_value: Any) -> list[str]:
    if isinstance(raw_value, str):
        normalized_value = _normalize_additional_spell_reference(raw_value)
        return [normalized_value] if normalized_value else []
    if isinstance(raw_value, list):
        values: list[str] = []
        for item in raw_value:
            values.extend(_flatten_additional_spell_values(item))
        return values
    if isinstance(raw_value, dict):
        values: list[str] = []
        for key in ("_", "all"):
            if key in raw_value:
                values.extend(_flatten_additional_spell_values(raw_value.get(key)))
        return values
    return []


def _resolve_additional_spell_option_titles(raw_value: Any, spell_catalog: dict[str, Any]) -> list[str]:
    if isinstance(raw_value, str):
        normalized_value = _normalize_additional_spell_reference(raw_value)
        return [normalized_value] if normalized_value else []
    if isinstance(raw_value, list):
        values: list[str] = []
        for item in raw_value:
            values.extend(_resolve_additional_spell_option_titles(item, spell_catalog))
        return values
    if isinstance(raw_value, dict):
        values: list[str] = []
        if "all" in raw_value:
            values.extend(
                option["label"]
                for option in _build_additional_spell_filter_options(str(raw_value.get("all") or ""), spell_catalog)
            )
        if "_" in raw_value:
            values.extend(_resolve_additional_spell_option_titles(raw_value.get("_"), spell_catalog))
        return values
    return []


def _normalize_additional_spell_reference(raw_value: str) -> str:
    clean_value = str(raw_value or "").strip()
    if not clean_value:
        return ""
    spell_tag_match = re.fullmatch(r"\{@spell ([^}]+)\}", clean_value)
    if spell_tag_match is not None:
        clean_value = spell_tag_match.group(1)
    if "|" in clean_value:
        clean_value = clean_value.split("|", 1)[0]
    if "#" in clean_value:
        clean_value = clean_value.split("#", 1)[0]
    return clean_value.replace("_", " ").strip()


def _summarize_level_up_spell_choices(
    *,
    definition: CharacterDefinition,
    selected_class: SystemsEntryRecord,
    selected_subclass: SystemsEntryRecord | None,
    feat_selections: list[dict[str, Any]],
    choice_sections: list[dict[str, Any]],
    values: dict[str, str],
    selected_choices: dict[str, list[str]],
    spell_catalog: dict[str, Any],
    target_level: int,
    feature_entries: list[dict[str, Any]] | None = None,
    automatic_prepared_feature_entries: list[dict[str, Any]] | None = None,
    extra_option_payloads: list[dict[str, Any]] | None = None,
    class_row_id: str = "",
) -> list[str]:
    existing_spell_rows = [
        dict(row or {})
        for row in list((definition.spellcasting or {}).get("class_rows") or [])
        if isinstance(row, dict)
    ]
    if not existing_spell_rows and class_row_id:
        existing_spell_rows = [{"class_row_id": class_row_id}]
    existing_spell_payload_keys = {
        payload_key
        for spell_payload in _assign_spell_payload_class_rows(
            list((definition.spellcasting or {}).get("spells") or []),
            spellcasting_rows=existing_spell_rows,
        )
        if (payload_key := _spell_payload_map_key(spell_payload))
    }
    existing_by_key = {_spell_payload_map_key(row): row for row in definition.spellcasting.get("spells", []) if isinstance(row, dict)}
    simulated_payloads = _build_level_up_spell_payloads(
        current_definition=definition,
        selected_class=selected_class,
        selected_subclass=selected_subclass,
        feat_selections=feat_selections,
        choice_sections=choice_sections,
        selected_choices=selected_choices,
        spell_catalog=spell_catalog,
        target_level=target_level,
        feature_entries=feature_entries,
        automatic_prepared_feature_entries=automatic_prepared_feature_entries,
        selected_campaign_option_payloads=extra_option_payloads,
        class_row_id=class_row_id,
    )

    summaries: list[str] = []
    seen: set[str] = set()
    for spell_payload in simulated_payloads:
        payload_key = _spell_payload_map_key(spell_payload)
        old = existing_by_key.get(payload_key, {})
        if (spell_payload.get("native_class_choice_state") in {"active", "retired"}
                and old.get("native_class_choice_state") != spell_payload.get("native_class_choice_state")):
            summaries.append(f"{spell_payload.get('name') or 'Spell'} (Class choice {spell_payload['native_class_choice_state']})")
            continue
        if payload_key and payload_key in existing_spell_payload_keys:
            continue
        label = str(spell_payload.get("name") or "").strip()
        normalized_label = normalize_lookup(label)
        if not label or normalized_label in seen:
            continue
        seen.add(normalized_label)
        summaries.append(label)
    return summaries


def _add_spell_to_payloads(
    spells_by_key: dict[str, dict[str, Any]],
    *,
    selected_value: str,
    spell_catalog: dict[str, Any],
    mark: str = "",
    is_always_prepared: bool = False,
    is_bonus_known: bool = False,
    is_ritual: bool = False,
    class_row_id: str = "",
    spell_source_row_id: str = "",
    spell_source_row_kind: str = "",
    spell_source_row_title: str = "",
    spell_source_ability_key: str = "",
    spell_source_mode: str = "",
    spell_source_spell_list_class_name: str = "",
    grant_source_label: str = "",
    spell_access_type: str = "",
    spell_access_uses: Any = None,
    spell_access_reset_on: str = "",
    spell_access_needs_review: bool = False,
    output_contributors: list[dict[str, Any]] | None = None,
) -> None:
    spell_entry = _resolve_spell_entry(selected_value, spell_catalog)
    if spell_entry is None and str(selected_value).startswith("source-spell:"):
        return
    spell_payload = _build_spell_payload(selected_value, spell_entry)
    support_payload = _spell_payload_support_kwargs(
        {
            "spell_source_row_id": spell_source_row_id,
            "spell_source_row_kind": spell_source_row_kind,
            "spell_source_row_title": spell_source_row_title,
            "spell_source_ability_key": spell_source_ability_key,
            "spell_source_mode": spell_source_mode,
            "spell_source_spell_list_class_name": spell_source_spell_list_class_name,
            "grant_source_label": grant_source_label,
            "spell_access_type": spell_access_type,
            "spell_access_uses": spell_access_uses,
            "spell_access_reset_on": spell_access_reset_on,
            "spell_access_needs_review": spell_access_needs_review,
        }
    )
    if support_payload:
        _apply_spell_payload_support_metadata(spell_payload, support_payload)
    elif str(class_row_id or "").strip():
        spell_payload["class_row_id"] = str(class_row_id or "").strip()
    payload_key = _spell_payload_map_key(
        {
            "systems_ref": _systems_ref_from_entry(spell_entry),
            "name": selected_value,
            **support_payload,
            "class_row_id": "" if support_payload else class_row_id,
        }
    )
    if not payload_key:
        return

    if output_contributors is not None:
        unmerged = deepcopy(spell_payload)
        unmerged.update(mark=mark, is_always_prepared=is_always_prepared,
                        is_bonus_known=is_bonus_known, is_ritual=is_ritual or unmerged.get("is_ritual", False))
        _record_spell_output_contribution(output_contributors, unmerged)

    existing_payload = spells_by_key.get(payload_key)
    if existing_payload is None:
        if mark:
            spell_payload["mark"] = mark
        if is_always_prepared:
            spell_payload["is_always_prepared"] = True
        if is_bonus_known:
            spell_payload["is_bonus_known"] = True
        if is_ritual:
            spell_payload["is_ritual"] = True
        if support_payload:
            _apply_spell_payload_support_metadata(spell_payload, support_payload)
        spells_by_key[payload_key] = spell_payload
        return

    if existing_payload.get("native_grant_projection") is True:
        # A legacy producer cannot add authority to a qualified projection.
        return

    if (
        _spell_payload_management_scope_key(existing_payload)
        == _spell_payload_management_scope_key(spell_payload)
        and _spell_access_claim(existing_payload) != _spell_access_claim(spell_payload)
        and (_spell_access_claim(existing_payload) is not None or _spell_access_claim(spell_payload) is not None)
    ):
        _quarantine_spell_access(existing_payload)
        _quarantine_spell_access(spell_payload)
        support_payload = _spell_payload_support_kwargs(spell_payload)
    existing_payload["mark"] = _merge_spell_mark(
        str(existing_payload.get("mark") or "").strip(),
        mark,
    )
    if is_always_prepared:
        existing_payload["is_always_prepared"] = True
    if is_bonus_known:
        existing_payload["is_bonus_known"] = True
    if is_ritual:
        existing_payload["is_ritual"] = True
    if support_payload:
        _apply_spell_payload_support_metadata(existing_payload, support_payload)


def _add_bonus_known_spell_to_payloads(
    spells_by_key: dict[str, dict[str, Any]],
    *,
    selected_value: str,
    spell_catalog: dict[str, Any],
    class_row_id: str = "",
    prefer_known_mark: bool = True,
    spell_source_row_id: str = "",
    spell_source_row_kind: str = "",
    spell_source_row_title: str = "",
    spell_source_ability_key: str = "",
    spell_source_mode: str = "",
    spell_source_spell_list_class_name: str = "",
    grant_source_label: str = "",
    spell_access_type: str = "",
    spell_access_uses: Any = None,
    spell_access_reset_on: str = "",
    spell_access_needs_review: bool = False,
    output_contributors: list[dict[str, Any]] | None = None,
) -> None:
    spell_entry = _resolve_spell_entry(selected_value, spell_catalog)
    mark = (
        "Cantrip"
        if spell_entry is not None and _spell_entry_level(spell_entry) == 0
        else ("Known" if prefer_known_mark else "")
    )
    _add_spell_to_payloads(
        spells_by_key,
        selected_value=selected_value,
        spell_catalog=spell_catalog,
        mark=mark,
        is_bonus_known=True,
        class_row_id=class_row_id,
        spell_source_row_id=spell_source_row_id,
        spell_source_row_kind=spell_source_row_kind,
        spell_source_row_title=spell_source_row_title,
        spell_source_ability_key=spell_source_ability_key,
        spell_source_mode=spell_source_mode,
        spell_source_spell_list_class_name=spell_source_spell_list_class_name,
        grant_source_label=grant_source_label,
        spell_access_type=spell_access_type,
        spell_access_uses=spell_access_uses,
        spell_access_reset_on=spell_access_reset_on,
        spell_access_needs_review=spell_access_needs_review,
        output_contributors=output_contributors,
    )


def _resolve_spell_entry(
    selected_value: str,
    spell_catalog: dict[str, Any],
) -> SystemsEntryRecord | None:
    clean_value = str(selected_value or "").strip()
    if not clean_value:
        return None
    if clean_value.startswith("source-spell:"):
        parts = clean_value.split(":", 2)
        if len(parts) != 3:
            return None
        candidates = [entry for entry in catalog_rows(spell_catalog, raw=True)
                      if catalog_field(spell_catalog, entry, "source_id").casefold() == parts[1].casefold()
                      and normalize_lookup(catalog_field(spell_catalog, entry, "title")) == normalize_lookup(parts[2])]
        return catalog_record(spell_catalog, candidates[0]) if len(candidates) == 1 else None
    by_entry_key = catalog_index(spell_catalog, "by_entry_key", copy=True)
    if clean_value in by_entry_key:
        return by_entry_key[clean_value]
    by_slug = catalog_index(spell_catalog, "by_slug", copy=True)
    if clean_value in by_slug:
        return by_slug[clean_value]
    return catalog_index(spell_catalog, "by_title", copy=True).get(normalize_lookup(clean_value))


def _resolve_spell_payload_entry(
    spell_payload: dict[str, Any],
    spell_catalog: dict[str, Any],
) -> SystemsEntryRecord | None:
    """Resolve durable stored identity while retaining slug-based form keys."""
    systems_ref = dict(spell_payload.get("systems_ref") or {})
    entry_key = str(systems_ref.get("entry_key") or "").strip()
    if entry_key:
        entry = catalog_index(spell_catalog, "by_entry_key", copy=True).get(entry_key)
        if entry is not None:
            return entry
    entry_slug = str(systems_ref.get("slug") or "").strip()
    if entry_slug:
        entry = catalog_index(spell_catalog, "by_slug", copy=True).get(entry_slug)
        if entry is not None:
            return entry
    spell_name = str(spell_payload.get("name") or "").strip()
    if not spell_name:
        return None
    return catalog_index(spell_catalog, "by_title", copy=True).get(normalize_lookup(spell_name))


def _build_spell_payload(
    selected_value: str,
    spell_entry: SystemsEntryRecord | None,
) -> dict[str, Any]:
    metadata = dict((spell_entry.metadata if spell_entry is not None else {}) or {})
    title = spell_entry.title if spell_entry is not None else str(selected_value or "").strip()
    source = spell_entry.source_id if spell_entry is not None else PHB_SOURCE_ID
    reference = (
        f"p. {spell_entry.source_page}"
        if spell_entry is not None and str(spell_entry.source_page or "").strip()
        else ""
    )
    return {
        "name": title,
        "casting_time": _format_spell_casting_time(metadata.get("casting_time")),
        "range": _format_spell_range(metadata.get("range")),
        "duration": _format_spell_duration(metadata.get("duration")),
        "components": _format_spell_components(metadata.get("components")),
        "save_or_hit": "",
        "source": source,
        "reference": reference,
        "mark": "",
        "is_always_prepared": False,
        "is_bonus_known": False,
        "is_ritual": bool(metadata.get("ritual")),
        "systems_ref": _systems_ref_from_entry(spell_entry),
    }


def _merge_spell_mark(existing_mark: str, new_mark: str) -> str:
    marks: list[str] = []
    for candidate in (existing_mark, new_mark):
        clean_candidate = str(candidate or "").strip()
        if not clean_candidate:
            continue
        for part in [part.strip() for part in clean_candidate.split("+")]:
            if part and part not in marks:
                marks.append(part)
    return " + ".join(marks)


def _normalize_spell_payloads(
    spell_payloads: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    normalized_spells: list[dict[str, Any]] = []
    index_by_key: dict[str, int] = {}
    for spell_payload in list(spell_payloads or []):
        payload = dict(spell_payload or {})
        if payload.get("native_grant_projection") is True:
            # The shared projector already groups exact class lanes and keeps
            # casting origins. Legacy alias/flag merging must not redo it.
            normalized_spells.append(deepcopy(payload))
            continue
        if payload.get("item_spell_review_only") or payload.get("spell_source_review_only"):
            _quarantine_reviewed_spell_entitlement(payload)
        name = str(payload.get("name") or "").strip()
        payload_key = _spell_payload_key(payload) or name
        if not payload_key:
            continue
        payload["name"] = name
        payload["is_always_prepared"] = _spell_payload_is_always_prepared(payload)
        payload["id"] = str(payload.get("id") or "").strip() or f"{slugify(name)}-{len(normalized_spells) + 1}"
        class_row_id = _spell_payload_class_row_id(payload)
        if class_row_id:
            payload["class_row_id"] = class_row_id
        else:
            payload.pop("class_row_id", None)
        source_row_id = _spell_payload_source_row_id(payload)
        if source_row_id:
            payload["spell_source_row_id"] = source_row_id
            payload["spell_source_row_kind"] = (
                str(payload.get("spell_source_row_kind") or "source").strip() or "source"
            )
            source_row_title = str(payload.get("spell_source_row_title") or "").strip()
            if source_row_title:
                payload["spell_source_row_title"] = source_row_title
            else:
                payload.pop("spell_source_row_title", None)
            source_ability_key = _prepared_spell_formula_ability_key(
                str(payload.get("spell_source_ability_key") or "").strip()
            )
            if source_ability_key:
                payload["spell_source_ability_key"] = source_ability_key
            else:
                payload.pop("spell_source_ability_key", None)
            source_mode = str(payload.get("spell_source_mode") or "").strip()
            if source_mode:
                payload["spell_source_mode"] = source_mode
            else:
                payload.pop("spell_source_mode", None)
            source_spell_list_class_name = str(payload.get("spell_source_spell_list_class_name") or "").strip()
            if source_spell_list_class_name:
                payload["spell_source_spell_list_class_name"] = source_spell_list_class_name
            else:
                payload.pop("spell_source_spell_list_class_name", None)
            payload.pop("class_row_id", None)
        else:
            payload.pop("spell_source_row_id", None)
            payload.pop("spell_source_row_kind", None)
            payload.pop("spell_source_row_title", None)
            payload.pop("spell_source_ability_key", None)
            payload.pop("spell_source_mode", None)
            payload.pop("spell_source_spell_list_class_name", None)
        grant_source_label = str(payload.get("grant_source_label") or "").strip()
        if grant_source_label:
            payload["grant_source_label"] = grant_source_label
        else:
            payload.pop("grant_source_label", None)
        access_payload = _spell_access_payload(payload)
        if access_payload:
            payload.update(access_payload)
        else:
            payload.pop("spell_access_type", None)
            payload.pop("spell_access_uses", None)
            payload.pop("spell_access_reset_on", None)
        if payload.get("spell_access_needs_review"):
            _quarantine_spell_access(payload)
        systems_ref = dict(payload.get("systems_ref") or {})
        if systems_ref:
            payload["systems_ref"] = systems_ref
        else:
            payload.pop("systems_ref", None)
        normalized_page_ref = _normalize_page_ref_payload(payload.get("page_ref"))
        if normalized_page_ref is not None:
            payload["page_ref"] = normalized_page_ref
        else:
            payload.pop("page_ref", None)

        explicit_identity = _spell_payload_normalization_identity(payload)
        scope_key = _spell_payload_management_scope_key(payload)
        candidate_keys: list[str] = []
        if explicit_identity:
            candidate_keys.append(f"{scope_key}|{explicit_identity}" if scope_key else explicit_identity)
        candidate_keys.extend(
            f"{scope_key}|name:{candidate}" if scope_key else f"name:{candidate}"
            for candidate in _merge_name_candidates(name)
        )

        existing_index = None
        for candidate_key in candidate_keys:
            candidate_index = index_by_key.get(candidate_key)
            if candidate_index is None:
                continue
            is_name_candidate = candidate_key.startswith("name:") or bool(
                scope_key and candidate_key.startswith(f"{scope_key}|name:")
            )
            if is_name_candidate and explicit_identity:
                existing_payload = normalized_spells[candidate_index]
                existing_explicit_identity = _spell_payload_normalization_identity(
                    existing_payload
                )
                if existing_explicit_identity and existing_explicit_identity != explicit_identity:
                    continue
            existing_index = candidate_index
            break

        existing_payload = normalized_spells[existing_index] if existing_index is not None else None
        if existing_payload is None:
            existing_index = len(normalized_spells)
            normalized_spells.append(payload)
            for candidate_key in candidate_keys:
                index_by_key[candidate_key] = existing_index
            continue
        if (
            _spell_payload_management_scope_key(existing_payload)
            == _spell_payload_management_scope_key(payload)
            and (
                payload.get("spell_access_needs_review")
                or existing_payload.get("spell_access_needs_review")
                or (
                    _spell_access_claim(existing_payload) != _spell_access_claim(payload)
                    and (_spell_access_claim(existing_payload) is not None or _spell_access_claim(payload) is not None)
                )
            )
        ):
            _quarantine_spell_access(existing_payload)
            _quarantine_spell_access(payload)
        existing_payload["mark"] = _merge_spell_mark(
            str(existing_payload.get("mark") or "").strip(),
            str(payload.get("mark") or "").strip(),
        )
        for key in ("is_always_prepared", "is_bonus_known", "is_ritual"):
            if bool(payload.get(key)):
                existing_payload[key] = True
        for key in ("casting_time", "range", "duration", "components", "save_or_hit", "source", "reference"):
            if not str(existing_payload.get(key) or "").strip() and str(payload.get(key) or "").strip():
                existing_payload[key] = payload.get(key)
        if not existing_payload.get("systems_ref") and payload.get("systems_ref"):
            existing_payload["systems_ref"] = dict(payload.get("systems_ref") or {})
        if not existing_payload.get("page_ref") and payload.get("page_ref"):
            existing_payload["page_ref"] = payload.get("page_ref")
        if list(payload.get("campaign_option_sources") or []):
            existing_payload["campaign_option_sources"] = _dedupe_campaign_spell_sources(
                list(existing_payload.get("campaign_option_sources") or [])
                + list(payload.get("campaign_option_sources") or [])
            )
        if payload.get("spell_source_row_id") or payload.get("grant_source_label") or payload.get("spell_access_type"):
            _apply_spell_payload_support_metadata(existing_payload, payload)
        if payload.get("item_spell_review_only"):
            existing_payload["item_spell_review_only"] = True
        if payload.get("spell_source_review_only"):
            existing_payload["spell_source_review_only"] = True
        if existing_payload.get("item_spell_review_only") or existing_payload.get("spell_source_review_only"):
            _quarantine_reviewed_spell_entitlement(existing_payload)
        updated_explicit_identity = _spell_payload_normalization_identity(
            existing_payload
        )
        existing_scope_key = _spell_payload_management_scope_key(existing_payload)
        updated_keys: list[str] = []
        if updated_explicit_identity:
            updated_keys.append(
                f"{existing_scope_key}|{updated_explicit_identity}" if existing_scope_key else updated_explicit_identity
            )
        updated_keys.extend(
            (
                f"{existing_scope_key}|name:{candidate}"
                if existing_scope_key
                else f"name:{candidate}"
            )
            for candidate in _merge_name_candidates(str(existing_payload.get("name") or "").strip())
        )
        for candidate_key in updated_keys:
            index_by_key[candidate_key] = existing_index
    return normalized_spells


def _format_spell_casting_time(value: Any) -> str:
    blocks = value if isinstance(value, list) else [value]
    parts: list[str] = []
    for block in blocks:
        if not isinstance(block, dict):
            cleaned = _clean_embedded_text(str(block or ""))
            if cleaned:
                parts.append(cleaned)
            continue
        amount = int(block.get("number") or 1)
        unit = str(block.get("unit") or "").replace("_", " ").strip()
        if not unit:
            continue
        label = unit if amount == 1 else f"{unit}s"
        parts.append(f"{amount} {label}")
    return ", ".join(parts) or "--"


def _format_spell_range(value: Any) -> str:
    if isinstance(value, str):
        return _clean_embedded_text(value) or "--"
    if not isinstance(value, dict):
        return "--"
    range_type = str(value.get("type") or "").strip().lower()
    if range_type == "point":
        distance = dict(value.get("distance") or {})
        distance_type = str(distance.get("type") or "").strip().lower()
        amount = distance.get("amount")
        if distance_type == "self":
            return "Self"
        if distance_type == "touch":
            return "Touch"
        if amount is not None:
            if distance_type == "feet":
                return f"{int(amount)} feet"
            if distance_type:
                return f"{amount} {distance_type}"
            return str(amount)
    if range_type == "special":
        return "Special"
    if range_type == "self":
        return "Self"
    return "--"


def _format_spell_duration(value: Any) -> str:
    blocks = value if isinstance(value, list) else [value]
    parts: list[str] = []
    for block in blocks:
        if isinstance(block, str):
            cleaned = _clean_embedded_text(block)
            if cleaned:
                parts.append(cleaned)
            continue
        if not isinstance(block, dict):
            continue
        duration_type = str(block.get("type") or "").strip().lower()
        if duration_type == "instant":
            parts.append("Instantaneous")
            continue
        if duration_type == "permanent":
            parts.append("Permanent")
            continue
        if duration_type == "special":
            parts.append("Special")
            continue
        if duration_type == "timed":
            duration = dict(block.get("duration") or {})
            amount = int(duration.get("amount") or 1)
            unit = str(duration.get("type") or "").replace("_", " ").strip()
            if unit:
                label = unit if amount == 1 else f"{unit}s"
                prefix = "Concentration, up to " if bool(block.get("concentration")) else ""
                parts.append(f"{prefix}{amount} {label}")
    return ", ".join(parts) or "--"


def _format_spell_components(value: Any) -> str:
    if isinstance(value, str):
        return _clean_embedded_text(value) or "--"
    if not isinstance(value, dict):
        return "--"
    parts: list[str] = []
    if value.get("v"):
        parts.append("V")
    if value.get("s"):
        parts.append("S")
    material = value.get("m")
    if material:
        if isinstance(material, str):
            parts.append(f"M ({_clean_embedded_text(material)})")
        else:
            parts.append("M")
    return ", ".join(parts) or "--"
