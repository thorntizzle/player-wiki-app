"""Complete optional full Character Inventory display, without viewer grants.

The accepted Session envelope owns all live item calculations. This wrapper
adds the actual native manager and separately source-qualified external spell
choices. Current route permissions, native writes and closing proofs remain
the caller's responsibility; preparation never records a positive permission.
"""
from __future__ import annotations

from types import CodeType, FunctionType
from urllib.parse import urlsplit

from ._native_read_policy import _capture_function_recipe, _function_recipe_matches
from ._prepared_character_stock_recipes import INVENTORY_DISPLAY_RECIPES
from .committed_publication import CommittedSourceConflict
from .prepared_character_live import LiveOverlayUnavailable, _plain, _same
from . import prepared_character_inventory as _inventory
from . import character_item_storage as _storage
from . import character_item_casting as _casting
from . import character_source_authority as _authority
from . import character_equipment_activation as _activation
from . import character_builder_equipment as _equipment
from . import character_mechanics_projection as _projection
from . import character_builder_foundation as _foundation
from . import character_builder_spells as _builder_spells
from . import repository as _repository
from . import character_assets as _assets
from . import character_builder_catalogs as _catalogs
from . import character_page_records as _pages


SCHEMA_VERSION = 1
_MANAGER_FIELDS = {"search_url", "campaign_item_page_options", "removable_item_refs", "supplemental_items"}
_SUPPLEMENTAL_FIELDS = {
    "id", "name", "quantity", "weight", "notes", "charges_current", "charges_max",
    "active_infusions", "is_attuned", "page_ref", "href", "is_systems_item",
    "is_campaign_item", "page_options", "source_label",
}
_SPELL_REF_FIELDS = {"entry_key", "entry_type", "library_slug", "source_id", "slug", "title",
                     "level", "body_digest", "metadata_digest"}
_MALFORMED = (LiveOverlayUnavailable, _inventory.UnsupportedInventory,
              TypeError, ValueError, KeyError, IndexError, AttributeError, RecursionError)


class UnsupportedFullInventory(ValueError):
    """A complete full Inventory display cannot be consumed safely."""


def _require(condition):
    if not condition:
        raise UnsupportedFullInventory("unsupported_full_inventory_display")


def _detach(value):
    try:
        return _plain(value)
    except LiveOverlayUnavailable:
        raise UnsupportedFullInventory("unsupported_full_inventory_display") from None


def _text(value, *, nonempty=False):
    _require(type(value) is str and (not nonempty or bool(value)))
    return value


def _identity(value):
    _text(value, nonempty=True)
    _require(value == value.strip() and all(ord(char) >= 32 for char in value))
    return value


def _local_url(value, *, allow_empty=False):
    _text(value)
    if allow_empty and value == "":
        return
    _require(value.startswith("/") and not value.startswith("//")
             and "\\" not in value and all(ord(char) >= 32 for char in value))
    parts = urlsplit(value)
    _require(not parts.scheme and not parts.netloc and not parts.query and not parts.fragment)


def _options(value):
    _require(type(value) is list and len(value) <= 4096)
    seen = set()
    for option in value:
        _require(type(option) is dict and set(option) == {"value", "label"})
        identity = _identity(option["value"])
        _text(option["label"], nonempty=True)
        _require(identity not in seen)
        seen.add(identity)


