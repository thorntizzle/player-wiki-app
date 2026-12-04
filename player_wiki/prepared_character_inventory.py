"""Optional, actor-neutral Session Inventory display and checked live plan.

Compilation uses the real Inventory projection and raw character owner. Reads
only reduce signed plain display facts; they never manufacture SourceAuthority
or authorize a mutation. Item state other than qualified live counters remains
bound to the ordinary prepared baseline token.
"""
from __future__ import annotations

from ._native_read_policy import (
    _capture_class_recipe, _class_recipe_matches, _capture_function_recipe, _function_recipe_matches,
)
from ._prepared_character_stock_recipes import INVENTORY_DISPLAY_RECIPES
from .prepared_character_live import (
    LiveOverlayUnavailable, _plain, _same, _slot_state, _spellcasting,
    overlay_section, recognized_avatar_counter_kind,
)
from . import character_presenter as _presenter
from . import character_numeric_presentation as _numeric
from . import character_item_casting as _casting
from . import character_item_capabilities as _capabilities
from . import character_item_actions as _actions
from . import character_item_prepared as _ammunition
from . import character_item_storage as _storage
from . import character_spell_slots as _slots
from . import character_equipment_activation as _activation
from . import character_source_authority as _authority
from . import character_spell_metrics as _metrics
from . import character_profile as _profile
from . import character_mechanics_projection as _projection
from . import character_builder_spells as _builder_spells
from . import item_spell_support as _spell_support
from . import prepared_character_live as _live


SCHEMA_VERSION = 1
PRESENTATION_FIELDS = (
    "slug", "name", "state_revision", "source_authority_identity",
    "current_hp", "max_hp", "temp_hp", "hit_dice", "numeric_statuses",
    "historical_numeric_rows", "projection_warnings", "hp_edit_allowed",
    "hit_dice_edit_allowed", "max_hp_raw", "class_level_text", "header_segments",
    "species", "background", "alignment", "identity_details",
    "inventory", "currency", "currency_values", "other_currency",
)
_ROW_FIELDS = {
    "id", "item_ref", "name", "href", "description_html", "quantity", "weight",
    "notes", "tags", "is_equipped", "is_attuned", "charges_current", "charges_max",
    "charges_raw_current", "charges_raw_max", "charges_authority_status", "item_uses_rule",
    "item_capability_notes", "item_noncasting_action", "prepared_ammunition",
    "item_casting_modes", "spell_storage", "charges_label", "active_infusions",
}
_MODE_FIELDS = {
    "id", "title", "spell_entry_key", "activation", "casting_level", "minimum_slot_level",
    "slot_cost", "counter_cost", "timing", "components", "trigger", "spell", "enabled",
    "disabled_reason", "slot_options",
}
_BLOCKERS = {"active", "source_present", "level_sufficient", "counter_sufficient"}


class UnsupportedInventory(ValueError):
    """The optional pane has no closed native display contract."""


def _require(condition):
    if not condition:
        raise UnsupportedInventory("unsupported_inventory_display")


def _detach(value):
    try:
        return _plain(value)
    except LiveOverlayUnavailable:
        raise UnsupportedInventory("unsupported_inventory_display") from None


def _integer(value, minimum=0, maximum=None):
    _require(type(value) is int and value >= minimum
             and (maximum is None or value <= maximum))
    return value


def _text(value, *, nonempty=False):
    _require(type(value) is str and (not nonempty or bool(value)))
    return value


def _options(slot_presentation, minimum=1, maximum=9):
    return [row for row in _slots.spell_slot_options_from_contributions(
        slot_presentation["slot_pools"]) if minimum <= row["level"] <= maximum
        and type(row.get("available")) is int and row["available"] > 0]


def _mode_reason(plan, options):
    # Deliberately retain the native modes_for_item precedence, including the
    # independent free-use counter check only for counter-cost modes.
    return ("Item is not currently active." if not plan["active"] else
            "Current spell source needs repair." if not plan["source_present"] else
            "Declared casting level is below the spell's level." if not plan["level_sufficient"] else
            "Free uses are unrecorded or exhausted." if not plan["counter_sufficient"] else
            "No qualified available spell slot." if plan["slot_cost"] and not options else "")


