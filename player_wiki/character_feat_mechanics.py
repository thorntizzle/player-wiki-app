"""Qualified numeric effects for Systems feats and retained core publications."""
from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy

from .systems_models import SystemsEntryRecord


FEAT_STAT_EFFECTS = "feat_stat_effects"
_FIELD_LIMITS = {"max_hp_per_level": (0, 20), "initiative_bonus": (-20, 20), "speed_bonus": (0, 100)}
_PASSIVES = {"perception", "insight", "investigation"}
_CORE_EFFECTS = {
    ("PHB", "tough"): {"max_hp_per_level": 2},
    ("XPHB", "tough"): {"max_hp_per_level": 2},
    ("PHB", "alert"): {"initiative_bonus": 5},
    ("PHB", "mobile"): {"speed_bonus": 10},
    ("PHB", "observant"): {"passive_bonuses": {"perception": 5, "investigation": 5}},
}


def feat_stat_effects(entry: object) -> dict:
    """Read bounded, typed mechanics from an already admitted Systems entry."""
    if (not isinstance(entry, SystemsEntryRecord) or entry.entry_type != "feat"
            or entry.library_slug.casefold() != "dnd-5e" or entry.metadata.get("page_ref")):
        return {}
    if FEAT_STAT_EFFECTS in entry.metadata:
        return deepcopy(valid_feat_stat_effects(entry.metadata[FEAT_STAT_EFFECTS]))
    for (source, leaf), effects in _CORE_EFFECTS.items():
        if (entry.source_id, entry.entry_key, entry.slug) == (
            source, f"dnd-5e|feat|{source.lower()}|{leaf}", f"{source.lower()}-feat-{leaf}",
        ):
            return deepcopy(effects)
    return {}


def valid_feat_stat_effects(effects: object) -> dict:
    if not isinstance(effects, dict) or effects.keys() - (_FIELD_LIMITS.keys() | {"passive_bonuses"}):
        return {}
    for key, (minimum, maximum) in _FIELD_LIMITS.items():
        if key in effects and (type(effects[key]) is not int or not minimum <= effects[key] <= maximum):
            return {}
    passive = effects.get("passive_bonuses", {})
    if not isinstance(passive, dict) or passive.keys() - _PASSIVES or any(
        type(amount) is not int or not -20 <= amount <= 20 for amount in passive.values()
    ):
        return {}
    return effects


def matches_feat_source(feature: dict, entry: SystemsEntryRecord) -> bool:
    ref = feature.get("systems_ref")
    return (not feature.get("page_ref") and isinstance(ref, dict)
            and all(ref.get(key) == getattr(entry, key) for key in ("entry_key", "source_id", "slug", "entry_type"))
            and ref.get("library_slug", entry.library_slug) == entry.library_slug)


def feat_effect_keys(value: object) -> list[str]:
    if not value:
        return []
    effects = valid_feat_stat_effects(value)
    keys = [
        f"{field.replace('_', '-')}:{effects[field]}"
        for field in ("initiative_bonus", "speed_bonus") if effects.get(field)
    ]
    keys.extend(f"passive-bonus:{skill}:{amount}"
                for skill, amount in effects.get("passive_bonuses", {}).items() if amount)
    return keys


def selected_feat_hp_bonus(selections: list[dict], level: int) -> int:
    return max(level, 0) * sum(feat_stat_effects(selection.get("entry")).get("max_hp_per_level", 0)
                               for selection in selections)


def level_up_feat_hp_bonus(definition, authority, selections: list[dict], target_level: int) -> int:
    bonus = selected_feat_hp_bonus(selections, target_level)
    if authority is None:
        return bonus
    for feature in definition.features:
        if not isinstance(feature, dict) or not isinstance(feature.get("id"), str):
            continue
        ref = feature.get("systems_ref")
        if isinstance(ref, dict) and ref.get("entry_type") == "feat":
            approved = authority.approved_payload("feature", feature["id"]).get(FEAT_STAT_EFFECTS, {})
            bonus += approved.get("max_hp_per_level", 0)
    return bonus


def continuing_feat_hp_matches(recipe: dict, approved_effects: Callable[[str], dict]) -> bool:
    effects = recipe.get("continuing_effects")
    return isinstance(effects, list) and all(
        isinstance(row, dict) and isinstance(row.get("owner_id"), str)
        and type(row.get("per_level")) is int
        and approved_effects(row["owner_id"]).get("max_hp_per_level") == row["per_level"]
        for row in effects
    )