def _check_manager(manager):
    _require(type(manager) is dict and set(manager) == _MANAGER_FIELDS)
    _local_url(manager["search_url"])
    _options(manager["campaign_item_page_options"])
    removable = manager["removable_item_refs"]
    _require(type(removable) is list and len(removable) <= 512)
    for identity in removable:
        _identity(identity)
    _require(removable == sorted(set(removable)))
    rows = manager["supplemental_items"]
    _require(type(rows) is list and len(rows) <= 512)
    ids, ordering = set(), []
    campaign_options = manager["campaign_item_page_options"]
    campaign_values = {row["value"] for row in campaign_options}
    for row in rows:
        _require(type(row) is dict and set(row) == _SUPPLEMENTAL_FIELDS)
        identity = _identity(row["id"])
        _require(identity not in ids)
        ids.add(identity)
        for field in ("name", "weight", "notes", "page_ref", "source_label"):
            _text(row[field])
        _require(type(row["quantity"]) is int and row["quantity"] >= 0
                 and all(type(row[key]) is bool for key in ("is_attuned", "is_systems_item", "is_campaign_item"))
                 and not (row["is_systems_item"] and row["is_campaign_item"]))
        ordering.append((row["name"].lower(), identity.lower()))
        # These are raw observations for removal review, not qualified current
        # counters. Keep their actual native scalar representation unchanged.
        for field in ("charges_current", "charges_max"):
            _require(row[field] is None or type(row[field]) in (str, int))
        infusions = row["active_infusions"]
        _require(type(infusions) is list and len(infusions) <= 512)
        for infusion in infusions:
            _require(type(infusion) is dict and set(infusion) <= {
                "infusion_key", "name", "source_feature_id", "effect_key", "key"}
                and all(type(value) is str for value in infusion.values()))
        _local_url(row["href"], allow_empty=True)
        _options(row["page_options"])
        # The actual native closure preserves the all-Items option order in
        # each row and may additionally include its current out-of-section ref.
        retained = [option for option in row["page_options"] if option["value"] in campaign_values]
        extras = [option for option in row["page_options"] if option["value"] not in campaign_values]
        _require(_same(retained, campaign_options)
                 and len(extras) <= 1 and all(option["value"] == row["page_ref"] for option in extras))
        if row["is_systems_item"]:
            _require(row["source_label"].startswith("Systems item (") and row["source_label"].endswith(")"))
        elif row["is_campaign_item"]:
            _require(bool(row["page_ref"]) and row["source_label"] == "Campaign item")
        else:
            _require(not row["page_ref"] and row["source_label"] == "Custom item")
    _require(ordering == sorted(ordering))


def check_manager(manager):
    """Return detached complete native manager facts, never edit permission."""
    try:
        result = _detach(manager)
        _check_manager(result)
        return result
    except CommittedSourceConflict:
        raise
    except _MALFORMED:
        raise UnsupportedFullInventory("unsupported_full_inventory_display") from None


def _check_external(external, inventory):
    _require(type(external) is list and len(external) <= 512)
    storage_rows = [(row, plan) for row, plan in zip(
        inventory["presentation"]["inventory"], inventory["rows"]) if row["spell_storage"] is not None]
    _require(len(storage_rows) == len(external))
    for descriptor, (row, plan) in zip(external, storage_rows):
        _require(type(descriptor) is dict and set(descriptor) == {"id", "minimum", "maximum", "spells"}
                 and descriptor["id"] == row["id"] and type(plan["storage"]) is dict
                 and type(descriptor["minimum"]) is int and type(descriptor["maximum"]) is int
                 and 1 <= descriptor["minimum"] <= descriptor["maximum"] <= 9
                 and descriptor["minimum"] == plan["storage"]["minimum"]
                 and descriptor["maximum"] == plan["storage"]["maximum"]
                 and type(descriptor["spells"]) is list and len(descriptor["spells"]) <= 4096)
        keys = set()
        for spell in descriptor["spells"]:
            _require(type(spell) is dict and set(spell) == _SPELL_REF_FIELDS)
            for field in ("entry_key", "entry_type", "library_slug", "source_id", "slug", "title"):
                _identity(spell[field])
            _require(spell["entry_type"] == "spell" and spell["entry_key"] not in keys
                     and type(spell["level"]) is int
                     and descriptor["minimum"] <= spell["level"] <= descriptor["maximum"])
            keys.add(spell["entry_key"])
            for field in ("body_digest", "metadata_digest"):
                digest = _text(spell[field])
                _require(len(digest) == 64 and all(char in "0123456789abcdef" for char in digest))


