"""One-shot current-snapshot native positive Inventory quantity transitions.

A real worker validates the complete old state with its full native authority.
The optional signed plan is bound to that exact state AND revision. Consumption
uses no authority adapter and does not keep a prepared head current after save.
"""
from __future__ import annotations

import copy
import re
import sys

from flask import current_app, g, has_app_context, has_request_context, request

# Retain the real partial app bootstrap once; never import or adopt a later app.
import sys as _inventory_sys
from types import ModuleType as _InventoryModuleType, FunctionType as _InventoryFunctionType
_INVENTORY_SYS_MODULES = _inventory_sys.modules
_INVENTORY_APP = _INVENTORY_SYS_MODULES.get("player_wiki.app")
_INVENTORY_PACKAGE = _INVENTORY_SYS_MODULES.get("player_wiki")
_INVENTORY_APP_NAMESPACE = (vars(_INVENTORY_APP)
    if type(_INVENTORY_APP) is _InventoryModuleType else None)
_INVENTORY_PACKAGE_NAMESPACE = (vars(_INVENTORY_PACKAGE)
    if type(_INVENTORY_PACKAGE) is _InventoryModuleType else None)


from ._native_read_policy import (_capture_function_recipe, _function_recipe_matches,
                                 _capture_class_recipe, _class_recipe_matches)
from .committed_publication import CommittedSourceConflict
from . import prepared_character_inventory_dependency as _dependency
from . import prepared_character_writes as _writes
from . import prepared_character_store as _store
from . import prepared_character_compiler as _compiler
from . import character_service as _service
from . import character_state_service as _state_service
from . import character_source_authority as _authority
from . import character_models as _models
from . import character_hit_dice as _hit_dice
from . import character_artificer_infusions as _infusions
from . import character_item_capabilities as _capabilities
from . import character_item_casting as _casting
from . import character_item_prepared as _ammunition
from . import character_item_actions as _actions
from . import character_spell_slots as _slots
from . import character_artificer_assignments as _assignments
from . import character_parent_facets as _facets
from . import character_equipment_activation as _activation
from . import character_builder_equipment as _equipment
from . import character_session_admission as _admission
from . import character_request_context as _context
from . import prepared_character_runtime as _runtime
from . import system_policy as _systems
from . import character_mechanics_projection as _mechanics
from . import auth_store as _auth_models


_OWN_MODULE = _INVENTORY_SYS_MODULES.get(__name__)
_OWN_NAMESPACE = (vars(_OWN_MODULE) if type(_OWN_MODULE) is _InventoryModuleType else None)

SCHEMA_VERSION = 1
KIND = "native_inventory_positive_quantity_current_snapshot_v1"
_PLAN_FIELDS = frozenset({"schema_version", "kind", "state_revision", "state_digest",
                         "definition_digest", "rows"})
_ROW_FIELDS = frozenset({"index", "id", "quantity", "source_entry_key", "source_digest"})
_FORM_REQUIRED = frozenset({"_csrf_token", "expected_revision", "mode", "page", "quantity"})
_FORM_ALLOWED = _FORM_REQUIRED | frozenset({"operation", "return_view"})


def _hex(value):
    return (type(value) is str and len(value) == 64
            and all(char in "0123456789abcdef" for char in value))


def _id(value):
    return (type(value) is str and 0 < len(value) <= 512 and value == value.strip()
            and all(ord(char) >= 32 for char in value))


def _plain_state(state):
    return _writes.json.loads(_writes._canonical(state))


def _supported_state(state, constraints):
    return (type(state) is dict and "feature_states" not in state
        and type(constraints) is dict and constraints.get("avatar_proof") is None
        and type(state.get("inventory")) is list and len(state["inventory"]) <= 512
        and all(type(row) is dict and "active_infusions" not in row
                for row in state["inventory"]))