def _reduce(presentation, plans, slot_presentation, *, include_store_choices=False):
    _require(len(presentation["inventory"]) == len(plans))
    for row, plan in zip(presentation["inventory"], plans):
        _require(row["id"] == plan["id"] and row["item_ref"] == plan["item_ref"]
                 and len(row["item_casting_modes"]) == len(plan["modes"]))
        for mode, descriptor in zip(row["item_casting_modes"], plan["modes"]):
            _require(mode["id"] == descriptor["id"]
                     and mode["slot_cost"] == descriptor["slot_cost"]
                     and mode["minimum_slot_level"] == descriptor["minimum_slot_level"])
            options = _options(slot_presentation, descriptor["minimum_slot_level"]) if descriptor["slot_cost"] else []
            reason = _mode_reason(descriptor, options)
            mode.update(slot_options=options, enabled=not reason, disabled_reason=reason)
        storage = row["spell_storage"]
        rule = plan["storage"]
        _require((storage is None) == (rule is None))
        if rule is not None:
            storage["slot_options"] = _options(slot_presentation, rule["minimum"], rule["maximum"])
            if include_store_choices:
                storage["store_choices"] = _storage.present_store_choices(
                    storage, slot_presentation["slot_pools"], minimum=rule["minimum"], maximum=rule["maximum"],
                )
        ammunition = plan["ammunition"]
        if ammunition is not None:
            dto = row["prepared_ammunition"]
            options = _options(slot_presentation)
            dto.update(slot_options=options, can_load=bool(ammunition["known_empty"]
                and ammunition["owner"] and ammunition["load_active"] and options))


def _check_slots(value):
    _require(type(value) is dict and set(value) == {"slot_pools", "slots", "slot_totals"}
             and type(value["slot_pools"]) is list and len(value["slot_pools"]) <= 128)
    ids, keys = set(), set()
    for pool in value["slot_pools"]:
        _require(type(pool) is dict and set(pool) in (
            {"id", "title", "shared", "row_ids", "source_kind", "lifecycle", "slots", "needs_repair"},
            {"id", "title", "shared", "row_ids", "source_kind", "source_key", "lifecycle", "slots", "needs_repair"}))
        identity = _text(pool["id"])
        _require(identity not in ids and type(pool["shared"]) is bool
                 and type(pool["needs_repair"]) is bool and type(pool["row_ids"]) is list
                 and all(type(row) is str for row in pool["row_ids"])
                 and type(pool["slots"]) is list and len(pool["slots"]) <= 9)
        ids.add(identity)
        for field in ("title", "source_kind", "lifecycle"):
            _text(pool[field])
        if "source_key" in pool:
            _text(pool["source_key"])
        for slot in pool["slots"]:
            _require(type(slot) is dict and set(slot) == {"level", "label", "slot_lane_id", "used",
                "max", "raw_max", "available", "authority_status", "can_edit", "is_granted"})
            level = _integer(slot["level"], 1, 9)
            _require(slot["slot_lane_id"] == identity and (identity, level) not in keys
                     and type(slot["can_edit"]) is bool and type(slot["is_granted"]) is bool)
            keys.add((identity, level))
            _text(slot["label"])
            _text(slot["authority_status"])
            used = _integer(slot["used"])
            if slot["can_edit"]:
                maximum = _integer(slot["max"])
                _require(used <= maximum and type(slot["available"]) is int
                         and slot["available"] == maximum - used)
            else:
                _require(slot["max"] is None and slot["available"] is None)
    _require(_same(value["slots"], value["slot_pools"][0]["slots"] if len(value["slot_pools"]) == 1 else [])
             and _same(value["slot_totals"], _slots.spell_slot_totals(value["slot_pools"])))


