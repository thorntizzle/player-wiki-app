"""Worker-proved, closed LONG-rest effects; consumers evaluate plain JSON only.

The signed metadata capability is cross-bound to the v5 certificate.
It admits no extra mutable leaves and carries no request or source authority.
"""
from __future__ import annotations

import json

from flask import current_app, has_app_context, has_request_context

from . import character_state_service as native
from . import character_hit_dice, character_spell_slots, character_item_capabilities
from .character_request_context import _plain_recipe


POLICY_VERSION = "native-long-rest-independent-counters-v1"
_FIELDS = {"schema_version", "kind", "certificate_digest", "policy_version",
           "resources", "slots", "adjustments", "label", "skipped", "can_apply"}


def _capture(module, names):
    return tuple((name, value, value.__code__, value.__defaults__, value.__kwdefaults__,
                  _plain_recipe((value.__defaults__, value.__kwdefaults__)), value.__closure__,
                  tuple((cell, cell.cell_contents) for cell in value.__closure__ or ()))
                 for name in names for value in (vars(module)[name],))


# Only the qualified DND LONG-rest call graph. Unrelated action, defensive,
# spending and presentation helpers do not disable this capability.
_HELPERS = tuple((module, _capture(module, names)) for module, names in (
    (character_hit_dice, ("derive_hit_dice_max_pools", "_profile_class_rows",
        "_coerce_nonnegative_int", "_hit_die_faces_for_class_row", "_extract_faces",
        "_normalize_class_name", "normalize_verified_hit_dice_state_payload",
        "recover_verified_hit_dice_pools", "set_verified_hit_dice_current_values")),
    (character_spell_slots, ("expire_slot_grants", "qualified_slot_grants", "_grant_context",
        "_valid_grant", "slot_grant_id", "slot_value_digest", "grant_binding",
        "slot_pool_identity_conflicts", "_base_slot_pool_identities", "_is_slot_grant_status",
        "normalize_spell_slot_lane_id", "normalize_spell_slot_progression",
        "spell_slot_lanes_from_spellcasting", "spell_slot_lane_title_map",
        "bind_class_slot_observations", "spell_slot_contributions", "spell_slot_totals")),
    (character_item_capabilities, ("known_counter", "item_counter_rule",
        "qualified_hit_die_recovery_bonus", "qualified_item_capabilities", "active_clause",
        "_physical_rows", "_qualified_capability_physical_row", "_text", "_keys",
        "normalize_item_capabilities")),
    (native, ("deepcopy", "derive_hit_dice_max_pools", "recover_verified_hit_dice_pools",
        "set_verified_hit_dice_current_values", "profile_class_rows", "normalize_spell_slot_lane_id",
        "spell_slot_lane_title_map", "is_xianxia_system")),
))


def native_rest_policies(service):
    """Decline extension/monkeypatch rest semantics, as counter writers do."""
    if type(service) is not native.CharacterStateService:
        return False
    try:
        for name, declaration, function, code, defaults, keywords, values, closure, cells in native._NATIVE_CHECKED_REST_METHODS:
            actual = (vars(native.CharacterStateService.apply_rest).get("__wrapped__")
                      if name == "_apply_rest_body" else vars(native.CharacterStateService).get(name))
            if (actual is not declaration or name in vars(service) or function.__code__ is not code
                    or function.__defaults__ is not defaults or function.__kwdefaults__ is not keywords
                    or _plain_recipe(tuple((keywords or {}).items())) != _plain_recipe(values)
                    or function.__closure__ is not closure
                    or any(cell.cell_contents is not value for cell, value in cells)):
                return False
        for module, functions in _HELPERS:
            for name, function, code, defaults, keywords, values, closure, cells in functions:
                if (vars(module).get(name) is not function or function.__code__ is not code
                        or function.__defaults__ is not defaults or function.__kwdefaults__ is not keywords
                        or _plain_recipe((defaults, keywords)) != values or function.__closure__ is not closure
                        or any(cell.cell_contents is not value for cell, value in cells)):
                    return False
        return True
    except (AttributeError, TypeError, ValueError, RecursionError):
        return False


def _copy(value):
    from .prepared_character_writes import _canonical
    return json.loads(_canonical(value))