def check_section(section):
    """Return a detached checked full envelope before selected consumption."""
    try:
        result = _detach(section)
        _require(type(result) is dict and set(result) == {
            "schema_version", "inventory", "manager", "external_choices"}
            and type(result["schema_version"]) is int and result["schema_version"] == SCHEMA_VERSION)
        _inventory.check_section(result["inventory"])
        _check_manager(result["manager"])
        _check_external(result["external_choices"], result["inventory"])
        refs = {row["item_ref"] for row in result["inventory"]["presentation"]["inventory"]}
        _require(set(result["manager"]["removable_item_refs"]) <= refs)
        return result
    except CommittedSourceConflict:
        raise
    except _MALFORMED:
        raise UnsupportedFullInventory("unsupported_full_inventory_display") from None


def build_section(record, projection, inventory_section, manager, *, systems_service):
    """Wrap actual Session facts and native manager with real external sources."""
    try:
        _require(native_policy() and type(projection) is dict)
        inventory = _detach(_inventory.check_section(inventory_section))
        authority, state = projection.get("source_authority"), projection.get("state")
        _require(type(authority) is _AUTHORITY_CLASS and type(state) is dict
                 and authority.state_revision == record.state_record.revision
                 and inventory["presentation"]["state_revision"] == record.state_record.revision
                 and inventory["presentation"]["slug"] == record.definition.character_slug)
        entries = authority.item_capability_entries(record.definition)
        _require(type(entries) is list and all(type(entry) is dict for entry in entries))
        lookup = {entry["physical_id"]: entry for entry in entries}
        _require(len(lookup) == len(entries))
        external = []
        spell_references = None
        for row, plan in zip(inventory["presentation"]["inventory"], inventory["rows"]):
            baseline = row["spell_storage"]
            if baseline is None:
                continue
            entry = lookup.get(row["id"])
            _require(entry is not None and entry["catalog_id"] == row["item_ref"])
            rule = entry["capability"].get("storage")
            _require(type(rule) is dict and type(plan["storage"]) is dict
                     and rule["minimum_level"] == plan["storage"]["minimum"]
                     and rule["maximum_level"] == plan["storage"]["maximum"])
            if spell_references is None:
                spell_references = _casting.external_spell_references(record.definition.campaign_slug, systems_service)
            actual = _detach(_storage.present_storage(state, record.definition, authority, entry,
                                                       external_choices=spell_references,
                                                       include_store_choices=False))
            _require(type(actual) is dict)
            spells = actual.pop("external_spell_options")
            actual["external_spell_options"] = []
            # This adds only the full-page source list. A changed custody,
            # current metric, slot option or other native field must decline.
            _require(_same(actual, baseline))
            external.append({"id": row["id"], "minimum": rule["minimum_level"],
                             "maximum": rule["maximum_level"], "spells": spells})
        return check_section({"schema_version": SCHEMA_VERSION, "inventory": inventory,
                              "manager": manager, "external_choices": external})
    except CommittedSourceConflict:
        raise
    except _MALFORMED:
        raise UnsupportedFullInventory("unsupported_full_inventory_display") from None


def overlay(section, metadata, *, include_external_choices=False):
    """Overlay current Session mechanics and freshly gated external choices."""
    try:
        _require(native_policy() and type(include_external_choices) is bool)
        envelope = check_section(section)
        result = _inventory.overlay(envelope["inventory"], metadata)
        choices = {row["id"]: row["spells"] for row in envelope["external_choices"]}
        for row in result["inventory"]:
            storage = row["spell_storage"]
            if storage is not None:
                _require(row["id"] in choices and storage["external_spell_options"] == [])
                if include_external_choices:
                    storage["external_spell_options"] = _detach(choices[row["id"]])
        return result
    except CommittedSourceConflict:
        raise
    except _MALFORMED:
        raise UnsupportedFullInventory("unsupported_full_inventory_display") from None


