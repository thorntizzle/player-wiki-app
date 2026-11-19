"""Full-Inventory-only proof for a closed neutral positive quantity delta.

This never makes an old head current and never supplies write authority. The
store/caller proves the signed same-version source pair and fresh nonstate
observations. Restoring exactly the certified atoms must reproduce the complete
existing narrowed state basis before a detached display quantity is changed.
"""
from __future__ import annotations

import hashlib
import json
from types import FunctionType

from flask import current_app, has_app_context

from ._native_read_policy import (
    _capture_function_recipe, _function_recipe_matches,
    _capture_class_recipe, _class_recipe_matches,
)
from .committed_publication import CommittedSourceConflict
from .prepared_character_live import LiveOverlayUnavailable
from . import prepared_character_inventory as _inventory
from . import prepared_character_inventory_full as _full
from . import prepared_character_writes as _writes
from . import prepared_character_store as _store
from . import prepared_character_resources as _resources
from . import character_request_context as _context
from . import character_source_authority as _authority
from . import character_mechanics_projection as _mechanics
from . import character_equipment_activation as _activation
from . import character_builder_equipment as _equipment
from . import character_builder_derivation as _derivation
from . import character_builder as _builder
from . import character_page_records as _pages
from . import character_presenter as _presenter
from . import character_armor_models as _armor
from . import character_artificer_assignments as _assignments
from . import character_service as _service
from . import character_state_service as _state_service
from . import character_models as _models
from . import systems_models as _systems_models
from . import campaign_item_mechanics as _item_mechanics
from . import prepared_character_signing as _signing
from . import systems_service as _systems


SCHEMA_VERSION = 1
KIND = "full_inventory_neutral_positive_quantity_v1"
_PLAN_FIELDS = frozenset({"schema_version", "kind", "constraints", "observation_basis", "rows"})
_ROW_FIELDS = frozenset({"index", "id", "quantity", "display_index", "source_entry_key", "source_digest"})
_PHYSICAL_FIELDS = frozenset({"id", "catalog_ref", "name", "quantity", "weight", "notes", "tags",
    "is_equipped", "is_attuned", "weapon_wield_mode", "charges_current", "charges_max"})
_CATALOG_REQUIRED = frozenset({"id", "name", "default_quantity", "weight", "notes", "tags", "systems_ref",
    "source_kind", "is_equipped", "is_attuned", "is_currency_only", "currency",
    "equipped_state_explicit", "charges_current", "charges_max"})
_CATALOG_OPTIONAL = frozenset({"weapon_wield_mode", "description_markdown"})
_REF_FIELDS = frozenset({"entry_key", "entry_type", "source_id", "slug", "title"})
_ZERO_SEED_KEYS = frozenset({"cp", "sp", "ep", "gp", "pp"})
_ERRORS = (TypeError, ValueError, KeyError, IndexError, AttributeError, RecursionError, LiveOverlayUnavailable)


class UnsupportedInventoryDependency(ValueError):
    """Optional full read cannot prove its complete narrow quantity delta."""


def _require(condition):
    if not condition:
        raise UnsupportedInventoryDependency("unsupported_inventory_quantity_dependency")


def _detach(value):
    return json.loads(_store._encode(value))


def _same(left, right):
    return _store._encode(left) == _store._encode(right)


def _digest(value):
    return hashlib.sha256(_store._encode(value).encode("utf-8")).hexdigest()


def _hex(value):
    return type(value) is str and len(value) == 64 and all(char in "0123456789abcdef" for char in value)


def _id(value):
    return type(value) is str and bool(value) and value == value.strip()


def _references(value, result):
    """Retain exact keyed/list references; do not guess consumers from titles."""
    if type(value) is str:
        result.add(value)
    elif type(value) is dict:
        for key, child in value.items():
            result.add(key)
            _references(child, result)
    elif type(value) is list:
        for child in value:
            _references(child, result)


def _constraints(value, *, campaign, character):
    _require(type(value) is dict and set(value) == _writes._FIELDS
        and type(value["schema_version"]) is int and value["schema_version"] == _writes._VERSION
        and value["kind"] == _writes._KIND and value["campaign_slug"] == campaign
        and value["character_slug"] == character and _hex(value["definition_digest"])
        and _hex(value["state_basis_digest"]) and type(value["max_hp"]) is int and value["max_hp"] > 0)


