from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
import json
from pathlib import Path
import re
from typing import Any

from .db import get_db
from .repository import normalize_lookup
from .system_policy import DND_5E_SYSTEM_CODE, systems_library_matches_ruleset
from .systems_models import SystemsEntryRecord
from .systems_store import SystemsStore


@dataclass(slots=True)
class SystemsMetadataRepairChange:
    entry_key: str
    slug: str
    title: str
    source_id: str
    fields: list[str] = field(default_factory=list)
    values: dict[str, dict[str, Any]] = field(default_factory=dict)


@dataclass(slots=True)
class SystemsMetadataRepairResult:
    scanned_count: int = 0
    repairable_count: int = 0
    repaired_count: int = 0
    changes: list[SystemsMetadataRepairChange] = field(default_factory=list)
    skipped_unreadable_entries: list[str] = field(default_factory=list)


_SPELL_BONUS_CLASSES = {
    name.casefold(): name for name in (
        "Artificer", "Barbarian", "Bard", "Cleric", "Druid", "Fighter", "Monk",
        "Paladin", "Ranger", "Rogue", "Sorcerer", "Warlock", "Wizard",
    )
}
_PAIRED_SPELL_BONUS = re.compile(
    r"(?:You can use (?:the|this) (?P<focus_item>[a-z]{1,40}) as a spellcasting focus "
    r"for your spells while wearing or holding it, and you gain|"
    r"While wearing or holding (?:the|this) (?P<held_item>[a-z]{1,40}), you gain) "
    r"a \+(?P<bonus>[1-9][0-9]?) bonus to spell attack rolls and to the saving throw DCs "
    r"of your (?P<class_name>[a-z]+) spells\.", re.IGNORECASE,
)
_RESOURCE_REFERENCE = re.compile(
    r"In addition, when you roll any Hit Dice to recover hit points while you are carrying "
    r"(?:the|this) (?P<item>[a-z]{1,40}), you can regain [1-9][0-9]? [a-z]{1,40} points\. "
    r"This property of (?:the|this) (?P=item) can't be used again until the next dawn\.",
    re.IGNORECASE,
)


def _native_item_requires_attunement(value: Any) -> bool:
    # Keep the native reqAttune value contract shared with equipment semantics;
    # this Systems layer must not import character derivation to interpret it.
    if value in (None, "", False, [], {}):
        return False
    if isinstance(value, str) and value.strip().casefold() in {
        "", "false", "none", "no", "not required",
    }:
        return False
    return True


def _literal_item_spell_bonus(entries: Any) -> tuple[int, str, bool] | None:
    """Account for the complete supported flat source form, or infer nothing.

    This is a finite grammar, not a prose-condition classifier. A standalone
    bonus paragraph, or that paragraph preceded by the complete supported blood
    attunement procedure, may have one separate recovery paragraph. All other
    sentences, paragraphs and structures withhold extraction regardless of words.
    The recovery paragraph remains reference-only; it grants no resource rules.
    """
    if (type(entries) is not list or not 1 <= len(entries) <= 2
            or any(type(value) is not str or not value or len(value) > 8192 for value in entries)):
        return None
    matched = None
    attunement_context = False
    references: list[str] = []
    for paragraph in entries:
        sentences = re.split(r"(?<=[.!?])\s+", paragraph.strip())
        match = _PAIRED_SPELL_BONUS.fullmatch(sentences[-1])
        if match is not None:
            if matched is not None:
                return None
            item = (match["focus_item"] or match["held_item"]).casefold()
            setup = [
                f"to attune to this {item}, you must place a few drops of your blood into it.",
                f"the {item} can't be opened while your attunement to it lasts.",
                f"if your attunement to the {item} ends, the contained blood turns to ash.",
            ]
            if sentences[:-1] and [sentence.casefold() for sentence in sentences[:-1]] != setup:
                return None
            attunement_context = bool(sentences[:-1])
            matched = match
        else:
            references.append(" ".join(sentences))
    if matched is None:
        return None
    item = (matched["focus_item"] or matched["held_item"]).casefold()
    for paragraph in references:
        reference = _RESOURCE_REFERENCE.fullmatch(paragraph)
        if reference is None or reference["item"].casefold() != item:
            return None
    class_name = _SPELL_BONUS_CLASSES.get(matched["class_name"].casefold())
    return (int(matched["bonus"]), class_name, attunement_context) if class_name is not None else None


