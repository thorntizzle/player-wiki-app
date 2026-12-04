"""Opt-in prepared constraints and live player-notes writes.

Preparation proves a full native validation fixed point. A consuming write
preserves every other state value and changes only its explicit counter leaves.
The signed certificate carries neither actor permission nor SourceAuthority.
Unsupported cases decline before writing; persistence errors never replay.
"""
from __future__ import annotations

import hashlib
import json

from flask import current_app, g, has_app_context, has_request_context, request

# Retain the real partial app bootstrap once; never import or adopt a later app.
import sys as _inventory_sys
from types import ModuleType as _InventoryModuleType, FunctionType as _InventoryFunctionType
from ._native_read_policy import _capture_function_recipe
from ._native_read_policy import _function_recipe_matches as _inventory_recipe_matches
_INVENTORY_SYS_MODULES = _inventory_sys.modules
_INVENTORY_APP = _INVENTORY_SYS_MODULES.get("player_wiki.app")
_INVENTORY_PACKAGE = _INVENTORY_SYS_MODULES.get("player_wiki")
_INVENTORY_APP_NAMESPACE = (vars(_INVENTORY_APP)
    if type(_INVENTORY_APP) is _InventoryModuleType else None)
_INVENTORY_PACKAGE_NAMESPACE = (vars(_INVENTORY_PACKAGE)
    if type(_INVENTORY_PACKAGE) is _InventoryModuleType else None)


from . import auth, prepared_character_store as prepared, character_spell_slots as slot_rules
from .auth_store import (AuthStore, UserAccount, CampaignMembership, SessionRecord,
                         ApiTokenRecord, isoformat, utcnow)
from .character_models import CharacterDefinition, CharacterStateRecord
from .character_service import validate_state, CharacterStateValidationError
from .character_source_authority import SourceAuthority, numeric_value_digest
from .character_store import (CharacterStateStore, CharacterStateConflictError,
    CharacterStateUnavailableError, _UNPROTECTED_STATE_WRITE, source_writer_reserved)
from .character_request_context import (_checked_hp_bindings, _HP_RECORD_KINDS,
    before_state_observation_write, _plain_recipe)
from .prepared_character_runtime import _access_observation
from .db import get_db
from .prepared_character_resources import build_plan as build_resource_plan, checked_rows as checked_resources
from .divine_avatar_forms import (DIVINE_AVATAR_FORMS_STATE_KEY,
    _declares_divine_avatar_feature, _legacy_avatar_selection_rows,
    character_has_divine_avatar_forms, qualified_divine_avatar_capability,
    DIVINE_AVATAR_MECHANIC_KEY, DIVINE_AVATAR_MECHANIC_VERSION,
    AVATAR_OF_MOURNING_FORM_KEY, AVATAR_OF_MOURNING_FORM_VERSION,
    _mourning_transient_effects)
# Capture native rest helper identities before application extensions run.
from .prepared_character_rest import native_rest_policies as _rest_policies


_VERSION = 6
_KIND = "native_independent_counters_live_notes_fixed_point_v6"
_FIELDS = frozenset({"schema_version", "kind", "campaign_slug", "character_slug",
                     "definition_digest", "state_basis_digest", "max_hp", "slot_plan", "resource_plan",
                     "avatar_proof", "quantity_plan"})
_AVATAR_EFFECTS = {
    "effect_id": "divine_avatar_form:avatar_of_mourning@1",
    "ability_score_overrides": {"wis": 26},
    "stat_adjustments": {"armor_class": 4},
    "spellcasting_adjustments": {"save_dc": 3, "attack_bonus": 3},
}
_SLOT_FUNCTIONS = tuple((name, vars(slot_rules)[name], vars(slot_rules)[name].__code__,
    vars(slot_rules)[name].__defaults__, vars(slot_rules)[name].__kwdefaults__,
    _plain_recipe((vars(slot_rules)[name].__defaults__, vars(slot_rules)[name].__kwdefaults__)))
    for name in ("normalize_spell_slot_lane_id", "normalize_spell_slot_progression",
                 "spell_slot_lanes_from_spellcasting", "bind_class_slot_observations", "spell_slot_contributions"))
_STORE_METHODS = tuple((name, vars(CharacterStateStore)[name], vars(CharacterStateStore)[name].__code__)
    for name in ("replace_state", "_map_state", "get_state", "get_exact_state"))
_AUTH_METHODS = tuple((name, vars(AuthStore)[name], vars(AuthStore)[name].__code__)
    for name in ("get_character_assignment", "list_character_assignments_for_user",
                 "list_campaign_visibility_settings"))
_AUTH_FUNCTIONS = tuple((name, vars(auth)[name], vars(auth)[name].__code__)
    for name in ("get_current_user", "get_current_memberships", "get_auth_store",
                 "clear_campaign_visibility_cache", "get_campaign_access_facts",
                 "get_campaign_role", "get_campaign_visibility_settings",
                 "get_effective_campaign_visibility", "get_campaign_scope_visibility",
                 "can_access_campaign_scope", "can_access_own_character",
                 "can_edit_character", "has_session_mode_access"))


def _canonical(value):
    # Existing bounded builtin JSON admission distinguishes bool/int/float and
    # refuses arbitrary serialization/copy protocols and nonfinite numbers.
    return prepared._encode(value)


