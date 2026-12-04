"""Source-owned spell storage, with latest actor-bound audit custody.

Absence is unknown. An empty ledger is an explicit observation, never a read
default. Spell snapshots retain original caster values after later changes.
"""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
import json
from math import isfinite
import re

from .character_item_casting import STORAGE_KEY, bounded_action_argument, context, integer, text
from .character_item_capabilities import (
    item_action_receipt_identity,
    item_checkpoint_matches,
)
from .character_item_receipts import SPELL_EVENT as EVENT, checkpoint_rows
from .character_spell_slots import slot_value_digest

STORAGE_ACTIONS = frozenset({"initialize", "store", "observe_external", "release"})
CAST_ACTION_FIELDS = frozenset({"kind", "item_id", "mode_id", "confirm_trigger", "slot_level", "slot_lane_id"})
SHA256 = re.compile(r"[0-9a-f]{64}")


def _unique_receipt_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Item spell receipt has duplicate fields.")
        result[key] = value
    return result


def _reject_receipt_constant(value):
    raise ValueError(f"Unsupported number in item spell receipt: {value}")


def _finite_receipt_float(value):
    result = float(value)
    if not isfinite(result):
        _reject_receipt_constant(value)
    return result


def _ordinary_cast_receipt(data, action):
    """Recognize the exact cast form, including the old incidental ledger pair."""
    return (
        set(action) == CAST_ACTION_FIELDS
        and text(action["mode_id"]) and action["mode_id"] == data.get("mode_id")
        and type(action["confirm_trigger"]) is bool
        and (action["slot_level"] is None or bounded_action_argument(action["slot_level"]))
        and bounded_action_argument(action["slot_lane_id"])
        and all(type(data.get(key)) is str and SHA256.fullmatch(data[key])
                for key in ("source_basis_digest", "prior_state_digest", "state_digest"))
        and (("ledger" not in data and "ledger_digest" not in data)
             or ("ledger" in data and data.get("ledger_digest") == slot_value_digest(data["ledger"])))
    )


def _decode_receipt(row):
    raw = row["metadata_json"]
    if type(raw) is not str or len(raw.encode("utf-8")) > 65_536:
        raise ValueError("Unsupported item spell receipt.")
    data = json.loads(raw, object_pairs_hook=_unique_receipt_fields,
                      parse_constant=_reject_receipt_constant, parse_float=_finite_receipt_float)
    item_id = item_action_receipt_identity(data, source="item_spell_action_v1", valid_identity=text)
    if item_id is None:
        raise ValueError("Unknown item spell receipt identity.")
    kind = data.get("kind")
    action = data.get("action")
    actor = row["actor_user_id"]
    bound = (type(kind) is str and type(action) is dict
             and action.get("kind") == kind and action.get("item_id") == item_id
             and type(data.get("state_revision")) is int and data["state_revision"] > 0
             and type(data.get("prior_state_revision")) is int
             and data["prior_state_revision"] == data["state_revision"] - 1)
    # A redacted ordinary cast still carries no storage custody.
    ordinary = (bound and kind == "cast" and (type(actor) is int and actor > 0 or actor is None)
                and _ordinary_cast_receipt(data, action))
    return item_id, data, bound, ordinary


def _receipt_checkpoint(row, data, bound):
    actor = row["actor_user_id"]
    if (not bound or type(actor) is not int or actor < 1 or data.get("kind") not in STORAGE_ACTIONS
            or data.get("ledger_digest") != slot_value_digest(data.get("ledger"))):
        return None
    return {"audit_id": row["id"], "actor_user_id": actor, "state_revision": data["state_revision"],
            "basis": data.get("source_basis_digest"), "ledger_digest": data["ledger_digest"]}


def classify_receipt(row):
    item_id, data, bound, ordinary = _decode_receipt(row)
    if ordinary:
        return "cast", None
    # A decoding or digest error must keep the historical whole-scope path.
    # Invalid attempts with a recognized owner still mask its older witnesses.
    _receipt_checkpoint(row, data, bound)
    return "witness", item_id


