"""Closed, actor-independent Session Equipment display contract.

Only the worker resolves item sources. Request consumers validate signed plain
display data; normal native POSTs retain all current authority and state checks.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json


SCHEMA_VERSION = 2
PRESENTATION_FIELDS = (
    "slug", "name", "state_revision", "source_authority_identity",
    "current_hp", "max_hp", "temp_hp", "hit_dice", "numeric_statuses",
    "historical_numeric_rows", "projection_warnings", "hp_edit_allowed", "hit_dice_edit_allowed",
    "max_hp_raw", "class_level_text", "header_segments", "species",
    "background", "alignment", "identity_details", "arcane_armor_state", "item_use_actions",
)
_ROW_TEXT = {"id", "name", "weight", "notes", "href", "description_html", "equipped_label",
             "weapon_wield_mode", "attunement_hint", "source_label"}
_ROW_BOOL = {"is_equipped", "is_attuned", "requires_attunement", "supports_attunement",
             "supports_weapon_wield_mode"}
_MANAGER_KEYS = {"rows", "attuned_count", "equipped_count", "max_attuned_items",
                 "equipment_item_refs", "attunable_item_refs", "at_attunement_limit",
                 "over_attunement_limit"}
_ARMOR_TEXT = {"feature_key", "label", "status_label", "hands_label", "reason"}
_ARMOR_KEYS = _ARMOR_TEXT | {"available", "enabled", "hands", "defensive_field_temp_hp"}
_NATIVE_ARMOR_KEYS = _ARMOR_KEYS | {"hands_free", "thunder_gauntlets_available",
    "defensive_field_available", "feature_availability", "attacks", "summary_presentations"}


class UnsupportedEquipment(ValueError):
    """A preparation shape has no closed Equipment display contract."""


def _require(condition):
    if not condition:
        raise UnsupportedEquipment("unsupported_equipment_display")


def _text_list(value):
    return type(value) is list and all(type(item) is str for item in value)


def _field_provenance(value):
    """The owning intake producer's closed field/source/excerpt records."""
    from .campaign_item_mechanics import CAMPAIGN_ITEM_METADATA_KEYS
    sources = {"manual_review", "published_page_metadata", "body", "classification",
               "base_weapon_profile", "base_armor_profile", "curated_item_effect"}
    _require(type(value) is dict and set(value) <= set(CAMPAIGN_ITEM_METADATA_KEYS))
    for row in value.values():
        _require(type(row) is dict and set(row) in ({"source"}, {"source", "excerpt"})
                 and type(row["source"]) is str and row["source"] in sources
                 and ("excerpt" not in row or type(row["excerpt"]) is str and len(row["excerpt"]) <= 240))


def _action_free(value, *, entry, campaign, systems_service, _path=()):
    """A complete qualified Inventory v2 subtree is not an Equipment action."""
    if type(value) is dict:
        for key, child in value.items():
            if ((_path == () and key == "campaign_item_mechanics_field_provenance")
                    or (_path == ("campaign_item_mechanics",) and key == "field_provenance")):
                # Only these two established intake locations describe field
                # provenance. They do not declare capabilities or item actions.
                _field_provenance(child)
                continue
            if key == "item_use_actions":
                _require(type(child) is list and child == [])
            elif key == "item_capabilities":
                _require(type(child) is dict)
                if child:
                    _require(_path == ())
                    from .character_item_capabilities import (
                        normalize_item_capabilities, validate_capability_spell_support)
                    from .character_item_casting import validate_mode_sources
                    try:
                        capability = normalize_item_capabilities(child)
                        _require(capability.get("schema_version") == 2 and entry is not None
                                 and capability == entry["capability"])
                        validate_capability_spell_support(capability, value.get("spell_support", []))
                        validate_mode_sources(capability, value.get("spell_support", []),
                            campaign.slug, systems_service)
                    except (TypeError, ValueError):
                        raise UnsupportedEquipment("unsupported_equipment_display") from None
                # The typed normalizer checked every nested field, including
                # its Inventory-owned storage clause. Generic aliases outside
                # this fully validated subtree remain unsupported below.
                continue
            elif key in {"prepared_ammunition", "item_casting_modes", "casting_modes",
                         "spell_storage", "storage"}:
                _require(child is None or type(child) in (dict, list) and not child)
            _action_free(child, entry=entry, campaign=campaign, systems_service=systems_service,
                _path=(*_path, key))
    elif type(value) in (list, tuple):
        for child in value:
            _action_free(child, entry=entry, campaign=campaign, systems_service=systems_service,
                _path=(*_path, "[]"))