def _digest(value):
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _avatar_counter_kind(state, proof, maximum, plan, resource_plan):
    """Consume a signed mutation proof, never the prepared display variants."""
    from .prepared_character_live import recognized_avatar_counter_kind, LiveOverlayUnavailable
    capability = {"mechanic_key": DIVINE_AVATAR_MECHANIC_KEY,
        "mechanic_version": DIVINE_AVATAR_MECHANIC_VERSION,
        "form_key": AVATAR_OF_MOURNING_FORM_KEY, "form_version": AVATAR_OF_MOURNING_FORM_VERSION}
    bindings = {"max_hp": maximum, "slot_plan": plan, "resource_plan": []}
    expected = {"schema_version": 1, "kind": "native_avatar_positive_hp_class_slots_v1",
        "capability": capability, "effects_digest": _digest(_AVATAR_EFFECTS),
        "exhaustion_level": state.get("exhaustion_level", 0),
        "variant_bindings": {"inactive": bindings, "active": bindings}}
    if (resource_plan != [] or _canonical(proof) != _canonical(expected)
            or _canonical(_mourning_transient_effects()) != _canonical(_AVATAR_EFFECTS)):
        raise ValueError("Unsupported Avatar counter proof")
    try:
        return recognized_avatar_counter_kind(state)
    except LiveOverlayUnavailable:
        raise ValueError("Unsupported Avatar counter state") from None


def _basis(state, plan, maximum, resource_plan, avatar_proof=None):
    detached = json.loads(_canonical(state))
    if type(detached) is not dict or type(detached.get("vitals")) is not dict:
        raise ValueError("Unsupported vitals representation")
    for key in ("current_hp", "temp_hp"):
        value = detached["vitals"].get(key)
        if type(value) is not int or value < 0 or (key == "current_hp" and value > maximum):
            raise ValueError("Unsupported vitals representation")
        detached["vitals"][key] = None
    if type(plan) is not list or (plan and type(detached.get("spell_slots")) is not list):
        raise ValueError("Unsupported slot plan")
    indices, identities = set(), set()
    for entry in plan:
        if (type(entry) is not dict or set(entry) != {"index", "lane_id", "level", "max"}
                or type(entry["index"]) is not int or not 0 <= entry["index"] < len(detached["spell_slots"])
                or entry["index"] in indices or type(entry["lane_id"]) is not str
                or type(entry["level"]) is not int or not 1 <= entry["level"] <= 9
                or type(entry["max"]) is not int or entry["max"] < 0
                or (entry["lane_id"], entry["level"]) in identities):
            raise ValueError("Unsupported slot plan")
        row = detached["spell_slots"][entry["index"]]
        if (type(row) is not dict or set(row) not in (
                {"level", "max", "used"}, {"level", "max", "used", "slot_lane_id"})
                or type(row.get("level")) is not int or row["level"] != entry["level"]
                or type(row.get("max")) is not int or row["max"] != entry["max"]
                or type(row.get("slot_lane_id", "")) is not str
                or row.get("slot_lane_id", "") != entry["lane_id"]
                or type(row.get("used")) is not int or not 0 <= row["used"] <= entry["max"]):
            raise ValueError("Planned slot state changed")
        indices.add(entry["index"])
        identities.add((entry["lane_id"], entry["level"]))
        row["used"] = None
    notes = detached.get("notes")
    if type(notes) is not dict or type(notes.get("player_notes_markdown")) is not str:
        raise ValueError("Unsupported player notes representation")
    notes["player_notes_markdown"] = None
    checked_resources(detached, resource_plan)
    for entry in resource_plan:
        detached["resources"][entry["index"]]["current"] = None
    if avatar_proof is not None:
        _avatar_counter_kind(state, avatar_proof, maximum, plan, resource_plan)
        # Only the recognized v1 lifecycle can vary across the reusable proof.
        # Each action binds it exactly through _action_basis. Exhaustion stays
        # value-bound: absent and native-created zero have the same meaning,
        # but any changed level requires native validation/new preparation.
        features = detached.get("feature_states")
        if type(features) is dict:
            features.pop(DIVINE_AVATAR_FORMS_STATE_KEY, None)
            if not features:
                detached.pop("feature_states")
        detached["exhaustion_level"] = state.get("exhaustion_level", 0)
    return _digest(detached)


# Both Inventory consumers bind these exact providers at bootstrap. Each
# consumer still verifies its own full policy before using a signed plan.
_INVENTORY_STATE_BASIS_RECIPES = tuple(
    (_inventory_sys.modules[__name__], name, _capture_function_recipe(globals()[name]))
    for name in ("_basis", "_canonical", "_digest")
)


def _action_basis(state, slot_index=None, resource_index=None, *, player_notes=False, inventory_index=None):
    """A per-action delta proof, deliberately narrower than certificate BASIS."""
    detached = json.loads(_canonical(state))
    if inventory_index is not None:
        if slot_index is not None or resource_index is not None or player_notes:
            raise ValueError("Unsupported Inventory action combination")
        detached["inventory"][inventory_index]["quantity"] = None
    elif player_notes:
        if (slot_index is not None or resource_index is not None
                or type(detached.get("notes")) is not dict
                or type(detached["notes"].get("player_notes_markdown")) is not str):
            raise ValueError("Unsupported player notes action")
        detached["notes"]["player_notes_markdown"] = None
    elif resource_index is not None:
        detached["resources"][resource_index]["current"] = None
    elif slot_index is None:
        for key in ("current_hp", "temp_hp"):
            detached["vitals"][key] = None
    else:
        detached["spell_slots"][slot_index]["used"] = None
    return _digest(detached)