def _effects(plan, certificate, state):
    """Validate the full live basis before evaluating any rest leaf."""
    from .prepared_character_writes import _basis, _digest, _FIELDS as certificate_fields, _VERSION, _KIND
    if (type(plan) is not dict or set(plan) != _FIELDS
            or type(plan.get("schema_version")) is not int or plan["schema_version"] != 1
            or plan.get("kind") != "closed_native_long_rest"
            or plan.get("policy_version") != POLICY_VERSION
            or type(certificate) is not dict or set(certificate) != certificate_fields
            or type(certificate.get("schema_version")) is not int or certificate["schema_version"] != _VERSION
            or certificate.get("kind") != _KIND
            or certificate.get("avatar_proof") is not None
            or plan.get("certificate_digest") != _digest(certificate)
            or _basis(state, certificate["slot_plan"], certificate["max_hp"], certificate["resource_plan"])
                != certificate["state_basis_digest"]
            or state["vitals"]["current_hp"] <= 0
            or type(plan.get("resources")) is not list or type(plan.get("slots")) is not list
            or type(plan.get("adjustments")) is not dict or plan.get("label") != "Long Rest"
            or plan.get("skipped") != [] or plan.get("can_apply") is not True):
        return None
    resources = {entry["index"]: entry for entry in certificate["resource_plan"]}
    slots = {entry["index"]: entry for entry in certificate["slot_plan"]}
    proposed = _copy(state)
    changes = []
    seen = set()
    for entry in plan["resources"]:
        if (type(entry) is not dict or set(entry) != {"index", "id", "maximum", "label", "reset"}
                or type(entry["index"]) is not int or entry["index"] in seen
                or entry["index"] not in resources or type(entry["label"]) is not str):
            return None
        seen.add(entry["index"])
        binding = resources[entry["index"]]
        if (entry["id"] != binding["id"] or type(entry["maximum"]) is not int
                or entry["maximum"] != binding["max"]):
            return None
        row = state["resources"][entry["index"]]
        reset = entry["reset"]
        if reset == "unchanged" and type(reset) is str:
            value = row["current"]  # Never a worker-time captured current.
        elif type(reset) is int and 0 <= reset <= binding["max"]:
            value = reset
        else:
            return None
        proposed["resources"][entry["index"]]["current"] = value
        if row["current"] != value:
            changes.append(native.CharacterRestChange(entry["label"],
                f"{row['current']} / {entry['maximum']}", f"{value} / {entry['maximum']}"))
    seen = set()
    for entry in plan["slots"]:
        if (type(entry) is not dict or set(entry) != {"index", "label"}
                or type(entry["index"]) is not int or entry["index"] in seen
                or entry["index"] not in slots or type(entry["label"]) is not str):
            return None
        seen.add(entry["index"])
        binding = slots[entry["index"]]
        row = state["spell_slots"][entry["index"]]
        proposed["spell_slots"][entry["index"]]["used"] = 0
        if row["used"]:
            changes.append(native.CharacterRestChange(entry["label"],
                f"{binding['max'] - row['used']} available / {binding['max']}",
                f"{binding['max']} available / {binding['max']}"))
    if seen != set(slots):
        return None
    adjustments = _copy(plan["adjustments"])
    adjustments["current_hp"] = state["vitals"]["current_hp"]
    preview = native.CharacterRestPreview("long", plan["label"], changes, adjustments, [], True)
    return preview, proposed


def evaluate_rest_plan(plan, certificate, state, rest_type):
    """Shared preview/apply evaluator. Unsupported input has no effect."""
    if type(rest_type) is not str or rest_type.strip().lower() != "long":
        return None
    try:
        return _effects(plan, certificate, state)
    except (KeyError, AttributeError, IndexError, TypeError, ValueError, RecursionError):
        return None


def preview_rest_plan(plan, certificate, state, rest_type):
    result = evaluate_rest_plan(plan, certificate, state, rest_type)
    return result[0] if result is not None else None