def _checked_plan(value, state, constraints, *, revision, definition_digest):
    if (type(value) is not dict or set(value) != _PLAN_FIELDS
            or type(value.get("schema_version")) is not int or value["schema_version"] != SCHEMA_VERSION
            or value.get("kind") != KIND or type(value.get("state_revision")) is not int
            or value["state_revision"] != revision or revision < 1
            or not _hex(value.get("state_digest")) or not _hex(value.get("definition_digest"))
            or value["definition_digest"] != definition_digest
            or value["state_digest"] != _writes._digest(state)
            or not _supported_state(state, constraints)):
        return None
    inventory, rows = state["inventory"], value.get("rows")
    if (type(rows) is not list or not 1 <= len(rows) <= len(inventory)
            or any(type(item) is not dict or not _id(item.get("id")) for item in inventory)
            or len({item["id"] for item in inventory}) != len(inventory)):
        return None
    indices, identities = set(), set()
    for row in rows:
        if (type(row) is not dict or set(row) != _ROW_FIELDS
                or type(row.get("index")) is not int or not 0 <= row["index"] < len(inventory)
                or row["index"] in indices or not _id(row.get("id")) or row["id"] in identities
                or type(row.get("quantity")) is not int or row["quantity"] < 1
                or not _id(row.get("source_entry_key")) or not _hex(row.get("source_digest"))):
            return None
        item = inventory[row["index"]]
        if (item.get("id") != row["id"] or type(item.get("quantity")) is not int
                or item["quantity"] != row["quantity"]):
            return None
        indices.add(row["index"])
        identities.add(row["id"])
    return value


def build_plan(record, projection, constraints, dependency_plan, *, diagnostics):
    """Attest the actual old native fixed point, with neutral read facts as a filter."""
    diagnostics.update(status="declined", stage="policy", candidate_count=0, certified_count=0)
    if not has_app_context() or has_request_context() or (_stock_policy is not _STOCK_POLICY[0] or _stock_policy.__code__ is not _STOCK_POLICY[1]
            or _stock_policy.__defaults__ is not _STOCK_POLICY[2]
            or _stock_policy.__kwdefaults__ is not _STOCK_POLICY[3]
            or not _function_recipe_matches(_STOCK_POLICY[4], _stock_policy) or not _stock_policy()):
        return None
    try:
        diagnostics["stage"] = "inputs"
        if (type(record) is not _models.CharacterRecord or type(record.definition) is not _models.CharacterDefinition
                or type(record.state_record) is not _models.CharacterStateRecord
                or record.definition.system != "DND-5E" or record.definition.status != "active"
                or type(projection) is not dict or type(constraints) is not dict
                or set(constraints) != _writes._FIELDS or constraints.get("schema_version") != _writes._VERSION
                or constraints.get("kind") != _writes._KIND or constraints.get("quantity_plan") is not None
                or not _supported_state(record.state_record.state, constraints)
                or type(dependency_plan) is not dict or set(dependency_plan) != _dependency._PLAN_FIELDS
                or dependency_plan.get("schema_version") != _dependency.SCHEMA_VERSION
                or dependency_plan.get("kind") != _dependency.KIND
                or _writes._canonical(dependency_plan.get("constraints")) != _writes._canonical(constraints)):
            return None
        state, definition = record.state_record.state, record.definition
        authority = projection.get("source_authority")
        diagnostics["stage"] = "native_authority"
        effective, warnings = _activation.effective_definition(definition, state)
        if (type(authority) is not _authority.SourceAuthority or warnings
                or type(record.state_record.revision) is not int or record.state_record.revision < 1
                or authority.state_revision != record.state_record.revision
                or authority.state_digest != _authority.numeric_value_digest(state)
                or authority.definition_digest != _authority.numeric_value_digest(effective.to_dict())
                or constraints.get("campaign_slug") != definition.campaign_slug
                or constraints.get("character_slug") != definition.character_slug
                or constraints.get("definition_digest") != _writes._digest(definition.to_dict())
                or _writes._basis(state, constraints["slot_plan"], constraints["max_hp"],
                    constraints["resource_plan"], constraints["avatar_proof"]) != constraints["state_basis_digest"]):
            return None
        diagnostics["stage"] = "native_fixed_point"
        validated = _service.validate_state(definition, state, source_authority=authority, previous_state=state)
        _writes._preservation(state, validated, definition, authority)
        if _writes._canonical(validated) != _writes._canonical(state) or (_stock_policy is not _STOCK_POLICY[0] or _stock_policy.__code__ is not _STOCK_POLICY[1]
                or _stock_policy.__defaults__ is not _STOCK_POLICY[2]
                or _stock_policy.__kwdefaults__ is not _STOCK_POLICY[3]
            or not _function_recipe_matches(_STOCK_POLICY[4], _stock_policy) or not _stock_policy()):
            return None
        diagnostics["stage"] = "neutral_candidates"
        candidates = dependency_plan.get("rows")
        if type(candidates) is not list:
            return None
        diagnostics["candidate_count"] = len(candidates)
        rows = [{key: row[key] for key in ("index", "id", "quantity", "source_entry_key", "source_digest")}
                for row in candidates if type(row) is dict and set(row) == _dependency._ROW_FIELDS]
        if len(rows) != len(candidates):
            return None
        plan = {"schema_version": SCHEMA_VERSION, "kind": KIND,
            "state_revision": record.state_record.revision, "state_digest": _writes._digest(state),
            "definition_digest": _writes._digest(definition.to_dict()), "rows": rows}
        if _checked_plan(plan, state, constraints, revision=record.state_record.revision,
                         definition_digest=constraints["definition_digest"]) is None:
            return None
        diagnostics.update(status="ready", stage="ready", certified_count=len(rows))
        return _plain_state(plan)
    except CommittedSourceConflict:
        raise
    except (TypeError, ValueError, KeyError, IndexError, AttributeError, RecursionError):
        return None


