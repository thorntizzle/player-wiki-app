"""Resolve and apply row-scoped automatically prepared spell observations."""

from __future__ import annotations

import json
from typing import Any

from .character_builder_catalogs import _class_progression_for_builder, _subclass_progression_for_builder
from .character_builder_constants import ABILITY_SCORE_IMPROVEMENT_NAMES
from .character_builder_spells import (
    _assign_spell_payload_class_rows,
    _automatic_prepared_spell_lookup_keys,
    _normalize_spell_payloads,
    _spell_mark_tokens,
    _spell_payload_class_row_id,
    _spell_payload_key,
)
from .repository import normalize_lookup
from .systems_models import SystemsEntryRecord


def _spell_feature_entry_identity(feature_entry: dict[str, Any]) -> tuple[str, str]:
    entry = feature_entry.get("entry") or feature_entry.get("systems_entry")
    choice_slot = str(feature_entry.get("instance_key") or "").strip()
    if isinstance(entry, SystemsEntryRecord):
        return ("systems", json.dumps(
            [entry.library_slug, entry.entry_type, entry.source_id, entry.entry_key, choice_slot],
            ensure_ascii=False, separators=(",", ":"),
        ))
    campaign_option = dict(feature_entry.get("campaign_option") or {})
    if campaign_option:
        return (
            "campaign",
            str(
                campaign_option.get("page_ref")
                or campaign_option.get("id")
                or feature_entry.get("page_ref")
                or feature_entry.get("label")
                or feature_entry.get("name")
                or ""
            ).strip(),
        )
    return (
        "label",
        str(feature_entry.get("page_ref") or feature_entry.get("label") or feature_entry.get("name") or "").strip(),
    )