def check_section(section):
    """Validate the optional signed envelope before selected consumption."""
    _require(type(section) is dict and set(section) == {
        "schema_version", "presentation", "slot_presentation", "rows", "avatar_kind"}
        and type(section["schema_version"]) is int and section["schema_version"] == SCHEMA_VERSION)
    # Enforce the same finite plain representation bound used by live overlays.
    _detach(section)
    selected = section["presentation"]
    _require(type(selected) is dict and set(selected) == set(PRESENTATION_FIELDS) | {
        "presentation_scope", "projection_fields", "death_save_summary", "divine_avatar_forms_state"}
        and selected["presentation_scope"] == "inventory"
        and selected["projection_fields"] == list(PRESENTATION_FIELDS))
    _text(selected["slug"], nonempty=True)
    _text(selected["name"], nonempty=True)
    _integer(selected["state_revision"])
    _require(type(selected["hp_edit_allowed"]) is bool
             and type(selected["hit_dice_edit_allowed"]) is bool)
    _require(section["avatar_kind"] is None or type(section["avatar_kind"]) is str
             and section["avatar_kind"] in {"inactive", "active"})
    _require(type(selected["numeric_statuses"]) is dict
             and type(selected["inventory"]) is list and len(selected["inventory"]) <= 512
             and type(section["rows"]) is list and len(section["rows"]) == len(selected["inventory"]))
    _require(type(selected["currency_values"]) is dict and set(selected["currency_values"]) == {"cp", "sp", "ep", "gp", "pp"}
             and type(selected["currency"]) is list and len(selected["currency"]) == 5
             and type(selected["other_currency"]) is list
             and all(type(item) is str for item in selected["other_currency"]))
    for coin, currency in zip(("cp", "sp", "ep", "gp", "pp"), selected["currency"]):
        _require(type(currency) is dict and set(currency) == {"label", "amount", "key", "description"}
                 and currency["key"] == coin and currency["label"] == coin.upper()
                 and currency["description"] == "" and type(currency["amount"]) is int
                 and type(selected["currency_values"][coin]) is int
                 and selected["currency_values"][coin] == currency["amount"])
    _check_slots(section["slot_presentation"])
    ids = set()
    for row, plan in zip(selected["inventory"], section["rows"]):
        _require(type(row) is dict and set(row) == _ROW_FIELDS
                 and type(plan) is dict and set(plan) == {"id", "item_ref", "modes", "storage", "ammunition"})
        identity = _text(row["id"], nonempty=True)
        _require(identity not in ids and plan["id"] == identity and plan["item_ref"] == row["item_ref"])
        ids.add(identity)
        for field in ("item_ref", "name", "href", "description_html", "weight", "notes",
                      "charges_authority_status", "charges_label"):
            _text(row[field])
        _integer(row["quantity"])
        _require(type(row["is_equipped"]) is bool and type(row["is_attuned"]) is bool
                 and type(row["tags"]) is list and all(type(tag) is str for tag in row["tags"])
                 and type(row["item_casting_modes"]) is list and len(row["item_casting_modes"]) <= 8
                 and type(plan["modes"]) is list and len(plan["modes"]) == len(row["item_casting_modes"]))
        mode_ids = set()
        for mode, descriptor in zip(row["item_casting_modes"], plan["modes"]):
            _require(type(mode) is dict and set(mode) == _MODE_FIELDS
                     and type(descriptor) is dict and set(descriptor) == _BLOCKERS | {
                         "id", "minimum_slot_level", "slot_cost"}
                     and all(type(descriptor[key]) is bool for key in _BLOCKERS)
                     and type(mode["enabled"]) is bool and type(mode["slot_options"]) is list)
            mode_id = _text(mode["id"], nonempty=True)
            _require(mode_id not in mode_ids and mode_id == descriptor["id"]
                     and type(descriptor["slot_cost"]) is int and descriptor["slot_cost"] in {0, 1}
                     and type(mode["slot_cost"]) is int and mode["slot_cost"] == descriptor["slot_cost"]
                     and type(mode["counter_cost"]) is int and mode["counter_cost"] == 1 - mode["slot_cost"])
            mode_ids.add(mode_id)
            for field in ("title", "spell_entry_key", "activation", "timing", "components", "trigger", "disabled_reason"):
                _text(mode[field])
            _integer(descriptor["minimum_slot_level"], descriptor["slot_cost"], 9)
            _require(type(mode["minimum_slot_level"]) is int
                     and mode["minimum_slot_level"] == descriptor["minimum_slot_level"]
                     and (mode["slot_cost"] == 1 or descriptor["minimum_slot_level"] == 0)
                     and (mode["slot_cost"] == 0 or descriptor["counter_sufficient"]))
        storage, rule = row["spell_storage"], plan["storage"]
        _require((storage is None) == (rule is None))
        if rule is not None:
            _require(type(rule) is dict and set(rule) == {"minimum", "maximum"}
                     and type(storage) is dict and set(storage) == {"known", "reason", "active", "can_initialize",
                         "capacity", "occupied", "spells", "choices", "slot_options", "external_spell_options"}
                     and storage["external_spell_options"] == [])
            _require(all(type(storage[key]) is bool for key in ("known", "active", "can_initialize"))
                     and type(storage["spells"]) is list and type(storage["choices"]) is list
                     and type(storage["slot_options"]) is list)
            _text(storage["reason"])
            minimum = _integer(rule["minimum"], 1, 9)
            maximum = _integer(rule["maximum"], minimum, 9)
            _integer(storage["capacity"], 1)
            if storage["known"]:
                _integer(storage["occupied"], 0, storage["capacity"])
            for choice in storage["choices"]:
                _require(type(choice) is dict and type(choice.get("spell_ref")) is dict)
                for field in ("id", "label", "class_row_id"):
                    _text(choice.get(field), nonempty=True)
                _integer(choice["spell_ref"].get("level"), minimum, maximum)
        ammo = plan["ammunition"]
        if ammo is not None:
            _require(type(ammo) is dict and set(ammo) == {"known_empty", "owner", "load_active"}
                     and all(type(flag) is bool for flag in ammo.values())
                     and type(row["prepared_ammunition"]) is dict
                     and set(row["prepared_ammunition"]) == {"known", "reason", "payload", "loaded_choice",
                        "can_observe", "choices", "slot_options", "can_load", "can_discharge", "activation_note", "table_managed"}
                     and all(type(row["prepared_ammunition"][key]) is bool for key in (
                        "known", "can_observe", "can_load", "can_discharge", "table_managed"))
                     and type(row["prepared_ammunition"]["choices"]) is list
                     and type(row["prepared_ammunition"]["slot_options"]) is list
                     and ammo["known_empty"] == (row["prepared_ammunition"]["known"]
                        and row["prepared_ammunition"]["payload"] is None))
        else:
            # Preserve native repair-only ammunition observations, but never
            # let a rich load DTO escape the typed live slot plan.
            dto = row["prepared_ammunition"]
            _require(dto is None or type(dto) is dict and set(dto) == {"known", "reason", "can_observe"}
                     and dto["known"] is False and dto["can_observe"] is False)
    reduced = _detach(selected)
    _reduce(reduced, section["rows"], section["slot_presentation"])
    _require(_same(reduced, selected))
    return section