def load_checkpoints(definition, physical_ids=None):
    from .db import get_db

    found = {}
    for row in checkpoint_rows(get_db(), definition, EVENT, physical_ids):
        try:
            item_id, data, bound, ordinary = _decode_receipt(row)
            if not ordinary and item_id not in found:
                found[item_id] = _receipt_checkpoint(row, data, bound)
        except (TypeError, ValueError, AttributeError, RecursionError):
            return {}
    return found if physical_ids is None else {key: found[key] for key in physical_ids if key in found}


def _valid_metrics(metrics):
    return (type(metrics) is dict and set(metrics) == {"ability", "ability_modifier", "save_dc", "attack_bonus"}
            and metrics["ability"] in ("str", "dex", "con", "int", "wis", "cha")
            and type(metrics["ability_modifier"]) is int and -10 <= metrics["ability_modifier"] <= 30
            and type(metrics["save_dc"]) is int and 0 <= metrics["save_dc"] <= 99
            and type(metrics["attack_bonus"]) is int and -30 <= metrics["attack_bonus"] <= 99)


def _valid_ledger_shape(ledger, entry):
    rule = entry["capability"]["storage"]
    if (type(ledger) is not dict or set(ledger) != {"schema_version", "catalog_id", "source_basis_digest", "spells"}
            or type(ledger.get("schema_version")) is not int or ledger["schema_version"] != 1
            or ledger.get("catalog_id") != entry["catalog_id"]
            or ledger.get("source_basis_digest") != entry["source_basis_digest"]
            or type(ledger.get("spells")) is not list or len(ledger["spells"]) > rule["capacity"]):
        return False
    ids, total = set(), 0
    for spell in ledger["spells"]:
        if (type(spell) is not dict or set(spell) != {"id", "spell_ref", "slot_level", "caster", "metrics", "provenance"}
                or not text(spell.get("id")) or spell["id"] in ids or type(spell.get("slot_level")) is not int
                or not rule["minimum_level"] <= spell["slot_level"] <= rule["maximum_level"]
                or not _valid_metrics(spell.get("metrics")) or not text(spell.get("caster"), 120)
                or type(spell.get("provenance")) is not dict
                or spell["provenance"].get("kind") not in ("qualified_character_cast", "manager_observed_external_cast")):
            return False
        ref = spell.get("spell_ref")
        if (type(ref) is not dict or type(ref.get("entry_key")) is not str or type(ref.get("level")) is not int
                or not 1 <= ref["level"] <= spell["slot_level"]):
            return False
        total += spell["slot_level"]
        ids.add(spell["id"])
    return total <= rule["capacity"]


def _matches_current_spells(ledger, spells):
    return all(spell["spell_ref"] == spells.get(spell["spell_ref"]["entry_key"])
               for spell in ledger["spells"])


_REPAIR_CUSTODY = "Stored spell custody or current source needs repair; observations are preserved."


def witnessed_ledger(state, authority, entry, checkpoints):
    """Check stored shape and custody before using the ledger to select sources."""
    storage = state.get(STORAGE_KEY)
    if storage is None and STORAGE_KEY not in state:
        return None, "Stored spells are not recorded."
    if type(storage) is not dict or len(storage) > 100:
        return None, "Spell storage needs manager repair."
    ledger = storage.get(entry["physical_id"])
    if entry["physical_id"] not in storage:
        return None, "Stored spells are not recorded."
    checkpoint = checkpoints.get(entry["physical_id"])
    if (not _valid_ledger_shape(ledger, entry)
            or not item_checkpoint_matches(checkpoint, authority, entry, ledger, slot_value_digest)):
        return None, _REPAIR_CUSTODY
    return ledger, ""


def qualified_ledger(state, definition, authority, entry):
    facts = context(authority)
    ledger, reason = witnessed_ledger(state, authority, entry, facts.get("storage_checkpoints", {}))
    if ledger is not None and not _matches_current_spells(ledger, facts.get("spells", {})):
        return None, _REPAIR_CUSTODY
    return ledger, reason


def _storage_slot_options(slot_pools, minimum, maximum):
    from .character_spell_slots import spell_slot_options_from_contributions

    return [option for option in spell_slot_options_from_contributions(slot_pools)
            if minimum <= option["level"] <= maximum and type(option.get("available")) is int
            and option["available"] > 0]