def _basis(state, constraints):
    return _writes._basis(state, constraints["slot_plan"], constraints["max_hp"],
                          constraints["resource_plan"], constraints["avatar_proof"])


def _observations(value):
    _require(type(value) is dict and set(value) == {"auth_audit_log", "committed_character_portraits"}
             and all(_hex(digest) for digest in value.values()))


def _no_special_owners(record, projection, numeric, service, catalog):
    state = record.state_record.state
    _require(_assignments.KEY not in state and all(not row.get("active_infusions") for row in state["inventory"]))
    feature_state = state.get("feature_states", {})
    _require(type(feature_state) is dict and "arcane_armor" not in feature_state)
    # Retained selection, qualified custody, source owners AND actual native
    # no-model projection are checked. State-key absence alone proves nothing.
    owners = (record.definition, projection["definition"], numeric["source_authority_definition"])
    for owner in owners:
        _require(_armor.stored(owner) == () and _armor.current_contract(owner, service) is None)
        _require(not any(row.get("active_infusions") for row in owner.equipment_catalog))
        authority = projection["source_authority"] if owner is projection["definition"] else numeric["source_authority"]
        _require(_armor.qualified(owner, service, authority.verified_numeric_actions) == ())
        _require(not any(type(row) is dict and (row.get("systems_ref") or {}).get("entry_key")
            in {_armor.ARCANE, _armor.MODEL, *_armor.ELECTIVE_CHILDREN, _assignments.INFUSE, _assignments.TINKERING}
            for row in owner.features))
    # Inventory's exact dependency scope omits arcane_armor, so its empty DTO
    # cannot itself establish this negative owner branch. Use the actual native
    # producer with the real owner, authority, state and current service.
    frame = _armor.projection(record.definition, state, projection["source_authority"], service, catalog)
    _require(type(frame) is dict and frame.get("available") is False
             and frame.get("reason") == "The current Armor Model selection needs source verification.")


def _owner_bindings(record, projection, numeric, constraints):
    raw = record.definition
    _require(type(raw) is _models.CharacterDefinition and raw.system == "DND-5E" and raw.status == "active")
    scoped, full = projection["source_authority"], numeric["source_authority"]
    _require(type(scoped) is _authority.SourceAuthority and type(full) is _authority.SourceAuthority)
    reconciled, warnings = _activation.effective_definition(raw, record.state_record.state)
    raw_digest = _authority.numeric_value_digest(raw.to_dict())
    input_digest = _authority.numeric_value_digest(reconciled.to_dict())
    state_digest = _authority.numeric_value_digest(record.state_record.state)
    _require(not warnings and scoped.state_revision == full.state_revision == record.state_record.revision
        and scoped.state_digest == full.state_digest == state_digest
        and scoped.definition_digest == full.definition_digest == input_digest
        and scoped.original_definition_digest in ("", raw_digest)
        and full.original_definition_digest in ("", raw_digest)
        and _authority.numeric_value_digest(numeric["source_authority_definition"].to_dict()) == input_digest
        and _hex(scoped.source_snapshot_digest) and scoped.source_snapshot_digest == full.source_snapshot_digest
        and constraints["definition_digest"] == _digest(raw.to_dict()))
    for producer in (projection, numeric):
        warnings = producer.get("projection_warnings")
        _require(type(warnings) is list and all(type(row) is dict and type(row.get("code")) is str
            and row["code"] not in {"read_time_projection_failed", "transient_mechanics_projection_failed"} for row in warnings))
    hp = full.field_status("stats.max_hp")
    _require(hp.is_effective and type(hp.effective) is int and hp.effective == constraints["max_hp"])


def _zero_currency_seed(value):
    # Seed shape is source input, not live currency or a quantity multiplier.
    return (type(value) is dict and (not value or set(value) == _ZERO_SEED_KEYS
        and all(type(key) is str for key in value)
        and all(type(amount) is int and amount == 0 for amount in value.values())))


def _canonical_marker(state, owners):
    # Only this exact native identity footprint is excluded from mechanical
    # reference classification. The entire unchanged marker stays in _basis.
    _require(type(state) is dict)
    marker = state.get("equipment_activation")
    _require(type(marker) is dict and set(marker) == {"schema_version", "known_definition_ids"}
        and type(marker["schema_version"]) is int and marker["schema_version"] == 1
        and marker["schema_version"] == _activation.ACTIVATION_SCHEMA_VERSION)
    identities = marker["known_definition_ids"]
    _require(type(identities) is list and len(identities) <= 512
        and all(_id(value) for value in identities) and identities == sorted(set(identities)))
    for owner in owners:
        _require(type(owner) is _models.CharacterDefinition
            and _same(marker, _activation.activation_marker(owner)))