def _form_quantity(record, item_id, expected_revision, quantity, delta, actor):
    """Narrow request admission only; invalid/unsupported input keeps native order."""
    if (not has_request_context() or request.method != "POST"
            or request.endpoint != "character_session_inventory" or request.args
            or type(item_id) is not str or not _id(item_id) or type(quantity) is not str
            or not quantity or not quantity.isascii() or not quantity.isdecimal()
            or len(quantity) > 64 or delta is not None
            or type(expected_revision) is not int or expected_revision < 1
            or type(actor) is not int or actor < 1
            or type(request.view_args) is not dict
            or request.view_args.get("campaign_slug") != record.definition.campaign_slug
            or request.view_args.get("character_slug") != record.definition.character_slug
            or request.view_args.get("item_id") != item_id
            or getattr(g, "current_auth_source", None) != "browser_session"
            or type(getattr(g, "current_session_record", None)) is not _auth_models.SessionRecord
            or type(getattr(g, "current_user", None)) is not _auth_models.UserAccount
            or g.current_user.id != actor):
        return False
    form = request.form
    if (not _FORM_REQUIRED <= set(form) or not set(form) <= _FORM_ALLOWED
            or any(len(form.getlist(key)) != 1 for key in form)
            or not form.get("_csrf_token") or form.get("mode") != "read" or form.get("page") != "inventory"
            or form.get("operation") not in (None, "", "quantity")
            or form.get("return_view") not in (None, "") or form.get("quantity") != quantity):
        return False
    revision = form.get("expected_revision")
    if (type(revision) is not str or not revision or len(revision) > 64
            or not revision.isascii() or not revision.isdecimal() or int(revision) != expected_revision):
        return False
    return int(quantity) > 0


