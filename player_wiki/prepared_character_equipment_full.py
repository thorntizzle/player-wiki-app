"""Strict-current full Equipment display facts, never permission or a delta.

The caller proves current signed inputs and the original app-local full manager.
This finite import-time guard adds Equipment's actual native edges to the stock
full Inventory family; it never probes a replacement provider.
"""
from __future__ import annotations

import builtins as _builtins
import sys as _sys
from types import CodeType, FunctionType, ModuleType

from . import _native_read_policy as _policy
from . import prepared_character_inventory_full as _full_inventory
from . import prepared_character_inventory as _inventory
from . import prepared_character_equipment as _section
from . import prepared_character_live as _live
from . import character_equipment_state as _state
from . import character_equipment_activation as _activation
from . import character_equipment_presentation as _presentation
from . import character_builder_equipment as _equipment
from . import character_mechanics_projection as _projection
from . import character_item_capabilities as _capabilities
from . import character_item_casting as _casting
from . import campaign_item_mechanics as _campaign_items
from . import system_policy as _systems
from . import character_models as _models
from . import character_presenter as _presenter
from . import character_read_projection as _read_projection
from . import committed_publication as _publication


SCHEMA_VERSION = 1
PURPOSE = "full-character-equipment-current-v1"
_OWN_NAMESPACE = globals()
_OWN_MODULE = _sys.modules.get(__name__)
_SYS_MODULES = _sys.modules
_PACKAGE = _SYS_MODULES.get(__package__)
_PACKAGE_NAMESPACE = vars(_PACKAGE) if type(_PACKAGE) is ModuleType else None
_BUILTINS_NAMESPACE = vars(_builtins)
_ORIGINAL_IMPORT = _BUILTINS_NAMESPACE.get("__import__")
_CAPTURE = _policy._capture_function_recipe
_MATCHES = _policy._function_recipe_matches
_FULL_POLICY = _full_inventory.native_policy
_FULL_POLICY_RECIPE = _CAPTURE(_FULL_POLICY)
_CHARACTER_DEFINITION = _models.CharacterDefinition
_DEFINITION_NAMESPACE = type.__getattribute__(_CHARACTER_DEFINITION, "__dict__")
_TO_DICT = _DEFINITION_NAMESPACE.get("to_dict")
_FROM_DICT = _DEFINITION_NAMESPACE.get("from_dict")
_TO_DICT_RECIPE = _CAPTURE(_TO_DICT)
_FROM_DICT_FUNCTION = _FROM_DICT.__func__ if type(_FROM_DICT) is classmethod else None
_FROM_DICT_RECIPE = _CAPTURE(_FROM_DICT_FUNCTION)
_MANIFEST = _presenter.DND_SECTION_DEPENDENCY_MANIFEST
_DEPENDENCY = _MANIFEST.get("equipment")
_DEPENDENCY_VALUES = (
    _DEPENDENCY.output_fields, _DEPENDENCY.mechanics_components,
    _DEPENDENCY.catalog_components, _DEPENDENCY.derivation_components,
) if _DEPENDENCY is not None else None


class UnsupportedFullEquipment(ValueError):
    """The optional current full Equipment artifact is unavailable."""


def _require(condition):
    if not condition:
        raise UnsupportedFullEquipment("unsupported_full_equipment_display")


def _capture_action_free():
    """Only this declaration has the established empty-tuple path default."""
    function = vars(_section).get("_action_free")
    if type(function) is not FunctionType or function.__closure__ is not None:
        return None
    defaults, keywords = function.__defaults__, function.__kwdefaults__
    if (defaults is not None or type(keywords) is not dict or set(keywords) != {"_path"}
            or type(keywords["_path"]) is not tuple or keywords["_path"] != ()):
        return None
    namespace, builtins = function.__globals__, function.__builtins__
    if type(namespace) is not dict or type(builtins) is not dict:
        return None
    names, pending = set(), [function.__code__]
    while pending:
        code = pending.pop()
        names.update(code.co_names)
        pending.extend(child for child in code.co_consts if type(child) is CodeType)
    bindings = tuple((name, name in namespace,
        namespace[name] if name in namespace else builtins.get(name, _policy._MISSING))
        for name in sorted(names))
    return (function, function.__code__, defaults, keywords, keywords["_path"],
            namespace, builtins, bindings)