def add_dnd5e_item_spellcasting_metadata(
    metadata: dict[str, Any], *, entries: Any,
    native_fields: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Pure additive metadata repair; existing typed choices require review.

    Native bonuses corroborate a literal clause, never supply its target scope.
    An absent raw field is allowed; null, bool, expressions and disagreement are
    unsupported. No item title, rarity, attunement eligibility or character ID
    participates in spell value/scope extraction.
    """
    result = dict(metadata)
    fields: list[str] = []
    if ("requires_attunement" not in result
            and _native_item_requires_attunement(result.get("attunement"))):
        result["requires_attunement"] = True
        fields.append("requires_attunement")
    source = native_fields if native_fields is not None else metadata
    if ("spellcasting_modifiers" in result or "spellcasting_modifiers" in source
            or "native_spellcasting_modifiers" in result or "native_spellcasting_modifiers" in source):
        return result, fields
    literal = _literal_item_spell_bonus(entries)
    if literal is None:
        return result, fields
    bonus, class_name, attunement_context = literal
    native_attunement = result.get("attunement")
    if attunement_context and (
        type(native_attunement) not in (bool, str)
        or not _native_item_requires_attunement(native_attunement)
    ):
        # The procedure cannot invent an absent native requirement or contradict
        # explicit nonattunement; a normalized flag alone is not that source fact.
        return result, fields
    for key in ("bonusSpellAttack", "bonusSpellSaveDc"):
        if key not in source:
            continue
        value = source[key]
        if type(value) is str and len(value) <= 8 and re.fullmatch(r"\+?[1-9][0-9]?", value):
            value = int(value)
        if type(value) is not int or value != bonus:
            return result, fields
    result["spellcasting_modifiers"] = [{
        "effect_id": f"spellcasting-bonus:{class_name.casefold()}",
        "spell_attack_bonus": bonus,
        "spell_save_dc": bonus,
        "class_selector": {"class_name": class_name},
    }]
    fields.append("spellcasting_modifiers")
    return result, fields


def repair_dnd5e_item_metadata(
    store: SystemsStore,
    *,
    dry_run: bool = False,
    source_ids: list[str] | None = None,
) -> SystemsMetadataRepairResult:
    """Backfill stale shared item metadata without changing character derivation rules."""

    result = SystemsMetadataRepairResult()
    connection = get_db()
    if connection.in_transaction:
        raise ValueError("DND-5E item metadata backfill requires its own transaction.")
    normalized_source_ids = [
        str(source_id or "").strip().upper()
        for source_id in list(source_ids or [])
        if str(source_id or "").strip()
    ] or None

    connection.execute("BEGIN" if dry_run else "BEGIN IMMEDIATE")
    try:
        library = store.get_library(DND_5E_SYSTEM_CODE)
        if library is not None:
            if library.status != "active" or not systems_library_matches_ruleset(DND_5E_SYSTEM_CODE, library.system_code):
                raise ValueError("DND-5E metadata repair requires an active DND-5E library.")
            _backfill_dnd5e_items(store, result, connection, dry_run, normalized_source_ids)
        if dry_run:
            connection.rollback()
        else:
            connection.commit()
    except BaseException:
        connection.rollback()
        raise
    return result


def _backfill_dnd5e_items(store, result, connection, dry_run, source_ids):
    offset = 0
    while entries := store.list_item_metadata_backfill_rows(
        source_ids, limit=500, offset=offset, connection=connection,
    ):
        for entry_key, entry, preimage in entries:
            result.scanned_count += 1
            if entry is None:
                result.skipped_unreadable_entries.append(entry_key)
                continue
            metadata, fields = repair_dnd5e_item_metadata_payload(entry)
            if not fields:
                continue
            result.repairable_count += 1
            result.changes.append(SystemsMetadataRepairChange(
                entry_key=entry.entry_key, slug=entry.slug, title=entry.title,
                source_id=entry.source_id, fields=fields,
                values={key: {**({"before": entry.metadata[key]} if key in entry.metadata else {}),
                              "after": metadata[key]} for key in fields},
            ))
            if not dry_run:
                store.write_item_metadata_backfill(entry, metadata, preimage=preimage, connection=connection)
                result.repaired_count += 1
        offset += len(entries)


def repair_dnd5e_item_metadata_payload(entry: SystemsEntryRecord) -> tuple[dict[str, Any], list[str]]:
    body = entry.body if isinstance(entry.body, dict) else {}
    metadata, fields = add_dnd5e_item_spellcasting_metadata(
        dict(entry.metadata or {}), entries=body.get("entries"),
    )
    profile = _qualified_phb_item_profile(entry)
    if not profile:
        return metadata, fields
    # Retain the whole observed profile when its existing mechanics disagree
    # with the reference. Filling related fields could otherwise mix two rules.
    if any(not _missing_profile_value(metadata, key)
           and json.dumps(metadata[key], sort_keys=True) != json.dumps(value, sort_keys=True)
           for key, value in profile.items()):
        return metadata, fields
    for key, value in profile.items():
        if _missing_profile_value(metadata, key):
            metadata[key] = value
            fields.append(key)
    return metadata, fields


def _missing_profile_value(metadata: dict[str, Any], key: str) -> bool:
    if key not in metadata:
        return True
    # Imported scalar fields can use null or an empty string as a placeholder.
    # Lists and booleans encode existing observations, including empty/false.
    return key not in {"properties", "armor", "stealth_disadvantage"} and metadata[key] in (None, "")


def _qualified_phb_item_profile(entry: SystemsEntryRecord) -> dict[str, Any] | None:
    base_item = entry.metadata.get("base_item")
    if base_item not in (None, ""):
        if type(base_item) is not str:
            return None
        parts = base_item.split("|")
        if len(parts) != 2 or parts[1].strip().upper() != "PHB":
            return None
        name = parts[0]
    elif entry.source_id == "PHB":
        name = entry.title
        identity = normalize_lookup(name)
        if (entry.entry_key != f"dnd-5e|item|phb|{identity}"
                or entry.slug != f"phb-item-{identity}"
                or entry.source_path not in {"data/items-base.json", "data/items.json"}):
            return None
    else:
        return None

    key = normalize_lookup(name)
    armor = _load_phb_armor_profiles().get(key)
    if armor:
        result = {
            "type": armor["type"], "ac": armor["base_ac"], "armor": True,
            "stealth_disadvantage": bool(armor.get("stealth_disadvantage")),
        }
        if armor.get("minimum_strength") is not None:
            result["strength"] = int(armor["minimum_strength"])
        return result

    weapon = _load_phb_weapon_profiles().get(key)
    if not weapon:
        return None
    candidates = {
        "type": weapon.get("type"),
        "weapon_category": weapon.get("weapon_category"),
        "dmg1": weapon.get("damage"),
        "damage": _format_weapon_profile_damage(weapon.get("damage"), weapon.get("damage_type")),
        "versatile_damage": weapon.get("versatile_damage"),
        "damage_type": weapon.get("damage_type"),
        "range": weapon.get("range"),
        "properties": list(weapon.get("properties") or ()),
    }
    return {key: value for key, value in candidates.items() if value not in (None, "", [])}


def _format_weapon_profile_damage(raw_dmg: str, raw_damage_type: str) -> str:
    damage_type = str(raw_damage_type or "").strip()
    if not damage_type:
        return str(raw_dmg or "").strip()
    damage_type_key = damage_type.upper()
    damage_type_text = {
        "B": "bludgeoning",
        "P": "piercing",
        "S": "slashing",
    }.get(damage_type_key, str(damage_type).lower())
    parts = [str(raw_dmg or "").strip(), damage_type_text]
    return " ".join(part for part in parts if part).strip()


@lru_cache(maxsize=1)
def _load_phb_armor_profiles() -> dict[str, dict[str, Any]]:
    reference_path = Path(__file__).resolve().parent / "data" / "phb_armor_profiles.json"
    if not reference_path.exists():
        return {}
    payload = json.loads(reference_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        return {}
    return {
        normalize_lookup(str(title)): {"title": str(title).strip(), **dict(profile or {})}
        for title, profile in payload.items()
        if isinstance(profile, dict)
    }


@lru_cache(maxsize=1)
def _load_phb_weapon_profiles() -> dict[str, dict[str, Any]]:
    reference_path = Path(__file__).resolve().parent / "data" / "phb_weapon_profiles.json"
    if not reference_path.exists():
        return {}
    payload = json.loads(reference_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        return {}
    return {
        normalize_lookup(str(title)): {"title": str(title).strip(), **dict(profile or {})}
        for title, profile in payload.items()
        if isinstance(profile, dict)
    }