def try_write_quantity(service, record, item_id, *, expected_revision, quantity=None,
                       delta=None, updated_by_user_id=None):
    """Decline before the scalar; after it, every failure raises without replay."""
    invocation = None
    if has_request_context():
        # Issued immediately around the native body, and consumed once before
        # any admission delegate. Nested/direct calls cannot inherit it.
        invocation = g.pop("prepared_inventory_quantity_invocation", None)
        g.prepared_inventory_quantity_reason = "request_unsupported"
    if (type(record) is not _models.CharacterRecord or type(record.definition) is not _models.CharacterDefinition
            or type(record.state_record) is not _models.CharacterStateRecord
            or (_stock_policy is not _STOCK_POLICY[0] or _stock_policy.__code__ is not _STOCK_POLICY[1]
            or _stock_policy.__defaults__ is not _STOCK_POLICY[2]
            or _stock_policy.__kwdefaults__ is not _STOCK_POLICY[3]
            or not _function_recipe_matches(_STOCK_POLICY[4], _stock_policy) or not _stock_policy())
            or not _form_quantity(record, item_id, expected_revision, quantity, delta, updated_by_user_id)):
        return None
    if (type(invocation) is not tuple or len(invocation) != 7
            or invocation[0] is not service or invocation[1] is not record
            or invocation[2] != expected_revision or invocation[3] != item_id
            or invocation[4] != quantity or invocation[5] is not None
            or invocation[6] != updated_by_user_id):
        return None
    g.prepared_inventory_quantity_reason = "current_constraints_unavailable"
    context = _writes._counter_context(service, record, expected_revision=expected_revision,
        updated_by_user_id=updated_by_user_id, endpoint="character_session_inventory")
    if context is None:
        return None
    certificate, state = context[1], context[3]
    raw_plan = certificate.get("quantity_plan")
    g.prepared_inventory_quantity_reason = "plan_unavailable"
    if type(raw_plan) is dict and type(raw_plan.get("state_revision")) is int:
        if raw_plan["state_revision"] != expected_revision:
            g.prepared_inventory_quantity_reason = "revision_changed"
            return None
        if raw_plan.get("state_digest") != _writes._digest(state):
            g.prepared_inventory_quantity_reason = "state_changed"
            return None
    plan = _checked_plan(raw_plan, state, certificate,
        revision=expected_revision, definition_digest=_writes._digest(record.definition.to_dict()))
    if plan is None:
        return None
    g.prepared_inventory_quantity_reason = "target_unsupported"
    entries = [row for row in plan["rows"] if row["id"] == item_id]
    if len(entries) != 1 or (_stock_policy is not _STOCK_POLICY[0] or _stock_policy.__code__ is not _STOCK_POLICY[1]
                or _stock_policy.__defaults__ is not _STOCK_POLICY[2]
                or _stock_policy.__kwdefaults__ is not _STOCK_POLICY[3]
            or not _function_recipe_matches(_STOCK_POLICY[4], _stock_policy) or not _stock_policy()):
        return None
    entry = entries[0]
    proposed = _plain_state(state)
    g.prepared_inventory_quantity_reason = "entered"
    service._apply_inventory_quantity_update(proposed, item_id, quantity=quantity, delta=None)
    # Scalar has been entered. No subsequent unsupported return is permitted.
    if (type(proposed.get("inventory")) is not list or entry["index"] >= len(proposed["inventory"])
            or type(proposed["inventory"][entry["index"]].get("quantity")) is not int
            or proposed["inventory"][entry["index"]]["quantity"] < 1
            or proposed["inventory"][entry["index"]]["quantity"] != int(quantity)
            or (_stock_policy is not _STOCK_POLICY[0] or _stock_policy.__code__ is not _STOCK_POLICY[1]
                or _stock_policy.__defaults__ is not _STOCK_POLICY[2]
                or _stock_policy.__kwdefaults__ is not _STOCK_POLICY[3]
            or not _function_recipe_matches(_STOCK_POLICY[4], _stock_policy) or not _stock_policy())):
        raise _writes.CharacterStateConflictError("The native prepared Inventory transition changed.")
    result = _writes._persist_counter(service, record, context, proposed,
        expected_revision=expected_revision, updated_by_user_id=updated_by_user_id,
        inventory_index=entry["index"])
    g.prepared_inventory_quantity_reason = "consumed"
    g.prepared_inventory_quantity_consumed = (service, record, result)
    return result