def _catalog_row(row):
    _require(type(row) is dict and _CATALOG_REQUIRED <= set(row)
        and set(row) <= _CATALOG_REQUIRED | _CATALOG_OPTIONAL
        and _id(row["id"]) and _id(row["name"])
        and type(row["default_quantity"]) is int and row["default_quantity"] > 0
        and type(row["weight"]) is str and row["notes"] == "" and row["tags"] == []
        and row["source_kind"] == "" and row["is_equipped"] is False and row["is_attuned"] is False
        and row["is_currency_only"] is False and _zero_currency_seed(row["currency"])
        and row["equipped_state_explicit"] is True
        and row["charges_current"] is None and row["charges_max"] is None
        and row.get("weapon_wield_mode", "") == "" and row.get("description_markdown", "") == "")
    ref = row["systems_ref"]
    _require(type(ref) is dict and set(ref) == _REF_FIELDS and all(_id(value) for value in ref.values())
             and ref["entry_type"] == "item")


def _physical(row):
    _require(type(row) is dict and set(row) == _PHYSICAL_FIELDS and _id(row["id"])
        and row["catalog_ref"] == row["id"] and _id(row["name"])
        and type(row["quantity"]) is int and row["quantity"] > 0
        and type(row["weight"]) is str and row["notes"] == "" and row["tags"] == []
        and row["is_equipped"] is False and row["is_attuned"] is False
        and row["weapon_wield_mode"] == "" and row["charges_current"] is None and row["charges_max"] is None)