_ACTION_FREE_RECIPE = _capture_action_free()


def _action_free_matches():
    if _ACTION_FREE_RECIPE is None:
        return False
    function, code, defaults, keywords, path, namespace, builtins, bindings = _ACTION_FREE_RECIPE
    return (vars(_section).get("_action_free") is function and function.__code__ is code
        and function.__defaults__ is defaults and function.__kwdefaults__ is keywords
        and function.__closure__ is None and function.__globals__ is namespace
        and function.__builtins__ is builtins and set(keywords) == {"_path"}
        and keywords["_path"] is path and type(path) is tuple and path == ()
        and builtins.get("__import__") is _ORIGINAL_IMPORT
        and all((name in namespace) is local
            and (namespace[name] if local else builtins.get(name, _policy._MISSING)) is value
            for name, local, value in bindings))


# Finite declarations beyond the already retained full Inventory family.
_RECIPE_NAMES = (
    (_policy, ("_capture_function_recipe", "_function_recipe_matches")),
    (_state, ("build_record_equipment_support_lookup",)),
    (_activation, ("suppress_unresolved_linked_sources", "_eligible_item_page_refs",
                   "_normalized_item_page_ref")),
    (_presentation, ("activation_display", "manager_counts")),
    (_equipment, ("resolve_weapon_wield_mode", "weapon_wield_mode_label")),
    (_section, ("_require", "_text_list", "_field_provenance", "qualify_sources",
                "armor_display", "_check_armor", "check_manager", "check_section", "same_body")),
    (_live, ("_variant_patches", "_avatar_context")),
    (_projection, ("resolve_projected_item_metadata", "normalize_page_ref_slug")),
    (_capabilities, ("validate_capability_spell_support",)),
    (_campaign_items, ("campaign_item_mechanics_is_approved", "is_campaign_item_mechanics_metadata",
                       "campaign_item_character_metadata")),
    (_systems, ("_normalize_system_key", "normalize_system_code", "system_policy_for_code",
                "is_xianxia_system")),
    (_models, ("_normalize_proficiency_text", "_dedupe_proficiency_values")),
)
_RECIPES = tuple((owner, name, _CAPTURE(vars(owner).get(name)))
                 for owner, names in _RECIPE_NAMES for name in names)

# Retain actual module objects and their namespaces, including the old family's
# local-import destinations. Module replacement never supplies its own anchors.
_MODULE_ALIASES = tuple((name, globals()[name]) for name in (
    "_policy", "_full_inventory", "_inventory", "_section", "_live", "_state",
    "_activation", "_presentation", "_equipment", "_projection", "_capabilities",
    "_casting", "_campaign_items", "_systems", "_models", "_presenter",
    "_read_projection", "_publication", "_builtins", "_sys"))
_MODULE_ANCHORS = tuple((module.__name__, module, vars(module)) for module in {
    module for _, module in _MODULE_ALIASES
} | {module for _, module in _full_inventory._MODULES}
  | {module for _, module in _inventory._MODULES})
_SET_SNAPSHOTS = tuple((name, vars(_section).get(name), frozenset(vars(_section)[name]))
    for name in ("_ROW_TEXT", "_ROW_BOOL", "_MANAGER_KEYS", "_ARMOR_TEXT",
                 "_ARMOR_KEYS", "_NATIVE_ARMOR_KEYS"))
_LIVE_SET_SNAPSHOTS = tuple((name, vars(_live).get(name), frozenset(vars(_live)[name]))
    for name in ("_VARIANT_SCOPES", "_NUMERIC_ROOTS"))