def check_persistence(service, record, certificate, state, proposed, index, expected_revision):
    """Fresh typed admission at the shared persistence boundary, before its CAS."""
    if ((_stock_policy is not _STOCK_POLICY[0] or _stock_policy.__code__ is not _STOCK_POLICY[1]
            or _stock_policy.__defaults__ is not _STOCK_POLICY[2]
            or _stock_policy.__kwdefaults__ is not _STOCK_POLICY[3]
            or not _function_recipe_matches(_STOCK_POLICY[4], _stock_policy) or not _stock_policy()) or type(index) is not int
            or _checked_plan(certificate.get("quantity_plan"), state, certificate,
                revision=expected_revision, definition_digest=_writes._digest(record.definition.to_dict())) is None):
        raise _writes.CharacterStateConflictError("Prepared Inventory inputs changed before saving.")
    entries = [row for row in certificate["quantity_plan"]["rows"] if row["index"] == index]
    if len(entries) != 1 or type(proposed.get("inventory")) is not list or index >= len(proposed["inventory"]):
        raise _writes.CharacterStateConflictError("The prepared Inventory target changed.")
    before, after = state["inventory"][index], proposed["inventory"][index]
    if (type(after) is not dict or after.get("id") != before.get("id")
            or type(after.get("quantity")) is not int or after["quantity"] < 1):
        raise _writes.CharacterStateConflictError("The prepared Inventory quantity changed.")


# Fixed application-level omitted-validator and no-intent branches only.
_RECIPE_NAMES = (
    (_dependency, ("native_policy", "build_plan")),
    (_service, ("_require_typed_activation_values", "_normalize_attunement_state", "_inventory_item_ref", "_normalize_notes_payload")),
    (_infusions, ("normalize_active_infusions",)),
    (_hit_dice, ("derive_hit_dice_max_pools", "normalize_verified_hit_dice_state_payload", "_profile_class_rows",
        "_hit_die_faces_for_class_row", "_extract_faces", "_coerce_nonnegative_int", "_normalize_class_name")),
    (_authority.SourceAuthority, ("item_counter_rule",)),
    (_state_service.CharacterStateService, ("_apply_inventory_quantity_update", "_find_by_id")),
    (_capabilities, ("item_counter_rule", "_text", "_keys")),
    (_ammunition, ("normalize_capabilities", "validate_transition", "require_preserved")),
    (_slots, ("validate_slot_grant_transition", "require_slot_grants_preserved")),
    (_casting, ("validate_transition", "require_storage_preserved")),
    (_actions, ("validate_transition",)),
    (_assignments, ("validate_transition", "require_preserved")),
    (_facets, ("digest",)),
    (_systems, ("is_xianxia_system", "system_policy_for_code", "normalize_system_code", "_normalize_system_key")),
    (_mechanics, ("build_character_numeric_projection", "build_effective_character_values")),
    (_writes, ("_preservation", "_counter_context", "_persist_counter", "_action_basis", "_basis", "_canonical", "_digest",
        "_configuration", "_fresh_access", "_unique_object", "build_constraints")),
    (_store, ("read_section", "current_token", "verify_section", "_producer_identity")),
    (_admission, ("validate_session_admission", "validate_loaded_context")),
    (_context, ("before_state_observation_write",)),
    (_runtime, ("close_prepared_write_context", "_access_observation")),
    (_compiler, ("_compile_sections", "compile_sections", "_native_services", "_native_record", "_json_value")),
    (re, ("fullmatch", "sub", "_compile")),
)
_RECIPES = tuple((owner, name, _capture_function_recipe(vars(owner).get(name)))
                 for owner, names in _RECIPE_NAMES for name in names)
_MODULES = tuple((name, value) for name, value in (
    ("_dependency", _dependency), ("_writes", _writes), ("_store", _store), ("_compiler", _compiler),
    ("_service", _service), ("_state_service", _state_service), ("_authority", _authority), ("_models", _models),
    ("_hit_dice", _hit_dice), ("_infusions", _infusions), ("_capabilities", _capabilities), ("_casting", _casting),
    ("_ammunition", _ammunition), ("_actions", _actions), ("_slots", _slots), ("_assignments", _assignments),
    ("_facets", _facets), ("_activation", _activation), ("_equipment", _equipment), ("_admission", _admission),
    ("_context", _context), ("_runtime", _runtime), ("_systems", _systems), ("_mechanics", _mechanics), ("_auth_models", _auth_models),
    ("copy", copy), ("re", re), ("sys", sys)))