def _candidate(campaign, record, projection, numeric, section, item, index, raw, effective,
               display, display_index, systems, catalog, linked, external, page_records, diagnostic):
    diagnostic["stage"] = "catalog_shape"
    _catalog_row(raw)
    _catalog_row(effective)
    diagnostic["stage"] = "physical_shape"
    _physical(item)
    projected_item = projection["state"]["inventory"][index]
    _physical(projected_item)
    _require(_same(item, projected_item))
    diagnostic["stage"] = "native_display"
    _require(_same(raw, effective) and raw["id"] == item["id"] == display["id"] == display["item_ref"]
        and raw["name"] == item["name"] == display["name"]
        and raw["weight"] == item["weight"] == display["weight"]
        and display["quantity"] == item["quantity"] and type(display["quantity"]) is int
        and display["is_equipped"] is False and display["is_attuned"] is False
        and display["notes"] == "" and display["tags"] == []
        and display["charges_current"] is None and display["charges_max"] is None
        and display["charges_raw_current"] is None and display["charges_raw_max"] is None
        and display["charges_authority_status"] == "NEEDS REPAIR" and display["charges_label"] == ""
        and display["item_uses_rule"] is None and display["item_capability_notes"] == []
        and display["item_noncasting_action"] is None and display["prepared_ammunition"] is None
        and display["item_casting_modes"] == [] and display["spell_storage"] is None and display["active_infusions"] == [])
    identity, ref = item["id"], raw["systems_ref"]
    diagnostic["stage"] = "references"
    references = set(external)
    for owner in (record.definition, projection["definition"], numeric["source_authority_definition"]):
        for other in owner.equipment_catalog:
            if other.get("id") != identity:
                _references(other, references)
    for other in record.state_record.state["inventory"]:
        if other.get("id") != identity:
            _references(other, references)
    for authority in (projection["source_authority"], numeric["source_authority"]):
        for grant in authority.grants:
            if grant.kind != "item" or grant.instance_id != identity:
                _references(json.loads(grant.payload_json), references)
    _require(identity not in linked and identity not in references and ref["entry_key"] not in references
        and all(row["id"] != identity for row in section["manager"]["supplemental_items"]))
    authorities = (projection["source_authority"], numeric["source_authority"])
    diagnostic["stage"] = "source_ownership"
    for authority in authorities:
        _require(authority.status_for("item", identity) == "VERIFIED"
            and authority.approved_payload("item", identity) == {} and identity not in authority.active_item_ids
            and not any(entry["physical_id"] == identity for entry in authority.item_capability_entries(record.definition)))
        _require(type(authority.equipment_hand_rows) is tuple
                 and all(type(value) is str for value in authority.equipment_hand_rows))
        hands = [json.loads(value) for value in authority.equipment_hand_rows]
        matches = [hand for hand in hands if type(hand) is dict and hand.get("id") == identity]
        _require(len(matches) == 1 and _same(matches[0], {**{key: item[key] for key in (
            "id", "catalog_ref", "quantity", "is_equipped", "is_attuned", "weapon_wield_mode",
            "charges_current", "charges_max")}, "activation_current": True}))
    entry = _authority._current_systems_entry(campaign.slug, "systems", ref["entry_key"], systems)
    diagnostic["stage"] = "source_grammar"
    _require(type(entry) is _systems_models.SystemsEntryRecord and entry.entry_type == "item"
        and all(getattr(entry, key) == value for key, value in ref.items())
        and _same(entry.metadata, {"attunement": None, "base_item": None, "weight": None, "rarity": "none", "type": "G"})
        and _same(entry.body, {"entries": None}))
    _require(display["description_html"] == "" and display["href"] ==
        _presenter.build_character_entry_href(campaign.slug, systems_ref=ref))
    payload, reason = _authority._current_payload(campaign_slug=campaign.slug, kind="item", source_kind="systems",
        source_key=entry.entry_key, systems_service=systems, pages={}, expected_slug=entry.slug, expected_ref=ref)
    diagnostic["stage"] = "current_payload"
    _require(reason == "" and _same(payload, entry.metadata))
    # Native item metadata deliberately drops weight (not a mechanical field).
    # Bind the full raw source above and its exact four-field current reduction.
    _require(_same(_mechanics.resolve_projected_item_metadata(campaign, effective, systems_service=systems),
        {"attunement": None, "base_item": None, "rarity": "none", "type": "G"}))
    support = _equipment.describe_equipment_state_support(effective, item_catalog=catalog, entry=entry,
        trusted_source=("systems_key", entry.entry_key))
    diagnostic["stage"] = "native_support"
    _require(_same(support, {"supports_equipped_state": False, "supports_attunement": False,
            "requires_attunement": False, "is_weapon": False, "is_armor": False,
            "is_magic_item": False, "supports_weapon_wield_mode": False, "weapon_wield_modes": []})
        and _equipment._resolve_weapon_profile(effective, catalog, entry=entry, metadata=entry.metadata,
            trusted_source_kind="systems_key") is None
        and _equipment._resolve_armor_profile(effective, catalog, entry=entry, metadata=entry.metadata,
            trusted_source_kind="systems_key") is None
        and _equipment._item_effect_metadata(entry.metadata) == {})
    merged = [row for row in _pages._effective_inventory_items(record.definition, record.state_record.state)
              if row.get("id") == identity]
    diagnostic["stage"] = "page_membership"
    _require(len(merged) == 1 and _pages._item_is_carried(merged[0]) is True
        and _pages._item_is_active(merged[0]) is False
        and _mechanics.armorer_item_occupies_hand(merged[0]) is False
        and _pages._resolve_item_body_candidate_index(merged[0], page_records) is None)
    # Unknown-counter repair is a retained declaration, never an entitlement.
    status = projection["source_authority"].resource_status("item_charge", identity)
    diagnostic["stage"] = "negative_counter"
    shown = section["inventory"]["presentation"]["numeric_statuses"].get("item_charge:" + identity)
    _require(not status.is_effective and status.status == "UNKNOWN" and status.raw is None
        and status.effective is None and status.reason == "resource_owner_unproven" and shown is None)
    return {"index": index, "id": identity, "quantity": item["quantity"], "display_index": display_index,
            "source_entry_key": entry.entry_key, "source_digest": _digest({"metadata": entry.metadata, "body": entry.body})}