def compatible_storage_choices(choices, slot_pools, options, *, minimum, maximum):
    """Pair each exact spell/caster choice with spendable slots in its level budget."""
    counts = Counter(pool["id"] for pool in slot_pools)
    by_id = {pool["id"]: pool for pool in slot_pools if counts[pool["id"]] == 1}
    available = [(option, by_id[option["slot_lane_id"]]) for option in options
                 if minimum <= option["level"] <= maximum and option["slot_lane_id"] in by_id]
    result = []
    for choice in choices:
        level = choice["spell_ref"]["level"]
        if not minimum <= level <= maximum:
            continue
        slots = [
            option for option, pool in available
            if option["level"] >= level
            and (pool["source_kind"] != "class" or choice["class_row_id"] in pool["row_ids"])
        ]
        if slots:
            result.append({"id": choice["id"], "label": choice["label"], "slot_options": slots})
    return result


def present_store_choices(storage, slot_pools, *, minimum, maximum):
    if not storage["known"]:
        return []
    remaining = storage["capacity"] - storage["occupied"]
    return compatible_storage_choices(storage["choices"], slot_pools, storage["slot_options"],
                                      minimum=minimum, maximum=min(maximum, remaining))


def present_storage(state, definition, authority, entry, *, external_choices=None, include_store_choices=True):
    from .character_item_capabilities import active_clause
    rule = entry["capability"].get("storage")
    if rule is None:
        return None
    ledger, reason = qualified_ledger(state, definition, authority, entry)
    active = active_clause(entry, rule["activation"])
    facts = context(authority)
    choices = [deepcopy(choice) for choice in facts.get("choices", [])
               if rule["minimum_level"] <= choice["spell_ref"]["level"] <= rule["maximum_level"]]
    from .character_spell_slots import spell_slot_contributions
    slot_pools = spell_slot_contributions(definition.spellcasting, state, authority)
    minimum, maximum = rule["minimum_level"], rule["maximum_level"]
    options = _storage_slot_options(slot_pools, minimum, maximum)
    raw = state.get(STORAGE_KEY)
    can_initialize = (STORAGE_KEY not in state or type(raw) is dict and entry["physical_id"] not in raw)
    result = {"known": ledger is not None, "reason": reason, "active": active, "can_initialize": can_initialize,
        "capacity": rule["capacity"], "occupied": sum(s["slot_level"] for s in ledger["spells"]) if ledger is not None else None,
        "spells": deepcopy(ledger["spells"]) if ledger is not None else [], "choices": choices, "slot_options": options,
        "external_spell_options": [deepcopy(ref) for ref in (external_choices or ())
            if minimum <= ref["level"] <= maximum]}
    if include_store_choices:
        result["store_choices"] = present_store_choices(result, slot_pools, minimum=minimum, maximum=maximum)
    return result