# Import at stock app bootstrap. App-local manager closures/catalog aliases are
# checked separately by the app owner; no request or provider is forged here.
_RECIPE_NAMES = (
    (_inventory, ("native_policy", "check_section", "overlay")),
    (_casting, ("external_spell_references",)),
    (_activation, ("effective_definition", "analyze_activation",
                   "activation_value_issue", "require_activation_values",
                   "inventory_row_has_item")),
    (_projection, ("build_character_inventory_item_ref",)),
    (_equipment, ("_normalize_equipment_payloads", "_recover_equipment_link_payloads",
        "_normalize_page_ref_payload", "_normalize_equipment_quantity", "_normalize_merge_text",
        "_format_currency_seed", "_merge_currency_seed", "_dedupe_preserve_order",
        "_normalize_explicit_link_identity", "explicit_weapon_wield_mode",
        "_normalize_weapon_wield_mode_value", "_weapon_wield_mode_options_for_profile",
        "describe_equipment_state_support", "_resolve_weapon_bonus_from_metadata", "_resolve_item_entry",
        "_metadata_requires_attunement", "_metadata_is_magic_item", "_split_magic_item_name",
        "_humanize_item_reference", "_humanize_words", "_parse_optional_int_value",
        "_build_armor_profile", "_armor_profile_from_entry", "_materialize_builtin_profile_value",
        "_profile_item_entry", "_item_support_metadata_from_entry", "_weapon_profile_from_resolved_item",
        "_armor_profile_from_resolved_item", "_equipped_armor_profiles")),
    (_foundation, ("_extract_campaign_page_ref", "_systems_ref_slug")),
    (_builder_spells, ("_merge_name_candidates",)),
    (_repository, ("normalize_lookup", "slugify")),
    (_assets, ("build_character_item_catalog",)),
    (_pages, ("list_visible_character_page_records", "_committed_visible_records", "_normalized_sections")),
    (_catalogs, ("_build_item_catalog", "_item_catalog_indices", "_item_catalog_auxiliary",
        "_builtin_phb_item_profile_snapshots", "_freeze_builtin_profile_value", "_materialize_builtin_profile_value",
        "_attach_campaign_item_page_support", "_build_campaign_item_page_support",
        "_build_campaign_item_support_metadata", "_campaign_item_page_support_metadata",
        "_merge_campaign_item_support_metadata", "_resolve_campaign_item_weapon_title",
        "_list_campaign_enabled_entries", "_first_entries_by_builder_key",
        "_builder_service_cache_identity", "_builder_cache_context",
        "_builder_cache_get", "_builder_request_cache", "_cache_key_is_current")),
)
_RECIPES = INVENTORY_DISPLAY_RECIPES + tuple(
    (owner, name, _capture_function_recipe(vars(owner).get(name)))
    for owner, names in _RECIPE_NAMES for name in names
)
_MODULES = tuple((name, globals()[name]) for name in (
    "_inventory", "_storage", "_casting", "_authority", "_activation", "_equipment",
    "_projection", "_foundation", "_builder_spells", "_repository", "_assets", "_catalogs", "_pages"))
_AUTHORITY_CLASS = _authority.SourceAuthority
_PLAIN_ALIASES = tuple((name, globals()[name]) for name in ("_plain", "_same", "urlsplit"))


def _capture_sentinel_helper(name):
    """Finite stock sentinel-default recipe; never unwrap a decorated helper."""
    function = vars(_equipment).get(name)
    if type(function) is not FunctionType or function.__closure__ is not None:
        return None
    sentinel = vars(_equipment).get("_UNRESOLVED_ITEM_ENTRY")
    if type(sentinel) is not object:
        return None
    atoms = (type(None), bool, int, float, str, bytes)
    defaults, keywords = function.__defaults__, function.__kwdefaults__
    if (defaults is not None and (type(defaults) is not tuple
            or any(type(value) not in atoms for value in defaults))):
        return None
    if (type(keywords) is not dict or keywords.get("entry") is not sentinel
            or any(type(key) is not str or (value is not sentinel and type(value) not in atoms)
                   for key, value in keywords.items())):
        return None
    names, pending = set(), [function.__code__]
    while pending:
        code = pending.pop()
        names.update(code.co_names)
        pending.extend(value for value in code.co_consts if type(value) is CodeType)
    namespace, builtins = function.__globals__, function.__builtins__
    if type(namespace) is not dict or type(builtins) is not dict:
        return None
    bindings = tuple((key, key in namespace,
        namespace[key] if key in namespace else builtins.get(key)) for key in sorted(names))
    return (function, function.__code__, defaults, keywords, tuple(keywords.items()),
            namespace, builtins, bindings, sentinel)