def _slot_plan(definition, state, authority):
    rows = state.get("spell_slots", [])
    if type(rows) is not list:
        return []
    # Count the actual native helper's normalized identity, including retained
    # unknown rows such as a string level. Do not certify an ambiguous selector.
    keys = [(slot_rules.normalize_spell_slot_lane_id(row.get("slot_lane_id")),
             int(row.get("level") or 0)) for row in rows]
    pools = slot_rules.spell_slot_contributions(definition.spellcasting, state, authority)
    pool_ids = [pool["id"] for pool in pools]
    result = []
    for index, row in enumerate(rows):
        lane, level = keys[index]
        if (type(row) is not dict or type(row.get("level")) is not int or not 1 <= level <= 9
                or type(row.get("slot_lane_id", "")) is not str
                or row.get("slot_lane_id", "") != lane
                or type(row.get("max")) is not int or row["max"] < 0
                or type(row.get("used")) is not int or not 0 <= row["used"] <= row["max"]
                or keys.count((lane, level)) != 1 or pool_ids.count(lane) != 1):
            continue
        pool = next(pool for pool in pools if pool["id"] == lane)
        slots = [slot for slot in pool["slots"] if slot["level"] == level]
        status = authority.resource_status("spell_slot", f"{lane}:{level}")
        if (pool["source_kind"] != "class" or pool.get("needs_repair") is not False
                or len(slots) != 1 or slots[0].get("can_edit") is not True
                or slots[0].get("is_granted") is not False
                or not status.is_effective or type(status.effective) is not dict
                or type(status.effective.get("max")) is not int
                or status.effective["max"] != row["max"] or slots[0]["max"] != row["max"]):
            continue
        result.append({"index": index, "lane_id": lane, "level": level, "max": row["max"]})
    return result


def _avatar_absent(definition, source_definition, state, projection, authority):
    features = state.get("feature_states", {})
    if type(features) is not dict or DIVINE_AVATAR_FORMS_STATE_KEY in features:
        return False
    # Numeric-only and whole-mechanics producers expose different display
    # fields. Qualification uses the actual reconciled definition below, never
    # a fabricated field or an assumed presentation-only output.
    transient = projection.get("transient_effects")
    avatar = projection.get("divine_avatar_forms_state")
    if (type(transient) is not dict or bool(transient)
            or (avatar is not None and (type(avatar) is not dict or avatar.get("available") is not False))):
        return False
    return (not character_has_divine_avatar_forms(definition)
        and not character_has_divine_avatar_forms(source_definition)
        and not _legacy_avatar_selection_rows(definition)
        and not any(_declares_divine_avatar_feature(feature) for feature in definition.features)
        and not qualified_divine_avatar_capability(source_definition, authority))


def _preservation(prior, result, definition, authority=None):
    # These genuine no-intent branches require exact subtree preservation and
    # consume no source authority. Preparation also invokes them with its real
    # authority; the dedicated writer does not manufacture an adapter.
    from .character_spell_slots import validate_slot_grant_transition
    from .character_item_casting import validate_transition as storage
    from .character_item_prepared import validate_transition as ammunition
    from .character_item_actions import validate_transition as item_action
    from .character_artificer_assignments import validate_transition as assignment
    validate_slot_grant_transition(prior, result, definition, authority, None)
    storage(prior, result, definition, authority, None)
    ammunition(prior, result, definition, authority, None)
    item_action(prior, result, definition, authority, None)
    assignment(prior, result, definition, authority, None)


def _build_avatar_counter_proof(record, projection, authority, maximum, plan, avatar_capability):
    """Prove the closed v1 footprint against actual native numeric authorities.

    The display capability contributes only its source/version identity. HP and
    ordinary slot limits come independently from current and durable numeric
    binding of the actual saved state, never from display patches or a fabricated
    activation. This known footprint changes Wisdom/AC/spell metrics, not HP or
    class slot capacity. Resources (including indirect Wisdom formulas) and rest
    remain native until their own variant invariants are proved. Exhaustion is
    bound to its actual worker value; this proves no invariance across levels.
    """
    basis = projection.get("_avatar_preparation_basis")
    if type(basis) is not dict or type(avatar_capability) is not dict:
        return None
    durable = basis.get("durable_authority")
    source = basis.get("authority")
    source_definition = basis.get("definition")
    if type(durable) is not SourceAuthority or type(source) is not SourceAuthority:
        return None
    capability = qualified_divine_avatar_capability(source_definition, source)
    if (not capability or set(avatar_capability) != {
            "schema_version", "mechanic_key", "mechanic_version", "form_key",
            "form_version", "max_hp", "variants"}
            or type(avatar_capability.get("schema_version")) is not int
            or avatar_capability["schema_version"] != 1
            or any(type(avatar_capability.get(key)) is not type(value)
                   or avatar_capability[key] != value for key, value in capability.items())
            or type(avatar_capability.get("variants")) is not dict
            or set(avatar_capability["variants"]) != {"inactive", "active"}
            or type(avatar_capability.get("max_hp")) is not int
            or avatar_capability["max_hp"] != maximum):
        return None
    state = record.state_record.state
    context = source._numeric_context(source_definition, state, formula_scope="durable")
    hp = durable.field_status("stats.max_hp")
    if (not context["valid"] or context["blocked"]
            or durable.state_revision != record.state_record.revision
            or durable.state_digest != authority.state_digest
            or durable.definition_digest != authority.definition_digest
            or not hp.is_effective or type(hp.effective) is not int or hp.effective != maximum
            or _canonical(_mourning_transient_effects()) != _canonical(_AVATAR_EFFECTS)
            or _canonical(_slot_plan(record.definition, state, durable)) != _canonical(plan)):
        return None
    bindings = {"max_hp": maximum, "slot_plan": plan, "resource_plan": []}
    proof = {"schema_version": 1, "kind": "native_avatar_positive_hp_class_slots_v1",
        "capability": capability, "effects_digest": _digest(_AVATAR_EFFECTS),
        "exhaustion_level": state.get("exhaustion_level", 0),
        "variant_bindings": {"inactive": bindings, "active": bindings}}
    kind = _avatar_counter_kind(state, proof, maximum, plan, [])
    if _canonical(projection.get("transient_effects")) != _canonical(
            _AVATAR_EFFECTS if kind == "active" else {}):
        return None
    return proof


