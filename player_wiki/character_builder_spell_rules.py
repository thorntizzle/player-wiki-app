"""Native spell progression and the shared fallback spell lists."""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from .character_builder_constants import ABILITY_KEYS, ABILITY_LABELS, DEFAULT_ABILITY_SCORE, EXTRA_PHB_LEVEL_ONE_SPELL_LISTS
from .character_builder_equipment import _ability_modifier
from .character_builder_foundation import _effective_spellcasting_profile_for_row
from .repository import normalize_lookup
from .systems_models import SystemsEntryRecord


def _spell_list_class_name_for_class(
    class_name: str,
    *,
    selected_class: SystemsEntryRecord | None = None,
    selected_subclass: SystemsEntryRecord | None = None,
    row_level: int = 0,
    effective_spellcasting_profile: dict[str, Any] | None = None,
) -> str:
    progression = (
        _effective_spellcasting_profile_for_row(
            class_name,
            selected_class=selected_class,
            selected_subclass=selected_subclass,
            row_level=row_level,
        )
        if effective_spellcasting_profile is None
        else dict(effective_spellcasting_profile)
    )
    return str(progression.get("spell_list_class_name") or class_name or "").strip()


def _spell_progression_value(
    class_name: str,
    key: str,
    target_level: int,
    *,
    selected_class: SystemsEntryRecord | None = None,
    selected_subclass: SystemsEntryRecord | None = None,
) -> int:
    progression = _effective_spellcasting_profile_for_row(
        class_name,
        selected_class=selected_class,
        selected_subclass=selected_subclass,
        row_level=target_level,
    )
    values = list(progression.get(key) or [])
    if 1 <= target_level <= len(values):
        return max(int(values[target_level - 1] or 0), 0)
    return 0


def _spell_slot_progression_for_class_level(
    class_name: str,
    target_level: int,
    *,
    selected_class: SystemsEntryRecord | None = None,
    selected_subclass: SystemsEntryRecord | None = None,
    effective_spellcasting_profile: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    progression = (
        _effective_spellcasting_profile_for_row(
            class_name,
            selected_class=selected_class,
            selected_subclass=selected_subclass,
            row_level=target_level,
        )
        if effective_spellcasting_profile is None
        else dict(effective_spellcasting_profile)
    )
    slot_rows = list(progression.get("slot_progression") or [])
    if 1 <= target_level <= len(slot_rows):
        return [dict(slot) for slot in list(slot_rows[target_level - 1] or [])]
    return []


def _prepared_spell_count_for_level(
    class_name: str,
    ability_scores: dict[str, int],
    target_level: int,
    *,
    selected_class: SystemsEntryRecord | None = None,
    selected_subclass: SystemsEntryRecord | None = None,
) -> int:
    progression = _effective_spellcasting_profile_for_row(
        class_name,
        selected_class=selected_class,
        selected_subclass=selected_subclass,
        row_level=target_level,
    )
    prepared_progression = list(progression.get("prepared_spells_progression") or [])
    if 1 <= target_level <= len(prepared_progression):
        return max(int(prepared_progression[target_level - 1] or 0), 0)
    formula = str(progression.get("prepared_spells") or "").strip()
    if formula:
        return _evaluate_prepared_spell_formula(formula, ability_scores, target_level)
    return 0


def _evaluate_prepared_spell_formula(
    formula: str,
    ability_scores: dict[str, int],
    target_level: int,
) -> int:
    clean_formula = str(formula or "").strip()
    match = re.fullmatch(r"<\$level\$>(?:\s*/\s*(\d+))?\s*\+\s*<\$([a-z]+)_mod\$>", clean_formula)
    if match is None:
        match = re.fullmatch(r"level(?:\s*/\s*(\d+))?\s*\+\s*([a-z]+)", clean_formula, flags=re.IGNORECASE)
    if match is None:
        return 0
    divisor_text, ability_key = match.groups()
    clean_ability_key = _prepared_spell_formula_ability_key(ability_key)
    if clean_ability_key not in ABILITY_KEYS:
        return 0
    level_value = int(target_level or 0)
    if divisor_text:
        divisor = max(int(divisor_text or 1), 1)
        level_value //= divisor
    modifier = _ability_modifier(ability_scores.get(clean_ability_key, DEFAULT_ABILITY_SCORE))
    return max(level_value + modifier, 1)


def _prepared_spell_formula_ability_key(raw_ability_key: str) -> str:
    clean_key = normalize_lookup(str(raw_ability_key or "").strip())
    if clean_key in ABILITY_KEYS:
        return clean_key
    return next(
        (
            ability_key
            for ability_key, label in ABILITY_LABELS.items()
            if clean_key == normalize_lookup(label)
        ),
        "",
    )


@lru_cache(maxsize=1)
def _load_phb_level_one_spell_lists() -> dict[str, dict[str, list[str]]]:
    reference_path = Path(__file__).resolve().parent / "data" / "phb_level_one_spell_lists.json"
    if not reference_path.exists():
        return {}
    payload = json.loads(reference_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        return {}
    normalized: dict[str, dict[str, list[str]]] = {}
    for class_name, levels in payload.items():
        if not isinstance(levels, dict):
            continue
        normalized[str(class_name)] = {
            str(level_key): [str(item).strip() for item in list(level_values or []) if str(item).strip()]
            for level_key, level_values in levels.items()
        }
    for class_name, levels in EXTRA_PHB_LEVEL_ONE_SPELL_LISTS.items():
        class_payload = normalized.setdefault(str(class_name), {})
        for level_key, titles in levels.items():
            existing_titles = list(class_payload.get(str(level_key)) or [])
            merged_titles = existing_titles + [title for title in titles if title not in existing_titles]
            class_payload[str(level_key)] = merged_titles
    return normalized
