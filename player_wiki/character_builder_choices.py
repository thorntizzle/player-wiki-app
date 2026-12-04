"""Shared validation for native Builder form choices."""

from __future__ import annotations

from typing import Any

from .character_builder_constants import ABILITY_KEYS, DEFAULT_ABILITY_SCORE
from .character_builder_foundation import _normalize_selected_choice_value


class CharacterBuildError(ValueError):
    pass


def _coerce_ability_scores(values: dict[str, str]) -> dict[str, int]:
    scores: dict[str, int] = {}
    for ability_key in ABILITY_KEYS:
        try:
            scores[ability_key] = int(str(values.get(ability_key) or DEFAULT_ABILITY_SCORE).strip() or DEFAULT_ABILITY_SCORE)
        except ValueError:
            scores[ability_key] = DEFAULT_ABILITY_SCORE
    return scores


def _feat_field_name(instance_key: str, category: str, index: int) -> str:
    return f"feat_{instance_key}_{category}_{index}"


def _resolve_builder_choices(
    choice_sections: list[dict[str, Any]],
    values: dict[str, str],
    *,
    strict: bool = True,
) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    selected_choices: dict[str, list[str]] = {}
    paired_field_metadata: dict[str, dict[str, str]] = {}
    for section in choice_sections:
        grouped_values: dict[str, list[str]] = {}
        for field in list(section.get("fields") or []):
            field_name = str(field.get("name") or "")
            group_key = str(field.get("group_key") or field_name)
            is_required = bool(field.get("required", True))
            paired_field_name = str(field.get("paired_field_name") or "").strip()
            if paired_field_name:
                paired_field_metadata[field_name] = {
                    "label": str(field.get("label") or field_name).strip() or field_name,
                    "paired_field_name": paired_field_name,
                    "paired_label": str(field.get("paired_field_label") or paired_field_name).strip() or paired_field_name,
                }
            raw_value = str(values.get(field_name) or "").strip()
            allowed_values = {str(option.get("value") or "").strip() for option in list(field.get("options") or [])}
            selected_value = _normalize_selected_choice_value(raw_value, allowed_values)
            if not raw_value:
                if strict and is_required:
                    raise CharacterBuildError(f"{field.get('label') or 'A required choice'} is required.")
                continue
            if selected_value not in allowed_values:
                if strict:
                    raise CharacterBuildError(f"{field.get('label') or 'A choice'} is not valid for the current selection.")
                continue
            if selected_value:
                grouped_values.setdefault(group_key, []).append(selected_value)
        for group_key, group_values in grouped_values.items():
            if strict and len(group_values) != len(set(group_values)):
                raise CharacterBuildError("Choose distinct options when a choice group grants more than one selection.")
            selected_choices[group_key] = group_values
    if strict:
        _validate_paired_choice_fields(values, paired_field_metadata)

    fixed_proficiencies = {
        "skills": [],
        "languages": [],
        "tools": [],
    }
    return fixed_proficiencies, selected_choices


def _validate_paired_choice_fields(
    values: dict[str, str],
    paired_field_metadata: dict[str, dict[str, str]],
) -> None:
    seen_pairs: set[tuple[str, str]] = set()
    for field_name, metadata in paired_field_metadata.items():
        paired_field_name = str(metadata.get("paired_field_name") or "").strip()
        if not paired_field_name:
            continue
        pair_key = tuple(sorted((field_name, paired_field_name)))
        if pair_key in seen_pairs:
            continue
        seen_pairs.add(pair_key)
        left_value = str(values.get(field_name) or "").strip()
        right_value = str(values.get(paired_field_name) or "").strip()
        if bool(left_value) == bool(right_value):
            continue
        left_label = str(metadata.get("label") or field_name).strip() or field_name
        right_label = str(metadata.get("paired_label") or paired_field_name).strip() or paired_field_name
        raise CharacterBuildError(f"{left_label} and {right_label} must both be chosen together.")