def build_constraints(record, projection, *, systems_service=None, campaign_page_records=None,
                      avatar_capability=None):
    """Certify an actual durable state using the worker's FULL native output."""
    if not has_app_context() or has_request_context():
        return None
    if (type(record) is not _HP_RECORD_KINDS[0]
            or type(record.state_record) is not _HP_RECORD_KINDS[1]
            or type(record.definition) is not CharacterDefinition
            or record.definition.system != "DND-5E" or record.definition.status != "active"
            or type(projection) is not dict):
        return None
    authority = projection.get("source_authority")
    state, definition = record.state_record.state, record.definition
    if (type(authority) is not SourceAuthority
            or authority.state_revision != record.state_record.revision):
        return None
    try:
        _canonical(definition.to_dict())
        _canonical(state)
        from .character_equipment_activation import effective_definition
        reconciled, _warnings = effective_definition(definition, state)
        if (authority.state_digest != numeric_value_digest(state)
                or numeric_value_digest(reconciled.to_dict()) != authority.definition_digest):
            return None
        avatar_absent = _avatar_absent(definition, reconciled, state, projection, authority)
        warnings = projection.get("projection_warnings")
        if (type(warnings) is not list or any(type(row) is not dict
                or type(row.get("code")) is not str or row["code"] in {
                    "read_time_projection_failed", "transient_mechanics_projection_failed"}
                for row in warnings)):
            return None
        hp = authority.field_status("stats.max_hp")
        if not hp.is_effective or type(hp.effective) is not int or hp.effective < 1:
            return None
        validated = validate_state(definition, state, source_authority=authority, previous_state=state)
        _preservation(state, validated, definition, authority)
        if _canonical(validated) != _canonical(state):
            return None
        plan = _slot_plan(definition, state, authority)
        avatar_proof = (None if avatar_absent else _build_avatar_counter_proof(
            record, projection, authority, hp.effective, plan, avatar_capability))
        if not avatar_absent and avatar_proof is None:
            return None
        resources = (build_resource_plan(reconciled, state, authority,
            systems_service=systems_service, campaign_page_records=campaign_page_records)
            if avatar_absent else [])
        basis = _basis(state, plan, hp.effective, resources, avatar_proof)
        return {"schema_version": _VERSION, "kind": _KIND,
            "campaign_slug": definition.campaign_slug, "character_slug": definition.character_slug,
            "definition_digest": _digest(definition.to_dict()), "state_basis_digest": basis,
            "max_hp": hp.effective, "slot_plan": plan, "resource_plan": resources,
            "avatar_proof": avatar_proof, "quantity_plan": None}
    except (TypeError, ValueError, RecursionError):
        return None


def _configuration(campaign, character):
    config = current_app.config
    campaigns, characters = (config.get("PREPARED_CHARACTER_CAMPAIGNS", ()),
                             config.get("PREPARED_CHARACTER_SLUGS", ()))
    if (config.get("PREPARED_CHARACTER_WRITES") is not True
            or config.get("PREPARED_CHARACTER_READS") is not True
            or type(campaigns) not in (list, tuple) or type(characters) not in (list, tuple)
            or not campaigns or not characters
            or any(type(value) is not str for value in (*campaigns, *characters))
            or campaign not in campaigns or character not in characters):
        return None
    return tuple(campaigns), tuple(characters)


def _native_policies(service):
    from .character_state_service import CharacterStateService
    if (type(service) is not CharacterStateService
            or not _checked_hp_bindings(service, current_app.extensions.get("_native_checked_hp_authority_recipe"))):
        return False
    state_store = vars(service).get("state_store")
    auth_store = current_app.extensions.get("auth_store")
    if type(state_store) is not CharacterStateStore or type(auth_store) is not AuthStore:
        return False
    for receiver, kind, methods in ((state_store, CharacterStateStore, _STORE_METHODS),
                                    (auth_store, AuthStore, _AUTH_METHODS)):
        if (any(name in vars(kind) for name in ("__getattribute__", "__getattr__", "__setattr__"))
                or any(name in vars(receiver) or vars(kind).get(name) is not function
               or function.__code__ is not code for name, function, code in methods)):
            return False
    return (all(vars(auth).get(name) is function and function.__code__ is code
                for name, function, code in _AUTH_FUNCTIONS)
            and _native_slot_policies(service) and _native_resource_policies(service))


def _native_resource_policies(service):
    from . import character_state_service as state_service
    kind = state_service.CharacterStateService
    try:
        for name, declaration, function, code, defaults, keywords, values, closure, cells in state_service._NATIVE_CHECKED_RESOURCE_METHODS:
            actual = (vars(kind.update_resource).get("__wrapped__")
                      if name == "_update_resource_body" else vars(kind).get(name))
            if (actual is not declaration or name in vars(service) or function.__code__ is not code
                    or function.__defaults__ is not defaults or function.__kwdefaults__ is not keywords
                    or _plain_recipe(tuple((keywords or {}).items())) != _plain_recipe(values)
                    or function.__closure__ is not closure
                    or any(cell.cell_contents is not value for cell, value in cells)):
                return False
        return True
    except (TypeError, ValueError, RecursionError):
        return False


def _native_inventory_quantity_policies(service):
    """Prove only the ordinary quantity recipe, without widening counter policies."""
    from . import character_state_service as state_service
    kind = state_service.CharacterStateService
    try:
        for name, declaration, function, code, defaults, keywords, values, closure, cells in state_service._NATIVE_CHECKED_INVENTORY_QUANTITY_METHODS:
            actual = (vars(kind.update_inventory_quantity).get("__wrapped__")
                      if name == "_update_inventory_quantity_body" else vars(kind).get(name))
            if (actual is not declaration or name in vars(service) or function.__code__ is not code
                    or function.__defaults__ is not defaults or function.__kwdefaults__ is not keywords
                    or _plain_recipe(tuple((keywords or {}).items())) != _plain_recipe(values)
                    or function.__closure__ is not closure
                    or any(cell.cell_contents is not value for cell, value in cells)):
                return False
        return True
    except (TypeError, ValueError, RecursionError):
        return False