def apply_storage(state, definition, authority, entry, params):
    from .character_item_capabilities import active_clause
    rule = entry["capability"].get("storage")
    if rule is None:
        raise ValueError("This item has no current spell-storage capability.")
    result = deepcopy(state)
    kind = params.get("kind")
    if kind == "initialize":
        if params.get("manager_confirmed") is not True:
            raise ValueError("A manager must explicitly confirm an empty storage baseline.")
        storage = result.get(STORAGE_KEY)
        if (STORAGE_KEY in result and type(storage) is not dict) or type(storage) is dict and entry["physical_id"] in storage:
            raise ValueError("Existing storage observations need a separate repair; they cannot be reset.")
        if type(storage) is dict and len(storage) >= 100:
            raise ValueError("The item storage observation limit has been reached.")
        result.setdefault(STORAGE_KEY, {})[entry["physical_id"]] = {"schema_version": 1,
            "catalog_id": entry["catalog_id"], "source_basis_digest": entry["source_basis_digest"], "spells": []}
        return result
    ledger, reason = qualified_ledger(state, definition, authority, entry)
    if ledger is None:
        raise ValueError(reason)
    target = result[STORAGE_KEY][entry["physical_id"]]
    if kind == "release":
        if not active_clause(entry, rule["activation"]):
            raise ValueError("Casting from storage requires the qualified worn and attuned item.")
        matches = [spell for spell in target["spells"] if spell["id"] == params.get("stored_id")]
        if len(matches) != 1:
            raise ValueError("Choose one currently stored spell.")
        target["spells"].remove(matches[0])
        return result
    if kind not in {"store", "observe_external"}:
        raise ValueError("Choose a supported item spell operation.")
    facts = context(authority)
    level = integer(params.get("slot_level"), rule["minimum_level"], rule["maximum_level"])
    remaining = rule["capacity"] - sum(spell["slot_level"] for spell in ledger["spells"])
    if level > remaining:
        raise ValueError("The ring cannot hold that spell; no slot or ledger change was made.")
    identity = params.get("stored_id")
    if not text(identity) or re.fullmatch(r"[0-9a-f]{32}", identity) is None or any(spell["id"] == identity for spell in ledger["spells"]):
        raise ValueError("The new stored spell identity is invalid.")
    if kind == "store":
        choices = [choice for choice in facts.get("choices", []) if choice["id"] == params.get("choice_id")]
        if len(choices) != 1:
            raise ValueError("Choose a currently castable spell with qualified original-caster metrics.")
        choice = choices[0]
        ref = choice["spell_ref"]
        metrics = {k: choice[k] for k in ("ability", "ability_modifier", "save_dc", "attack_bonus")}
        caster = definition.character_slug
        lane = params.get("slot_lane_id", "")
        from .character_spell_slots import spell_slot_contributions
        pools = spell_slot_contributions(definition.spellcasting, state, authority)
        minimum, maximum = rule["minimum_level"], min(rule["maximum_level"], remaining)
        options = _storage_slot_options(pools, minimum, maximum)
        compatible = compatible_storage_choices((choice,), pools, options, minimum=minimum, maximum=maximum)
        if not compatible or not any(row["slot_lane_id"] == lane and row["level"] == level
                                     for row in compatible[0]["slot_options"]):
            raise ValueError("Choose a compatible qualified available slot for this caster.")
        from .character_spell_slots import spend_slot_contribution
        result = spend_slot_contribution(result, definition.spellcasting, authority, lane, level)
        target = result[STORAGE_KEY][entry["physical_id"]]
        provenance = {"kind": "qualified_character_cast", "class_row_id": choice["class_row_id"],
            "authority": authority.identity, "slot_lane_id": lane}
    else:
        if params.get("manager_confirmed") is not True:
            raise ValueError("An external casting needs explicit manager confirmation of its original facts.")
        ref = facts.get("spells", {}).get(params.get("spell_entry_key"))
        metrics = params.get("metrics")
        caster = params.get("caster")
        if ref is None or not _valid_metrics(metrics) or not text(caster, 120):
            raise ValueError("Record the actual original caster and complete casting metrics; no values are inferred.")
        provenance = {"kind": "manager_observed_external_cast"}
    if not rule["minimum_level"] <= ref["level"] <= level:
        raise ValueError("The stored slot must support the exact spell's current level.")
    target["spells"].append({"id": identity, "spell_ref": deepcopy(ref), "slot_level": level,
        "caster": caster, "metrics": deepcopy(metrics), "provenance": provenance})
    if not _valid_ledger_shape(target, entry) or not _matches_current_spells(target, facts.get("spells", {})):
        raise ValueError("The proposed stored spell ledger needs repair.")
    return result


def audit_metadata(prior, result, definition, authority, params, expected_revision):
    from .character_item_casting import item_entry
    entry = item_entry(authority, definition, params["item_id"])
    receipt = {"source": "item_spell_action_v1", "item_id": params["item_id"], "kind": params["kind"],
        "mode_id": params.get("mode_id", ""), "prior_state_revision": expected_revision,
        "action": deepcopy(params),
        "state_revision": expected_revision + 1, "source_basis_digest": entry["source_basis_digest"],
        "prior_state_digest": slot_value_digest(prior), "state_digest": slot_value_digest(result)}
    if params["kind"] in STORAGE_ACTIONS:
        ledger = result[STORAGE_KEY][params["item_id"]]
        receipt.update(ledger=deepcopy(ledger), ledger_digest=slot_value_digest(ledger))
    return receipt