def _dedupe_spell_feature_entries(feature_entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    deduped: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for feature_entry in list(feature_entries or []):
        payload = dict(feature_entry or {})
        marker = _spell_feature_entry_identity(payload)
        if not marker[1] or marker in seen:
            continue
        seen.add(marker)
        deduped.append(payload)
    return deduped


def _spell_feature_entries_from_progressions(
    *,
    class_progression: list[dict[str, Any]],
    subclass_progression: list[dict[str, Any]],
    target_level: int,
    selected_choices: dict[str, list[str]] | None = None,
    optionalfeature_catalog: dict[str, SystemsEntryRecord] | None = None,
) -> list[dict[str, Any]]:
    feature_entries: list[dict[str, Any]] = []

    def append_entry(entry: SystemsEntryRecord | None) -> None:
        if not isinstance(entry, SystemsEntryRecord):
            return
        if normalize_lookup(entry.entry_type) not in {
            normalize_lookup("classfeature"),
            normalize_lookup("subclassfeature"),
            normalize_lookup("optionalfeature"),
        }:
            return
        feature_entries.append({"entry": entry})

    for progression in (class_progression, subclass_progression):
        for group in list(progression or []):
            if int(group.get("level") or 0) > target_level:
                continue
            for feature_row in list(group.get("feature_rows") or []):
                append_entry(feature_row.get("entry"))
    if selected_choices:
        for feature_entry in _collect_progression_feature_entries(
            progression=class_progression,
            target_level=target_level,
            selected_choices=selected_choices,
            group_key="levelup_class_options",
            optionalfeature_catalog=optionalfeature_catalog,
        ):
            append_entry(feature_entry.get("entry"))
        for feature_entry in _collect_progression_feature_entries(
            progression=subclass_progression,
            target_level=target_level,
            selected_choices=selected_choices,
            group_key="levelup_subclass_options",
            optionalfeature_catalog=optionalfeature_catalog,
        ):
            append_entry(feature_entry.get("entry"))
        for feature_entry in _collect_progression_feature_entries(
            progression=class_progression,
            target_level=target_level,
            selected_choices=selected_choices,
            group_key="class_option",
            optionalfeature_catalog=optionalfeature_catalog,
        ):
            append_entry(feature_entry.get("entry"))
        for feature_entry in _collect_progression_feature_entries(
            progression=subclass_progression,
            target_level=target_level,
            selected_choices=selected_choices,
            group_key="subclass_option",
            optionalfeature_catalog=optionalfeature_catalog,
        ):
            append_entry(feature_entry.get("entry"))
    return _dedupe_spell_feature_entries(feature_entries)


def _collect_progression_feature_entries(
    *,
    progression: list[dict[str, Any]],
    target_level: int,
    selected_choices: dict[str, list[str]],
    group_key: str,
    optionalfeature_catalog: dict[str, SystemsEntryRecord] | None = None,
) -> list[dict[str, Any]]:
    from .character_armor_models import model_member_allowed
    feature_entries: list[dict[str, Any]] = []
    selected_values = list(selected_choices.get(group_key) or [])
    if not selected_values:
        selected_value_lookup: dict[str, list[str]] = {}
        for key, values in selected_choices.items():
            clean_key = str(key or "").strip()
            if clean_key == group_key or clean_key.startswith(f"{group_key}_"):
                selected_value_lookup[clean_key] = list(values or [])
        for key in sorted(selected_value_lookup):
            selected_values.extend(selected_value_lookup[key])
    selected_index = 0
    for group in progression:
        if int(group.get("level") or 0) != target_level:
            continue
        for feature_row in list(group.get("feature_rows") or []):
            label = str(feature_row.get("label") or "").strip()
            normalized_label = normalize_lookup(label)
            if "choose subclass feature" in normalized_label:
                continue
            if normalized_label in ABILITY_SCORE_IMPROVEMENT_NAMES:
                continue
            embedded_card = dict(feature_row.get("embedded_card") or {})
            option_groups = list(embedded_card.get("option_groups") or [])
            if option_groups:
                for option_group in option_groups:
                    selected_slug = selected_values[selected_index] if selected_index < len(selected_values) else ""
                    selected_index += 1
                    selected_option = next(
                        (
                            option
                            for option in list(option_group.get("options") or [])
                            if str(option.get("slug") or "").strip() == selected_slug
                        ),
                        None,
                    )
                    if selected_option is None:
                        continue
                    selected_entry = selected_option.get("entry")
                    if not isinstance(selected_entry, SystemsEntryRecord):
                        selected_entry = dict(optionalfeature_catalog or {}).get(
                            str(selected_option.get("slug") or "").strip()
                        )
                    if not model_member_allowed(selected_entry):
                        continue
                    feature_entries.append(
                        {
                            "kind": "optionalfeature",
                            "entry": selected_entry if isinstance(selected_entry, SystemsEntryRecord) else None,
                            "name": str(selected_option.get("label") or "").strip(),
                            "label": str(selected_option.get("label") or "").strip(),
                            "slug": str(selected_option.get("slug") or "").strip(),
                        }
                    )
                if not feature_row.get("has_bundled_grants"):
                    continue
            if feature_row.get("deterministic_grant") is False:
                continue
            entry = feature_row.get("entry")
            if isinstance(entry, SystemsEntryRecord):
                if not model_member_allowed(entry):
                    # Only the independently authenticated attained collector
                    # may append the selected model's mechanical members.
                    continue
                feature_entries.append(
                    {
                        "kind": "systems",
                        "entry": entry,
                        "name": entry.title,
                        "label": entry.title,
                        **({"native_acquisition": {
                            "grant_rule_id": entry.entry_key,
                            "choice_slot_id": entry.entry_key,
                        }} if entry.entry_type in {"classfeature", "subclassfeature"} else {}),
                    }
                )
    return feature_entries


def _canonical_automatic_prepared_spell_mark(mark: str) -> str:
    parts: list[str] = []
    for part in [part.strip() for part in str(mark or "").split("+")]:
        normalized_part = normalize_lookup(part)
        if normalized_part == "cantrip" and "Cantrip" not in parts:
            parts.append("Cantrip")
        elif normalized_part == "spellbook" and "Spellbook" not in parts:
            parts.append("Spellbook")
        elif normalized_part == "ritual book" and "Ritual book" not in parts:
            parts.append("Ritual book")
    return " + ".join(parts)


def _automatic_prepared_feature_entries(
    *,
    feature_entries: list[dict[str, Any]] | None = None,
    class_progression: list[dict[str, Any]] | None = None,
    subclass_progression: list[dict[str, Any]] | None = None,
    target_level: int,
    selected_choices: dict[str, list[str]] | None = None,
    optionalfeature_catalog: dict[str, SystemsEntryRecord] | None = None,
) -> list[dict[str, Any]]:
    merged_feature_entries = [dict(feature_entry or {}) for feature_entry in list(feature_entries or [])]
    if class_progression or subclass_progression:
        merged_feature_entries.extend(
            _spell_feature_entries_from_progressions(
                class_progression=list(class_progression or []),
                subclass_progression=list(subclass_progression or []),
                target_level=target_level,
                selected_choices=selected_choices,
                optionalfeature_catalog=optionalfeature_catalog,
            )
        )
    return _dedupe_spell_feature_entries(merged_feature_entries)


def _automatic_prepared_spell_lookup_keys_for_row(
    *,
    selected_class: SystemsEntryRecord | None,
    selected_subclass: SystemsEntryRecord | None,
    spell_catalog: dict[str, Any],
    target_level: int,
    feature_entries: list[dict[str, Any]] | None = None,
    class_progression: list[dict[str, Any]] | None = None,
    subclass_progression: list[dict[str, Any]] | None = None,
    selected_choices: dict[str, list[str]] | None = None,
    optionalfeature_catalog: dict[str, SystemsEntryRecord] | None = None,
) -> set[str]:
    return _automatic_prepared_spell_lookup_keys(
        selected_class=selected_class,
        selected_subclass=selected_subclass,
        spell_catalog=spell_catalog,
        target_level=target_level,
        feature_entries=_automatic_prepared_feature_entries(
            feature_entries=feature_entries,
            class_progression=class_progression,
            subclass_progression=subclass_progression,
            target_level=target_level,
            selected_choices=selected_choices,
            optionalfeature_catalog=optionalfeature_catalog,
        ),
    )


def _apply_automatic_prepared_spell_flags(
    spell_payloads: list[dict[str, Any]],
    *,
    campaign_slug: str,
    systems_service: Any | None,
    resolved_class_rows: list[dict[str, Any]],
    spell_catalog: dict[str, Any],
    feature_entries: list[dict[str, Any]] | None = None,
    campaign_page_records: list[Any] | None = None,
) -> list[dict[str, Any]]:
    row_lookup_keys = _prepare_automatic_prepared_spell_lookup_keys(
        campaign_slug=campaign_slug,
        systems_service=systems_service,
        resolved_class_rows=resolved_class_rows,
        spell_catalog=spell_catalog,
        feature_entries=feature_entries,
        campaign_page_records=campaign_page_records,
    )
    return _apply_prepared_automatic_prepared_spell_flags(
        spell_payloads,
        resolved_class_rows=resolved_class_rows,
        row_lookup_keys=row_lookup_keys,
    )


def _prepare_automatic_prepared_spell_lookup_keys(
    *,
    campaign_slug: str,
    systems_service: Any | None,
    resolved_class_rows: list[dict[str, Any]],
    spell_catalog: dict[str, Any],
    feature_entries: list[dict[str, Any]] | None = None,
    campaign_page_records: list[Any] | None = None,
) -> dict[str, frozenset[str]]:
    """Resolve every service-backed automatic-prepared input before derivation."""
    row_lookup_keys: dict[str, set[str]] = {}
    for row in resolved_class_rows:
        row_id = str(row.get("row_id") or "").strip()
        selected_class = row.get("selected_class")
        if not row_id or not isinstance(selected_class, SystemsEntryRecord):
            continue
        selected_subclass = (
            row.get("selected_subclass")
            if isinstance(row.get("selected_subclass"), SystemsEntryRecord)
            else None
        )
        row_level = max(int(row.get("row_level") or 0), 0)
        class_progression = []
        subclass_progression = []
        if systems_service is not None:
            class_progression = _class_progression_for_builder(
                systems_service,
                campaign_slug,
                selected_class,
                campaign_page_records=campaign_page_records,
            )
            subclass_progression = _subclass_progression_for_builder(
                systems_service,
                campaign_slug,
                selected_subclass,
                campaign_page_records=campaign_page_records,
            )
        row_lookup_keys[row_id] = _automatic_prepared_spell_lookup_keys_for_row(
            selected_class=selected_class,
            selected_subclass=selected_subclass,
            spell_catalog=spell_catalog,
            target_level=row_level,
            feature_entries=feature_entries,
            class_progression=class_progression,
            subclass_progression=subclass_progression,
        )

    return {
        row_id: frozenset(lookup_keys)
        for row_id, lookup_keys in row_lookup_keys.items()
    }


def _apply_prepared_automatic_prepared_spell_flags(
    spell_payloads: list[dict[str, Any]],
    *,
    resolved_class_rows: list[dict[str, Any]],
    row_lookup_keys: dict[str, frozenset[str]] | dict[str, set[str]],
) -> list[dict[str, Any]]:
    """Apply already-resolved row keys without touching services or caches."""

    if not row_lookup_keys:
        return _normalize_spell_payloads(spell_payloads)

    assigned_payloads = _assign_spell_payload_class_rows(
        spell_payloads,
        spellcasting_rows=[
            {"class_row_id": str(row.get("row_id") or "").strip()}
            for row in resolved_class_rows
            if str(row.get("row_id") or "").strip()
        ],
    )
    updated_payloads: list[dict[str, Any]] = []
    for payload in assigned_payloads:
        spell_payload = dict(payload or {})
        if spell_payload.get("native_grant_projection") is True:
            updated_payloads.append(spell_payload)
            continue
        row_id = _spell_payload_class_row_id(spell_payload)
        payload_key = _spell_payload_key(spell_payload)
        if payload_key and payload_key in row_lookup_keys.get(row_id, set()):
            spell_payload["is_always_prepared"] = True
            spell_payload["mark"] = _canonical_automatic_prepared_spell_mark(
                str(spell_payload.get("mark") or "").strip()
            )
        updated_payloads.append(spell_payload)
    return _normalize_spell_payloads(updated_payloads)