def _native_notes_policies(service):
    from . import character_state_service as state_service
    kind = state_service.CharacterStateService
    try:
        for name, declaration, function, code, defaults, keywords, values, closure, cells in state_service._NATIVE_CHECKED_NOTES_METHODS:
            actual = (vars(kind.update_player_notes).get("__wrapped__")
                      if name == "_update_player_notes_body" else vars(kind).get(name))
            if (actual is not declaration or name in vars(service) or function.__code__ is not code
                    or function.__defaults__ is not defaults or function.__kwdefaults__ is not keywords
                    or _plain_recipe(tuple((keywords or {}).items())) != _plain_recipe(values)
                    or function.__closure__ is not closure
                    or any(cell.cell_contents is not value for cell, value in cells)):
                return False
        sanitizer, code = state_service._NATIVE_CHECKED_NOTES_SANITIZER
        return state_service.sanitize_rich_markdown is sanitizer and sanitizer.__code__ is code
    except (TypeError, ValueError, RecursionError):
        return False


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate state object key")
        result[key] = value
    return result


def _native_slot_policies(service):
    from . import character_state_service as state_service
    kind = state_service.CharacterStateService
    try:
        for name, function, code, defaults, keywords, values, closure, cells in state_service._NATIVE_CHECKED_SLOT_METHODS:
            actual = (vars(kind.update_spell_slots).get("__wrapped__")
                      if name == "_update_spell_slots_body" else vars(kind).get(name))
            if (actual is not function or name in vars(service) or function.__code__ is not code
                    or function.__defaults__ is not defaults or function.__kwdefaults__ is not keywords
                    or _plain_recipe(tuple((keywords or {}).items())) != _plain_recipe(values)
                    or function.__closure__ is not closure
                    or any(cell.cell_contents is not value for cell, value in cells)):
                return False
        for name, function, code, defaults, keywords, values in _SLOT_FUNCTIONS:
            if (vars(slot_rules).get(name) is not function or function.__code__ is not code
                    or function.__defaults__ is not defaults or function.__kwdefaults__ is not keywords
                    or _plain_recipe((defaults, keywords)) != values):
                return False
        return state_service.normalize_spell_slot_lane_id is slot_rules.normalize_spell_slot_lane_id
    except (TypeError, ValueError, RecursionError):
        return False


def _fresh_access(connection, campaign, character, actor_id):
    observation = _access_observation(connection, campaign)
    if observation is None or not observation[-2] or not observation[-1]:
        raise CharacterStateConflictError("Character access or active Session changed before saving.")
    user = auth.get_current_user()
    if type(user) is not UserAccount or user.id != actor_id:
        raise CharacterStateConflictError("Character actor changed before saving.")
    auth.clear_campaign_visibility_cache(campaign)
    if (not (auth.can_access_campaign_scope(campaign, "characters")
             or auth.can_access_own_character(campaign, character))
            or not auth.has_session_mode_access(campaign, character)):
        raise CharacterStateConflictError("Character access changed before saving.")
    return observation


def _counter_context(service, record, *, expected_revision, updated_by_user_id, endpoint, notes_only=False):
    """Current preimage/access, plus signed numeric facts for counter routes."""
    if (not has_request_context() or request.method != "POST"
            or request.endpoint != endpoint
            or type(record) is not _HP_RECORD_KINDS[0]
            or type(record.state_record) is not _HP_RECORD_KINDS[1]
            or type(record.definition) is not CharacterDefinition
            or record.definition.system != "DND-5E" or record.definition.status != "active"
            or type(expected_revision) is not int or expected_revision < 1
            or type(updated_by_user_id) is not int or updated_by_user_id < 1):
        return None
    campaign, character = record.definition.campaign_slug, record.definition.character_slug
    configuration = _configuration(campaign, character)
    if (configuration is None or not _native_policies(service)
            or (notes_only and not _native_notes_policies(service))):
        return None
    source = getattr(g, "current_auth_source", None)
    credential = (getattr(g, "current_session_record", None) if source == "browser_session"
                  else getattr(g, "current_api_token_record", None) if source == "api_token" else None)
    if not ((source == "browser_session" and type(credential) is SessionRecord)
            or (source == "api_token" and type(credential) is ApiTokenRecord)):
        return None
    memberships = getattr(g, "current_memberships", None)
    if (type(getattr(g, "current_user", None)) is not UserAccount
            or type(getattr(g, "authenticated_user", None)) is not UserAccount
            or type(memberships) is not list
            or any(type(row) is not CampaignMembership for row in memberships)):
        return None
    admission = getattr(g, "character_session_admission", None)
    if notes_only and admission is None:
        from .prepared_character_runtime import participating_write_request
        if not participating_write_request(campaign, character):
            return None
    from .character_session_admission import validate_session_admission
    validate_session_admission(admission, campaign, character,
        request_identity=request._get_current_object(), user_id=updated_by_user_id, issuance_state=g)
    if getattr(g, "character_session_mutation_started", None) is not True:
        return None
    connection = get_db()
    if not source_writer_reserved(connection):
        return None
    certificate = (None if notes_only else
                   prepared.read_section(connection, campaign, character, "write_constraints"))
    token = prepared.current_token(connection, campaign, character)
    if token is None:
        return None
    if not notes_only and (type(certificate) is not dict or set(certificate) != _FIELDS
            or type(certificate.get("schema_version")) is not int
            or certificate["schema_version"] != _VERSION or certificate.get("kind") != _KIND
            or certificate.get("campaign_slug") != campaign or certificate.get("character_slug") != character
            or type(certificate.get("max_hp")) is not int or certificate["max_hp"] < 1
            or any(type(certificate[key]) is not str or len(certificate[key]) != 64
                   or any(char not in "0123456789abcdef" for char in certificate[key])
                   for key in ("definition_digest", "state_basis_digest"))):
        return None
    row = connection.execute("""SELECT revision,state_json FROM main.character_state
        WHERE campaign_slug=? AND character_slug=?""", (campaign, character)).fetchone()
    if row is None or row["revision"] != expected_revision or expected_revision != record.state_record.revision:
        return None
    try:
        state = json.loads(row["state_json"], object_pairs_hook=_unique_object)
        if type(state) is not dict or _canonical(state) != _canonical(record.state_record.state):
            return None
        if notes_only:
            if (type(state.get("notes")) is not dict
                    or type(state["notes"].get("player_notes_markdown")) is not str):
                return None
        elif (_digest(record.definition.to_dict()) != certificate["definition_digest"]
                or _basis(state, certificate["slot_plan"], certificate["max_hp"], certificate["resource_plan"],
                          certificate["avatar_proof"])
                    != certificate["state_basis_digest"]):
            return None
    except (TypeError, ValueError, RecursionError):
        return None
    # Full Character edits remain available after the campaign Session ends.
    # Decline before any prepared effect; the ordinary route retains its own
    # Session-origin gate. Invalid access observations still fail closed below.
    initial_access = _access_observation(connection, campaign)
    if initial_access is not None and not initial_access[-1]:
        return None
    access = _fresh_access(connection, campaign, character, updated_by_user_id)
    return connection, certificate, token, state, configuration, access