def build_section(record, projection, presentation):
    """Compile from actual scoped native Inventory, never the broad union DTO."""
    _require(native_policy() and type(projection) is dict)
    authority = projection.get("source_authority")
    _require(type(authority) is _authority.SourceAuthority
             and authority.state_revision == record.state_record.revision)
    state = projection.get("state")
    _require(type(state) is dict and type(record.state_record.state) is dict)
    selected = _detach(presentation)
    entries = authority.item_capability_entries(record.definition)
    _require(type(entries) is list and all(type(entry) is dict for entry in entries))
    lookup = {entry["physical_id"]: entry for entry in entries}
    _require(len(lookup) == len(entries))
    contributions = _detach(_slots.spell_slot_contributions(record.definition.spellcasting, state, authority))
    slots = {"slot_pools": contributions,
             "slots": _detach(contributions[0]["slots"]) if len(contributions) == 1 else [],
             "slot_totals": _slots.spell_slot_totals(contributions)}
    # Reusing the checked pure reducer must leave the baseline fully identical.
    original_slots = _detach(slots)
    # Native display may normalize/merge unrelated state. Only the raw live
    # counters must reproduce this complete native slot presentation exactly.
    rows, pools = _slot_state(record.state_record.state)
    _spellcasting(slots, rows, pools)
    _require(_same(slots, original_slots))
    facts = _casting.context(authority)
    plans = []
    for row in selected["inventory"]:
        if row["spell_storage"] is not None:
            # Pair slots at delivery after the live counters have been read.
            # Keep the signed baseline compatible with existing prepared rows.
            row["spell_storage"].pop("store_choices", None)
        entry = lookup.get(row["id"])
        modes, storage, ammunition = [], None, None
        if entry is not None:
            capability = entry["capability"]
            for mode in capability.get("modes", []):
                spell = facts.get("spells", {}).get(mode["spell_entry_key"])
                current = authority.resource_status("item_charge", entry["physical_id"])
                counter_sufficient = (not mode["counter_cost"] or current.is_effective
                    and type(current.effective) is dict and current.effective.get("current", 0) >= 1)
                modes.append({"id": mode["id"], "minimum_slot_level": mode["minimum_slot_level"],
                    "slot_cost": mode["slot_cost"], "active": _capabilities.active_clause(entry, mode["activation"]),
                    "source_present": spell is not None,
                    "level_sufficient": spell is None or (mode["minimum_slot_level"] if mode["slot_cost"]
                        else mode["casting_level"]) >= spell["level"],
                    "counter_sufficient": bool(counter_sufficient)})
            rule = capability.get("storage")
            if rule is not None:
                storage = {"minimum": rule["minimum_level"], "maximum": rule["maximum_level"]}
            if capability.get("schema_version") == 4:
                rule = capability["prepared_ammunition"]
                ledger, _ = _ammunition.qualified_ledger(state, authority, entry)
                ammunition = {"known_empty": ledger is not None and ledger["payload"] is None,
                    "owner": _ammunition.owner_available(authority, record.definition, entry),
                    "load_active": _capabilities.active_clause(entry, rule["load_activation"])}
        plans.append({"id": row["id"], "item_ref": row["item_ref"], "modes": modes,
                      "storage": storage, "ammunition": ammunition})
    avatar = selected.get("divine_avatar_forms_state")
    _require(type(avatar) is dict and type(avatar.get("available")) is bool)
    kind = recognized_avatar_counter_kind(record.state_record.state) if avatar["available"] else None
    result = {"schema_version": SCHEMA_VERSION, "presentation": selected,
              "slot_presentation": slots, "rows": plans, "avatar_kind": kind}
    return _detach(check_section(result))