_SECTION_FIELDS = _section.PRESENTATION_FIELDS
_SECTION_FIELDS_VALUE = tuple(_SECTION_FIELDS)
_SECTION_SCHEMA = _section.SCHEMA_VERSION
_WEAPON_LABELS = _equipment.WEAPON_WIELD_MODE_LABELS
_WEAPON_LABEL_VALUES = tuple(_WEAPON_LABELS.items())
_METADATA_KEYS = _campaign_items.CAMPAIGN_ITEM_METADATA_KEYS
_METADATA_KEYS_VALUE = tuple(_METADATA_KEYS)
_APPROVED_REVIEW = _campaign_items.CAMPAIGN_ITEM_REVIEW_APPROVED
_SYSTEM_CODES = _systems._SYSTEM_CODE_BY_KEY
_SYSTEM_CODE_VALUES = tuple(_SYSTEM_CODES.items())
_SYSTEM_POLICIES = _systems._SYSTEM_POLICIES
_SYSTEM_POLICY_VALUES = tuple((key, value, value.code) for key, value in _SYSTEM_POLICIES.items())


def _modules_current():
    return (type(_OWN_MODULE) is ModuleType and vars(_OWN_MODULE) is _OWN_NAMESPACE
        and _sys.modules is _SYS_MODULES and _SYS_MODULES.get(__name__) is _OWN_MODULE
        and type(_PACKAGE) is ModuleType and vars(_PACKAGE) is _PACKAGE_NAMESPACE
        and _SYS_MODULES.get(__package__) is _PACKAGE
        and _PACKAGE_NAMESPACE.get(__name__.rsplit(".", 1)[-1]) is _OWN_MODULE
        and vars(_builtins) is _BUILTINS_NAMESPACE
        and _BUILTINS_NAMESPACE.get("__import__") is _ORIGINAL_IMPORT
        and all(globals().get(alias) is module for alias, module in _MODULE_ALIASES)
        and all(_SYS_MODULES.get(name) is module and vars(module) is namespace
            and (not name.startswith(__package__ + ".")
                 or _PACKAGE_NAMESPACE.get(name.rsplit(".", 1)[-1]) is module)
            for name, module, namespace in _MODULE_ANCHORS))


def _contracts_current():
    return (_section.SCHEMA_VERSION is _SECTION_SCHEMA and type(_SECTION_SCHEMA) is int
        and _SECTION_SCHEMA == 2 and _section.PRESENTATION_FIELDS is _SECTION_FIELDS
        and type(_SECTION_FIELDS) is tuple and _SECTION_FIELDS == _SECTION_FIELDS_VALUE
        and all(vars(_section).get(name) is original and type(original) is set
                and original == snapshot for name, original, snapshot in _SET_SNAPSHOTS)
        and all(vars(_live).get(name) is original and type(original) is set
                and original == snapshot for name, original, snapshot in _LIVE_SET_SNAPSHOTS)
        and _equipment.WEAPON_WIELD_MODE_LABELS is _WEAPON_LABELS
        and type(_WEAPON_LABELS) is dict and tuple(_WEAPON_LABELS.items()) == _WEAPON_LABEL_VALUES
        and _campaign_items.CAMPAIGN_ITEM_METADATA_KEYS is _METADATA_KEYS
        and type(_METADATA_KEYS) is tuple and _METADATA_KEYS == _METADATA_KEYS_VALUE
        and _campaign_items.CAMPAIGN_ITEM_REVIEW_APPROVED is _APPROVED_REVIEW
        and type(_APPROVED_REVIEW) is str and _APPROVED_REVIEW == "approved"
        and _systems._SYSTEM_CODE_BY_KEY is _SYSTEM_CODES
        and type(_SYSTEM_CODES) is dict and tuple(_SYSTEM_CODES.items()) == _SYSTEM_CODE_VALUES
        and _systems._SYSTEM_POLICIES is _SYSTEM_POLICIES
        and type(_SYSTEM_POLICIES) is dict and len(_SYSTEM_POLICIES) == len(_SYSTEM_POLICY_VALUES)
        and all(_SYSTEM_POLICIES.get(key) is value and value.code == code
                for key, value, code in _SYSTEM_POLICY_VALUES)
        and _presenter.DND_SECTION_DEPENDENCY_MANIFEST is _MANIFEST
        and _MANIFEST.get("equipment") is _DEPENDENCY and _DEPENDENCY is not None
        and (_DEPENDENCY.output_fields, _DEPENDENCY.mechanics_components,
             _DEPENDENCY.catalog_components, _DEPENDENCY.derivation_components) == _DEPENDENCY_VALUES)