def _sentinel_helper_matches(name, recipe):
    if recipe is None:
        return False
    function, code, defaults, keywords, values, namespace, builtins, bindings, sentinel = recipe
    return (vars(_equipment).get(name) is function and function.__code__ is code
        and function.__defaults__ is defaults and function.__kwdefaults__ is keywords
        and function.__closure__ is None and function.__globals__ is namespace
        and function.__builtins__ is builtins and len(keywords) == len(values)
        and all(type(key) is str for key in keywords)
        and all(key in keywords and keywords[key] is value for key, value in values)
        and vars(_equipment).get("_UNRESOLVED_ITEM_ENTRY") is sentinel
        and all((key in namespace) is local
            and (namespace[key] if local else builtins.get(key)) is value
            for key, local, value in bindings))


_SENTINEL_RECIPES = tuple((name, _capture_sentinel_helper(name)) for name in (
    "_resolve_item_support_metadata", "_resolve_armor_profile", "_resolve_weapon_profile"))

_BINDING_MISSING = object()
_GETATTR_DEFAULT = getattr


def _named_bindings(function, *, mutable_generation=False):
    namespace, builtins = function.__globals__, function.__builtins__
    if type(namespace) is not dict or type(builtins) is not dict:
        return None
    names, pending = set(), [function.__code__]
    while pending:
        code = pending.pop()
        names.update(code.co_names)
        pending.extend(value for value in code.co_consts if type(value) is CodeType)
    bindings = tuple((key, key in namespace,
        namespace[key] if key in namespace else builtins.get(key, _BINDING_MISSING))
        for key in sorted(names) if not (mutable_generation and key == "_BUILDER_CACHE_GENERATION"))
    if mutable_generation and (type(namespace.get("_BUILDER_CACHE_GENERATION")) is not int
                               or namespace["_BUILDER_CACHE_GENERATION"] < 0):
        return None
    return namespace, builtins, bindings, mutable_generation


def _bindings_match(function, recipe):
    if recipe is None:
        return False
    namespace, builtins, bindings, mutable_generation = recipe
    return (function.__globals__ is namespace and function.__builtins__ is builtins
        and (not mutable_generation or type(namespace.get("_BUILDER_CACHE_GENERATION")) is int
             and namespace["_BUILDER_CACHE_GENERATION"] >= 0)
        and all((key in namespace) is local
            and (namespace[key] if local else builtins.get(key, _BINDING_MISSING)) is value
            for key, local, value in bindings))


def _capture_catalog_variant(name):
    """Only four known stock declarations need a nonstandard recipe."""
    function = vars(_catalogs).get(name)
    if type(function) is not FunctionType or function.__closure__ is not None:
        return None
    defaults, keywords = function.__defaults__, function.__kwdefaults__
    if name == "_item_catalog_groups":
        valid = (type(defaults) is tuple and len(defaults) == 1
                 and defaults[0] is _GETATTR_DEFAULT and keywords is None)
    elif name == "_sort_entries_for_builder":
        valid = (defaults is None and type(keywords) is dict and set(keywords) == {"field"}
                 and keywords["field"] is _GETATTR_DEFAULT)
    elif name == "_cached_builder_entry_records":
        valid = (defaults is None and type(keywords) is dict
                 and set(keywords) == {"entry_types", "capture_generation"}
                 and type(keywords["entry_types"]) is tuple and not keywords["entry_types"]
                 and keywords["capture_generation"] is None)
    elif name == "_builder_process_cache_get":
        valid = (defaults is None and type(keywords) is dict
                 and set(keywords) == {"revision_checked"} and keywords["revision_checked"] is False)
    else:
        return None
    if not valid:
        return None
    bindings = _named_bindings(function, mutable_generation=name == "_builder_process_cache_get")
    if bindings is None:
        return None
    return function, function.__code__, defaults, keywords, tuple((keywords or {}).items()), bindings


def _catalog_variant_matches(name, recipe):
    if recipe is None:
        return False
    function, code, defaults, keywords, values, bindings = recipe
    return (vars(_catalogs).get(name) is function and function.__code__ is code
        and function.__closure__ is None and function.__defaults__ is defaults
        and function.__kwdefaults__ is keywords
        and (keywords is None or len(keywords) == len(values)
             and all(type(key) is str for key in keywords)
             and all(key in keywords and keywords[key] is value for key, value in values))
        and _bindings_match(function, bindings))