def build_plan(campaign, record, projection, full_section, constraints, *, systems_service,
               item_catalog, observation_basis, numeric_projection, diagnostics):
    """Issue an optional display-only plan from the real normal-worker inputs."""
    diagnostics.update(status="declined", stage="policy", candidate_count=0, certified_count=0, candidates=[], decline_counts={})
    try:
        _require(native_policy())
        diagnostics["stage"] = "inputs"
        _constraints(constraints, campaign=campaign.slug, character=record.definition.character_slug)
        _observations(observation_basis)
        section = _full.check_section(full_section)
        diagnostics["stage"] = "owner_bindings"
        _owner_bindings(record, projection, numeric_projection, constraints)
        state, effective = record.state_record.state, projection["definition"]
        _require(type(state) is dict and type(state.get("inventory")) is list and len(state["inventory"]) <= 512)
        diagnostics["stage"] = "activation"
        _require(_activation.activation_marker_kind(state) == "valid_v1")
        _canonical_marker(state, (record.definition, projection["definition"],
                                  numeric_projection["source_authority_definition"]))
        activation = _activation.analyze_activation(record.definition, state)
        _require(not activation["blocked"] and activation["warnings"] == []
            and all(row["source"] == "sqlite" and row["status"] == "exact" for row in activation["rows"]))
        diagnostics["stage"] = "special_owners"
        _no_special_owners(record, projection, numeric_projection, systems_service, item_catalog)
        diagnostics["stage"] = "fixed_point"
        _require(_basis(state, constraints) == constraints["state_basis_digest"])
        presented = section["inventory"]["presentation"]
        _require(presented["slug"] == record.definition.character_slug and presented["state_revision"] == record.state_record.revision
            and presented["max_hp"] == constraints["max_hp"])
        raw_rows, effective_rows, physical = record.definition.equipment_catalog, effective.equipment_catalog, state["inventory"]
        _require(all(type(rows) is list and all(type(row) is dict and _id(row.get("id")) for row in rows)
            and len({row["id"] for row in rows}) == len(rows) for rows in (raw_rows, effective_rows, physical)))
        raw_by_id, effective_by_id = ({row["id"]: row for row in rows} for rows in (raw_rows, effective_rows))
        displays = {row["id"]: (index, row) for index, row in enumerate(presented["inventory"])}
        _require(len(displays) == len(presented["inventory"]))
        linked, external = set(), set()
        for owner in (record.definition, effective, numeric_projection["source_authority_definition"]):
            _references({key: value for key, value in owner.to_dict().items() if key not in {"equipment_catalog", "attacks"}}, external)
            for attack in owner.attacks:
                linked.update(_mechanics.resolve_attack_linked_item_refs(attack,
                    inventory_lookup={row["id"]: row for row in physical}, equipment_catalog_lookup=effective_by_id))
        _references({key: value for key, value in state.items()
                     if key not in {"inventory", "equipment_activation"}}, external)
        diagnostics["stage"] = "source_phase"
        _require(type(systems_service) is _systems.PhaseCharacterReadSystemsService)
        phase = systems_service.source_read_phase
        phase.require_open()
        _require(phase.systems_view() is systems_service and phase.owner.campaign_slug == campaign.slug
                 and phase.owner.character_slug == record.definition.character_slug)
        page_records = phase.page_records(include_body=False)
        certified = []
        for index, item in enumerate(physical):
            diagnostics.update(stage="candidate", candidate_count=index + 1)
            detail = {"index": index, "status": "declined", "stage": "identity"}
            if index < 64:
                diagnostics["candidates"].append(detail)
            identity = item["id"]
            try:
                display_index, display = displays[identity]
                row = _candidate(campaign, record, projection, numeric_projection, section, item, index,
                    raw_by_id[identity], effective_by_id[identity], display, display_index, systems_service,
                    item_catalog, linked, external, page_records, detail)
                certified.append(row)
                detail["status"] = "ready"
            except CommittedSourceConflict:
                raise
            except _ERRORS as error:
                detail["reason"] = detail["stage"] + "_unsupported"
                counts = diagnostics["decline_counts"]
                counts[detail["reason"]] = counts.get(detail["reason"], 0) + 1
        _require(bool(certified))
        diagnostics.update(status="ready", stage="ready", certified_count=len(certified))
        return _detach({"schema_version": SCHEMA_VERSION, "kind": KIND, "constraints": constraints,
                        "observation_basis": observation_basis, "rows": certified})
    except CommittedSourceConflict:
        raise
    except _ERRORS as error:
        diagnostics["exception_type"] = type(error).__name__
        return None