def _model_current():
    namespace = type.__getattribute__(_CHARACTER_DEFINITION, "__dict__")
    return (_models.CharacterDefinition is _CHARACTER_DEFINITION
        and namespace.get("to_dict") is _TO_DICT
        and namespace.get("from_dict") is _FROM_DICT and type(_FROM_DICT) is classmethod
        and _FROM_DICT.__func__ is _FROM_DICT_FUNCTION
        and _MATCHES(_TO_DICT_RECIPE, _TO_DICT)
        and _MATCHES(_FROM_DICT_RECIPE, _FROM_DICT_FUNCTION))


def native_policy():
    """Admit only the retained native family before any provider is entered."""
    try:
        return (globals() is _OWN_NAMESPACE and vars(_OWN_MODULE) is _OWN_NAMESPACE
            and _policy._capture_function_recipe is _CAPTURE
            and _policy._function_recipe_matches is _MATCHES
            and all(_MATCHES(recipe, globals().get(name)) for name, recipe in _HELPER_RECIPES)
            and _modules_current() and _contracts_current() and _model_current()
            and all(_MATCHES(recipe, vars(owner).get(name))
                    and recipe[0].__builtins__.get("__import__") is _ORIGINAL_IMPORT
                    for owner, name, recipe in _RECIPES)
            and _action_free_matches()
            and _full_inventory.native_policy is _FULL_POLICY
            and _MATCHES(_FULL_POLICY_RECIPE, _FULL_POLICY)
            and _FULL_POLICY())
    except _publication.CommittedSourceConflict:
        raise
    except (TypeError, ValueError, KeyError, IndexError, AttributeError):
        return False


def check_section(full):
    """Detach and check a full-purpose artifact without reconstructing sources."""
    try:
        result = _live._plain(full)
        _require(type(result) is dict and set(result) == {"schema_version", "purpose", "equipment"}
            and type(result["schema_version"]) is int and result["schema_version"] == SCHEMA_VERSION
            and type(result["purpose"]) is str and result["purpose"] == PURPOSE)
        _section.check_section(result["equipment"])
        _require(result["equipment"]["dependency_plan"] is None)
        return result
    except _publication.CommittedSourceConflict:
        raise
    except (_live.LiveOverlayUnavailable, _section.UnsupportedEquipment,
            TypeError, ValueError, KeyError, IndexError, AttributeError, RecursionError):
        raise UnsupportedFullEquipment("unsupported_full_equipment_display") from None


def prepare(equipment, manager):
    """Replace the scoped manager with the actual full-native detached manager."""
    try:
        _require(native_policy())
        result = _live._plain(equipment)
        _section.check_section(result)
        result["manager"] = _live._plain(manager)
        result["dependency_plan"] = None
        return check_section({"schema_version": SCHEMA_VERSION, "purpose": PURPOSE, "equipment": result})
    except _publication.CommittedSourceConflict:
        raise
    except (_live.LiveOverlayUnavailable, _section.UnsupportedEquipment,
            TypeError, ValueError, KeyError, IndexError, AttributeError, RecursionError):
        raise UnsupportedFullEquipment("unsupported_full_equipment_display") from None


# Capture after definitions and every referenced constant exists. The policy
# excludes itself from internal recipes; callers hold its original recipe.
_HELPER_RECIPES = tuple((name, _CAPTURE(globals()[name])) for name in (
    "_require", "_action_free_matches", "_modules_current", "_contracts_current",
    "_model_current", "check_section", "prepare"))
_ORIGINAL_POLICY_RECIPE = _CAPTURE(native_policy)
_ORIGINAL_SELF_RECIPES = tuple((name, _CAPTURE(globals()[name]))
    for name in ("native_policy", "prepare", "check_section"))