def overlay(section, metadata):
    """Return a detached current pane; any unsupported transition declines."""
    _require(native_policy())
    envelope = _detach(check_section(section))
    context = _detach(metadata)
    state = context.get("private_live_state")
    _require(type(state) is dict)
    kind = envelope["avatar_kind"]
    variant = context.get("private_avatar_numeric_variant")
    _require((kind is None) == (variant is None))
    if kind is not None:
        _require(kind == recognized_avatar_counter_kind(state))
    context["private_inventory_avatar_kind"] = kind
    result = overlay_section(envelope["presentation"], context)
    rows, pools = _slot_state(state)
    _spellcasting(envelope["slot_presentation"], rows, pools)
    _reduce(result, envelope["rows"], envelope["slot_presentation"], include_store_choices=True)
    # resource:* numeric statuses describe source templates, including their
    # historical initial_current; they are not live state.resources counters.
    # Keep those native declarations intact. The shared resource overlay owns
    # checked current usage and roster previews, independently of this pane.
    return result


# App imports this module during stock bootstrap, before extensions can replace
# helpers. Keep module aliases AND callable recipes: local imports in native
# producers must not accidentally admit an altered helper on the fast path.
_NUMERIC_STATUS_CLASS = _numeric.NumericSheetStatus
_NUMERIC_STATUS_FUNCTIONS = ("__init__", "for_path", "_present", "all_rows")
_NUMERIC_STATUS_RECIPE = _capture_class_recipe(
    _NUMERIC_STATUS_CLASS, functions=_NUMERIC_STATUS_FUNCTIONS,
    inherited=("__new__", "__getattribute__", "__setattr__"),
    absent=("__getattr__", "__dict__"), slots=True,
)
_RECIPE_NAMES = (
    (_NUMERIC_STATUS_CLASS, _NUMERIC_STATUS_FUNCTIONS),
    (_live, ("_plain", "_same", "_integer", "_require", "_lane", "_slot_state", "_counter",
        "_numeric_usage", "_usage_copy", "_common", "_spellcasting", "overlay_section",
        "recognized_avatar_counter_kind", "_avatar_root", "_closed")),
    (_presenter, ("present_dnd_character_section", "present_prepared_dnd_character_section",
        "_present_character_detail", "build_character_entry_href", "build_systems_entry_href",
        "build_campaign_page_href", "resolve_item_description_html", "resolve_linked_systems_entry",
        "resolve_linked_entry_description_html", "build_item_properties_html", "item_property_rows",
        "item_armor_profile", "item_armor_class_label", "item_armor_dex_label", "_item_optional_int",
        "item_weapon_profile", "item_weapon_type_label", "item_damage_label", "item_properties_label",
        "render_campaign_markdown", "_render_campaign_markdown_html")),
    (_casting, ("modes_for_item", "normalize_capabilities",
        "validate_mode_sources", "validate_legacy_spell_support", "text", "integer")),
    (_capabilities, ("normalize_item_capabilities", "qualified_item_capabilities", "_physical_rows",
        "_qualified_capability_physical_row", "active_clause", "known_counter")),
    (_actions, ("presentation", "conditional_notes", "normalize_capabilities")),
    (_ammunition, ("presentation", "qualified_ledger", "_valid_payload", "owner_available", "context",
        "bind_context", "_bearer_save_dc", "load_checkpoints")),
    (_slots, ("bind_class_slot_observations", "spell_slot_contributions",
        "spell_slot_options_from_contributions", "spell_slot_totals",
        "spell_slot_lanes_from_spellcasting", "normalize_spell_slot_lane_id", "normalize_spell_slot_progression",
        "slot_pool_identity_conflicts", "qualified_slot_grants", "_grant_context", "_valid_grant")),
    (_authority, ("_current_systems_entry", "_source_identity")),
    (_metrics, ("_metric",)),
    (_profile, ("profile_class_rows",)),
    (_projection, ("project_spell_action_state",)),
    (_builder_spells, ("_resolve_item_spell_selector",)),
    (_spell_support, ("parse_item_spell_support",)),
    (_authority, ("_authority_rows_index", "_build_authority_row_index")),
    (_authority.SourceAuthority, ("item_capability_entries", "resource_status", "field_status",
        "approved_payload", "status_for", "annotate_spellcasting", "_manual_row_authorized")),
)
_RECIPES = INVENTORY_DISPLAY_RECIPES + tuple(
    (owner, name, _capture_function_recipe(vars(owner).get(name)))
    for owner, names in _RECIPE_NAMES for name in names
)
_MODULES = tuple((name, globals()[name]) for name in (
    "_presenter", "_numeric", "_casting", "_capabilities", "_actions", "_storage", "_ammunition",
    "_slots", "_activation", "_authority", "_metrics", "_profile", "_projection",
    "_builder_spells", "_spell_support", "_live"))