def _persist_counter(service, record, context, proposed, *, expected_revision,
                     updated_by_user_id, slot_index=None, resource_index=None, player_notes=False,
                     rest_plan=None, inventory_index=None):
    """Persist one admitted counter action or the native player-notes string."""
    connection, certificate, token, state, configuration, access = context
    campaign, character = record.definition.campaign_slug, record.definition.character_slug
    if slot_index is not None and (type(slot_index) is not int or not any(
            entry["index"] == slot_index for entry in certificate["slot_plan"])):
        raise CharacterStateConflictError("The prepared slot target changed.")
    if resource_index is not None and (slot_index is not None or type(resource_index) is not int or not any(
            entry["index"] == resource_index for entry in certificate["resource_plan"])):
        raise CharacterStateConflictError("The prepared resource target changed.")
    if inventory_index is not None:
        # Resolve only the retained authentic completed app's raw namespace.
        quantity_app_namespace = (_INVENTORY_APP_NAMESPACE
            if _INVENTORY_APP_NAMESPACE is not None and _INVENTORY_PACKAGE_NAMESPACE is not None
            and _inventory_sys.modules is _INVENTORY_SYS_MODULES
            and _INVENTORY_SYS_MODULES.get("player_wiki.app") is _INVENTORY_APP
            and _INVENTORY_SYS_MODULES.get("player_wiki") is _INVENTORY_PACKAGE
            and vars(_INVENTORY_APP) is _INVENTORY_APP_NAMESPACE
            and vars(_INVENTORY_PACKAGE) is _INVENTORY_PACKAGE_NAMESPACE
            and _INVENTORY_PACKAGE_NAMESPACE.get("app") is _INVENTORY_APP else None)
        quantity_original_module = globals().get("_INVENTORY_ORIGINAL_QUANTITY_MODULE")
        quantity_module = (quantity_app_namespace.get("_native_inventory_quantity_write_module")
            if quantity_app_namespace is not None else None)
        quantity_namespace = None
        if (type(quantity_original_module) is _InventoryModuleType
                and quantity_module is quantity_original_module
                and type(quantity_module) is _InventoryModuleType
                and _INVENTORY_SYS_MODULES.get("player_wiki.prepared_character_inventory_writes") is quantity_module
                and _INVENTORY_PACKAGE_NAMESPACE.get("prepared_character_inventory_writes") is quantity_module):
            quantity_namespace = vars(quantity_module)
            if (quantity_namespace.get("_OWN_MODULE") is not quantity_module
                    or quantity_namespace.get("_OWN_NAMESPACE") is not quantity_namespace):
                quantity_namespace = None
        quantity_original = None
        if quantity_namespace is not None:
            quantity_records = quantity_namespace.get("_ORIGINAL_SELF_RECIPES")
            if type(quantity_records) is tuple and quantity_records is quantity_namespace.get("_SELF_RECIPES"):
                quantity_originals = [row[1] for row in quantity_records
                    if type(row) is tuple and len(row) == 2 and type(row[0]) is str
                    and row[0] == "check_persistence"]
                if len(quantity_originals) == 1:
                    quantity_original = quantity_originals[0]
        quantity_abi = (quantity_app_namespace.get("_NATIVE_INVENTORY_QUANTITY_PERSIST")
            if quantity_namespace is not None else None)
        quantity_callback = None
        quantity_callback_ready = False
        if (type(quantity_original) is tuple and len(quantity_original) == 8
                and quantity_original[5] is quantity_namespace
                and type(quantity_original[0]) is _InventoryFunctionType):
            quantity_callback = quantity_original[0]
            quantity_callback_ready = (quantity_namespace.get("check_persistence") is quantity_callback
                and type(quantity_abi) is tuple and len(quantity_abi) == 6 and quantity_abi[0] is quantity_module
                and quantity_abi[1] is quantity_callback and quantity_abi[2] is quantity_original[1]
                and quantity_abi[3] is quantity_original[2] and quantity_abi[4] is quantity_original[3]
                and quantity_abi[5] is quantity_original
                and _inventory_recipe_matches(quantity_original, quantity_callback))
        if slot_index is not None or resource_index is not None or player_notes or rest_plan is not None:
            raise CharacterStateConflictError("The prepared Inventory action cannot combine counters.")
        if not quantity_callback_ready:
            raise CharacterStateConflictError("The prepared Inventory persistence recipe changed.")
        check_persistence = quantity_callback
        check_persistence(service, record, certificate, state, proposed, inventory_index, expected_revision)
        strict_delta = (_action_basis(state, inventory_index=inventory_index)
            == _action_basis(proposed, inventory_index=inventory_index))
        # Old authority certifies the exact old frame. Restore only in a detached
        # comparison copy; the proposed quantity is what the CAS persists.
        comparison = json.loads(_canonical(proposed))
        comparison["inventory"][inventory_index]["quantity"] = state["inventory"][inventory_index]["quantity"]
    elif rest_plan is not None:
        from .prepared_character_rest import evaluate_rest_plan
        evaluated = evaluate_rest_plan(rest_plan, certificate, state, "long")
        strict_delta = (slot_index is None and resource_index is None and not player_notes
            and evaluated is not None and _canonical(evaluated[1]) == _canonical(proposed)
            and _rest_action_basis(state, rest_plan) == _rest_action_basis(proposed, rest_plan))
    else:
        strict_delta = (_action_basis(state, slot_index, resource_index, player_notes=player_notes)
            == _action_basis(proposed, slot_index, resource_index, player_notes=player_notes))
    if (not strict_delta or (not player_notes and _basis(
            comparison if inventory_index is not None else proposed, certificate["slot_plan"],
            certificate["max_hp"], certificate["resource_plan"], certificate["avatar_proof"])
            != certificate["state_basis_digest"])):
        raise CharacterStateConflictError("The prepared counter action changed unrelated state.")
    _preservation(state, proposed, record.definition)
    if inventory_index is not None:
        check_persistence(service, record, certificate, state, proposed, inventory_index, expected_revision)
    if (_configuration(campaign, character) != configuration or not _native_policies(service)
            or (player_notes and not _native_notes_policies(service))
            or (rest_plan is not None and not _native_rest_policies(service))
            or prepared.current_token(connection, campaign, character) != token
            or _fresh_access(connection, campaign, character, updated_by_user_id) != access):
        raise CharacterStateConflictError("Prepared Character inputs or access changed before saving.")
    before_state_observation_write(service)
    from .prepared_character_runtime import close_prepared_write_context
    close_prepared_write_context(campaign, character)
    now = isoformat(utcnow())
    cursor = connection.execute(f"""UPDATE main.character_state
        SET revision=revision+1,state_json=?,updated_at=?,updated_by_user_id=?
        WHERE campaign_slug=? AND character_slug=? AND revision=? AND {_UNPROTECTED_STATE_WRITE}""",
        (json.dumps(proposed, sort_keys=True), now, updated_by_user_id, campaign, character,
         expected_revision, campaign, character))
    if cursor.rowcount != 1:
        available = connection.execute(f"""SELECT EXISTS(SELECT 1 FROM main.character_state
            WHERE campaign_slug=? AND character_slug=?) AND ({_UNPROTECTED_STATE_WRITE})""",
            (campaign, character, campaign, character)).fetchone()[0]
        error = CharacterStateConflictError if available else CharacterStateUnavailableError
        raise error("Character state changed before the prepared state action.")
    # Every operation after UPDATE either returns its outcome or raises. Never
    # fall back after an uncertain/committed persistence effect.
    stored = connection.execute("""SELECT campaign_slug,character_slug,revision,state_json,
        updated_at,updated_by_user_id FROM main.character_state
        WHERE campaign_slug=? AND character_slug=?""", (campaign, character)).fetchone()
    result = service.state_store._map_state(stored)
    if type(result) is not CharacterStateRecord:
        raise RuntimeError("Character state disappeared after the prepared state action")
    g.prepared_character_write = True
    return result


