"""Actor-independent preparation of the native DND Character read slice.

Only the worker calls this module. It consumes real committed records and the
ordinary effective-mechanics producers; an HTTP read never invokes it. Prepared
JSON contains presentation data and optional explicit validated write constraints,
never an authority object or permission to write.
"""
from __future__ import annotations

import math
import sqlite3
import time
from typing import Any
from uuid import uuid4

from flask import current_app, has_app_context, has_request_context

# Retain the real partial app bootstrap once; never import or adopt a later app.
import sys as _inventory_sys
from types import ModuleType as _InventoryModuleType, FunctionType as _InventoryFunctionType
from ._native_read_policy import _function_recipe_matches as _inventory_recipe_matches
_INVENTORY_SYS_MODULES = _inventory_sys.modules
_INVENTORY_APP = _INVENTORY_SYS_MODULES.get("player_wiki.app")
_INVENTORY_PACKAGE = _INVENTORY_SYS_MODULES.get("player_wiki")
_INVENTORY_APP_NAMESPACE = (vars(_INVENTORY_APP)
    if type(_INVENTORY_APP) is _InventoryModuleType else None)
_INVENTORY_PACKAGE_NAMESPACE = (vars(_INVENTORY_PACKAGE)
    if type(_INVENTORY_PACKAGE) is _InventoryModuleType else None)

from markupsafe import Markup

from . import prepared_character_store as store
from .prepared_comparison_currency import build_dependency as build_comparison_currency_dependency
from .character_models import CharacterDefinition, CharacterImportMetadata, CharacterRecord
from .character_read_diagnostics import emit_character_preparation_diagnostic
from .character_repository import CharacterRepository
from .character_store import CharacterStateStore
from .character_source_authority import preparation_authority_row_indexes
from .character_source_reads import SourceReadConflict, native_character_source_context
from .db import SourceReadConnectionFatal, get_db
from .migrations import preparation_registry_validation
from .rich_text import preparation_rich_html_cache
from ._native_read_policy import _capture_function_recipe
from . import prepared_character_equipment_full as _full_equipment

# Installed once by the original app bootstrap, before extension callbacks.
# A reload or a cleared destination cannot adopt a later replacement provider.
_FULL_EQUIPMENT_NAMESPACE = globals()
_FULL_EQUIPMENT_APP_BINDING = None
_FULL_EQUIPMENT_MODULE = _INVENTORY_SYS_MODULES.get(__name__)
_FULL_EQUIPMENT_HELPER_NAMESPACE = vars(_full_equipment)
_FULL_EQUIPMENT_HELPER_RECIPES = _full_equipment._ORIGINAL_SELF_RECIPES


def _full_equipment_builder(app):
    binding = _FULL_EQUIPMENT_NAMESPACE.get("_FULL_EQUIPMENT_APP_BINDING")
    if (type(binding) is not tuple or len(binding) != 2
            or _INVENTORY_SYS_MODULES is not _inventory_sys.modules
            or _INVENTORY_SYS_MODULES.get("player_wiki.app") is not _INVENTORY_APP
            or _INVENTORY_SYS_MODULES.get("player_wiki") is not _INVENTORY_PACKAGE
            or vars(_INVENTORY_APP) is not _INVENTORY_APP_NAMESPACE
            or vars(_INVENTORY_PACKAGE) is not _INVENTORY_PACKAGE_NAMESPACE
            or _INVENTORY_SYS_MODULES.get(__name__) is not _FULL_EQUIPMENT_MODULE
            or vars(_FULL_EQUIPMENT_MODULE) is not _FULL_EQUIPMENT_NAMESPACE
            or _INVENTORY_PACKAGE_NAMESPACE.get("prepared_character_compiler") is not _FULL_EQUIPMENT_MODULE
            or _INVENTORY_SYS_MODULES.get("player_wiki.prepared_character_equipment_full") is not _full_equipment
            or _INVENTORY_PACKAGE_NAMESPACE.get("prepared_character_equipment_full") is not _full_equipment
            or vars(_full_equipment) is not _FULL_EQUIPMENT_HELPER_NAMESPACE
            or _INVENTORY_APP_NAMESPACE.get("_FULL_EQUIPMENT_HANDOFF") is not binding
            or _INVENTORY_APP_NAMESPACE.get("_native_full_equipment_manager_builder") is not binding[0]
            or not _inventory_recipe_matches(binding[1], binding[0])):
        return None
    if any(not _inventory_recipe_matches(recipe, _FULL_EQUIPMENT_HELPER_NAMESPACE.get(name))
           for name, recipe in _FULL_EQUIPMENT_HELPER_RECIPES):
        return None
    return binding[0](app)


_FULL_EQUIPMENT_BUILDER_RECIPE = _capture_function_recipe(_full_equipment_builder)

from . import prepared_character_inventory_dependency as _inventory_dependency
_INVENTORY_DEPENDENCY_NAMESPACE = (vars(_inventory_dependency)
    if type(_inventory_dependency) is _InventoryModuleType else None)
_INVENTORY_DEPENDENCY_BUILD = (_INVENTORY_DEPENDENCY_NAMESPACE.get("build_plan")
    if _INVENTORY_DEPENDENCY_NAMESPACE is not None else None)
_INVENTORY_DEPENDENCY_RECIPE = _capture_function_recipe(_INVENTORY_DEPENDENCY_BUILD)


# Explicit player presentation contract, independent of whole presenter/context
# dictionaries. In particular, no import metadata, audit/custody witness, manager
# catalog, actor, session, or positive viewer permission is copied here.
_COMMON_FIELDS = (
    "slug", "name", "state_revision", "source_authority_identity",
    "current_hp", "max_hp", "temp_hp", "hit_dice", "numeric_statuses",
    "historical_numeric_rows", "projection_warnings", "hp_edit_allowed", "hit_dice_edit_allowed",
    "max_hp_raw", "class_level_text", "header_segments", "species",
    "background", "alignment", "identity_details",
)
_OVERVIEW_FIELDS = (
    "overview_stats", "overview_stat_rows", "defensive_rules", "death_save_summary",
)
_SECTION_FIELDS = {
    "quick": (*_OVERVIEW_FIELDS, "abilities", "skills", "proficiency_groups",
              "resources", "attacks", "hidden_attacks", "attack_reminders", "spellcasting"),
    "features": ("feature_groups", "divine_avatar_forms_state"),
    "spellcasting": ("spellcasting",),
    "overview": _OVERVIEW_FIELDS,
    "resources": ("resources",),
    "notes": ("reference_sections",),
}
_SHELL_FIELDS = (
    "include_spellcasting", "death_save_summary", "divine_avatar_forms_state",
)
_ROSTER_FIELDS = (
    "slug", "name", "class_level_text", "species", "background",
    "current_hp", "max_hp", "temp_hp", "resource_preview",
)
_FATAL_PROJECTION_CODES = frozenset({
    "read_time_projection_failed", "transient_mechanics_projection_failed",
})