def qualify_sources(campaign, record, projection, *, systems_service):
    """Inspect actual resolved metadata and output in the ordinary worker phase.

    Definition absence is insufficient: current Systems/page metadata may add an
    action even when a raw row is old, unequipped, or has zero quantity.
    """
    from .character_mechanics_projection import resolve_projected_item_metadata

    _require(type(projection) is dict and projection.get("item_use_actions") == [])
    authority = projection.get("source_authority")
    definition = projection.get("definition")
    _require(authority is not None and definition is not None)
    for owner in (record.definition, definition):
        entries = authority.item_capability_entries(owner)
        _require(type(entries) is list)
        qualified = {}
        physical_ids = set()
        for entry in entries:
            _require(entry["capability"].get("schema_version") == 2
                     and entry["catalog_id"] not in qualified
                     and entry["physical_id"] not in physical_ids)
            qualified[entry["catalog_id"]] = entry
            physical_ids.add(entry["physical_id"])
        rows = owner.equipment_catalog
        _require(type(rows) is list)
        for row in rows:
            _require(type(row) is dict)
            entry = qualified.get(row.get("id"))
            _action_free(row, entry=entry, campaign=campaign, systems_service=systems_service)
            # Inspect the resolved source metadata before the ordinary projection
            # filters malformed/unapproved contracts. Such a contract is outside
            # this slice even when the current native output withholds it.
            reference = row.get("systems_ref") or {}
            _require(type(reference) is dict)
            source = None
            if reference.get("entry_key"):
                source = systems_service.get_entry_for_campaign(campaign.slug, reference["entry_key"])
            elif reference.get("slug"):
                source = systems_service.get_entry_by_slug_for_campaign(campaign.slug, reference["slug"])
            elif row.get("page_ref"):
                from .character_mechanics_projection import normalize_page_ref_slug
                from .character_source_reads import phase_of
                page_ref = normalize_page_ref_slug(row["page_ref"])
                if page_ref:
                    # The closed Character store does not expose the campaign
                    # custom-entry scan. A page-linked row uses native Equipment.
                    _require(phase_of(systems_service) is None)
                    source = systems_service.get_campaign_item_entry_by_page_ref(campaign.slug, page_ref)
            if reference or row.get("page_ref"):
                _require(source is not None)
            if source is not None:
                _require(type(source.metadata) is dict)
                if entry is not None:
                    _require(source.entry_key == entry["source_ref"].get("entry_key"))
                _action_free(source.metadata, entry=entry, campaign=campaign,
                    systems_service=systems_service)
            metadata = resolve_projected_item_metadata(campaign, row,
                systems_service=systems_service)
            _require(type(metadata) is dict)
            _action_free(metadata, entry=entry, campaign=campaign, systems_service=systems_service)