_LIVE_ALIASES = tuple((name, globals()[name]) for name in (
    "_plain", "_same", "_slot_state", "_spellcasting", "overlay_section",
    "recognized_avatar_counter_kind"))
_AUTHORITY_CLASS = _authority.SourceAuthority
_DEPENDENCY_MANIFEST = _presenter.DND_SECTION_DEPENDENCY_MANIFEST
_DEPENDENCY = _DEPENDENCY_MANIFEST["inventory"]
_DEPENDENCY_VALUES = (_DEPENDENCY.output_fields, _DEPENDENCY.mechanics_components,
    _DEPENDENCY.catalog_components, _DEPENDENCY.derivation_components)


def native_policy():
    """Identity-only stock behavior check; never invoke a replacement probe."""
    return (_authority.SourceAuthority is _AUTHORITY_CLASS
        and all(globals().get(name) is module for name, module in _MODULES)
        and all(globals().get(name) is function for name, function in _LIVE_ALIASES)
        and _presenter.DND_SECTION_DEPENDENCY_MANIFEST is _DEPENDENCY_MANIFEST
        and _DEPENDENCY_MANIFEST.get("inventory") is _DEPENDENCY
        and (_DEPENDENCY.output_fields, _DEPENDENCY.mechanics_components,
             _DEPENDENCY.catalog_components, _DEPENDENCY.derivation_components) == _DEPENDENCY_VALUES
        and vars(_presenter).get("_numeric_presentation") is _numeric
        and vars(_numeric).get("NumericSheetStatus") is _NUMERIC_STATUS_CLASS
        and _class_recipe_matches(_NUMERIC_STATUS_RECIPE)
        and all(_function_recipe_matches(recipe, vars(owner).get(name))
                for owner, name, recipe in _RECIPES))
