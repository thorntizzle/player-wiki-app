"""Shared native profile and durable progression history operations."""

from __future__ import annotations

from typing import Any

from .auth_store import isoformat, utcnow
from .character_builder_derivation import _definition_base_stats_without_adjustments
from .character_builder_foundation import _resolve_native_character_level
from .character_models import CharacterDefinition
from .character_profile import ensure_profile_class_rows, profile_class_level_text, profile_primary_subclass_name, sync_profile_class_summary


def _character_source_type(definition: CharacterDefinition) -> str:
    return str((definition.source or {}).get("source_type") or "").strip()


def _native_character_subclass_name(definition: CharacterDefinition) -> str:
    return profile_primary_subclass_name(definition.profile)


def _native_progression_payload(source_payload: dict[str, Any] | None) -> dict[str, Any]:
    source = dict(source_payload or {})
    payload = dict(source.get("native_progression") or {})
    hp_baseline = dict(payload.get("hp_baseline") or {})
    try:
        baseline_level = int(hp_baseline.get("level") or 0)
        baseline_max_hp = int(hp_baseline.get("max_hp") or 0)
    except (TypeError, ValueError):
        baseline_level = 0
        baseline_max_hp = 0
    if baseline_level > 0 and baseline_max_hp > 0:
        payload["hp_baseline"] = {
            "level": baseline_level,
            "max_hp": baseline_max_hp,
        }
    else:
        payload.pop("hp_baseline", None)
    history = [dict(entry) for entry in list(payload.get("history") or []) if isinstance(entry, dict)]
    if history:
        payload["history"] = history
    return payload


def _native_progression_hp_baseline(source_payload: dict[str, Any] | None) -> dict[str, int] | None:
    payload = _native_progression_payload(source_payload)
    hp_baseline = dict(payload.get("hp_baseline") or {})
    try:
        level = int(hp_baseline.get("level") or 0)
        max_hp = int(hp_baseline.get("max_hp") or 0)
    except (TypeError, ValueError):
        return None
    if level <= 0 or max_hp <= 0:
        return None
    return {"level": level, "max_hp": max_hp}


def _ensure_native_progression_hp_baseline(
    source_payload: dict[str, Any] | None,
    *,
    level: int,
    max_hp: int,
    baseline_repaired: bool = False,
) -> dict[str, Any]:
    source = dict(source_payload or {})
    from .character_hp_recipe import recipe_for_source
    if recipe_for_source(source) is not None:
        return source
    if _native_progression_hp_baseline(source) is not None:
        if baseline_repaired:
            native_progression = _native_progression_payload(source)
            native_progression["baseline_repaired_at"] = isoformat(utcnow())
            source["native_progression"] = native_progression
        return source
    clean_level = max(int(level or 0), 0)
    clean_max_hp = max(int(max_hp or 0), 0)
    if clean_level <= 0 or clean_max_hp <= 0:
        return source
    native_progression = _native_progression_payload(source)
    native_progression["hp_baseline"] = {"level": clean_level, "max_hp": clean_max_hp}
    if baseline_repaired:
        native_progression["baseline_repaired_at"] = isoformat(utcnow())
    source["native_progression"] = native_progression
    return source


def _seed_source_hp_baseline_from_definition(
    source_payload: dict[str, Any] | None,
    definition: CharacterDefinition,
    *,
    baseline_repaired: bool = False,
) -> dict[str, Any]:
    current_level = _resolve_native_character_level(definition)
    base_stats = _definition_base_stats_without_adjustments(definition)
    try:
        max_hp = int(base_stats.get("max_hp") or 0)
    except (TypeError, ValueError):
        max_hp = 0
    return _ensure_native_progression_hp_baseline(
        source_payload,
        level=current_level,
        max_hp=max_hp,
        baseline_repaired=baseline_repaired,
    )


def _with_native_progression_event(
    source_payload: dict[str, Any] | None,
    *,
    kind: str,
    target_level: int,
    previous_level: int | None = None,
    baseline_repaired: bool = False,
    hp_gain: int | None = None,
    max_hp_delta: int | None = None,
    action: str | None = None,
    class_row_id: str | None = None,
    class_ref: dict[str, Any] | None = None,
    subclass_ref: dict[str, Any] | None = None,
    row_from_level: int | None = None,
    row_to_level: int | None = None,
) -> dict[str, Any]:
    source = dict(source_payload or {})
    native_progression = _native_progression_payload(source)
    if baseline_repaired:
        native_progression["baseline_repaired_at"] = isoformat(utcnow())
    history = [dict(entry) for entry in list(native_progression.get("history") or []) if isinstance(entry, dict)]
    event: dict[str, Any] = {
        "kind": str(kind or "").strip() or "managed",
        "at": isoformat(utcnow()),
        "target_level": int(target_level or 0),
    }
    if previous_level is not None:
        event["from_level"] = int(previous_level)
        event["to_level"] = int(target_level or 0)
    if hp_gain is not None:
        event["hp_gain"] = int(hp_gain)
    if max_hp_delta is not None:
        event["max_hp_delta"] = int(max_hp_delta)
    if str(action or "").strip():
        event["action"] = str(action or "").strip()
    if str(class_row_id or "").strip():
        event["class_row_id"] = str(class_row_id or "").strip()
    if isinstance(class_ref, dict) and class_ref:
        event["class_ref"] = dict(class_ref)
    if isinstance(subclass_ref, dict) and subclass_ref:
        event["subclass_ref"] = dict(subclass_ref)
    if row_from_level is not None:
        event["row_from_level"] = int(row_from_level)
    if row_to_level is not None:
        event["row_to_level"] = int(row_to_level)
    history.append(event)
    native_progression["history"] = history
    source["native_progression"] = native_progression
    return source


def _class_row_level_text(class_payload: dict[str, Any]) -> str:
    payload = dict(class_payload or {})
    class_name = str(
        payload.get("class_name")
        or dict(payload.get("systems_ref") or {}).get("title")
        or ""
    ).strip()
    level = int(payload.get("level") or 0)
    if class_name and level > 0:
        return f"{class_name} {level}"
    if class_name:
        return class_name
    if level > 0:
        return f"Level {level}"
    return "Class Row"


def _sync_profile_with_class_rows(profile: dict[str, Any], class_rows: list[dict[str, Any]]) -> dict[str, Any]:
    updated_profile = dict(profile or {})
    updated_profile["classes"] = ensure_profile_class_rows({"classes": class_rows})
    first_row = dict(updated_profile["classes"][0] or {}) if updated_profile["classes"] else {}
    updated_profile["class_ref"] = dict(first_row.get("systems_ref") or {}) or None
    updated_profile["subclass_ref"] = dict(first_row.get("subclass_ref") or {}) or None
    return sync_profile_class_summary(updated_profile)