def build_dependency_plan(campaign, record, projection, section, constraints, *, systems_service,
                          item_catalog, observation_basis, numeric_projection, diagnostics):
    """Worker-only proof for a closed neutral loadout delta, never write authority.

    Unknown source fields deliberately decline. This first descriptor covers
    source-owned nonarmor/nonweapon magic objects with no mechanical metadata,
    while the normal engine retains every broader item and activation path.
    """
    from .character_armor_models import stored
    from .character_builder_equipment import describe_equipment_state_support
    from .character_equipment_activation import (analyze_activation, activation_marker_kind,
                                                 effective_definition)
    from .character_mechanics_projection import resolve_attack_linked_item_refs
    from .character_source_authority import _current_systems_entry, numeric_value_digest
    from .prepared_character_writes import _basis, _FIELDS, _VERSION, _KIND
    from .prepared_character_store import _encode

    diagnostics.update(status="declined", stage="inputs", refusals=[], candidates=[], candidate_count=0)
    def observe(stage, condition):
        diagnostics["stage"] = stage
        if not condition:
            diagnostics["refusals"].append(stage)
    def require(stage, condition):
        observe(stage, condition)
        _require(condition)
    def code(value):
        if value == "":
            return "empty"
        return value.replace(" ", "_") if (type(value) is str and 0 < len(value) <= 64
            and all(char.isascii() and (char.isalnum() or char in "_ ") for char in value)) else "unsupported"
    def fields(value):
        if type(value) is not dict:
            return ["unsupported_container"]
        return sorted({code(key) for key in value})[:32]
    try:
        definition, authority = projection["definition"], projection["source_authority"]
        state = record.state_record.state
        require("constraints", type(constraints) is dict and set(constraints) == _FIELDS
                 and constraints["schema_version"] == _VERSION and constraints["kind"] == _KIND
                 )
        observe("observation_basis", observation_basis is not None)
        diagnostics["stage"] = "armor_selection"
        observe("armor_selection", stored(record.definition) == stored(definition) == ())
        # No retained selection means qualified() returns before the global
        # inventory/hand loop. A missing proof or digest mismatch cannot certify.
        frame = projection["arcane_armor_state"]
        observe("armor_frame", frame.get("reason") == "The current Armor Model selection needs source verification.")
        # Reuse the full native owner already built by the ordinary compiler.
        # A legitimate scoped display need not itself carry a full formula
        # owner. This adds proof without changing any scoped display byte.
        diagnostics["stage"] = "numeric_owner_inputs"
        full = numeric_projection["source_authority"]
        reconciled, activation_warnings = effective_definition(record.definition, state)
        raw_digest = numeric_value_digest(record.definition.to_dict())
        input_digest = numeric_value_digest(reconciled.to_dict())
        state_digest = numeric_value_digest(state)
        scoped_ac = authority.field_status("stats.armor_class")
        diagnostics["scoped_ac"] = {"status": code(scoped_ac.status), "reason": code(scoped_ac.reason)}
        ac = full.field_status("stats.armor_class")
        diagnostics["full_ac"] = {"status": code(ac.status), "reason": code(ac.reason)}
        bindings = {
            "activation": not activation_warnings,
            "revision": full.state_revision == authority.state_revision == record.state_record.revision,
            "state": full.state_digest == authority.state_digest == state_digest,
            "definition": full.definition_digest == authority.definition_digest == input_digest,
            "full_original": full.original_definition_digest in ("", raw_digest),
            "scoped_original": authority.original_definition_digest in ("", raw_digest),
            "numeric_input": numeric_value_digest(numeric_projection["source_authority_definition"].to_dict()) == input_digest,
            "source_snapshot": (type(full.source_snapshot_digest) is str and len(full.source_snapshot_digest) == 64
                and full.source_snapshot_digest == authority.source_snapshot_digest),
        }
        diagnostics["owner_bindings"] = bindings
        observe("numeric_owner_binding", all(bindings.values()))
        observe("numeric_owner_warnings", not any(row.get("code") in {
            "read_time_projection_failed", "transient_mechanics_projection_failed"}
            for row in numeric_projection["projection_warnings"]))
        observe("ac_recipe", ac.is_effective and ac.reason == "derived_from_qualified_native_recipe"
                 and type(ac.effective) is int and 0 <= ac.effective <= 100)
        displayed_ac = section["presentation"]["numeric_statuses"]["stats.armor_class"]
        observe("ac_display", displayed_ac["status"] == "VERIFIED" and displayed_ac["needs_repair"] is False
            and type(displayed_ac["effective"]) is int and displayed_ac["effective"] == ac.effective)
        observe("activation_marker", activation_marker_kind(state) == "valid_v1")
        analysis = analyze_activation(record.definition, state)
        observe("activation_rows", not analysis["blocked"] and not analysis["warnings"]
                 and all(row["source"] == "sqlite" and row["status"] == "exact"
                         for row in analysis["rows"]))
        # The explicit physical assignment lane has downstream effects outside
        # ordinary item metadata. It is intentionally outside this certificate.
        observe("assignment_absence", "artificer_assignments" not in state)
        raw_rows, rows, inventory = (record.definition.equipment_catalog,
                                    definition.equipment_catalog, state.get("inventory"))
        require("inventory_shape", type(inventory) is list and len(inventory) <= 512
                 and all(type(row) is dict for row in inventory))
        raw_lookup = {row["id"]: row for row in raw_rows}
        lookup = {row["id"]: row for row in rows}
        physical = {row.get("id"): row for row in inventory}
        require("identity_uniqueness", len(raw_lookup) == len(raw_rows) and len(lookup) == len(rows)
                 and len(physical) == len(inventory))
        linked, external_refs = set(), set()
        def referenced_values(value):
            if type(value) is str:
                external_refs.add(value)
            elif type(value) is dict:
                for key, child in value.items():
                    # References can be keyed maps as well as list values.
                    external_refs.add(key)
                    referenced_values(child)
            elif type(value) is list:
                for child in value:
                    referenced_values(child)
        for owner in (record.definition, definition):
            referenced_values({key: value for key, value in owner.to_dict().items()
                               if key not in {"equipment_catalog", "attacks"}})
            for attack in owner.attacks:
                linked.update(resolve_attack_linked_item_refs(attack,
                    inventory_lookup=physical, equipment_catalog_lookup=lookup))
        manager = section["manager"]
        manager_lookup = {row["id"]: row for row in manager["rows"]}
        # Structural metadata is closed, so unknown future effects cannot pass
        # just because today's ordinary effect projection drops them.
        metadata_fields = {"attunement", "base_item", "rarity", "type", "weight"}
        row_fields = {"id", "name", "default_quantity", "quantity", "weight", "notes", "tags",
            "systems_ref", "page_ref", "source_kind", "is_equipped", "is_attuned",
            "weapon_wield_mode", "is_currency_only", "currency", "equipped_state_explicit",
            "charges_current", "charges_max", "description_markdown"}
        physical_fields = {"id", "catalog_ref", "name", "quantity", "weight", "notes", "tags",
            "is_equipped", "is_attuned", "weapon_wield_mode", "charges_current", "charges_max"}
        certified = []
        diagnostics["stage"] = "candidate_consumers"
        for index, item in enumerate(inventory):
            diagnostics.update(stage="candidate_shape", candidate_index=index)
            diagnostics["candidate_count"] += 1
            candidate = {"index": index, "reasons": []}
            if index < 64:
                diagnostics["candidates"].append(candidate)
            identity = item.get("id")
            raw, projected, display = raw_lookup.get(identity), lookup.get(identity), manager_lookup.get(identity)
            candidate.update(raw_fields=fields(raw), projected_fields=fields(projected),
                physical_fields=fields(item), status=code(authority.status_for("item", identity)))
            for reason, valid in (
                ("catalog_missing", raw is not None and projected is not None),
                ("manager_missing", display is not None),
                ("linked_attack", identity not in linked),
                ("external_identity_reference", identity not in external_refs),
                ("physical_fields", not set(item) - physical_fields)):
                if not valid:
                    candidate["reasons"].append(reason)
            if raw is None or projected is None or display is None:
                continue
            for reason, valid in (
                ("physical_identity", item.get("catalog_ref") == identity),
                ("quantity", type(item.get("quantity")) is int and item["quantity"] == 1),
                ("equipped_type", type(item.get("is_equipped")) is bool),
                ("attunement", type(item.get("is_attuned")) is bool and not item["is_attuned"]),
                ("wield_mode", item.get("weapon_wield_mode") in (None, "")),
                ("charges", item.get("charges_current") is None and item.get("charges_max") is None),
                ("item_owner", authority.status_for("item", identity) == "VERIFIED"),
                ("item_effects", not authority.approved_payload("item", identity)),
                ("catalog_activation_type", not any(type(row[key]) is not bool for row in (raw, projected)
                    for key in ("is_equipped", "is_attuned") if key in row)),
                ("catalog_fields", not any(set(row) - row_fields for row in (raw, projected)))):
                if not valid:
                    candidate["reasons"].append(reason)
            ref = raw.get("systems_ref")
            if type(ref) is not dict or not ref.get("entry_key") or projected.get("systems_ref") != ref:
                candidate["reasons"].append("source_reference")
                continue
            if ref["entry_key"] in external_refs:
                candidate["reasons"].append("external_source_reference")
            diagnostics["stage"] = "candidate_source"
            entry = _current_systems_entry(campaign.slug, "systems", ref["entry_key"], systems_service)
            if (entry is None or entry.entry_type != "item" or type(entry.metadata) is not dict
                    or set(entry.metadata) - metadata_fields
                    or entry.metadata.get("attunement") is not None
                    or entry.metadata.get("base_item") is not None
                    or entry.metadata.get("type") is not None
                    or type(entry.metadata.get("rarity")) is not str):
                candidate["reasons"].append("neutral_source_metadata")
                continue
            diagnostics["stage"] = "candidate_support"
            support = describe_equipment_state_support(projected, item_catalog=item_catalog, entry=entry,
                trusted_source=("systems_key", entry.entry_key))
            if (not support.get("supports_equipped_state") or support.get("requires_attunement")
                    or support.get("is_weapon") or support.get("is_armor")
                    or support.get("supports_weapon_wield_mode") or display["supports_weapon_wield_mode"]
                    or display["requires_attunement"] or display["is_equipped"] != item["is_equipped"]):
                candidate["reasons"].append("neutral_display_support")
                continue
            if candidate["reasons"]:
                continue
            certified.append({"index": index, "id": identity, "is_equipped": item["is_equipped"],
                "source_entry_key": entry.entry_key,
                "source_digest": hashlib.sha256(_encode(entry.metadata).encode()).hexdigest()})
        observe("eligible_items", bool(certified))
        # Ready constraints independently prove the original complete state;
        # flags are restored to these original observations at consumption.
        diagnostics["stage"] = "state_basis"
        observe("state_basis", _basis(state, constraints["slot_plan"], constraints["max_hp"],
            constraints["resource_plan"], constraints["avatar_proof"]) == constraints["state_basis_digest"])
        if diagnostics["refusals"]:
            diagnostics["stage"] = diagnostics["refusals"][0]
            return None
        diagnostics.update(status="ready", stage="ready", certified_count=len(certified))
        return {"schema_version": 1, "kind": "source_neutral_equipped_v1",
            "armor_dependency": "no_retained_armor_model", "rows": certified,
            "constraints": deepcopy(constraints), "observation_basis": observation_basis}
    except (UnsupportedEquipment, AttributeError, KeyError, TypeError, ValueError) as error:
        diagnostics["exception_type"] = type(error).__name__
        return None