def _native_rest_policies(service):
    return _rest_policies(service)


def _rest_action_basis(state, plan):
    """One exact multi-leaf delta, excluding HP, HD, items and every other leaf."""
    detached = json.loads(_canonical(state))
    for entry in plan["resources"]:
        detached["resources"][entry["index"]]["current"] = None
    for entry in plan["slots"]:
        detached["spell_slots"][entry["index"]]["used"] = None
    return _digest(detached)


def try_write_rest(service, record, rest_type, *, expected_revision, current_hp=None,
                   hit_dice_current=None, updated_by_user_id=None):
    """One Session LONG-rest CAS, with every unsupported decline before UPDATE."""
    if (type(rest_type) is not str or rest_type != "long"
            or not has_request_context() or request.endpoint != "character_session_rest"
            or not _native_rest_policies(service)
            or type(current_hp) not in (type(None), int, str)
            or type(hit_dice_current) not in (type(None), dict)):
        return None
    context = _counter_context(service, record, expected_revision=expected_revision,
        updated_by_user_id=updated_by_user_id, endpoint="character_session_rest")
    if context is None:
        return None
    connection, certificate, _token, state, _configuration_value, _access = context
    metadata = prepared.read_section(connection, record.definition.campaign_slug,
        record.definition.character_slug, "metadata")
    if type(metadata) is not dict:
        return None
    plan = metadata.get("rest_plan")
    from .prepared_character_rest import evaluate_rest_plan
    evaluated = evaluate_rest_plan(plan, certificate, state, rest_type)
    if evaluated is None:
        return None
    proposed = evaluated[1]
    try:
        # Optional adjustment inputs must parse through the native scalar and
        # HD normalization helpers and be a true no-op on this current state.
        adjusted = json.loads(_canonical(proposed))
        if current_hp is not None and str(current_hp).strip() != "":
            service._apply_vitals_update(adjusted, current_hp=current_hp)
        if hit_dice_current is not None:
            from .character_hit_dice import set_verified_hit_dice_current_values
            pools = evaluated[0].adjustments.get("hit_dice", {}).get("pools", [])
            faces = {pool["faces"] for pool in pools}
            if any(type(key) is not int or key not in faces or type(value) not in (int, str)
                   for key, value in hit_dice_current.items()):
                return None
            adjusted = set_verified_hit_dice_current_values(record.definition, adjusted,
                hit_dice_current, faces)
        if _canonical(adjusted) != _canonical(proposed):
            return None
        _preservation(state, proposed, record.definition)
    except (KeyError, AttributeError, IndexError, TypeError, ValueError, RecursionError):
        return None
    return _persist_counter(service, record, context, proposed,
        expected_revision=expected_revision, updated_by_user_id=updated_by_user_id,
        rest_plan=plan)