def build_rest_plan(record, projection, certificate):
    """Prove native effect closure AFTER final supported-resource narrowing.

    Enumeration is independent of certificate membership: every native target
    is classified first. Full model and preview equality independently catch
    omitted effects, normalization, expiry, ordering and presentation drift.
    """
    from .prepared_character_writes import _digest, _canonical, _preservation
    from .character_source_authority import SourceAuthority
    from .character_service import validate_state
    if (not has_app_context() or has_request_context() or certificate is None
            or certificate.get("avatar_proof") is not None):
        return None
    service = current_app.extensions.get("character_state_service")
    authority = projection.get("source_authority")
    if (not native_rest_policies(service) or type(authority) is not SourceAuthority
            or authority.state_revision != record.state_record.revision):
        return None
    state, definition = record.state_record.state, record.definition
    try:
        if state["vitals"]["current_hp"] <= 0:
            return None
        resources, slots = [], []
        admitted_resources = {entry["index"]: entry for entry in certificate["resource_plan"]}
        admitted_slots = {entry["index"]: entry for entry in certificate["slot_plan"]}
        # Temporary capacity expiry is outside the initial counter scope.
        contributions = character_spell_slots.spell_slot_contributions(definition.spellcasting, state, authority)
        if (state.get(character_spell_slots.SLOT_GRANTS_KEY, []) != []
                or any(pool["source_kind"] != "class" or pool.get("needs_repair")
                       for pool in contributions)):
            return None
        for index, row in enumerate(state.get("resources", [])):
            status = authority.resource_status("resource", str(row.get("id") or ""))
            if not status.is_effective:
                # Unknown reset semantics are never an inertness proof.
                return None
            effective = {**row, **dict(status.effective or {})}
            if not service._should_reset_resource(effective, "long"):
                continue
            if index not in admitted_resources:
                # Non-admitted resetting targets must be a qualified no-op,
                # and remain baseline-bound by the certificate state basis.
                if service._reset_resource_value(effective) != row["current"]:
                    return None
                continue
            binding = admitted_resources[index]
            if effective.get("max") != binding["max"]:
                return None
            reset_kind = str(effective.get("reset_to") or "unchanged").strip().lower()
            if reset_kind == "unchanged":
                if "current" in (status.effective or {}) and status.effective["current"] != row["current"]:
                    return None
                reset = "unchanged"
            else:
                reset = service._reset_resource_value(effective)
                if type(reset) is not int or not 0 <= reset <= binding["max"]:
                    return None
            resources.append({"index": index, "id": binding["id"], "maximum": binding["max"],
                              "label": str(row.get("label") or "Resource"), "reset": reset})
        titles = character_spell_slots.spell_slot_lane_title_map(definition.spellcasting)
        for index, row in enumerate(state.get("spell_slots", [])):
            if index not in admitted_slots:
                return None  # Enumerate ALL native slot rows, even currently 0.
            binding = admitted_slots[index]
            label = f"{service._spell_level_label(binding['level'])} spell slots"
            if len(titles) > 1:
                label = f"{str(titles.get(binding['lane_id']) or 'Spell slots').strip()}: {label}"
            slots.append({"index": index, "label": label})
        # Independently qualify every HD target, and prove native recovery inert.
        if not service._hit_dice_authorized(definition, state, authority):
            return None
        # Enumerate all qualified item-reset counters, including already-full
        # counters: these leaves are outside the mask and must stay inert.
        for item, rule in service._rest_item_use_rows(definition, state, authority, "long"):
            if item["charges_current"] != rule["maximum"]:
                return None
        preview, modeled = service._rest_preview_with_state(record, "long", authority)
        if (preview.skipped or not preview.can_apply
                or _canonical(modeled.get("hit_dice")) != _canonical(state.get("hit_dice"))):
            return None
        plan = {"schema_version": 1, "kind": "closed_native_long_rest",
            "certificate_digest": _digest(certificate), "policy_version": POLICY_VERSION,
            "resources": resources, "slots": slots, "adjustments": preview.adjustments,
            "label": preview.label, "skipped": preview.skipped, "can_apply": preview.can_apply}
        evaluated = evaluate_rest_plan(plan, certificate, state, "long")
        if evaluated is None or evaluated[0] != preview or _canonical(evaluated[1]) != _canonical(modeled):
            return None
        validated = validate_state(definition, modeled, source_authority=authority, previous_state=state)
        _preservation(state, validated, definition, authority)
        if _canonical(validated) != _canonical(modeled):
            return None
        return plan
    except (KeyError, AttributeError, IndexError, TypeError, ValueError, RecursionError):
        return None