def overlay_dependency_manager(section, state, observation_basis, *, campaign, character):
    """Verify the detached delta and reduce only certified ordinary display rows."""
    from .prepared_character_writes import _basis, _FIELDS, _VERSION, _KIND
    from .prepared_character_store import _encode
    from .character_equipment_presentation import activation_display, manager_counts
    plan = section["dependency_plan"]
    _require(type(plan) is dict and set(plan) == {"schema_version", "kind", "armor_dependency",
        "rows", "constraints", "observation_basis"} and plan["schema_version"] == 1
        and plan["kind"] == "source_neutral_equipped_v1"
        and plan["armor_dependency"] == "no_retained_armor_model"
        and observation_basis is not None and plan["observation_basis"] == observation_basis)
    constraints = plan["constraints"]
    _require(type(constraints) is dict and set(constraints) == _FIELDS
        and type(constraints["schema_version"]) is int and constraints["schema_version"] == _VERSION
        and constraints["kind"] == _KIND and constraints["campaign_slug"] == campaign
        and constraints["character_slug"] == character)
    restored = json.loads(_encode(state))
    inventory = restored.get("inventory")
    _require(type(inventory) is list and len(inventory) <= 512
             and all(type(row) is dict for row in inventory))
    ids = [row.get("id") for row in inventory]
    _require(all(type(identity) is str and identity for identity in ids) and len(set(ids)) == len(ids))
    rows = plan["rows"]
    _require(type(rows) is list and 1 <= len(rows) <= 512)
    result = deepcopy(section["manager"])
    managers = {row["id"]: row for row in result["rows"]}
    indices, certified_ids = set(), set()
    for descriptor in rows:
        _require(type(descriptor) is dict and set(descriptor) == {
            "index", "id", "is_equipped", "source_entry_key", "source_digest"})
        index, identity = descriptor["index"], descriptor["id"]
        _require(type(index) is int and 0 <= index < len(inventory) and index not in indices
                 and type(identity) is str and identity not in certified_ids and identity in managers
                 and type(descriptor["is_equipped"]) is bool)
        item, display = inventory[index], managers[identity]
        _require(item.get("id") == item.get("catalog_ref") == identity
            and type(item.get("quantity")) is int and item["quantity"] == 1
            and type(item.get("is_equipped")) is bool and not display["requires_attunement"]
            and not display["supports_weapon_wield_mode"] and display["weapon_wield_mode"] == ""
            and display["is_equipped"] == descriptor["is_equipped"])
        indices.add(index)
        certified_ids.add(identity)
        activation = activation_display(item, requires_attunement=False,
            supports_weapon_wield_mode=False, resolved_weapon_wield_mode="",
            weapon_wield_mode_label=None)
        # Attunement, wield mode and every noncertified leaf remain basis-bound.
        display.update({key: activation[key] for key in ("is_equipped", "equipped_label")})
        item["is_equipped"] = descriptor["is_equipped"]
    _require(_basis(restored, constraints["slot_plan"], constraints["max_hp"],
        constraints["resource_plan"], constraints["avatar_proof"]) == constraints["state_basis_digest"])
    result.update(manager_counts(result["rows"], result["max_attuned_items"]))
    return check_manager(result)