def try_write_player_notes(service, record, *, expected_revision, notes_markdown,
                           updated_by_user_id=None):
    """A native sanitized text edit consumes no numeric authority certificate."""
    if type(notes_markdown) is not str:
        return None
    context = _counter_context(service, record, expected_revision=expected_revision,
        updated_by_user_id=updated_by_user_id, endpoint="character_session_notes", notes_only=True)
    if context is None:
        return None
    state = context[3]
    try:
        # No-intent custody checks must accept the untouched preimage before
        # invoking the native edit. Unsupported ledger shapes remain native.
        _preservation(state, state, record.definition)
    except (TypeError, ValueError, KeyError, AttributeError, RecursionError):
        return None
    proposed = json.loads(_canonical(state))
    service._apply_player_notes_update(proposed, notes_markdown=notes_markdown)
    return _persist_counter(service, record, context, proposed,
        expected_revision=expected_revision, updated_by_user_id=updated_by_user_id,
        player_notes=True)


def try_write_vitals(service, record, *, expected_revision, updated_by_user_id,
                     commit=True, current_hp=None, temp_hp=None, hp_delta=None,
                     temp_hp_delta=None, clear_temp_hp=False, excluded_values=()):
    """Try only the native HP/temp operation; all declines precede persistence."""
    if (type(commit) is not bool or type(clear_temp_hp) is not bool
            or type(excluded_values) not in (tuple, list)
            or any(value is not None for value in excluded_values)
            or any(type(value) not in (type(None), int, str)
                   for value in (current_hp, temp_hp, hp_delta, temp_hp_delta))):
        return None
    context = _counter_context(service, record, expected_revision=expected_revision,
        updated_by_user_id=updated_by_user_id, endpoint="character_session_vitals")
    if context is None:
        return None
    certificate, state = context[1], context[3]
    proposed = json.loads(_canonical(state))
    # Original native scalar conversions retain their order and errors.
    service._apply_vitals_update(proposed, current_hp=current_hp, temp_hp=temp_hp,
        hp_delta=hp_delta, temp_hp_delta=temp_hp_delta, clear_temp_hp=clear_temp_hp)
    hp, temporary = proposed["vitals"]["current_hp"], proposed["vitals"]["temp_hp"]
    if hp <= 0:
        return None
    if hp > certificate["max_hp"]:
        raise CharacterStateValidationError(
            f"current_hp must be between 0 and {certificate['max_hp']}, got {hp}")
    if temporary < 0:
        raise CharacterStateValidationError("temp_hp cannot be negative")
    return _persist_counter(service, record, context, proposed,
        expected_revision=expected_revision, updated_by_user_id=updated_by_user_id)


def try_write_spell_slots(service, record, level, *, slot_lane_id="", expected_revision,
                           used=None, delta_used=None, updated_by_user_id=None):
    """Try one exact ordinary class/Pact absolute-used edit; no relabel or grant."""
    absolute = type(used) in (int, str) and delta_used is None
    delta = used is None and type(delta_used) in (int, str)
    if (type(level) is not int or not 1 <= level <= 9 or type(slot_lane_id) is not str
            or not (absolute or delta)):
        return None
    context = _counter_context(service, record, expected_revision=expected_revision,
        updated_by_user_id=updated_by_user_id, endpoint="character_session_spell_slots")
    if context is None:
        return None
    certificate, state = context[1], context[3]
    lane = slot_rules.normalize_spell_slot_lane_id(slot_lane_id)
    if lane != slot_lane_id:
        return None
    matches = [entry for entry in certificate["slot_plan"]
               if entry["lane_id"] == lane and entry["level"] == level]
    if len(matches) != 1:
        return None  # Includes legacy blank-lane-to-named relabeling.
    entry = matches[0]
    proposed = json.loads(_canonical(state))
    service._apply_spell_slots_update(proposed, level, spellcasting=record.definition.spellcasting,
                                     slot_lane_id=slot_lane_id, used=used, delta_used=delta_used)
    next_used = proposed["spell_slots"][entry["index"]]["used"]
    if next_used < 0 or next_used > entry["max"]:
        label = f" in slot lane '{lane}'" if lane else ""
        raise CharacterStateValidationError(
            f"spell slot usage for level {level}{label} must be between 0 and {entry['max']}")
    return _persist_counter(service, record, context, proposed,
        expected_revision=expected_revision, updated_by_user_id=updated_by_user_id,
        slot_index=entry["index"])


def try_write_resource(service, record, resource_id, *, expected_revision,
                       current=None, delta=None, updated_by_user_id=None):
    """Try only an exact qualified remaining-count absolute Session edit."""
    if (type(resource_id) is not str or not resource_id or resource_id != resource_id.strip()
            or type(current) not in (int, str) or delta is not None):
        return None
    context = _counter_context(service, record, expected_revision=expected_revision,
        updated_by_user_id=updated_by_user_id, endpoint="character_session_resource")
    if context is None:
        return None
    certificate, state = context[1], context[3]
    entries = [entry for entry in certificate["resource_plan"] if entry["id"] == resource_id]
    if len(entries) != 1:
        return None
    entry = entries[0]
    proposed = json.loads(_canonical(state))
    service._apply_resource_update(proposed, resource_id, current=current, delta=None)
    row = proposed["resources"][entry["index"]]
    if row["current"] < 0:
        raise CharacterStateValidationError(f"resource '{row['label']}' current value cannot be negative")
    if row["current"] > entry["max"]:
        raise CharacterStateValidationError(f"resource '{row['label']}' current value cannot exceed max")
    return _persist_counter(service, record, context, proposed,
        expected_revision=expected_revision, updated_by_user_id=updated_by_user_id,
        resource_index=entry["index"])