def overlay_dependency(plan, full_section, state, observation_basis, *, campaign, character):
    """Prove the complete restored basis, then patch detached pane counts only."""
    _require(native_policy())
    plan, restored = _detach(plan), _detach(state)
    section = _full.check_section(full_section)
    _require(type(plan) is dict and set(plan) == _PLAN_FIELDS and type(plan["schema_version"]) is int
        and plan["schema_version"] == SCHEMA_VERSION and plan["kind"] == KIND)
    _observations(observation_basis)
    _observations(plan["observation_basis"])
    _require(_same(observation_basis, plan["observation_basis"]))
    constraints = plan["constraints"]
    _constraints(constraints, campaign=campaign, character=character)
    inventory = restored.get("inventory")
    _require(type(inventory) is list and len(inventory) <= 512
             and all(type(row) is dict and _id(row.get("id")) for row in inventory)
             and len({row["id"] for row in inventory}) == len(inventory))
    rows = plan["rows"]
    _require(type(rows) is list and 1 <= len(rows) <= 512)
    selected = section["inventory"]["presentation"]
    _require(selected["slug"] == character)
    indices, identities, display_indices = set(), set(), set()
    for row in rows:
        _require(type(row) is dict and set(row) == _ROW_FIELDS
            and type(row["index"]) is int and 0 <= row["index"] < len(inventory) and row["index"] not in indices
            and _id(row["id"]) and row["id"] not in identities and type(row["quantity"]) is int and row["quantity"] > 0
            and type(row["display_index"]) is int and 0 <= row["display_index"] < len(selected["inventory"])
            and row["display_index"] not in display_indices and _id(row["source_entry_key"]) and _hex(row["source_digest"]))
        current, display = inventory[row["index"]], selected["inventory"][row["display_index"]]
        _physical(current)
        _require(current["id"] == row["id"] == display["id"] == display["item_ref"]
            and type(display["quantity"]) is int and display["quantity"] == row["quantity"]
            and all(item["id"] != row["id"] for item in section["manager"]["supplemental_items"]))
        indices.add(row["index"])
        identities.add(row["id"])
        display_indices.add(row["display_index"])
        display["quantity"] = current["quantity"]
        current["quantity"] = row["quantity"]
    _require(_basis(restored, constraints) == constraints["state_basis_digest"])
    return _full.check_section(section)


# Fixed source families from the reviewed quantity-consumer map. No discovery,
# replacement invocation or general tuple/closure exemption occurs at runtime.
_RECIPE_NAMES = (
    (_activation, ("activation_marker",)),
    (_pages, ("_inventory_ref", "_effective_inventory_items", "_item_is_carried", "_item_is_active",
        "_resolve_item_body_candidate_index", "materialize_dnd_character_read_page_records",
        "_materialize_dnd_character_read_page_records", "_matching_ref_indexes", "_matching_item_title_indexes",
        "_item_title_candidates", "_normalized_page_ref", "_record_ref_aliases")),
    (_mechanics, ("project_item_use_actions", "project_item_use_action", "resolve_projected_item_metadata",
        "resolve_attack_linked_item_refs", "resolve_attack_equipped_state", "_attack_matches_weapon_wield_mode",
        "armorer_thunder_gauntlets_have_free_hands", "armorer_item_occupies_hand", "normalize_attack_equipment_refs",
        "normalize_page_ref_slug", "build_attack_name_candidates", "build_equipment_name_candidates", "dedupe_values",
        "present_arcane_armor_state", "_active_item_effect_entries", "merge_state_with_definition",
        "resolve_item_equipped_state")),
    (_presenter, ("_count_projected_dnd_item_actions", "_dnd_character_section_counts_from_projection")),
    (_equipment, ("_qualified_dual_wielder_ac_bonus", "_build_weapon_attack_contexts", "_resolve_off_hand_attack_context",
        "_active_item_effect_entries", "_item_effect_metadata", "_item_effect_is_active", "resolve_item_equipped_state")),
    (_derivation, ("_active_item_effect_entries_with_legacy_spell_review", "_item_effect_metadata",
        "_item_effect_is_active", "_qualified_dual_wielder_ac_bonus")),
    (_authority, ("_current_payload", "numeric_value_digest")),
    (_authority.SourceAuthority, ("spell_property_item_entries",)),
    (_models.CharacterDefinition, ("to_dict",)),
    (_item_mechanics, ("normalize_weapon_extra_damage", "campaign_item_character_metadata",
        "is_campaign_item_mechanics_metadata", "campaign_item_mechanics_is_approved")),
    (_armor, ("projection", "qualified", "stored", "validate", "current_contract", "custody", "_entry", "supported_rule", "digest", "canonical")),
    (_assignments, ("_inventory_basis",)),
    (_service, ("merge_state_with_definition", "build_inventory_state", "validate_state")),
    (_state_service, ("validate_state",)),
    (_writes, ("_basis", "_canonical", "_digest", "_avatar_counter_kind", "_native_policies", "_native_inventory_quantity_policies")),
    (_resources, ("checked_rows",)),
    (_store, ("_encode", "_unique_object", "_reject_json_constant", "equipment_observation_basis",
        "_equipment_source_token", "read_inventory_dependency_pair", "verify_section", "current_token", "current_live_state")),
    (_signing, ("verify_section", "_verifiable", "_mac", "_key", "producer_identity_available")),
    (_context, ("_ordinary_qualification_bodies", "_plain_recipe")),
    (_full, ("native_policy", "check_section", "_named_bindings", "_bindings_match")),
    (_inventory, ("native_policy",)),
)
_RECIPES = tuple((owner, name, _capture_function_recipe(vars(owner).get(name)))
                 for owner, names in _RECIPE_NAMES for name in names)