def armor_display(value):
    """Retain exactly the fields consumed by the existing Equipment armor card."""
    _require(type(value) is dict and set(value) <= _NATIVE_ARMOR_KEYS)
    result = {key: child for key, child in value.items() if key in _ARMOR_KEYS}
    _check_armor(result)
    return result


def _check_armor(value):
    _require(type(value) is dict and set(value) <= _ARMOR_KEYS
             and {"available", "enabled", "hands", "feature_key", "label", "status_label",
                  "hands_label"} <= set(value)
             and type(value["available"]) is bool
             and (value["enabled"] is None or type(value["enabled"]) is bool)
             and all(type(value[key]) is str for key in _ARMOR_TEXT & value.keys()))
    hands = value["hands"]
    _require(type(hands) is dict and set(hands) == {"main-hand", "off-hand"})
    for row in hands.values():
        _require(type(row) is dict and set(row) == {"status", "reason"}
                 and all(type(child) is str for child in row.values()))
    if "defensive_field_temp_hp" in value:
        _require(value["defensive_field_temp_hp"] is None
                 or type(value["defensive_field_temp_hp"]) is int
                 and value["defensive_field_temp_hp"] >= 0)


def check_manager(manager):
    """Validate the ordinary manager's complete display output without permissions."""
    _require(type(manager) is dict and set(manager) == _MANAGER_KEYS
             and type(manager["rows"]) is list and len(manager["rows"]) <= 512)
    for key in ("attuned_count", "equipped_count", "max_attuned_items"):
        _require(type(manager[key]) is int and manager[key] >= 0)
    for key in ("at_attunement_limit", "over_attunement_limit"):
        _require(type(manager[key]) is bool)
    for key in ("equipment_item_refs", "attunable_item_refs"):
        _require(_text_list(manager[key]))
    refs, attunable = [], []
    for row in manager["rows"]:
        _require(type(row) is dict and set(row) == _ROW_TEXT | _ROW_BOOL
                 | {"quantity", "tags", "weapon_wield_options"}
                 and all(type(row[key]) is str for key in _ROW_TEXT)
                 and all(type(row[key]) is bool for key in _ROW_BOOL)
                 and type(row["quantity"]) is int and row["quantity"] >= 0
                 and _text_list(row["tags"]) and row["id"] and row["id"] not in refs
                 and type(row["weapon_wield_options"]) is list)
        for option in row["weapon_wield_options"]:
            _require(type(option) is dict and set(option) == {"value", "label"}
                     and all(type(child) is str for child in option.values()))
        refs.append(row["id"])
        if row["requires_attunement"]:
            attunable.append(row["id"])
    _require(manager["equipment_item_refs"] == refs and manager["attunable_item_refs"] == attunable
             and manager["attuned_count"] == sum(row["is_attuned"] for row in manager["rows"])
             and manager["equipped_count"] == sum(row["is_equipped"] for row in manager["rows"])
             and manager["over_attunement_limit"] == (manager["attuned_count"] > manager["max_attuned_items"])
             and manager["at_attunement_limit"] == (manager["attuned_count"] >= manager["max_attuned_items"]))
    return manager