_IMPORT_MODULES = tuple((module.__name__, module) for module in (
    _capabilities, _casting, _ammunition, _actions, _slots, _assignments, _admission, _runtime,
    _store, _compiler, _state_service, _mechanics, _dependency, sys.modules[__name__]))
_SYS_MODULES = sys.modules
_QUANTITY_BODY = vars(_state_service.CharacterStateService.update_inventory_quantity).get("__wrapped__")
_QUANTITY_BODY_RECIPE = _capture_function_recipe(_QUANTITY_BODY)
_ALIASES = tuple((owner, name, origin, original, vars(origin).get(original)) for owner, name, origin, original in (
    (_service, "require_activation_values", _activation, "require_activation_values"),
    (_service, "_normalize_weapon_wield_mode_value", _equipment, "_normalize_weapon_wield_mode_value"),
    (_service, "normalize_active_infusions", _infusions, "normalize_active_infusions"),
    (_service, "derive_hit_dice_max_pools", _hit_dice, "derive_hit_dice_max_pools"),
    (_service, "normalize_verified_hit_dice_state_payload", _hit_dice, "normalize_verified_hit_dice_state_payload"),
    (_service, "is_xianxia_system", _systems, "is_xianxia_system"),
    (_hit_dice, "is_xianxia_system", _systems, "is_xianxia_system"),
    (_service, "deepcopy", copy, "deepcopy"), (_hit_dice, "deepcopy", copy, "deepcopy"),
    (_assignments, "digest", _facets, "digest"),
    (_writes, "_access_observation", _runtime, "_access_observation"),
    (_state_service, "validate_state", _service, "validate_state")))
_RULE_MAP = _hit_dice.STANDARD_DND_CLASS_HIT_DICE
_RULE_MAP_VALUES = tuple(_RULE_MAP.items())
_RULE_FACES = _hit_dice.VALID_HIT_DIE_FACES
_RULE_FACE_VALUES = frozenset(_RULE_FACES)
_RULE_DAMAGE = _ammunition._DAMAGE
_RULE_DAMAGE_VALUES = frozenset(_RULE_DAMAGE)
# The admitted definition system is exactly DND-5E. Its normalized lookup key
# is dnd5e; unrelated system-policy keys cannot be selected on this branch.
_SYSTEM_ALIASES = _systems._SYSTEM_CODE_BY_KEY
_SYSTEM_POLICIES = _systems._SYSTEM_POLICIES
_DND_POLICY = _SYSTEM_POLICIES["DND-5E"]
_POLICY_CLASS = _systems.SystemCodePolicy
_POLICY_CLASS_RECIPE = _capture_class_recipe(_POLICY_CLASS,
    inherited=("__new__", "__getattribute__"), absent=("__getattr__", "__dict__"), slots=True)
_DND_FIELDS = tuple((name, object.__getattribute__(_DND_POLICY, name)) for name in _POLICY_CLASS.__slots__)
_FULL_COMPONENTS = tuple((name, vars(_mechanics)[name]) for name in (
    "FULL_CHARACTER_MECHANICS_COMPONENTS", "FULL_CHARACTER_MECHANICS_CATALOGS", "FULL_DND_DERIVATION_COMPONENTS"))