_MODULES = tuple((name, globals()[name]) for name in (
    "_inventory", "_full", "_writes", "_store", "_resources", "_context", "_authority", "_mechanics",
    "_activation", "_equipment", "_derivation", "_builder", "_pages", "_presenter", "_armor",
    "_assignments", "_service", "_state_service", "_models", "_systems_models", "_item_mechanics", "_signing", "_systems"))
_PHASE_SERVICE = _systems.PhaseCharacterReadSystemsService
_SOURCE_FUNCTION = _authority.build_source_authority
_SOURCE_BINDINGS = _full._named_bindings(_SOURCE_FUNCTION)
_SOURCE_BODY_OWNED = any(row[2] is _SOURCE_FUNCTION for row in _context._QUALIFICATION_BODIES)
_ITEM_FIELDS = _authority._ITEM_EFFECT_FIELDS
_FIXED_BINDINGS = tuple((owner, name, vars(owner).get(name)) for owner, names in (
    (_writes, ("_FIELDS", "_VERSION", "_KIND")),
    (_assignments, ("KEY", "INFUSE", "TINKERING")),
    (_activation, ("ACTIVATION_SCHEMA_VERSION",)),
    (_armor, ("ARCANE", "MODEL", "ELECTIVE_CHILDREN")),
    (json, ("loads", "dumps")),
    (hashlib, ("sha256",)),
) for name in names)
_ALIASES = tuple((owner, name, origin, original, vars(origin).get(original)) for owner, name, origin, original in (
    (_mechanics, "describe_equipment_state_support", _equipment, "describe_equipment_state_support"),
    (_mechanics, "explicit_weapon_wield_mode", _equipment, "explicit_weapon_wield_mode"),
    (_mechanics, "resolve_item_equipped_state", _equipment, "resolve_item_equipped_state"),
    (_mechanics, "_active_item_effect_entries", _equipment, "_active_item_effect_entries"),
    (_mechanics, "merge_state_with_definition", _service, "merge_state_with_definition"),
    (_mechanics, "campaign_item_character_metadata", _item_mechanics, "campaign_item_character_metadata"),
    (_mechanics, "is_campaign_item_mechanics_metadata", _item_mechanics, "is_campaign_item_mechanics_metadata"),
    (_equipment, "normalize_weapon_extra_damage", _item_mechanics, "normalize_weapon_extra_damage"),
    (_derivation, "_resolve_item_support_metadata", _equipment, "_resolve_item_support_metadata"),
    (_derivation, "_resolve_armor_profile", _equipment, "_resolve_armor_profile"),
    (_derivation, "_normalize_equipment_payloads", _equipment, "_normalize_equipment_payloads"),
    (_derivation, "_item_effect_metadata", _equipment, "_item_effect_metadata"),
    (_derivation, "_item_effect_is_active", _equipment, "_item_effect_is_active"),
    (_derivation, "_qualified_dual_wielder_ac_bonus", _equipment, "_qualified_dual_wielder_ac_bonus"),
    (_builder, "describe_equipment_state_support", _equipment, "describe_equipment_state_support"),
    (_builder, "resolve_item_equipped_state", _equipment, "resolve_item_equipped_state"),
    (_state_service, "validate_state", _service, "validate_state"),
))
_BUILDER_DERIVATION = vars(_builder).get("_character_builder_derivation")
_CLASS_RECIPES = tuple((owner, name, kind, _capture_class_recipe(kind,
    functions=("__init__",), inherited=("__new__", "__getattribute__"),
    absent=("__getattr__", "__dict__"), slots=True)) for owner, name, kind in (
        (_authority, "SourceAuthority", _authority.SourceAuthority),
        (_systems_models, "SystemsEntryRecord", _systems_models.SystemsEntryRecord),
        (_models, "CharacterDefinition", _models.CharacterDefinition)))