class PreparedCompileError(RuntimeError):
    """A bounded public failure code; never persist a raw exception message."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _require_worker_context(app):
    if (not has_app_context() or current_app._get_current_object() is not app
            or has_request_context()):
        raise PreparedCompileError("worker_app_context_required")
    connection = get_db()
    if connection.in_transaction:
        raise PreparedCompileError("ambient_transaction")
    return connection


def _json_value(value: Any, *, allow_markup: bool = False) -> Any:
    """Detach only bounded builtin JSON and the presenter's known text type.

    Unsupported containers, custom mappings, dataclasses, callbacks and repr
    coercion are refused. This runs on inputs before any mechanics producer and
    on selected output fields before the source phase's closing proof.
    """
    remaining = 100_000
    active: set[int] = set()

    def visit(item, depth=0):
        nonlocal remaining
        remaining -= 1
        if remaining < 0 or depth > 64:
            raise PreparedCompileError("unsupported_representation")
        kind = type(item)
        if item is None or kind in (str, bool, int):
            return item
        if kind is float:
            if not math.isfinite(item):
                raise PreparedCompileError("unsupported_representation")
            return item
        if allow_markup and kind is Markup:
            return str(item)
        if kind not in (dict, list, tuple):
            raise PreparedCompileError("unsupported_representation")
        identity = id(item)
        if identity in active:
            raise PreparedCompileError("unsupported_representation")
        active.add(identity)
        try:
            if kind is dict:
                if any(type(key) is not str for key in item):
                    raise PreparedCompileError("unsupported_representation")
                return {key: visit(child, depth + 1) for key, child in item.items()}
            return [visit(child, depth + 1) for child in item]
        finally:
            active.remove(identity)

    return visit(value)


def _native_services(app):
    from .character_request_context import _stock_provider

    repository = app.extensions.get("character_repository")
    service = app.extensions.get("systems_service")
    page_store = app.extensions.get("campaign_page_store")
    # Reuse the existing identity-only provider admission. It invokes no
    # replacement provider as a probe and covers the actual page/store aliases.
    if (type(repository) is not CharacterRepository or service is None
            or not _stock_provider(service, page_store=page_store)
            or service.repository_store is not app.extensions.get("repository_store")
            or type(repository.state_store) is not CharacterStateStore
            or repository.state_store is not app.extensions.get("character_state_store")
            or "get_character" in vars(repository)):
        raise PreparedCompileError("unsupported_provider")
    return repository, service


def _read_only_import(record):
    if (type(record) is not CharacterRecord or type(record.definition) is not CharacterDefinition
            or type(record.state_record.state) is not dict
            or type(record.state_record.revision) is not int
            or type(record.committed_revision) is not int):
        raise PreparedCompileError("unsupported_character")
    from .system_policy import is_dnd_5e_system

    definition = record.definition
    if not is_dnd_5e_system(definition.system) or type(definition.source) is not dict:
        raise PreparedCompileError("unsupported_character")
    source_type = definition.source.get("source_type")
    native = (source_type == "native_character_builder"
              or type(definition.source.get("native_reconstruction_choices")) is dict)
    if not native:
        from .character_builder_constants import IMPORTED_CHARACTER_SOURCE_TYPES

        imported = record.import_metadata
        if (type(source_type) is not str or source_type not in IMPORTED_CHARACTER_SOURCE_TYPES
                or type(imported) is not CharacterImportMetadata
                or imported.campaign_slug != definition.campaign_slug
                or imported.character_slug != definition.character_slug):
            raise PreparedCompileError("unsupported_character")
    _json_value(definition.to_dict())
    _json_value(record.state_record.state)
    return not native


def _selected_dto(presented, scope, *, fields=None):
    if type(presented) is not dict:
        raise PreparedCompileError("invalid_presenter_output")
    fields = fields if fields is not None else (*_COMMON_FIELDS, *_SECTION_FIELDS[scope])
    if any(field not in presented for field in fields):
        raise PreparedCompileError("invalid_presenter_output")
    # hp_edit_allowed, per-pool can_edit, spell action availability, etc. are
    # source/mechanics eligibility only. The route supplies current actor access.
    selected = {field: presented[field] for field in fields}
    if (type(selected["slug"]) is not str or type(selected["name"]) is not str
            or type(selected["state_revision"]) is not int
            or type(selected["hp_edit_allowed"]) is not bool
            or type(selected["hit_dice_edit_allowed"]) is not bool):
        raise PreparedCompileError("invalid_presenter_output")
    return _json_value({"presentation_scope": scope,
                        "projection_fields": list(fields), **selected}, allow_markup=True)


def _player_issues(projection):
    """Publish status references and fixed guidance, never private witnesses."""
    authority = projection.get("source_authority")
    if authority is None:
        raise PreparedCompileError("source_authority_unavailable")
    issues = {}

    def add(kind, entry, status, reason):
        if any(type(value) is not str for value in (kind, entry, status, reason)):
            raise PreparedCompileError("invalid_issue_output")
        # Structured components make the stable identity unambiguous without
        # fingerprinting source rows or retaining their private evidence.
        key = (kind, entry, reason)
        issues[key] = {
            "id": [kind, entry, reason], "kind": kind, "entry": entry,
            "status": status, "reason": reason,
            "message": "Current source or owner needs manager review; automatic benefits are withheld where unproved.",
            "repair_page": "controls",
        }

    for row in authority.statuses:
        if row.status not in {"VERIFIED", "MANUAL"}:
            add(row.kind, row.instance_id, row.status, row.reason)
    for row in (*authority.field_statuses, *authority.resource_statuses):
        if not row.is_effective:
            add("numeric", row.path, row.status, row.reason)
    for warning in projection.get("projection_warnings") or []:
        code = warning.get("code") if type(warning) is dict else None
        if type(code) is not str:
            raise PreparedCompileError("invalid_issue_output")
        add("projection", code, "NEEDS REPAIR", code)
    return _json_value([issues[key] for key in sorted(issues)])


def _inactive_avatar_gate(record, projection, shell):
    """Detach only an actually qualified inactive v1 mechanics capability."""
    from .character_equipment_activation import effective_definition
    from .character_source_authority import numeric_value_digest
    from .divine_avatar_forms import (
        divine_avatar_activation_kind, qualified_divine_avatar_capability,
        AVATAR_OF_MOURNING_FORM_KEY, AVATAR_OF_MOURNING_FORM_VERSION,
    )

    state = record.state_record.state
    authority = projection.get("source_authority")
    if authority is None or divine_avatar_activation_kind(state) != "inactive":
        return None
    # Match the ordinary projection's pre-normalization, equipment-reconciled
    # input; a normalized display definition is not an authority input frame.
    definition, _warnings = effective_definition(record.definition, state)
    if (numeric_value_digest(definition.to_dict()) != authority.definition_digest
            or numeric_value_digest(state) != authority.state_digest):
        return None
    capability = qualified_divine_avatar_capability(definition, authority)
    maximum = authority.field_status("stats.max_hp")
    if (not capability or not maximum.is_effective
            or type(maximum.effective) is not int or maximum.effective <= 0):
        return None
    for dto in (projection.get("divine_avatar_forms_state"),
                shell.get("divine_avatar_forms_state")):
        if (type(dto) is not dict or dto.get("available") is not True
                or dto.get("display_only") is not False or dto.get("state_errors") != []
                or dto.get("active_form") != "" or dto.get("has_active_form") is not False):
            return None
        forms = dto.get("forms")
        if (type(forms) is not list or len(forms) != 1 or type(forms[0]) is not dict
                or forms[0].get("form_key") != AVATAR_OF_MOURNING_FORM_KEY
                or type(forms[0].get("form_version")) is not int
                or forms[0]["form_version"] != AVATAR_OF_MOURNING_FORM_VERSION
                or forms[0].get("active") is not False):
            return None
    return {"schema_version": 1, **capability, "max_hp": maximum.effective}


_AVATAR_NUMERIC_FIELDS = frozenset({
    "numeric_statuses", "overview_stats", "overview_stat_rows", "abilities", "skills",
    "attacks", "hidden_attacks", "attack_reminders", "spellcasting", "prepared_spell_manager",
})


def _avatar_numeric_patches(baseline, variant, *, header=False, scoped_aggregate_downgrade=False):
    """Only replace existing presentation leaves; never include live counters."""
    if not header and baseline["projection_warnings"] != variant["projection_warnings"]:
        # Warning lists are native presentation evidence, never numeric patches.
        raise PreparedCompileError("avatar_variant_projection_warnings_changed")
    patches = []
    nullable_paths = set()
    if scoped_aggregate_downgrade:
        from .character_numeric_presentation import scoped_avatar_history, scoped_aggregate_downgrades
        try:
            nullable_paths = scoped_aggregate_downgrades(baseline.get("numeric_statuses", {}),
                variant.get("numeric_statuses", {}))
            expected_history = scoped_avatar_history(baseline.get("numeric_statuses", {}),
                variant.get("numeric_statuses", {}), baseline.get("historical_numeric_rows"))
        except (TypeError, ValueError, KeyError):
            raise PreparedCompileError("avatar_variant_warning_history_changed") from None
        if expected_history != variant.get("historical_numeric_rows"):
            raise PreparedCompileError("avatar_variant_warning_history_changed")
    def compare(old, new, path):
        if (len(path) == 3 and path[0] == "numeric_statuses" and path[1] in nullable_paths
                and path[2] == "effective" and type(old) in (int, str) and new is None):
            patches.append({"path": path, "value": None})
            return
        if type(old) is not type(new):
            _avatar_refusal("patch_structure", path=path, old_type=type(old).__name__, new_type=type(new).__name__)
            raise PreparedCompileError("avatar_variant_structure_changed")
        if type(old) is dict:
            if old.keys() != new.keys():
                raise PreparedCompileError("avatar_variant_structure_changed")
            for key in old:
                compare(old[key], new[key], [*path, key])
        elif type(old) is list:
            if len(old) != len(new):
                raise PreparedCompileError("avatar_variant_structure_changed")
            for index, (left, right) in enumerate(zip(old, new)):
                compare(left, right, [*path, index])
        elif old != new:
            # Usage, observations and historical raw evidence remain owned by
            # the live reducer/baseline, even if a future arithmetic pass drifts.
            if (any(key in {"used", "current", "current_hp", "temp_hp", "raw", "state_revision",
                            "divine_avatar_forms_state", "death_save_summary"} for key in path)
                    or path[-1] in {"available", "used_display", "available_display"}):
                _avatar_refusal("patch_live_counter", path=path)
                raise PreparedCompileError("avatar_variant_changed_live_counter")
            patches.append({"path": path, "value": new})
    fields = {"numeric_statuses"} if header else _AVATAR_NUMERIC_FIELDS
    for field in sorted(fields & baseline.keys() & variant.keys()):
        compare(baseline[field], variant[field], [field])
    return patches


def _avatar_manager_display(manager, ledger):
    result = _json_value(manager)
    if result is None:
        return None
    for section in result["sections"]:
        matches = [pool for pool in ledger.get("pools", [])
                   if pool.get("class_row_id") == section["class_row_id"] and pool.get("kind") == "prepared"]
        if len(matches) != 1 or matches[0].get("status") != "KNOWN":
            continue
        pool = matches[0]
        for count in section["counts"]:
            if count.get("label") == "Prepared spells" and count.get("value") != "UNKNOWN":
                count["value"] = (str(pool["occupancy"]) + " / " + str(pool["allowance"]))
        if section.get("mode") == "prepared":
            section["can_add_spell"] = bool(section["can_manage"] and section["show_spell_form"]
                and pool["occupancy"] < pool["allowance"])
    return result


def _avatar_refusal(stage, **details):
    emit_character_preparation_diagnostic("avatar_variant_refusal", stage=stage, **details)
    return None


def _avatar_numeric_variants(campaign, record, projection, sections, *, reader, pages,
        dependencies, scope_pages):
    from .character_mechanics_projection import (
        build_character_mechanics_projection, prepare_avatar_numeric_projections,
    )
    from .character_presenter import (
        DND_SECTION_DEPENDENCY_MANIFEST, present_prepared_dnd_character_section,
    )
    prepared = prepare_avatar_numeric_projections(
        campaign=campaign, record=record, projection=projection, systems_service=reader,
        campaign_page_records=pages,
        components=frozenset().union(*(row.mechanics_components for row in dependencies)),
        derivation_components=frozenset().union(*(row.derivation_components for row in dependencies)))
    if prepared is None:
        return _avatar_refusal("combined_projection")
    prepared.pop("projections")
    variants = {kind: {"sections": {}, "header": None} for kind in ("inactive", "active")}
    try:
        for scope in _SECTION_FIELDS:
            dependency = DND_SECTION_DEPENDENCY_MANIFEST[scope]
            key = "session_overview" if scope == "overview" else scope
            scoped_projection = build_character_mechanics_projection(
                campaign=campaign, definition=record.definition,
                state=record.state_record.state, state_revision=record.state_record.revision,
                systems_service=reader, campaign_page_records=scope_pages[scope],
                components=dependency.mechanics_components,
                catalog_components=dependency.catalog_components,
                derivation_components=dependency.derivation_components,
                include_assignment_observations="feature_groups" in dependency.output_fields,
                _prepare_avatar=True,
            )
            scoped = prepare_avatar_numeric_projections(
                campaign=campaign, record=record, projection=scoped_projection,
                systems_service=reader, campaign_page_records=scope_pages[scope],
                components=dependency.mechanics_components,
                derivation_components=dependency.derivation_components,
                include_assignment_observations="feature_groups" in dependency.output_fields,
                allow_scoped_aggregate_downgrade=scope in {"resources", "notes"},
            )
            if scoped is None or {k: v for k, v in scoped.items() if k != "projections"} != prepared:
                return _avatar_refusal("scoped_projection_or_metadata", scope=scope, projection_missing=scoped is None)
            for kind, mechanics in scoped["projections"].items():
                presented = present_prepared_dnd_character_section(campaign, record, section=scope,
                    mechanics_projection=mechanics, systems_service=reader,
                    campaign_page_records=scope_pages[scope])
                selected = _selected_dto(presented, scope)
                if scope == "spellcasting":
                    selected["prepared_spell_manager"] = _avatar_manager_display(
                        sections[key].get("prepared_spell_manager"), mechanics["display_spell_choice_ledger"])
                variants[kind]["sections"][key] = _avatar_numeric_patches(sections[key], selected,
                    scoped_aggregate_downgrade=scope in {"resources", "notes"} and kind == "active")
                if scope == "quick":
                    variants[kind]["header"] = _avatar_numeric_patches(
                        sections["metadata"]["header"], selected, header=True)
    except PreparedCompileError as error:
        if error.code.startswith("avatar_variant_"):
            return _avatar_refusal("patch_rejection", scope=scope, kind=kind, code=error.code)
        raise
    return {**prepared, "variants": variants}


def _compile_equipment(app, campaign, record, *, reader, pages, shell, item_catalog,
                       avatar_capability, diagnostics):
    """Optional closed pane; an unsupported display cannot poison other sections."""
    from .character_mechanics_projection import (
        build_character_mechanics_projection, prepare_avatar_numeric_projections,
    )
    from .character_presenter import (
        DND_SECTION_DEPENDENCY_MANIFEST, present_prepared_dnd_character_section,
    )
    from .prepared_character_equipment import (
        SCHEMA_VERSION, PRESENTATION_FIELDS, UnsupportedEquipment, armor_display,
        qualify_sources, check_manager, check_section, same_body,
    )
    from .prepared_character_live import LiveOverlayUnavailable

    diagnostics.update(status="declined", stage="projection")
    dependency = DND_SECTION_DEPENDENCY_MANIFEST["equipment"]
    projection = build_character_mechanics_projection(
        campaign=campaign, definition=record.definition, state=record.state_record.state,
        state_revision=record.state_record.revision, systems_service=reader,
        campaign_page_records=pages, components=dependency.mechanics_components,
        catalog_components=dependency.catalog_components,
        derivation_components=dependency.derivation_components,
        include_assignment_observations=False, _prepare_avatar=True)

    def selected(mechanics):
        presented = present_prepared_dnd_character_section(campaign, record,
            section="equipment", mechanics_projection=mechanics,
            systems_service=reader, campaign_page_records=pages)
        dto = _selected_dto(presented, "equipment", fields=PRESENTATION_FIELDS)
        dto["arcane_armor_state"] = armor_display(dto["arcane_armor_state"])
        for field in ("death_save_summary", "divine_avatar_forms_state"):
            dto.setdefault(field, _json_value(shell[field]))
        return dto

    try:
        diagnostics["stage"] = "sources"
        qualify_sources(campaign, record, projection, systems_service=reader)
        diagnostics["stage"] = "presentation"
        baseline = selected(projection)
        diagnostics["stage"] = "manager_provider"
        manager_builder = app.extensions.get("prepared_character_equipment_manager_builder")
        if not callable(manager_builder):
            return None, projection
        manager = _json_value(manager_builder(campaign.slug, campaign, record,
            item_catalog=item_catalog, campaign_page_records=pages, systems_service=reader),
            allow_markup=True)
        diagnostics["stage"] = "manager_display"
        check_manager(manager)
        variants = None
        if shell.get("divine_avatar_forms_state", {}).get("available"):
            diagnostics["stage"] = "avatar_variants"
            if type(avatar_capability) is not dict:
                return None, projection
            prepared = prepare_avatar_numeric_projections(campaign=campaign, record=record,
                projection=projection, systems_service=reader, campaign_page_records=pages,
                components=dependency.mechanics_components,
                derivation_components=dependency.derivation_components,
                include_assignment_observations=False)
            if (prepared is None or {key: value for key, value in prepared.items() if key != "projections"}
                    != {key: value for key, value in avatar_capability.items() if key != "variants"}):
                return None, projection
            variants = {}
            for kind, mechanics in prepared["projections"].items():
                qualify_sources(campaign, record, mechanics, systems_service=reader)
                variant = selected(mechanics)
                # Only numeric-status leaves may differ. All item, armor,
                # warning, label and form-support data must remain identical.
                same_body(baseline, variant)
                variants[kind] = _avatar_numeric_patches(baseline, variant)
        section = {"schema_version": SCHEMA_VERSION, "presentation": baseline,
                   "manager": manager, "avatar_variants": variants, "dependency_plan": None}
        diagnostics["stage"] = "envelope"
        check_section(section)
        diagnostics.update(status="ready", stage="ready")
        return section, projection
    except (UnsupportedEquipment, LiveOverlayUnavailable) as error:
        diagnostics["exception_type"] = type(error).__name__
        return None, projection
    except PreparedCompileError as error:
        if (error.code.startswith("avatar_variant_")
                or error.code in {"invalid_presenter_output", "unsupported_representation"}):
            diagnostics["exception_type"] = "PreparedCompileError"
            return None, projection
        raise


def _compile_inventory(campaign, record, *, reader, pages, shell):
    """Optional Session pane using exactly the native Inventory projection."""
    from .character_mechanics_projection import build_character_mechanics_projection
    from .character_presenter import (
        DND_SECTION_DEPENDENCY_MANIFEST, present_prepared_dnd_character_section,
    )
    from .prepared_character_inventory import (
        PRESENTATION_FIELDS, UnsupportedInventory, build_section, native_policy,
    )
    from .prepared_character_live import LiveOverlayUnavailable

    if not native_policy():
        return None, None
    dependency = DND_SECTION_DEPENDENCY_MANIFEST["inventory"]
    projection = build_character_mechanics_projection(
        campaign=campaign, definition=record.definition, state=record.state_record.state,
        state_revision=record.state_record.revision, systems_service=reader,
        campaign_page_records=pages, components=dependency.mechanics_components,
        catalog_components=dependency.catalog_components,
        derivation_components=dependency.derivation_components,
        include_assignment_observations=False)
    try:
        presented = present_prepared_dnd_character_section(campaign, record,
            section="inventory", mechanics_projection=projection,
            systems_service=reader, campaign_page_records=pages)
        selected = _selected_dto(presented, "inventory", fields=PRESENTATION_FIELDS)
        for field in ("death_save_summary", "divine_avatar_forms_state"):
            selected.setdefault(field, _json_value(shell[field]))
        return build_section(record, projection, selected), projection
    except (UnsupportedInventory, LiveOverlayUnavailable):
        return None, projection
    except PreparedCompileError as error:
        if error.code in {"invalid_presenter_output", "unsupported_representation"}:
            return None, projection
        raise


def _compile_inventory_full(app, campaign, record, *, reader, pages, inventory, projection):
    """Publish the complete native manager and manager-only external choices."""
    if inventory is None or projection is None:
        return None
    from .app import _native_full_inventory_manager_builder
    from .prepared_character_inventory_full import build_section, UnsupportedFullInventory
    from .prepared_character_live import LiveOverlayUnavailable

    builder = _native_full_inventory_manager_builder(app)
    if builder is None:
        return None
    try:
        # Use its ordinary catalog builder as well as its complete visible-page
        # metadata. A targeted read catalog is not assumed manager-equivalent.
        # Bind routing only: the worker has no HTTP request or viewer. The
        # consumer regenerates this relative navigation URL on its fresh request.
        search_url = app.url_map.bind("").build("character_equipment_systems_item_search",
            {"campaign_slug": campaign.slug, "character_slug": record.definition.character_slug},
            force_external=False)
        manager = _json_value(builder(campaign.slug, campaign, record,
            campaign_page_records=pages, _prepared_search_url=search_url), allow_markup=True)
        result = build_section(record, projection, inventory, manager, systems_service=reader)
        return result if _native_full_inventory_manager_builder(app) is builder else None
    except (UnsupportedFullInventory, LiveOverlayUnavailable):
        return None
    except PreparedCompileError as error:
        if error.code in {"invalid_presenter_output", "unsupported_representation"}:
            return None
        raise


@preparation_registry_validation()
def _compile_sections(app, campaign_slug, character_slug, *, expected_token=None):
    from .committed_publication import preparation_page_reads
    from .committed_source_store import preparation_history_mappings

    connection = _require_worker_context(app)
    repository, service = _native_services(app)
    token = store.current_token(connection, campaign_slug, character_slug)
    if token is None:
        raise PreparedCompileError("source_unavailable")
    if expected_token is not None and token != expected_token:
        raise SourceReadConflict("Prepared Character inputs changed before compilation.")
    # The ordinary committed loader verifies definition/import/state/portrait.
    # The source phase below then binds this actual record to one full snapshot.
    from .prepared_character_live_schema import owned_schema_matches
    if not owned_schema_matches(connection):
        raise PreparedCompileError("invalidation_schema_unavailable")
    record = repository.get_character(campaign_slug, character_slug)
    if record is None:
        raise PreparedCompileError("source_unavailable")
    read_only_import = _read_only_import(record)

    from .character_mechanics_projection import build_character_mechanics_projection, build_character_numeric_projection
    from .character_presenter import (
        DND_SECTION_DEPENDENCY_MANIFEST,
        present_dnd_character_section,
        present_dnd_character_section_counts,
        prepare_character_roster_values,
        prepare_versioned_roster_card,
    )
    from .character_read_projection import build_dnd_character_read_shell_projection
    from .character_builder import _build_targeted_item_support_catalog
    from .character_equipment_state import build_record_equipment_support_lookup
    from .systems_service import ordinary_selected_character_phase

    with (
        native_character_source_context(
            record, systems_service=service, purpose="selected-character-read",
        ) as (phase, reader, pages, owner),
        preparation_page_reads(app, campaign_slug, connection, source_owner=owner),
        preparation_authority_row_indexes(),
        preparation_history_mappings(phase),
    ):
        if phase is None or not ordinary_selected_character_phase(reader):
            raise PreparedCompileError("unsupported_source_context")
        # Explicit worker ownership shares the same complete qualification
        # prefix without fabricating an HTTP actor or removing source checks.
        from .character_request_context import QualifiedCharacterContext
        phase._qualified_context = QualifiedCharacterContext(phase, preparation=True)
        if store.current_token(connection, campaign_slug, character_slug) != token:
            raise SourceReadConflict("Prepared Character inputs changed during capture.")
        captured_live = store.current_live_state(connection, campaign_slug, character_slug)
        if (captured_live is None or captured_live["revision"] != record.state_record.revision
                or store._encode(captured_live["state"]) != store._encode(record.state_record.state)):
            raise SourceReadConflict("Prepared Character live state changed before capture.")
        live_observation = (captured_live["epoch"], captured_live["revision"])
        campaign = phase.campaign()
        from .character_page_records import (
            list_visible_character_page_records,
            materialize_dnd_character_read_page_records,
        )
        metadata_pages = list_visible_character_page_records(phase.page_store(),
            campaign_slug, campaign, include_body=False, excluded_sections={"Sessions"})
        shell_pages = materialize_dnd_character_read_page_records(phase.page_store(),
            campaign_slug, metadata_pages, record.definition, record.state_record.state,
            section="shell", campaign=campaign)
        dependencies = [DND_SECTION_DEPENDENCY_MANIFEST[name] for name in _SECTION_FIELDS]
        projection = build_character_mechanics_projection(
            campaign=campaign, definition=record.definition,
            state=record.state_record.state, state_revision=record.state_record.revision,
            systems_service=reader, campaign_page_records=pages,
            components=frozenset().union(*(row.mechanics_components for row in dependencies)),
            catalog_components=frozenset().union(*(row.catalog_components for row in dependencies)),
            derivation_components=frozenset().union(*(row.derivation_components for row in dependencies)),
            _prepare_avatar=True,
        )
        issues = _player_issues(projection)
        from .character_state_normalization import missing_inventory_defaults
        legacy_inventory_count = missing_inventory_defaults(record.state_record.state)
        if legacy_inventory_count:
            issues.append({
                "id": ["state", "Inventory", "legacy_inventory_defaults"],
                "kind": "state", "entry": "Inventory", "status": "NEEDS REPAIR",
                "reason": "legacy_inventory_defaults",
                "message": "This sheet contains older inventory data that needs a manager's review.",
                "repair_page": "controls",
            })
        shell = build_dnd_character_read_shell_projection(campaign, record,
            systems_service=reader, campaign_page_records=shell_pages)
        shell = _json_value({field: shell[field] for field in _SHELL_FIELDS}, allow_markup=True)
        counts = present_dnd_character_section_counts(campaign, record,
            systems_service=reader, campaign_page_records=metadata_pages)
        if type(counts) is not dict or any(type(k) is not str or type(v) is not int for k, v in counts.items()):
            raise PreparedCompileError("invalid_section_counts")
        counts = {**counts, "issues": len(issues)}
        item_catalog = _build_targeted_item_support_catalog(
            list(record.definition.equipment_catalog or []), campaign_slug=campaign_slug,
            systems_service=reader, campaign_page_records=pages, include_inactive=True)
        _, equipment_support = build_record_equipment_support_lookup(record,
            item_catalog=item_catalog, systems_service=reader, campaign_page_records=pages)
        equipment_state_row_count = sum(
            1 for support in equipment_support.values()
            if bool(dict(support or {}).get("supports_equipped_state")))
        from .character_combat_facts import has_native_rules_basis
        from .prepared_character_api import versioned_values
        from .session_presenter import ordinary_versioned_passive_score_recipe
        native_rules = has_native_rules_basis(connection, campaign_slug)
        # Use the existing full numeric recipe for writes and the canonical
        # roster/Session values. Its write inputs stay singular and detached.
        numeric = build_character_numeric_projection(
            campaign=campaign, definition=record.definition,
            state=record.state_record.state, state_revision=record.state_record.revision,
            systems_service=reader, campaign_page_records=pages,
            _prepare_avatar=True,
        )
        roster_card, api_scores = prepare_character_roster_values(
            campaign, record, systems_service=reader, campaign_page_records=pages,
            effective_values=numeric, prepare_api_scores=(native_rules and ordinary_versioned_passive_score_recipe()),
        )
        if any(field not in roster_card for field in _ROSTER_FIELDS):
            raise PreparedCompileError("invalid_roster_output")
        roster = _json_value({field: roster_card[field] for field in _ROSTER_FIELDS}, allow_markup=True)
        # The application exposes its actual portrait helper, including the
        # committed portrait-byte proof. Missing portraits retain its ordinary
        # early-return behavior; configured portraits require the real helper.
        from .app import prepare_character_read_header_actions, ordinary_profile_portrait_provider
        from .character_assets import character_portrait_profile
        portrait_builder = app.extensions.get("prepared_character_portrait_builder")
        stock_profile_portrait = ordinary_profile_portrait_provider(app, portrait_builder)
        if callable(portrait_builder):
            display = portrait_builder(campaign, record.definition)
            portrait = _json_value({field: display[field] for field in ("asset_ref", "alt", "caption")},
                                   allow_markup=True) if display is not None else None
        elif not character_portrait_profile(record.definition)["asset_ref"]:
            portrait = None
        else:
            raise PreparedCompileError("portrait_provider_unavailable")
        sections = {}
        scope_pages = {}
        for scope in _SECTION_FIELDS:
            selected_pages = materialize_dnd_character_read_page_records(phase.page_store(),
                campaign_slug, shell_pages or metadata_pages, record.definition,
                record.state_record.state, section=scope, campaign=campaign)
            scope_pages[scope] = selected_pages
            presented = present_dnd_character_section(campaign, record, section=scope,
                include_player_notes_section=False, systems_service=reader,
                campaign_page_records=selected_pages)
            selected = _selected_dto(presented, scope)
            for field in ("death_save_summary", "divine_avatar_forms_state"):
                selected.setdefault(field, _json_value(shell[field]))
            sections["session_overview" if scope == "overview" else scope] = selected
        # The legacy full Spellcasting view includes preparation choices and
        # counts from the ordinary manager producer. Prepare that plain display
        # data once; its native class eligibility is freshly ANDed with viewer
        # permission by the read adapter, never treated as write authority.
        manager_builder = app.extensions.get("prepared_character_spell_manager_builder")
        if not callable(manager_builder):
            raise PreparedCompileError("spell_manager_provider_unavailable")
        manager = manager_builder(campaign_slug, campaign, record, systems_service=reader)
        if manager is not None:
            # Internal manager inputs include SystemsEntryRecord instances for
            # searches. The display consumes only these scalar/list fields.
            display_fields = (
                "can_add_cantrip", "can_add_spell", "can_manage", "class_row_id",
                "mode", "mode_label", "rules_note", "show_cantrip_form",
                "show_spell_form", "spell_add_kind", "spell_add_label", "title",
                "unavailable_message", "counts",
            )
            manager = {
                "sections": [{field: section[field] for field in display_fields}
                             for section in manager["sections"]],
            }
        sections["spellcasting"]["prepared_spell_manager"] = _json_value(manager, allow_markup=True)
        # Pane warnings retain the native scoped message/order. The separate
        # Issues section still reports union-scope repair work.
        sections["issues"] = {"count": len(issues), "entries": _json_value(issues)}
        from .character_builder_progression import native_level_up_readiness
        readiness = native_level_up_readiness(reader, campaign_slug, record.definition,
                                              campaign_page_records=pages)
        readiness = {"status": str(readiness.get("status") or "").strip(),
                     "message": str(readiness.get("message") or "").strip(),
                     "reasons": [str(reason).strip() for reason in list(readiness.get("reasons") or [])
                                 if str(reason or "").strip()]}
        sections["metadata"] = {
            "recipe_version": store.RECIPE_VERSION, "campaign_slug": campaign_slug,
            "character_slug": character_slug, "name": record.definition.name,
            "status": record.definition.status, "system": record.definition.system,
            "state_revision": record.state_record.revision,
            "committed_revision": record.committed_revision,
            "shell": shell, "section_counts": _json_value(counts),
            "equipment_state_row_count": equipment_state_row_count,
            "roster": roster, "portrait": portrait,
            "header": {field: sections["quick"][field] for field in _COMMON_FIELDS},
            "issue_count": len(issues), "level_up_readiness": readiness,
            "inactive_avatar_gate": _inactive_avatar_gate(record, projection, shell),
        }
        sections["metadata"]["section_counts"]["issues"] = len(issues)
        try:
            profile_actions = prepare_character_read_header_actions(
                campaign, record, systems_service=reader, page_records=metadata_pages,
            )
            if profile_actions is not None:
                sections["metadata"]["standalone_profile_actions"] = _json_value(profile_actions)
                if stock_profile_portrait and ordinary_profile_portrait_provider(app, portrait_builder):
                    sections["metadata"]["standalone_profile_portrait"] = True
        except SourceReadConflict:
            raise
        except (PreparedCompileError, TypeError, ValueError, KeyError, RecursionError):
            # The optional profile reader can use the ordinary header when
            # authoring facts cannot be prepared for this record.
            pass
        from .prepared_character_notes import prepare_notes_model
        sections["metadata"]["notes_live_model"] = prepare_notes_model(campaign, sections["notes"])
        sections["metadata"]["avatar_numeric_variants"] = _avatar_numeric_variants(
            campaign, record, projection, sections, reader=reader, pages=pages,
            dependencies=dependencies, scope_pages=scope_pages)
        equipment_pages = materialize_dnd_character_read_page_records(phase.page_store(),
            campaign_slug, shell_pages or metadata_pages, record.definition,
            record.state_record.state, section="equipment", campaign=campaign)
        equipment_diagnostic = {}
        # Capture eligibility BEFORE the scoped projection/presenter is entered.
        from .character_mechanics_projection import stock_item_action_slot_usage

        full_equipment_builder = (_full_equipment_builder(app)
            if _inventory_recipe_matches(_FULL_EQUIPMENT_BUILDER_RECIPE, _full_equipment_builder) else None)
        stock_combat_actions = stock_item_action_slot_usage()
        equipment, equipment_projection = _compile_equipment(app, campaign, record,
            reader=reader, pages=equipment_pages, shell=shell, item_catalog=item_catalog,
            avatar_capability=sections["metadata"]["avatar_numeric_variants"],
            diagnostics=equipment_diagnostic)
        if equipment is not None:
            sections["equipment"] = equipment
        full_equipment = None
        if (equipment is not None and full_equipment_builder is not None
                and _full_equipment_builder(app) is full_equipment_builder):
            try:
                manager = _json_value(full_equipment_builder(campaign.slug, campaign, record,
                    campaign_page_records=equipment_pages, systems_service=reader), allow_markup=True)
                if _full_equipment_builder(app) is full_equipment_builder:
                    full_equipment = _full_equipment.prepare(equipment, manager)
                if _full_equipment_builder(app) is not full_equipment_builder:
                    full_equipment = None
            except _full_equipment.UnsupportedFullEquipment:
                full_equipment = None
            except PreparedCompileError as error:
                if error.code not in {"invalid_presenter_output", "unsupported_representation"}:
                    raise
        if full_equipment is not None:
            sections["equipment_full"] = full_equipment
        emit_character_preparation_diagnostic("prepared_full_equipment_eligibility",
            character_slug=character_slug, status="ready" if full_equipment is not None else "native")
        inventory_pages = materialize_dnd_character_read_page_records(phase.page_store(),
            campaign_slug, shell_pages or metadata_pages, record.definition,
            record.state_record.state, section="inventory", campaign=campaign)
        inventory, inventory_projection = _compile_inventory(campaign, record,
            reader=reader, pages=inventory_pages, shell=shell)
        if inventory is not None:
            sections["inventory"] = inventory
        full_inventory = _compile_inventory_full(app, campaign, record,
            reader=reader, pages=inventory_pages, inventory=inventory, projection=inventory_projection)
        if full_inventory is not None:
            sections["inventory_full"] = full_inventory
        emit_character_preparation_diagnostic("prepared_inventory_eligibility",
            character_slug=character_slug, status="ready" if inventory is not None else "native",
            full_status="ready" if full_inventory is not None else "native")
        # Preserve all existing issues, and include any additional scoped item
        # producer warnings without replacing their native pane messages.
        issue_ids = {tuple(issue["id"]) for issue in issues}
        for issue in _player_issues(equipment_projection):
            if tuple(issue["id"]) not in issue_ids:
                issues.append(issue)
                issue_ids.add(tuple(issue["id"]))
        if inventory_projection is not None:
            for issue in _player_issues(inventory_projection):
                if tuple(issue["id"]) not in issue_ids:
                    issues.append(issue)
                    issue_ids.add(tuple(issue["id"]))
        sections["issues"] = {"count": len(issues), "entries": _json_value(issues)}
        sections["metadata"]["issue_count"] = len(issues)
        sections["metadata"]["section_counts"]["issues"] = len(issues)
        # Read invalidation also consumes the resource plan, independently of
        # whether this app enables prepared writes. Qualify with the full native
        # numeric recipe, not the selected display component union.
        from .prepared_character_writes import build_constraints, _basis as write_basis
        from .prepared_character_resources import build_supported_live_model
        constraints = None
        if not read_only_import:
            constraints = build_constraints(record, numeric, systems_service=reader,
                campaign_page_records=pages,
                avatar_capability=sections["metadata"]["avatar_numeric_variants"])
        sections["metadata"]["write_readiness"] = {
            "status": "ready" if constraints is not None else "native",
            "reason": "" if constraints is not None else (
                "legacy_inventory_defaults" if legacy_inventory_count else "unsupported_or_unqualified"),
        }
        from .character_combat_facts import build_sections as build_combat_facts
        sections.update(build_combat_facts(connection, record, numeric, constraints))
        resource_plan = constraints["resource_plan"] if constraints is not None else []
        supported_plan, resource_model = build_supported_live_model(
            record, resource_plan, sections, projection)
        if constraints is not None and supported_plan != resource_plan:
            # Only actually projected counters may be masked by live reads or
            # admitted writes. An unsupported display stays baseline-bound.
            constraints["resource_plan"] = supported_plan
            constraints["state_basis_digest"] = write_basis(record.state_record.state,
                constraints["slot_plan"], constraints["max_hp"], supported_plan, constraints["avatar_proof"])
        sections["metadata"]["resource_live_model"] = resource_model
        comparison_live = store.current_live_state(connection, campaign_slug, character_slug, strict=True)
        if (comparison_live is not None and comparison_live["revision"] == record.state_record.revision
                and store._encode(comparison_live["state"]) == store._encode(record.state_record.state)):
            comparison_dependency = build_comparison_currency_dependency(
                connection, campaign_slug, character_slug, sections["metadata"], comparison_live)
            if comparison_dependency is not None:
                sections["metadata"]["comparison_currency_dependency"] = comparison_dependency
        dependency_diagnostic = {"status": "declined", "stage": (
            "equipment_unavailable" if equipment is None else "constraints_unavailable")}
        if equipment is not None and constraints is not None:
            from .prepared_character_equipment import build_dependency_plan
            dependency_diagnostic["stage"] = "strict_state"
            dependency_live = store.current_live_state(connection, campaign_slug, character_slug, strict=True)
            if (dependency_live is not None and dependency_live["revision"] == record.state_record.revision
                    and store._encode(dependency_live["state"]) == store._encode(record.state_record.state)):
                equipment["dependency_plan"] = build_dependency_plan(campaign, record,
                    equipment_projection, equipment, constraints, systems_service=reader,
                    item_catalog=item_catalog,
                    observation_basis=store.equipment_observation_basis(connection, campaign_slug, character_slug),
                    numeric_projection=numeric, diagnostics=dependency_diagnostic)
        # The optional full Inventory exception never changes a head or writer.
        # It uses the FINAL constraints, after supported-resource narrowing.
        quantity_diagnostic = {"status": "declined", "stage": "inputs"}
        quantity_plan = None
        if full_inventory is not None and constraints is not None:
            quantity_live = store.current_live_state(connection, campaign_slug, character_slug, strict=True)
            if (quantity_live is not None and quantity_live["revision"] == record.state_record.revision
                    and store._encode(quantity_live["state"]) == store._encode(record.state_record.state)):
                quantity_producer_ready = (_INVENTORY_DEPENDENCY_NAMESPACE is not None
                    and _inventory_sys.modules is _INVENTORY_SYS_MODULES
                    and _INVENTORY_PACKAGE_NAMESPACE is not None
                    and _INVENTORY_SYS_MODULES.get("player_wiki") is _INVENTORY_PACKAGE
                    and vars(_INVENTORY_PACKAGE) is _INVENTORY_PACKAGE_NAMESPACE
                    and _INVENTORY_SYS_MODULES.get("player_wiki.prepared_character_inventory_dependency") is _inventory_dependency
                    and _INVENTORY_PACKAGE_NAMESPACE.get("prepared_character_inventory_dependency") is _inventory_dependency
                    and vars(_inventory_dependency) is _INVENTORY_DEPENDENCY_NAMESPACE
                    and _INVENTORY_DEPENDENCY_NAMESPACE.get("build_plan") is _INVENTORY_DEPENDENCY_BUILD
                    and _inventory_recipe_matches(_INVENTORY_DEPENDENCY_RECIPE, _INVENTORY_DEPENDENCY_BUILD))
                if quantity_producer_ready:
                    quantity_plan = _INVENTORY_DEPENDENCY_BUILD(campaign, record, inventory_projection,
                        full_inventory, constraints, systems_service=reader, item_catalog=item_catalog,
                        observation_basis=store.equipment_observation_basis(connection, campaign_slug, character_slug),
                        numeric_projection=numeric, diagnostics=quantity_diagnostic)
                    if not (_INVENTORY_DEPENDENCY_NAMESPACE is not None
                        and _inventory_sys.modules is _INVENTORY_SYS_MODULES
                        and _INVENTORY_PACKAGE_NAMESPACE is not None
                        and _INVENTORY_SYS_MODULES.get("player_wiki") is _INVENTORY_PACKAGE
                        and vars(_INVENTORY_PACKAGE) is _INVENTORY_PACKAGE_NAMESPACE
                        and _INVENTORY_SYS_MODULES.get("player_wiki.prepared_character_inventory_dependency") is _inventory_dependency
                        and _INVENTORY_PACKAGE_NAMESPACE.get("prepared_character_inventory_dependency") is _inventory_dependency
                        and vars(_inventory_dependency) is _INVENTORY_DEPENDENCY_NAMESPACE
                        and _INVENTORY_DEPENDENCY_NAMESPACE.get("build_plan") is _INVENTORY_DEPENDENCY_BUILD
                        and _inventory_recipe_matches(_INVENTORY_DEPENDENCY_RECIPE, _INVENTORY_DEPENDENCY_BUILD)):
                        raise SourceReadConflict("Inventory dependency producer changed during preparation.")
                else:
                    quantity_diagnostic["stage"] = "producer_policy"
        sections["metadata"]["inventory_quantity_dependency"] = quantity_plan
        emit_character_preparation_diagnostic("prepared_inventory_quantity_eligibility",
            character_slug=character_slug,
            **{key: quantity_diagnostic.get(key) for key in (
                "status", "stage", "candidate_count", "certified_count", "decline_counts", "candidates")})
        # One bounded ordinary-worker census, never an HTTP producer or a new
        # eligibility authority. No source contents, names or exception text.
        emit_character_preparation_diagnostic("prepared_equipment_eligibility",
            character_slug=character_slug, equipment=equipment_diagnostic, dependency=dependency_diagnostic)
        # Separate one-shot write purpose: display candidates alone never
        # authorize a mutation. Revalidate the actual full old native frame.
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
                    and row[0] == "build_plan"]
                if len(quantity_originals) == 1:
                    quantity_original = quantity_originals[0]
        quantity_abi = (quantity_app_namespace.get("_NATIVE_INVENTORY_QUANTITY_BUILD")
            if quantity_namespace is not None else None)
        quantity_callback = None
        quantity_callback_ready = False
        if (type(quantity_original) is tuple and len(quantity_original) == 8
                and quantity_original[5] is quantity_namespace
                and type(quantity_original[0]) is _InventoryFunctionType):
            quantity_callback = quantity_original[0]
            quantity_callback_ready = (quantity_namespace.get("build_plan") is quantity_callback
                and type(quantity_abi) is tuple and len(quantity_abi) == 6 and quantity_abi[0] is quantity_module
                and quantity_abi[1] is quantity_callback and quantity_abi[2] is quantity_original[1]
                and quantity_abi[3] is quantity_original[2] and quantity_abi[4] is quantity_original[3]
                and quantity_abi[5] is quantity_original
                and _inventory_recipe_matches(quantity_original, quantity_callback))
        quantity_write_diagnostic = {"status": "declined", "stage": "constraints_unavailable",
                                     "candidate_count": 0, "certified_count": 0}
        if constraints is not None:
            quantity_write_diagnostic["stage"] = "policy"
            if quantity_callback_ready:
                constraints["quantity_plan"] = quantity_callback(
                    record, numeric, constraints, quantity_plan, diagnostics=quantity_write_diagnostic)
        emit_character_preparation_diagnostic("prepared_inventory_quantity_write_eligibility",
            character_slug=character_slug, **quantity_write_diagnostic)
        # Bind rest effects to the FINAL certificate: unsupported display
        # counters were narrowed above and may not be silently treated covered.
        from .prepared_character_rest import build_rest_plan
        sections["metadata"]["rest_plan"] = build_rest_plan(record, numeric, constraints)
        if app.config.get("PREPARED_CHARACTER_WRITES"):
            sections["write_constraints"] = constraints
        combat_equipment = None
        if not native_rules and record.definition.status == "active" and inventory is not None:
            # A retained override build must refresh its stock Combat workspace
            # when the active Rules selection is deactivated.
            sections[store.COMBAT_RULES_DEFERRED] = True
        if (native_rules and record.definition.status == "active" and inventory is not None
                and full_equipment_builder is not None and stock_combat_actions
                and _full_equipment_builder(app) is full_equipment_builder):
            from .character_presenter import present_prepared_dnd_character_section
            from .prepared_combat_character import (
                EQUIPMENT_FIELDS, equipment_state_digest, supports_equipment_slot_refresh,
            )

            equipment_display = present_prepared_dnd_character_section(campaign, record,
                section="equipment", mechanics_projection=equipment_projection,
                systems_service=reader, campaign_page_records=equipment_pages)
            if equipment is not None:
                manager = equipment["manager"]
            else:
                build_manager = app.extensions["prepared_character_equipment_manager_builder"]
                manager = build_manager(campaign_slug, campaign, record, item_catalog=item_catalog,
                    campaign_page_records=equipment_pages, systems_service=reader)
            if (_full_equipment_builder(app) is full_equipment_builder
                    and stock_item_action_slot_usage()):
                from .character_combat_facts import QUICK_SECTION

                hp_independent = QUICK_SECTION in sections
                live_slots = hp_independent and supports_equipment_slot_refresh(
                    equipment_display["item_use_actions"], equipment_projection["item_use_actions"],
                    sections["spellcasting"]["spellcasting"])
                try:
                    combat_equipment = _json_value({
                        "state_digest": equipment_state_digest(
                            record.state_record.state, hp_independent=hp_independent, live_slots=live_slots),
                        "hp_independent": hp_independent,
                        "live_slots": live_slots,
                        "detail": {field: equipment_display[field] for field in EQUIPMENT_FIELDS},
                        "manager": manager,
                    }, allow_markup=True)
                except PreparedCompileError as error:
                    if error.code != "unsupported_representation":
                        raise
        sections = _json_value(sections, allow_markup=True)
    # Context exit closes the computation snapshot and repeats the complete
    # source/history/Systems closing proof freshly. Also close the epoch gap;
    # publication will compare this same token once more under its own reserve.
    if connection.in_transaction:
        raise PreparedCompileError("retained_read_transaction")
    if native_rules and len(sections) < store.MAX_SECTIONS:
        api_values = {}
        if api_scores is not None:
            api_values["scores"] = api_scores
        api_roster = prepare_versioned_roster_card(
            campaign_slug, record, systems_service=service, connection=connection,
        )
        if api_roster is not None and api_roster.get("numeric_owner") == "current_source_authority":
            api_values["roster"] = api_roster
        if api_values:
            sections[store.VERSIONED_API_SECTION] = _json_value(versioned_values(record, live_observation, api_values))
    if combat_equipment is not None and len(sections) < store.MAX_SECTIONS:
        sections[store.COMBAT_EQUIPMENT_SECTION] = combat_equipment
    if store.current_token(connection, campaign_slug, character_slug) != token:
        raise SourceReadConflict("Prepared Character inputs changed after compilation.")
    if store.current_live_observation(connection, campaign_slug, character_slug) != live_observation:
        raise SourceReadConflict("Prepared Character counters changed after compilation.")
    return sections, issues, live_observation


def _retryable_sqlite_contention(exc):
    if not isinstance(exc, sqlite3.OperationalError):
        return False
    code = getattr(exc, "sqlite_errorcode", None)
    return isinstance(code, int) and (code & 0xFF) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)


class CampaignSummaryRetry:
    """Keep prerequisite backoff local to the worker or operator watch loop."""

    def __init__(self):
        self._failures: dict[str, tuple[str | None, float, float]] = {}
        self.last_broad_campaign: str | None = None

    @property
    def campaign_cursor(self) -> str | None:
        # Source churn can lift a cooldown, but must not let that campaign
        # consume every limit-one batch while others wait.
        return self.last_broad_campaign if self._failures else None

    def deferred_campaigns(self, connection, campaign_slug) -> tuple[str, ...]:
        from .prepared_campaign_availability import campaign_token

        now = time.monotonic()
        deferred = []
        for campaign, (token, _, due) in self._failures.items():
            if now >= due or (campaign_slug is not None and campaign != campaign_slug):
                continue
            try:
                if campaign_token(connection, campaign) == token:
                    deferred.append(campaign)
            except sqlite3.OperationalError as exc:
                if not _retryable_sqlite_contention(exc):
                    raise
                deferred.append(campaign)
        return tuple(deferred)

    def prepare(self, app, connection, campaign) -> bool:
        from .prepared_campaign_availability import campaign_token, prepare_summary, read_summary

        old_token, delay, due = self._failures.get(campaign, (None, 0.0, 0.0))
        token = old_token
        try:
            token = campaign_token(connection, campaign)
            if token != old_token:
                delay, due = 0.0, 0.0
            if time.monotonic() < due:
                return False
            if read_summary(connection, campaign) is not None or prepare_summary(app, campaign):
                self._failures.pop(campaign, None)
                return True
        except sqlite3.OperationalError as exc:
            if not _retryable_sqlite_contention(exc):
                raise
            if time.monotonic() < due:
                return False
        delay = min(30.0, max(2.0, delay * 2.0))
        self._failures[campaign] = (token, delay, time.monotonic() + delay)
        return False


def _attempt_pending_head(app, connection, campaign, character, expected_token, worker_id):
    """Run the guarded claim, native compilation and publication for one observation."""
    attempt = str(uuid4())
    owner = attempt if worker_id is None else f"{worker_id}:{attempt}"
    token = store.claim(connection, campaign, character, owner, expected_token=expected_token)
    if token is None:
        return "skipped"
    from .committed_publication import preparation_page_reads

    try:
        with preparation_rich_html_cache(), preparation_page_reads(app, campaign, connection):
            sections, issues, live = _compile_sections(app, campaign, character, expected_token=token)
        published = store.publish(connection, campaign, character, owner, token, sections, issues,
                                  live_observation=live)
    except SourceReadConnectionFatal:
        # A quarantined handle cannot safely record even failure metadata.
        raise
    except Exception as exc:
        if isinstance(exc, SourceReadConflict) or _retryable_sqlite_contention(exc):
            try:
                store.release(connection, campaign, character, owner, token)
            except sqlite3.OperationalError as release_error:
                # The existing lease expiry leaves the same input eligible.
                if not _retryable_sqlite_contention(release_error):
                    raise
            return "stale"
        code = exc.code if type(exc) is PreparedCompileError else "compile_failed"
        store.fail(connection, campaign, character, owner, token, code)
        return "failed"
    if published:
        return "published"
    store.release(connection, campaign, character, owner, token)
    return "stale"


def drain_pending(app, limit: int = 2, *, campaign_slug: str | None = None,
                  character_slugs: tuple[str, ...] = (),
                  worker_id: str | None = None,
                  summary_retry: CampaignSummaryRetry | None = None) -> dict[str, int]:
    """Attempt one bounded batch; retain only safe, aggregate outcome counts.

    Each claim gets a new UUID, including another attempt in the same process.
    Expensive work holds a read snapshot, never a writer reservation. Store
    publication starts a new short transaction and checks both lease and token.
    No worker outcome is appended to character audit/history evidence.
    """
    if type(limit) is not int or not 1 <= limit <= 256:
        raise ValueError("Prepared worker batch must contain 1..256 heads.")
    if campaign_slug is not None and (type(campaign_slug) is not str or not campaign_slug):
        raise ValueError("Prepared campaign filter must be a nonempty slug.")
    if type(character_slugs) not in (tuple, list) or any(type(slug) is not str or not slug for slug in character_slugs):
        raise ValueError("Prepared character filters must be nonempty slugs.")
    if worker_id is not None and (type(worker_id) is not str or len(worker_id) != 32
            or any(char not in "0123456789abcdef" for char in worker_id)):
        raise ValueError("Prepared worker identity must contain 32 lowercase hexadecimal characters.")
    connection = _require_worker_context(app)
    _native_services(app)
    if summary_retry is None:
        summary_retry = CampaignSummaryRetry()

    summary = {"examined": 0, "claimed": 0, "published": 0,
               "stale": 0, "failed": 0, "skipped": 0}
    prepared_campaigns = {}
    # Scope selection precedes availability preparation and claiming, so an
    # explicitly selected prototype never charges unrelated characters/errors.
    selected_heads = store.pending_heads(connection, limit=limit,
        campaign_slug=campaign_slug, character_slugs=character_slugs,
        deferred_campaigns=summary_retry.deferred_campaigns(connection, campaign_slug),
        after_campaign=summary_retry.campaign_cursor if campaign_slug is None else None)
    from .systems_store import preparation_catalog_content

    with preparation_catalog_content(app, connection):
        for head in selected_heads:
            summary["examined"] += 1
            campaign, character = head["campaign_slug"], head["character_slug"]
            if campaign_slug is None:
                summary_retry.last_broad_campaign = campaign
            if campaign not in prepared_campaigns:
                prepared_campaigns[campaign] = summary_retry.prepare(app, connection, campaign)
            if not prepared_campaigns[campaign]:
                summary["skipped"] += 1
                continue
            outcome = _attempt_pending_head(app, connection, campaign, character, head["token"], worker_id)
            summary["claimed"] += int(outcome != "skipped")
            summary[outcome] += 1
    return summary