def _system_values():
    return (type(_SYSTEM_ALIASES) is dict and _systems._SYSTEM_CODE_BY_KEY is _SYSTEM_ALIASES
        and len(_SYSTEM_ALIASES) <= 64 and all(type(key) is str for key in _SYSTEM_ALIASES)
        and type(_SYSTEM_ALIASES.get("dnd5e")) is str and _SYSTEM_ALIASES.get("dnd5e") == "DND-5E"
        and type(_SYSTEM_POLICIES) is dict and _systems._SYSTEM_POLICIES is _SYSTEM_POLICIES
        and len(_SYSTEM_POLICIES) <= 64 and all(type(key) is str for key in _SYSTEM_POLICIES)
        and _SYSTEM_POLICIES.get("DND-5E") is _DND_POLICY
        and _systems.SystemCodePolicy is _POLICY_CLASS and type(_DND_POLICY) is _POLICY_CLASS
        and _class_recipe_matches(_POLICY_CLASS_RECIPE)
        and all(object.__getattribute__(_DND_POLICY, name) is value for name, value in _DND_FIELDS)
        and all(type(value) is frozenset and vars(_mechanics).get(name) is value
                for name, value in _FULL_COMPONENTS))


def _rule_values():
    return (type(_RULE_MAP) is dict and _hit_dice.STANDARD_DND_CLASS_HIT_DICE is _RULE_MAP
        and len(_RULE_MAP) == len(_RULE_MAP_VALUES)
        and all(type(key) is str and type(value) is int for key, value in _RULE_MAP.items())
        and all(_RULE_MAP.get(key) == value for key, value in _RULE_MAP_VALUES)
        and type(_RULE_FACES) is set and _hit_dice.VALID_HIT_DIE_FACES is _RULE_FACES
        and all(type(value) is int for value in _RULE_FACES) and frozenset(_RULE_FACES) == _RULE_FACE_VALUES
        and type(_RULE_DAMAGE) is set and _ammunition._DAMAGE is _RULE_DAMAGE
        and all(type(value) is str for value in _RULE_DAMAGE) and frozenset(_RULE_DAMAGE) == _RULE_DAMAGE_VALUES)


def native_policy():
    """Finite bootstrap recipes; no callable probing or late custom adoption."""
    if (not has_app_context() or sys.modules is not _SYS_MODULES
            or _inventory_sys.modules is not _INVENTORY_SYS_MODULES
            or _INVENTORY_PACKAGE_NAMESPACE is None or _INVENTORY_APP_NAMESPACE is None
            or _INVENTORY_SYS_MODULES.get("player_wiki.app") is not _INVENTORY_APP
            or vars(_INVENTORY_APP) is not _INVENTORY_APP_NAMESPACE
            or _INVENTORY_PACKAGE_NAMESPACE.get("app") is not _INVENTORY_APP
            or _INVENTORY_SYS_MODULES.get("player_wiki") is not _INVENTORY_PACKAGE
            or vars(_INVENTORY_PACKAGE) is not _INVENTORY_PACKAGE_NAMESPACE
            or _INVENTORY_PACKAGE_NAMESPACE.get("prepared_character_inventory_dependency") is not _dependency
            or _SELF_RECIPES is not _ORIGINAL_SELF_RECIPES
            or vars(_state_service).get("_INVENTORY_ORIGINAL_QUANTITY_MODULE") is not _OWN_MODULE
            or vars(_writes).get("_INVENTORY_ORIGINAL_QUANTITY_MODULE") is not _OWN_MODULE
            or vars(_compiler).get("_INVENTORY_ORIGINAL_QUANTITY_MODULE") is not _OWN_MODULE
            or any(globals().get(name) is not module for name, module in _MODULES)
            or any(_SYS_MODULES.get(name) is not module for name, module in _IMPORT_MODULES)
            or not all(_function_recipe_matches(recipe, vars(owner).get(name)) for owner, name, recipe in _RECIPES)
            or not all(function is not None and vars(owner).get(name) is function
                and vars(origin).get(original) is function for owner, name, origin, original, function in _ALIASES)
            or not _function_recipe_matches(_QUANTITY_BODY_RECIPE,
                vars(_state_service.CharacterStateService.update_inventory_quantity).get("__wrapped__"))
            or not all(_function_recipe_matches(recipe, globals().get(name)) for name, recipe in _SELF_RECIPES)
            or not _rule_values() or not _system_values()):
        return False
    service = current_app.extensions.get("character_state_service")
    return (_dependency.native_policy() and _writes._native_policies(service)
            and _writes._native_inventory_quantity_policies(service))