# Dataclass constructors have generated default-factory cells and immutable
# non-atomic defaults. Pin their actual raw bodies/defaults/cells alongside the
# class slot/dispatch declarations, without relaxing ordinary function capture.
def _capture_constructor(kind):
    if type(kind) is not type:
        return None
    function = type.__getattribute__(kind, "__dict__").get("__init__")
    if type(function) is not FunctionType:
        return None
    try:
        return (function, function.__code__, function.__defaults__, function.__kwdefaults__,
            tuple((function.__kwdefaults__ or {}).items()), function.__closure__,
            tuple((cell, cell.cell_contents) for cell in function.__closure__ or ()))
    except (TypeError, ValueError):
        return None


_CLASS_CONSTRUCTOR_RECIPES = tuple(_capture_constructor(kind)
    for _owner, _name, kind, _recipe in _CLASS_RECIPES)


def _constructor_matches(recipe):
    if recipe is None:
        return False
    function, code, defaults, keywords, values, closure, cells = recipe
    if (type(function) is not FunctionType or function.__code__ is not code
            or function.__defaults__ is not defaults or function.__kwdefaults__ is not keywords
            or function.__closure__ is not closure):
        return False
    if keywords is not None and (type(keywords) is not dict or len(keywords) != len(values)
            or any(type(name) is not str for name in keywords)
            or any(name not in keywords or keywords[name] is not value for name, value in values)):
        return False
    try:
        return all(cell.cell_contents is value for cell, value in cells)
    except ValueError:
        return False


def native_policy():
    """Use the actual app/service and fixed stock read-consumer recipes only."""
    if (not has_app_context() or any(globals().get(name) is not module for name, module in _MODULES)
            or not all(_function_recipe_matches(recipe, vars(owner).get(name)) for owner, name, recipe in _RECIPES)
            or not all(vars(owner).get(name) is kind and _class_recipe_matches(recipe)
                       for owner, name, kind, recipe in _CLASS_RECIPES)
            or not all(_constructor_matches(recipe) for recipe in _CLASS_CONSTRUCTOR_RECIPES)
            or _authority.build_source_authority is not _SOURCE_FUNCTION
            or not _SOURCE_BODY_OWNED
            or _authority._ITEM_EFFECT_FIELDS is not _ITEM_FIELDS
            or _systems.PhaseCharacterReadSystemsService is not _PHASE_SERVICE
            or not all(value is not None and vars(owner).get(name) is value for owner, name, value in _FIXED_BINDINGS)
            or not all(function is not None and vars(owner).get(name) is function
                       and vars(origin).get(original) is function for owner, name, origin, original, function in _ALIASES)
            or _BUILDER_DERIVATION is not _derivation
            or vars(_builder).get("_character_builder_derivation") is not _BUILDER_DERIVATION
            or not _full._bindings_match(_SOURCE_FUNCTION, _SOURCE_BINDINGS)
            or not all(_function_recipe_matches(recipe, globals().get(name)) for name, recipe in _SELF_RECIPES)):
        return False
    from .app import _native_full_inventory_manager_builder
    service = current_app.extensions.get("character_state_service")
    return (_inventory.native_policy() and _full.native_policy()
        and _native_full_inventory_manager_builder(current_app._get_current_object()) is not None
        and _writes._native_policies(service) and _writes._native_inventory_quantity_policies(service))


_SELF_RECIPES = tuple((name, _capture_function_recipe(globals()[name])) for name in (
    "_require", "_detach", "_same", "_digest", "_hex", "_id", "_references", "_constraints", "_basis",
    "_observations", "_no_special_owners", "_owner_bindings", "_zero_currency_seed", "_canonical_marker",
    "_catalog_row", "_physical", "_candidate",
    "build_plan", "overlay_dependency", "_capture_constructor", "_constructor_matches"))