_CATALOG_VARIANTS = tuple((name, _capture_catalog_variant(name)) for name in (
    "_item_catalog_groups", "_sort_entries_for_builder",
    "_cached_builder_entry_records", "_builder_process_cache_get"))
# PHB loaders and their immutable-snapshot cache are opaque native wrappers.
# Detect replacement at every retained edge; never unwrap or probe their code.
_PHB_WRAPPERS = tuple((owner, name, vars(owner).get(name)) for owner, names in (
    (_catalogs, ("_immutable_normalized_phb_item_profiles", "_load_phb_weapon_profiles", "_load_phb_armor_profiles")),
    (_equipment, ("_load_phb_weapon_profiles", "_load_phb_armor_profiles")),
) for name in names)


def _capture_cache_class(name):
    kind = vars(_catalogs).get(name)
    if type(kind) is not type:
        return None
    namespace = type.__getattribute__(kind, "__dict__")
    declarations = tuple(namespace.items())
    methods = []
    for method_name in ("__init__", "__new__"):
        if method_name not in namespace:
            continue
        declaration = namespace[method_name]
        function = declaration.__func__ if type(declaration) is staticmethod else declaration
        if type(function) is not FunctionType:
            return None
        if name == "_RevisionBoundCacheKey" and method_name == "__new__":
            closure = function.__closure__
            if (function.__defaults__ is not None or function.__kwdefaults__ is not None
                    or function.__code__.co_freevars != ("__class__",)
                    or type(closure) is not tuple or len(closure) != 1):
                return None
            try:
                if closure[0].cell_contents is not kind:
                    return None
            except ValueError:
                return None
            recipe = ("class_cell", function, function.__code__, closure, _named_bindings(function))
        else:
            recipe = ("plain", function, _capture_function_recipe(function))
            if recipe[2] is None:
                return None
        methods.append(recipe)
    return kind, type.__getattribute__(kind, "__mro__"), declarations, tuple(methods)


def _cache_class_matches(name, recipe):
    if recipe is None:
        return False
    kind, mro, declarations, methods = recipe
    if vars(_catalogs).get(name) is not kind or type.__getattribute__(kind, "__mro__") is not mro:
        return False
    namespace = type.__getattribute__(kind, "__dict__")
    if len(namespace) != len(declarations) or any(namespace.get(key, _BINDING_MISSING) is not value
                                                for key, value in declarations):
        return False
    for method in methods:
        if method[0] == "plain":
            if not _function_recipe_matches(method[2], method[1]):
                return False
        else:
            _, function, code, closure, bindings = method
            if (function.__code__ is not code or function.__defaults__ is not None
                    or function.__kwdefaults__ is not None or function.__closure__ is not closure
                    or not _bindings_match(function, bindings)):
                return False
            try:
                if closure[0].cell_contents is not kind:
                    return False
            except ValueError:
                return False
    return True


_CACHE_CLASSES = tuple((name, _capture_cache_class(name)) for name in (
    "_RevisionBoundCacheKey", "_BuilderCacheFlight"))


def native_policy():
    """Admit the fixed stock manager/catalog family, never a provider probe."""
    return (all(globals().get(name) is module for name, module in _MODULES)
        and _authority.SourceAuthority is _AUTHORITY_CLASS
        and all(globals().get(name) is value for name, value in _PLAIN_ALIASES)
        and all(_function_recipe_matches(recipe, vars(owner).get(name))
                for owner, name, recipe in _RECIPES)
        and all(_sentinel_helper_matches(name, recipe) for name, recipe in _SENTINEL_RECIPES)
        and all(_catalog_variant_matches(name, recipe) for name, recipe in _CATALOG_VARIANTS)
        and all(value is not None and vars(owner).get(name) is value for owner, name, value in _PHB_WRAPPERS)
        and all(_cache_class_matches(name, recipe) for name, recipe in _CACHE_CLASSES)
        and _inventory.native_policy())