# The completed original policy recipe is retained below, after self-recipes.
# Consumption uses raw authentic app data and never imports a replacement app.
def _stock_policy():
    # Resolve only the retained authentic completed app's raw namespace.
    quantity_app_namespace = (_INVENTORY_APP_NAMESPACE
        if _INVENTORY_APP_NAMESPACE is not None and _INVENTORY_PACKAGE_NAMESPACE is not None
        and _inventory_sys.modules is _INVENTORY_SYS_MODULES
        and _INVENTORY_SYS_MODULES.get("player_wiki.app") is _INVENTORY_APP
        and _INVENTORY_SYS_MODULES.get("player_wiki") is _INVENTORY_PACKAGE
        and vars(_INVENTORY_APP) is _INVENTORY_APP_NAMESPACE
        and vars(_INVENTORY_PACKAGE) is _INVENTORY_PACKAGE_NAMESPACE
        and _INVENTORY_PACKAGE_NAMESPACE.get("app") is _INVENTORY_APP else None)
    quantity_module = (quantity_app_namespace.get("_native_inventory_quantity_write_module")
        if quantity_app_namespace is not None else None)
    quantity_namespace = None
    if (type(quantity_module) is _InventoryModuleType and quantity_module is _OWN_MODULE
            and _INVENTORY_SYS_MODULES.get("player_wiki.prepared_character_inventory_writes") is quantity_module
            and _INVENTORY_PACKAGE_NAMESPACE.get("prepared_character_inventory_writes") is quantity_module):
        quantity_namespace = vars(quantity_module)
        if (quantity_namespace.get("_OWN_MODULE") is not quantity_module
                or quantity_namespace.get("_OWN_NAMESPACE") is not quantity_namespace):
            quantity_namespace = None
    quantity_original = None
    if quantity_namespace is not None:
        quantity_original = quantity_namespace.get("_ORIGINAL_POLICY_RECIPE")
    quantity_abi = (quantity_app_namespace.get("_NATIVE_INVENTORY_QUANTITY_POLICY")
        if quantity_namespace is not None else None)
    quantity_callback = None
    quantity_callback_ready = False
    if (type(quantity_original) is tuple and len(quantity_original) == 8
            and quantity_original[5] is quantity_namespace
            and type(quantity_original[0]) is _InventoryFunctionType):
        quantity_callback = quantity_original[0]
        quantity_callback_ready = (quantity_namespace.get("native_policy") is quantity_callback
            and type(quantity_abi) is tuple and len(quantity_abi) == 3 and quantity_abi[0] is quantity_module
            and quantity_abi[1] is quantity_callback and quantity_abi[2] is quantity_original
            and _function_recipe_matches(quantity_original, quantity_callback))
    return (quantity_callback_ready and quantity_module is _OWN_MODULE
        and quantity_namespace is _OWN_NAMESPACE
        and vars(_state_service).get("_INVENTORY_ORIGINAL_QUANTITY_MODULE") is _OWN_MODULE
        and vars(_writes).get("_INVENTORY_ORIGINAL_QUANTITY_MODULE") is _OWN_MODULE
        and vars(_compiler).get("_INVENTORY_ORIGINAL_QUANTITY_MODULE") is _OWN_MODULE
        and quantity_callback())


_STOCK_POLICY = (_stock_policy, _stock_policy.__code__, _stock_policy.__defaults__,
                 _stock_policy.__kwdefaults__, _capture_function_recipe(_stock_policy))
_SELF_RECIPES = tuple((name, _capture_function_recipe(globals()[name])) for name in (
    "_hex", "_id", "_plain_state", "_supported_state", "_checked_plan", "build_plan", "_form_quantity",
    "try_write_quantity", "check_persistence", "_rule_values", "_system_values", "_stock_policy"))

# These exact original records are completed before app constructs its four ABIs.
# App tuples may reference them; they cannot redefine the declarations.
_ORIGINAL_SELF_RECIPES = _SELF_RECIPES
_ORIGINAL_POLICY_RECIPE = _capture_function_recipe(native_policy)