def check_section(section):
    """Check the signed envelope before any selected display is consumed."""
    _require(type(section) is dict and set(section) == {
        "schema_version", "presentation", "manager", "avatar_variants", "dependency_plan"}
        and type(section["schema_version"]) is int and section["schema_version"] == SCHEMA_VERSION)
    selected = section["presentation"]
    _require(type(selected) is dict and set(selected) == set(PRESENTATION_FIELDS) | {
        "presentation_scope", "projection_fields", "death_save_summary", "divine_avatar_forms_state"}
        and selected["presentation_scope"] == "equipment"
        and selected["projection_fields"] == list(PRESENTATION_FIELDS)
        and type(selected["slug"]) is str and type(selected["name"]) is str
        and type(selected["state_revision"]) is int and selected["state_revision"] >= 0
        and type(selected["item_use_actions"]) is list and selected["item_use_actions"] == [])
    _check_armor(selected["arcane_armor_state"])
    check_manager(section["manager"])
    variants = section["avatar_variants"]
    _require(variants is None or type(variants) is dict and set(variants) == {"inactive", "active"}
             and all(type(patches) is list for patches in variants.values()))
    if variants is not None:
        # Use the existing patch grammar, which only permits presentation numeric
        # leaves. This never authorizes an item action or manager permission.
        from copy import deepcopy
        from .prepared_character_live import _variant_patches
        for patches in variants.values():
            _require(all(type(patch) is dict and type(patch.get("path")) is list
                         and patch["path"] and patch["path"][0] == "numeric_statuses"
                         for patch in patches))
            _variant_patches(deepcopy(selected), patches)
    _require(section["dependency_plan"] is None or type(section["dependency_plan"]) is dict)
    return section


def same_body(baseline, variant):
    """Every nonnumeric displayed field must be exactly equivalent across Avatar."""
    _require({key: value for key, value in baseline.items() if key != "numeric_statuses"}
             == {key: value for key, value in variant.items() if key != "numeric_statuses"})
