from __future__ import annotations

from .character_source_reads import SourceReadConflict, source_active, phase_of, builder_source_reader
from .db import SourceReadConnectionFatal

from collections import OrderedDict
from copy import deepcopy
import hashlib
import json
import re
import sys
from threading import Event, RLock
from types import ModuleType
from typing import Any

from .character_adjustments import effective_recoverable_max_hp
from .divine_avatar_forms import (
    active_divine_avatar_transient_effects,
    present_divine_avatar_forms_state,
)
from .character_builder import (
    ATTACK_MODE_WEAPON_OFF_HAND,
    ATTACK_MODE_WEAPON_TWO_HANDED,
    WEAPON_WIELD_MODE_OFF_HAND,
    WEAPON_WIELD_MODE_TWO_HANDED,
    CharacterBuildError,
    DND_DERIVATION_COMPONENTS,
    FULL_DND_DERIVATION_COMPONENTS,
    _attack_mode_components,
    _infer_attack_mode_key_from_payload,
    _spell_payload_is_always_prepared,
    _spell_payload_map_key,
    describe_equipment_state_support,
    explicit_weapon_wield_mode,
    normalize_definition_to_native_model,
    project_definition_with_transient_effects,
    resolve_item_equipped_state,
)
from .campaign_item_mechanics import campaign_item_character_metadata, is_campaign_item_mechanics_metadata
from .character_builder_equipment import _active_item_effect_entries
from .character_spell_effects import project_spellcasting_item_effects
from .character_source_authority import build_source_authority
from .character_builder_catalogs import (
    _bind_revision_key,
    _cache_key_is_current,
    _build_authoring_equipment_catalog,
    _build_item_catalog,
    _build_scoped_item_catalog,
    _build_scoped_spell_catalog,
    _build_targeted_item_support_catalog,
    _build_spell_catalog,
    _builder_normalization_page_key,
    _builder_service_cache_identity,
    _builder_static_revision_key,
)
from .character_builder_constants import (
    BUILDER_PROGRESS_ENTRY_TYPES,
    BUILDER_STATIC_CACHE_MAX_ENTRIES,
    BUILDER_STATIC_ENTRY_TYPES,
    CAMPAIGN_ITEMS_SECTION,
    CAMPAIGN_MECHANICS_SECTION,
    CHARACTER_BUILDER_VERSION,
)
from .character_models import CharacterDefinition
from .character_hp_recipe import HitPointRecipeError
from .character_service import (merge_state_with_definition, project_legacy_read_state,
                                project_quarantined_activation_read_state)
from .character_equipment_activation import effective_definition, suppress_unresolved_linked_sources
from .character_spell_slots import normalize_spell_slot_lane_id, spell_slot_lanes_from_spellcasting
from .models import Campaign
from .repository import normalize_lookup
from .system_policy import is_dnd_5e_system, is_xianxia_system
from .xianxia_character_model import (
    XIANXIA_DEFENSE_BASE,
    XIANXIA_EFFORT_KEYS,
    XIANXIA_EFFORT_LABELS,
    derive_xianxia_actions_per_turn,
    derive_xianxia_check_formula_strings,
    derive_xianxia_defense,
    derive_xianxia_difficulty_state_adjustments,
    derive_xianxia_effort_damage_strings,
    derive_xianxia_honor_interaction_reminders,
)
from .xianxia_systems_seed import XIANXIA_HOMEBREW_SOURCE_ID


_PROJECTION_FAILURE_MODULES = frozenset({
    "character_mechanics_projection", "character_service",
    "character_equipment_activation", "character_builder",
    "character_builder_derivation", "character_builder_progression",
    "character_builder_catalogs", "character_builder_equipment",
    "character_builder_features", "character_builder_spells",
    "character_builder_choices", "character_builder_foundation",
    "character_builder_progression_state", "character_builder_spell_preparation",
    "character_builder_spell_rules",
    "character_ability_inputs", "character_source_authority",
    "character_hit_dice", "character_spell_slots", "character_models",
    "character_hp_recipe", "systems_service", "systems_store",
})


def _projection_failure_word(value: Any, limit: int) -> bool:
    return (type(value) is str and 0 < len(value) <= limit
            and all(c.isascii() and (c.isalnum() or c in "._<>") for c in value))


def _snapshot_projection_exception(error: BaseException) -> tuple:
    """Detach bounded source metadata before suppression; never format errors.

    All objects used during inspection are local. Only immutable strings/ints
    and tuples escape; no exception, traceback, frame, value or absolute path.
    """
    try:
        package = __file__.replace("\\", "/").rsplit("/", 1)[0]
        approved = {
            (package + "/" + module + ".py").casefold(): "player_wiki/" + module + ".py"
            for module in _PROJECTION_FAILURE_MODULES
        }
        rows = []
        seen = set()
        current = error
        relation = 0
        truncated = 0
        while current is not None and len(rows) < 4:
            if id(current) in seen:
                truncated = 1
                break
            seen.add(id(current))
            cls = type(current)
            module = type.__dict__["__module__"].__get__(cls, type(cls))
            name = type.__dict__["__qualname__"].__get__(cls, type(cls))
            permitted_module = module == "builtins" or module in {
                "player_wiki." + item for item in _PROJECTION_FAILURE_MODULES
            }
            type_available = (permitted_module and _projection_failure_word(module, 160)
                              and _projection_failure_word(name, 160))
            identity = module + "." + name if type_available else "withheld_class"
            omitted = 0 if type_available else 1
            sites = []
            traceback = BaseException.__dict__["__traceback__"].__get__(current, type(current))
            visited = 0
            while traceback is not None and visited < 64:
                visited += 1
                code = traceback.tb_frame.f_code
                filename = code.co_filename
                relative = (approved.get(filename.replace("\\", "/").casefold())
                            if type(filename) is str else None)
                function = code.co_name
                line = traceback.tb_lineno
                if (relative is not None and _projection_failure_word(function, 128)
                        and type(line) is int and 0 < line <= 10000000):
                    sites.append((relative, function, line))
                    if len(sites) > 8:
                        sites.pop(0)
                        omitted = 1
                else:
                    omitted = 1
                traceback = traceback.tb_next
            if traceback is not None:
                omitted = 1
            rows.append((identity, relation, tuple(sites), omitted))
            cause = BaseException.__dict__["__cause__"].__get__(current, type(current))
            relation = 1
            if cause is None and not BaseException.__dict__["__suppress_context__"].__get__(current, type(current)):
                cause = BaseException.__dict__["__context__"].__get__(current, type(current))
                relation = 2
            current = cause
        if current is not None:
            truncated = 1
        # Reserve the deepest site of every included exception first, then
        # allocate remaining capacity to the next deepest sites, round-robin.
        lengths = [len(row[2]) for row in rows]
        retained = [0] * len(rows)
        remaining = 8
        for depth in range(1, 9):
            for index, length in enumerate(lengths):
                if remaining and length >= depth:
                    retained[index] += 1
                    remaining -= 1
        detached = []
        for index, (identity, relation, sites, omitted) in enumerate(rows):
            count = retained[index]
            omitted = int(bool(omitted or count < len(sites)))
            truncated |= omitted
            detached.append((identity, relation, sites[-count:] if count else (), omitted))
        return (1, 1, truncated, tuple(detached))
    except BaseException:
        return (1, 2, 0, ())


class _CharacterProjectionDiagnostics:
    """Private per-call catch provenance; never part of a projection payload."""

    __slots__ = ("origins", "failed", "original_failure")

    def __init__(self) -> None:
        self.origins = 0
        self.failed = False
        self.original_failure = None


def _note_projection_failure(diagnostics: _CharacterProjectionDiagnostics | None,
                             origin: int) -> None:
    try:
        if type(diagnostics) is _CharacterProjectionDiagnostics:
            diagnostics.origins |= origin
    except BaseException:
        try:
            if type(diagnostics) is _CharacterProjectionDiagnostics:
                diagnostics.failed = True
        except BaseException:
            pass


def _note_original_projection_failure(
    diagnostics: _CharacterProjectionDiagnostics | None, error: BaseException,
) -> None:
    try:
        if type(diagnostics) is _CharacterProjectionDiagnostics:
            diagnostics.original_failure = (
                _snapshot_projection_exception(error)
                if diagnostics.original_failure is None else (1, 2, 0, ())
            )
    except BaseException:
        # Failure to retain original sites must not replace the domain refusal
        # or invalidate independently collected source219 warning/origin bits.
        pass


class CharacterNumericProjectionError(ValueError):
    """The read projection could not supply a current numeric authority."""

    def _attach_projection_diagnostic(
        self, warnings: int, diagnostics: _CharacterProjectionDiagnostics | None,
    ) -> None:
        """Attach only immutable finite metadata, without changing the refusal."""
        try:
            if (type(warnings) is not int or not 1 <= warnings <= 3
                    or type(diagnostics) is not _CharacterProjectionDiagnostics
                    or diagnostics.failed is not False):
                return
            origins = diagnostics.origins
            if type(origins) is not int or not 0 <= origins <= 7:
                return
            self._projection_failure_diagnostic = (1, 1, warnings, origins)
        except BaseException:
            pass
        try:
            if (type(diagnostics) is _CharacterProjectionDiagnostics
                    and diagnostics.original_failure is not None):
                self._projection_original_failure = diagnostics.original_failure
        except BaseException:
            pass


ARCANE_ARMOR_STATE_KEY = "arcane_armor"
ARCANE_ARMOR_FEATURE_NAME = "arcane armor"
GUARDIAN_ARMOR_THUNDER_GAUNTLETS_NAME = "guardian armor: thunder gauntlets"
GUARDIAN_ARMOR_DEFENSIVE_FIELD_NAME = "guardian armor: defensive field"
XIANXIA_STANCE_RULE_ENTRY_KEY = f"xianxia|rule|{XIANXIA_HOMEBREW_SOURCE_ID.lower()}|stance"
XIANXIA_STANCE_ACTIVATION_RULE_ENTRY_KEY = (
    f"xianxia|rule|{XIANXIA_HOMEBREW_SOURCE_ID.lower()}|stance-activation-rules"
)
XIANXIA_AURA_ACTIVATION_RULE_ENTRY_KEY = (
    f"xianxia|rule|{XIANXIA_HOMEBREW_SOURCE_ID.lower()}|aura-activation-rules"
)
XIANXIA_HONOR_RULE_ENTRY_KEY = f"xianxia|rule|{XIANXIA_HOMEBREW_SOURCE_ID.lower()}|honor"
XIANXIA_SKILLS_RULE_ENTRY_KEY = f"xianxia|rule|{XIANXIA_HOMEBREW_SOURCE_ID.lower()}|skills"
XIANXIA_RULE_TEXT_REFERENCE_SPECS = (
    ("Ranges and Distance", "ranges-and-distance"),
    ("Timing and Initiative", "timing-and-initiative"),
    ("Critical Hits", "critical-hits"),
    ("Sneak Attacks", "sneak-attacks"),
    ("Minions", "minions"),
    ("Companion Derivation", "companion-derivation"),
)
ATTACK_NAME_SUFFIX_PATTERN = re.compile(r"\s*\([^)]*\)\s*$")
FULL_CHARACTER_MECHANICS_COMPONENTS = frozenset(
    {
        "arcane_armor",
        "attack_reminders",
        "attacks",
        "defensive_rules",
        "divine_avatar",
        "equipment",
        "inventory",
        "item_actions",
        "xianxia",
    }
)
FULL_CHARACTER_MECHANICS_CATALOGS = frozenset({"items", "spells"})
ITEM_SUPPORT_DERIVATION_COMPONENTS = frozenset(
    {"item_ability_minimums", "item_resource_bonuses", "item_spell_grants"}
)
_NORMALIZED_DEFINITION_FULL_CACHE: OrderedDict[tuple[Any, ...], str] = OrderedDict()
_NORMALIZED_DEFINITION_SCOPED_CACHE: OrderedDict[tuple[Any, ...], str] = OrderedDict()
_NORMALIZED_DEFINITION_FLIGHTS: dict[tuple[Any, ...], "_NormalizedDefinitionFlight"] = {}
_NORMALIZED_DEFINITION_CACHE_LOCK = RLock()
NORMALIZATION_SYSTEMS_ENTRY_TYPES = tuple(
    sorted(set(BUILDER_STATIC_ENTRY_TYPES) | set(BUILDER_PROGRESS_ENTRY_TYPES))
)


class _NormalizedDefinitionFlight:
    def __init__(self) -> None:
        self.event = Event()
        self.payload_json = ""
        self.error: BaseException | None = None


def _character_definition_digest(definition: CharacterDefinition) -> str:
    canonical_payload = json.dumps(
        definition.to_dict(),
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    return hashlib.sha256(canonical_payload.encode("utf-8")).hexdigest()


def _normalization_page_records(campaign_page_records: list[Any] | None, *, campaign: Campaign | None = None) -> list[Any]:
    relevant_sections = {CAMPAIGN_MECHANICS_SECTION, CAMPAIGN_ITEMS_SECTION, "Spells"}
    records: list[Any] = []
    for record in list(campaign_page_records or []):
        page = record.get("page") if isinstance(record, dict) else getattr(record, "page", None)
        if isinstance(page, dict):
            section = str(page.get("section") or "").strip()
        else:
            section = str(getattr(page, "section", "") or "").strip()
        if not section and isinstance(record, dict):
            section = str(record.get("section") or "").strip()
        published = page.get("published") if isinstance(page, dict) else getattr(page, "published", False)
        if not bool(published):
            continue
        reveal_after = page.get("reveal_after_session") if isinstance(page, dict) else getattr(page, "reveal_after_session", 0)
        if campaign is not None and int(reveal_after or 0) > int(campaign.current_session or 0):
            continue
        # Preserve unknown record adapters for compatibility; real campaign
        # records always expose their section and are narrowed here.
        if not section or section in relevant_sections:
            records.append(record)
    return records


def _normalized_definition_cache_key(
    *,
    activated: bool,
    campaign_slug: str,
    definition: CharacterDefinition,
    systems_service: Any,
    campaign_page_records: list[Any],
    projection_recipe: tuple[Any, ...],
    revision_entry_types: tuple[str, ...],
    context_entry_types: tuple[str, ...] | None = None,
) -> tuple[Any, ...] | None:
    # SourceAuthority includes the current source payloads and verified private
    # audit witnesses.  Neither is represented by the builder's static revision
    # key.  A cache hit here could restore numbers from an obsolete witness or
    # a disabled/replaced source, so activated projections are rebuilt.
    if activated:
        return None
    revision_key = _builder_static_revision_key(
        systems_service,
        campaign_slug,
        entry_types=revision_entry_types,
        context_entry_types=context_entry_types,
    )
    if revision_key is None:
        return None
    return _bind_revision_key((
        "normalized-character-definition",
        activated,
        _builder_service_cache_identity(systems_service),
        campaign_slug,
        _character_definition_digest(definition),
        CHARACTER_BUILDER_VERSION,
        revision_key,
        projection_recipe,
        _builder_normalization_page_key(campaign_page_records),
    ), revision_key)


def _normalized_definition_from_cache(
    *,
    cache_key: tuple[Any, ...],
    build_definition,
    full_normalization_recipe: bool,
) -> CharacterDefinition:
    if not _cache_key_is_current(cache_key):
        return build_definition()
    cache = (
        _NORMALIZED_DEFINITION_FULL_CACHE
        if full_normalization_recipe
        else _NORMALIZED_DEFINITION_SCOPED_CACHE
    )
    with _NORMALIZED_DEFINITION_CACHE_LOCK:
        payload_json = cache.get(cache_key)
        if payload_json is not None:
            cache.move_to_end(cache_key)
            flight = None
            is_builder = False
        else:
            flight = _NORMALIZED_DEFINITION_FLIGHTS.get(cache_key)
            is_builder = flight is None
            if flight is None:
                flight = _NormalizedDefinitionFlight()
                _NORMALIZED_DEFINITION_FLIGHTS[cache_key] = flight

    if payload_json is not None:
        return CharacterDefinition.from_dict(json.loads(payload_json))

    if not is_builder:
        assert flight is not None
        flight.event.wait()
        if flight.error is not None:
            raise flight.error
        if not _cache_key_is_current(cache_key):
            return build_definition()
        return CharacterDefinition.from_dict(json.loads(flight.payload_json))

    try:
        normalized_definition = build_definition()
        payload_json = json.dumps(
            normalized_definition.to_dict(),
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        )
        current = _cache_key_is_current(cache_key)
    except BaseException as exc:
        with _NORMALIZED_DEFINITION_CACHE_LOCK:
            flight.error = exc
            if _NORMALIZED_DEFINITION_FLIGHTS.get(cache_key) is flight:
                _NORMALIZED_DEFINITION_FLIGHTS.pop(cache_key, None)
            flight.event.set()
        raise

    with _NORMALIZED_DEFINITION_CACHE_LOCK:
        flight.payload_json = payload_json
        if (
            _NORMALIZED_DEFINITION_FLIGHTS.get(cache_key) is flight
            and current
        ):
            cache[cache_key] = payload_json
            cache.move_to_end(cache_key)
            while len(cache) > BUILDER_STATIC_CACHE_MAX_ENTRIES:
                cache.popitem(last=False)
        if _NORMALIZED_DEFINITION_FLIGHTS.get(cache_key) is flight:
            _NORMALIZED_DEFINITION_FLIGHTS.pop(cache_key, None)
        flight.event.set()
    return CharacterDefinition.from_dict(json.loads(payload_json))


def build_effective_character_values(
    *,
    campaign: Campaign,
    definition: CharacterDefinition,
    state: dict[str, Any],
    state_revision: int | None,
    systems_service: Any | None,
    campaign_page_records: list[Any] | None,
    selected_components: frozenset[str],
    selected_catalogs: frozenset[str],
    selected_derivation_components: frozenset[str],
    _failure_diagnostics: _CharacterProjectionDiagnostics | None = None,
    _prepare_avatar: bool = False,
    _linked_numeric_items: bool = False,
) -> dict[str, Any]:
    """Derive read-only effective values from durable inputs and approved sources.

    Definition normalization precedes state reconciliation, as on save. The
    transient form pass uses the normalized base but never becomes a saved
    definition or a normalized-definition cache entry.
    """
    from .campaign_rules_settings import bind
    with bind(campaign.slug):
        from .committed_publication import active, CommittedSourceConflict
        from .repository_store import play_linked_repository_active
        require_linked_integrity = play_linked_repository_active()
        activated = source_active(systems_service)
        if (activated and systems_service is not None
                and not is_xianxia_system(getattr(definition, "system", ""))
                and state_revision is None):
            raise ValueError("A durable state revision is required for DND character mechanics projection")
        projected_definition, activation_warnings = effective_definition(definition, state)
        if not activated:
            projected_definition, legacy_warnings = suppress_unresolved_linked_sources(
                projected_definition, campaign.slug, systems_service, campaign_page_records
            )
            activation_warnings = list(activation_warnings) + list(legacy_warnings)
        normalization_page_records = _normalization_page_records(campaign_page_records, campaign=campaign)
        def qualify_sources(_complete_phase_pages=False):
            source_authority = None
            if activated and not is_xianxia_system(projected_definition.system):
                try:
                    from . import character_source_repair

                    verified_manual_actions = character_source_repair.load_verified_manual_actions(
                        campaign.slug, projected_definition.character_slug,
                        **({"connection": phase_of(systems_service).connection} if phase_of(systems_service) is not None else {})
                    )
                    load_numeric = getattr(character_source_repair, "load_verified_numeric_actions", None)
                    verified_numeric_actions = (
                        load_numeric(campaign.slug, projected_definition.character_slug,
                            **({"connection": phase_of(systems_service).connection} if phase_of(systems_service) is not None else {}))
                        if callable(load_numeric) else ()
                    )
                except SourceReadConnectionFatal:
                    raise
                except (RuntimeError, TypeError, ValueError) as error:
                    if phase_of(systems_service) is not None or (
                        require_linked_integrity and isinstance(error, (CommittedSourceConflict, SourceReadConflict))
                    ):
                        raise
                    # Offline renderers have no trusted audit reader. MANUAL fails closed.
                    verified_manual_actions = ()
                    verified_numeric_actions = ()
                source_authority = build_source_authority(
                    definition=projected_definition,
                    state=state,
                    systems_service=systems_service,
                    campaign_page_records=normalization_page_records,
                    verified_manual_actions=tuple(verified_manual_actions),
                    verified_numeric_actions=tuple(verified_numeric_actions),
                    state_revision=state_revision,
                    **({"_canonical_phase_pages": True} if _complete_phase_pages else {}),
                )
            return projected_definition, list(activation_warnings), source_authority

        from .character_request_context import qualified_character_prefix
        projected_definition, activation_warnings, source_authority = qualified_character_prefix(
            systems_service,
            (definition, projected_definition, state, state_revision, normalization_page_records),
            qualify_sources,
            prepare_pages=True,
        )
        source_warnings = ([{"code": code, "message": message}
                            for code, message in source_authority.warnings]
                           if source_authority is not None else [])
        authority_input_definition = projected_definition
        original_source_authority = source_authority
        if _prepare_avatar:
            from flask import has_request_context
            if has_request_context():
                raise ValueError("Avatar numeric preparation requires a worker context")
        projected_state = deepcopy(state or {})
        projection_warnings: list[dict[str, str]] = list(activation_warnings) + source_warnings
        scoped_item_catalog: dict[str, Any] | None = None
        scoped_spell_catalog: dict[str, Any] | None = None
        scoped_catalogs_ready = False

        needs_targeted_item_support = bool(
            selected_derivation_components & ITEM_SUPPORT_DERIVATION_COMPONENTS
        ) or bool(
            selected_components & {"attacks", "attack_reminders", "defensive_rules"}
        )
        linked_numeric_items = False
        if (_linked_numeric_items and activated and phase_of(systems_service) is None
                and is_dnd_5e_system(definition.system)):
            linked_numeric_items = _ordinary_linked_numeric_catalog(systems_service)
        item_catalog_recipe = (
            "linked"
            if linked_numeric_items
            else "full"
            if "items" in selected_catalogs
            else (
                "targeted-all"
                if needs_targeted_item_support and "attacks" in selected_components
                else "targeted-active"
                if needs_targeted_item_support
                else "empty"
            )
        )
        spell_catalog_recipe = "full" if "spells" in selected_catalogs else "empty"
        projection_recipe = (
            "components",
            tuple(sorted(selected_components)),
            "catalogs",
            item_catalog_recipe,
            spell_catalog_recipe,
            "derivation",
            tuple(sorted(selected_derivation_components)),
        )
        full_normalization_recipe = bool(
            selected_components == FULL_CHARACTER_MECHANICS_COMPONENTS
            and selected_catalogs == FULL_CHARACTER_MECHANICS_CATALOGS
            and selected_derivation_components == FULL_DND_DERIVATION_COMPONENTS
            and not linked_numeric_items
        )
        normalization_revision_entry_types = (
            BUILDER_STATIC_ENTRY_TYPES
            if full_normalization_recipe
            else NORMALIZATION_SYSTEMS_ENTRY_TYPES
        )

        def _ensure_scoped_catalogs() -> None:
            nonlocal scoped_catalogs_ready, scoped_item_catalog, scoped_spell_catalog
            if scoped_catalogs_ready:
                return
            if linked_numeric_items:
                scoped_item_catalog = _build_authoring_equipment_catalog(
                    projected_definition, systems_service, normalization_page_records,
                )
            elif "items" in selected_catalogs:
                from .character_read_foundation import build_read_item_catalog
                scoped_item_catalog = build_read_item_catalog(
                    builder_source_reader(systems_service), campaign.slug, normalization_page_records)
                if scoped_item_catalog is None:
                    scoped_item_catalog = _build_scoped_item_catalog(
                        builder_source_reader(systems_service), campaign.slug,
                        campaign_page_records=normalization_page_records,
                    )
            elif needs_targeted_item_support:
                scoped_item_catalog = _build_targeted_item_support_catalog(
                    list(getattr(projected_definition, "equipment_catalog", []) or []),
                    campaign_slug=campaign.slug,
                    systems_service=builder_source_reader(systems_service),
                    campaign_page_records=normalization_page_records,
                    include_inactive="attacks" in selected_components,
                )
            else:
                scoped_item_catalog = _build_item_catalog([])
            if "spells" in selected_catalogs:
                from .character_read_foundation import build_read_spell_catalog
                scoped_spell_catalog = build_read_spell_catalog(builder_source_reader(systems_service), campaign.slug, scoped=True)
                if scoped_spell_catalog is None:
                    scoped_spell_catalog = _build_scoped_spell_catalog(builder_source_reader(systems_service), campaign.slug)
            else:
                scoped_spell_catalog = _build_spell_catalog([])
            scoped_catalogs_ready = True

        if systems_service is not None:
            try:
                cache_key = (
                    _normalized_definition_cache_key(
                        activated=activated,
                        campaign_slug=campaign.slug,
                        definition=projected_definition,
                        systems_service=systems_service,
                        campaign_page_records=normalization_page_records,
                        projection_recipe=projection_recipe,
                        revision_entry_types=normalization_revision_entry_types,
                        context_entry_types=tuple(
                            entry_type for entry_type in normalization_revision_entry_types
                            if (entry_type != "item" or item_catalog_recipe == "full")
                            and (entry_type != "spell" or spell_catalog_recipe == "full")
                        ),
                    )
                    if campaign_page_records is not None
                    else None
                )

                def _normalize_definition() -> CharacterDefinition:
                    normalization_kwargs: dict[str, Any] = {
                        "systems_service": systems_service,
                        "campaign_page_records": normalization_page_records,
                        "source_authority": source_authority,
                    }
                    _ensure_scoped_catalogs()
                    normalization_kwargs.update(
                        {
                            "derivation_components": selected_derivation_components,
                            "item_catalog": scoped_item_catalog,
                            "spell_catalog": scoped_spell_catalog,
                        }
                    )
                    from .character_read_foundation import normalize_read_facade
                    return normalize_read_facade(
                        normalize_definition_to_native_model, projected_definition,
                        mode="effective" if activated else "historical",
                        **normalization_kwargs,
                    )

                # Keep the exact catalogue available to the final authority binder,
                # including when normalization itself is served from the cache.
                _ensure_scoped_catalogs()
                projected_definition = (
                    _normalized_definition_from_cache(
                        cache_key=cache_key,
                        build_definition=_normalize_definition,
                        full_normalization_recipe=full_normalization_recipe,
                    )
                    if cache_key is not None
                    else _normalize_definition()
                )
                quarantine_activation = (activated and is_dnd_5e_system(definition.system) and type(state) is dict
                    and any(warning.get("code") in {"malformed_activation_boolean", "malformed_wield_mode"}
                            or "equipment_activation" in state and warning.get("code") == "activation_migration_required"
                            for warning in activation_warnings))
                if quarantine_activation:
                    projected_state = project_quarantined_activation_read_state(
                        projected_definition, projected_state,
                        incoming_definition=definition, source_authority=source_authority,
                        state_revision=state_revision,
                    )
                elif (activated and is_dnd_5e_system(definition.system)
                        and type(state) is dict and "equipment_activation" not in state):
                    projected_state = project_legacy_read_state(
                        projected_definition, projected_state,
                        incoming_definition=definition, source_authority=source_authority,
                        state_revision=state_revision,
                    )
                else:
                    projected_state = merge_state_with_definition(
                        projected_definition, projected_state,
                        source_authority=source_authority,
                    )
            except (CharacterBuildError, TypeError, ValueError) as error:
                if require_linked_integrity and isinstance(error, CommittedSourceConflict):
                    raise
                _note_original_projection_failure(_failure_diagnostics, error)
                _note_projection_failure(_failure_diagnostics, 1)
                projected_definition, _ = effective_definition(definition, state)
                if source_authority is not None:
                    projected_definition = source_authority.effective_definition(projected_definition)
                else:
                    projected_definition, _ = suppress_unresolved_linked_sources(
                        projected_definition, campaign.slug, systems_service, campaign_page_records
                    )
                projected_state = deepcopy(state or {})
                projection_warnings.append(
                    {
                        "code": "read_time_projection_failed",
                        "message": "Some character mechanics could not be safely projected; manager review is required.",
                    }
                )

        avatar_preparation_basis = None
        from .divine_avatar_forms import qualified_divine_avatar_capability
        if (_prepare_avatar and original_source_authority is not None
                and qualified_divine_avatar_capability(authority_input_definition, original_source_authority)):
            # This is a real durable binding against the unchanged actual input,
            # captured before current-state numeric binding can consume its recipe.
            durable_candidate = deepcopy(projected_definition)
            durable_authority = original_source_authority.bind_projected_numbers(
                durable_candidate, item_catalog=scoped_item_catalog,
                systems_service=systems_service, campaign_page_records=normalization_page_records,
                input_definition=authority_input_definition, input_state=state, formula_scope="durable")
            avatar_preparation_basis = {
                "definition": authority_input_definition,
                "normalized_definition": deepcopy(projected_definition),
                "authority": original_source_authority,
                "durable_definition": durable_authority.suppress_unknown_numbers(
                    durable_candidate, item_catalog=scoped_item_catalog),
                "durable_authority": durable_authority,
                "spell_catalog": scoped_spell_catalog,
            }
        transient_effects: dict[str, Any] = {}
        if "divine_avatar" in selected_components:
            try:
                transient_effects = active_divine_avatar_transient_effects(
                    authority_input_definition,
                    state,
                    source_authority=source_authority,
                    page_records=normalization_page_records,
                )
                if transient_effects:
                    _ensure_scoped_catalogs()
                    transient_kwargs: dict[str, Any] = {
                        "systems_service": systems_service,
                        "campaign_page_records": normalization_page_records,
                        "source_authority": source_authority,
                    }
                    transient_kwargs.update(
                        {
                            "derivation_components": selected_derivation_components,
                            "item_catalog": scoped_item_catalog,
                            "spell_catalog": scoped_spell_catalog,
                        }
                    )
                    projected_definition = project_definition_with_transient_effects(
                        projected_definition,
                        transient_effects,
                        **transient_kwargs,
                    )
            except (CharacterBuildError, TypeError, ValueError) as error:
                if require_linked_integrity and isinstance(error, CommittedSourceConflict):
                    raise
                transient_effects = {}
                _note_projection_failure(_failure_diagnostics, 2)
                projection_warnings.append(
                    {
                        "code": "transient_mechanics_projection_failed",
                        "message": "Some transient mechanics could not be safely projected; manager review is required.",
                    }
                )
        if source_authority is not None:
            projected_definition.spellcasting = source_authority.annotate_spellcasting(
                dict(projected_definition.spellcasting or {}), definition=definition,
            )
            if not source_authority.field_status("stats.armor_class").is_effective:
                _ensure_scoped_catalogs()
            try:
                source_authority = source_authority.bind_projected_numbers(
                    projected_definition, item_catalog=scoped_item_catalog,
                    systems_service=systems_service, campaign_page_records=normalization_page_records,
                    input_definition=authority_input_definition, input_state=state, formula_scope="current",
                )
            except HitPointRecipeError:
                _note_projection_failure(_failure_diagnostics, 4)
                projection_warnings.append({
                    "code": "read_time_projection_failed",
                    "message": "Some character mechanics need manager review before they can be calculated.",
                })
            else:
                # Current rules text belongs to the read projection. Saved notes and
                # resource observations remain untouched by this display overlay.
                resources = projected_state.get("resources")
                for resource in resources if isinstance(resources, list) else []:
                    if not isinstance(resource, dict):
                        continue
                    status = source_authority.resource_status("resource", str(resource.get("id") or ""))
                    if (status.is_effective and status.reason == "derived_from_current_managed_owner"
                            and isinstance(status.effective, dict) and isinstance(status.effective.get("notes"), str)):
                        resource["notes"] = status.effective["notes"]
            projected_definition = source_authority.suppress_unknown_numbers(
                projected_definition, item_catalog=scoped_item_catalog,
            )
        elif not activated and type(projected_definition.stats.get("max_hp")) is int:
            maximum = projected_definition.stats["max_hp"]
            adjusted = effective_recoverable_max_hp(projected_definition.stats, maximum)
            if adjusted != maximum:
                projected_definition = deepcopy(projected_definition)
                projected_definition.stats["max_hp"] = adjusted
        return {
            "definition": projected_definition,
            "state": projected_state,
            "projection_warnings": projection_warnings,
            "source_authority": source_authority,
            "source_authority_definition": authority_input_definition,
            "item_catalog": scoped_item_catalog,
            "campaign_page_records": normalization_page_records,
            "transient_effects": transient_effects,
            "_avatar_preparation_basis": avatar_preparation_basis,
        }


def build_character_numeric_projection(
    *, campaign: Campaign, definition: Any, state: dict[str, Any],
    state_revision: int | None, systems_service: Any | None = None,
    campaign_page_records: list[Any] | None = None,
    _failure_diagnostics: _CharacterProjectionDiagnostics | None = None,
    _prepare_avatar: bool = False,
) -> dict[str, Any]:
    """Use the full numeric recipe without constructing display-only outputs.

    Current witnesses, activation, normalization, transient effects, projected
    number binding and their failure warnings remain the ordinary read recipe.
    Callers must still check those warnings and the resulting state revision.
    No authority or source facts are cached here.
    """
    return build_effective_character_values(
        campaign=campaign, definition=definition, state=state,
        state_revision=state_revision, systems_service=systems_service,
        campaign_page_records=campaign_page_records,
        selected_components=FULL_CHARACTER_MECHANICS_COMPONENTS,
        selected_catalogs=FULL_CHARACTER_MECHANICS_CATALOGS,
        selected_derivation_components=FULL_DND_DERIVATION_COMPONENTS,
        _failure_diagnostics=_failure_diagnostics,
        _prepare_avatar=_prepare_avatar,
        _linked_numeric_items=not _prepare_avatar,
    )


def build_character_header_definition(
    campaign: Campaign,
    record: CharacterRecord,
    *,
    systems_service: Any,
    campaign_page_records: list[Any],
) -> CharacterDefinition:
    """Use the same effective definition as the sheet before display finishing."""
    return build_effective_character_values(
        campaign=campaign,
        definition=record.definition,
        state=record.state_record.state or {},
        state_revision=record.state_record.revision,
        systems_service=systems_service,
        campaign_page_records=campaign_page_records,
        selected_components=FULL_CHARACTER_MECHANICS_COMPONENTS,
        selected_catalogs=FULL_CHARACTER_MECHANICS_CATALOGS,
        selected_derivation_components=FULL_DND_DERIVATION_COMPONENTS,
    )["definition"]


def build_character_mechanics_projection(
    *,
    campaign: Campaign,
    definition: Any,
    state: dict[str, Any],
    state_revision: int | None = None,
    systems_service: Any | None = None,
    campaign_page_records: list[Any] | None = None,
    components: frozenset[str] | None = None,
    catalog_components: frozenset[str] | None = None,
    derivation_components: frozenset[str] | None = None,
    include_assignment_observations: bool = False,
    _failure_diagnostics: _CharacterProjectionDiagnostics | None = None,
    _prepare_avatar: bool = False,
) -> dict[str, Any]:
    from .committed_publication import active
    if (source_active(systems_service) and systems_service is not None
            and not is_xianxia_system(getattr(definition, "system", ""))
            and state_revision is None):
        raise ValueError("A durable state revision is required for DND character mechanics projection")
    selected_components = (
        FULL_CHARACTER_MECHANICS_COMPONENTS
        if components is None
        else frozenset(components)
    )
    selected_catalogs = (
        FULL_CHARACTER_MECHANICS_CATALOGS
        if catalog_components is None
        else frozenset(catalog_components)
    )
    selected_derivation_components = (
        FULL_DND_DERIVATION_COMPONENTS
        if derivation_components is None
        else frozenset(derivation_components)
    )
    unknown_components = selected_components - FULL_CHARACTER_MECHANICS_COMPONENTS
    unknown_catalogs = selected_catalogs - FULL_CHARACTER_MECHANICS_CATALOGS
    unknown_derivation_components = (
        selected_derivation_components - DND_DERIVATION_COMPONENTS
    )
    if unknown_components:
        raise ValueError(
            "Unknown character mechanics projection components: "
            + ", ".join(sorted(unknown_components))
        )
    if unknown_catalogs:
        raise ValueError(
            "Unknown character mechanics projection catalogs: "
            + ", ".join(sorted(unknown_catalogs))
        )
    if unknown_derivation_components:
        raise ValueError(
            "Unknown DND derivation components: "
            + ", ".join(sorted(unknown_derivation_components))
        )

    effective_values = build_effective_character_values(
        campaign=campaign,
        definition=definition,
        state=state,
        state_revision=state_revision,
        systems_service=systems_service,
        campaign_page_records=campaign_page_records,
        selected_components=selected_components,
        selected_catalogs=selected_catalogs,
        selected_derivation_components=selected_derivation_components,
        _failure_diagnostics=_failure_diagnostics,
        _prepare_avatar=_prepare_avatar,
    )
    return _finish_character_mechanics_projection(
        campaign=campaign, definition=definition, state=state,
        systems_service=systems_service, selected_components=selected_components,
        selected_derivation_components=selected_derivation_components,
        include_assignment_observations=include_assignment_observations,
        effective_values=effective_values,
    )


def build_checked_dnd_passive_scores(campaign, record, *, systems_service, campaign_page_records):
    """Project Session's three passive scores from the selected source snapshot."""
    from dataclasses import replace
    from .campaign_rules_settings import bind
    from .character_adjustments import apply_manual_stat_adjustments, strip_manual_stat_adjustments
    from .character_builder_derivation import (
        PASSIVE_CHECK_ABILITIES, _derive_ability_input_frame, _derive_definition_skills,
        _derive_passive_score_values, _extract_character_effect_keys, _normalize_feature_payloads,
        _proficiency_bonus_for_level, _resolve_native_character_level,
    )
    from .character_read_foundation import checked_session_score_catalogs
    from .character_source_authority import _qualified_spell_capacity_scores_from_context
    from .character_source_repair import load_verified_manual_actions, load_verified_numeric_actions
    from .committed_source_store import session_score_history_mappings

    phase = phase_of(systems_service)
    if phase is None:
        raise ValueError("Passive scores require a checked Character source.")
    definition, state = record.definition, record.state_record.state
    with bind(campaign.slug):
        source_definition, warnings = effective_definition(definition, state)
        pages = _normalization_page_records(campaign_page_records, campaign=campaign)
        manual = load_verified_manual_actions(campaign.slug, definition.character_slug, connection=phase.connection)
        with session_score_history_mappings(phase):
            numeric = load_verified_numeric_actions(campaign.slug, definition.character_slug, connection=phase.connection)
        with checked_session_score_catalogs(phase):
            authority = build_source_authority(definition=source_definition, state=state,
                systems_service=systems_service, campaign_page_records=pages,
                verified_manual_actions=manual, verified_numeric_actions=numeric,
                state_revision=record.state_record.revision, _canonical_phase_pages=True, _passive_read=True)
        context = authority._numeric_context(source_definition, state)
        recipe_scores = _qualified_spell_capacity_scores_from_context(authority, source_definition, context)
        projected = authority.effective_definition(source_definition, _passive_read=True)
        ability_scores, durable_scores, _, working_authority = _derive_ability_input_frame(
            source_definition, projected, item_effect_entries=authority.active_item_effect_entries(source_definition),
            complete_ability_layers=True, source_authority=authority, transient_payload=context["effects"],
        )
        level = _resolve_native_character_level(projected)
        proficiency = _proficiency_bonus_for_level(level) if level > 0 else int(projected.stats.get("proficiency_bonus") or 2)
        projected.features = _normalize_feature_payloads(projected.features)
        skills = _derive_definition_skills(projected, ability_scores=ability_scores, proficiency_bonus=proficiency,
            proficiency_ability_scores=durable_scores, source_authority=working_authority,
            selected_skills=frozenset(PASSIVE_CHECK_ABILITIES))
        selected = {skill for skill, ability in PASSIVE_CHECK_ABILITIES.items()
                    if working_authority.field_status(f"skills.{skill}").is_effective
                    and working_authority.field_status(f"stats.ability_scores.{ability}.score").is_effective
                    and working_authority.field_status("stats.proficiency_bonus").is_effective}
        stats, adjustments = strip_manual_stat_adjustments(projected.stats)
        stats.update(_derive_passive_score_values(ability_scores, skills,
            _extract_character_effect_keys(projected.features), selected=selected))
        projected.stats = apply_manual_stat_adjustments(stats, adjustments)
        authority = replace(authority, field_statuses=authority._projected_numeric_field_rows(
            projected, context=context, recipe_scores=recipe_scores, systems_service=systems_service,
            campaign_page_records=pages, _passive_read=True,
        ))
        fields = [authority.field_status(f"stats.passive_{skill}") for skill in PASSIVE_CHECK_ABILITIES]
        projected.stats = {row.path.removeprefix("stats."): row.effective for row in fields if row.is_effective}
        warnings = list(warnings) + [{"code": code, "message": message} for code, message in authority.warnings]
        if any(not row.is_effective for row in fields):
            warnings.append({"code": "numeric_authority_unknown",
                "message": "Some character totals need manager verification; raw values remain for table reference."})
        return {"definition": projected, "source_authority": authority, "projection_warnings": warnings}


def build_dnd_passive_score_projection(campaign, record, *, systems_service, campaign_page_records):
    """Keep numeric authority and warnings without building a Character workspace."""
    return _build_dnd_numeric_display_projection(
        campaign, record, systems_service=systems_service,
        campaign_page_records=campaign_page_records, include_roster_values=False,
    )


def build_dnd_roster_projection(campaign, record, *, systems_service, campaign_page_records):
    """Return the verified values, resource roles and warnings used by roster cards."""
    return _build_dnd_numeric_display_projection(
        campaign, record, systems_service=systems_service,
        campaign_page_records=campaign_page_records, include_roster_values=True,
    )


def _build_dnd_numeric_display_projection(campaign, record, *, systems_service,
                                          campaign_page_records, include_roster_values):
    definition = record.definition
    state = record.state_record.state
    effective = build_effective_character_values(
        campaign=campaign, definition=definition, state=state, state_revision=record.state_record.revision,
        systems_service=systems_service, campaign_page_records=campaign_page_records,
        selected_components=FULL_CHARACTER_MECHANICS_COMPONENTS,
        selected_catalogs=FULL_CHARACTER_MECHANICS_CATALOGS,
        selected_derivation_components=FULL_DND_DERIVATION_COMPONENTS,
    )
    return _finish_dnd_numeric_display_projection(
        campaign, record, systems_service=systems_service, effective=effective,
        include_roster_values=include_roster_values,
    )


def prepare_dnd_roster_projection(campaign, record, *, systems_service, effective_values):
    """Finish display values without changing the worker's numeric write inputs."""
    from flask import has_request_context
    if has_request_context():
        raise ValueError("Prepared roster projection requires a worker context.")
    display = {
        **effective_values,
        "definition": deepcopy(effective_values["definition"]),
        "projection_warnings": list(effective_values["projection_warnings"]),
        "_avatar_preparation_basis": None,
    }
    return _finish_dnd_numeric_display_projection(
        campaign, record, systems_service=systems_service, effective=display,
        include_roster_values=True,
    )


def _finish_dnd_numeric_display_projection(campaign, record, *, systems_service,
                                            effective, include_roster_values):
    definition, state = record.definition, record.state_record.state
    projected = effective["definition"]
    authority = effective["source_authority"]
    warnings = effective["projection_warnings"]
    if (authority is None or any(warning.get("code") in {
            "read_time_projection_failed", "transient_mechanics_projection_failed",
    } for warning in warnings)):
        # Retained data following failed normalization still needs the ordinary error checks.
        return _finish_character_mechanics_projection(
            campaign=campaign, definition=definition, state=state, systems_service=systems_service,
            selected_components=FULL_CHARACTER_MECHANICS_COMPONENTS,
            selected_derivation_components=FULL_DND_DERIVATION_COMPONENTS,
            include_assignment_observations=False, effective_values=effective,
        )
    _apply_spellcasting_projection(definition, effective, include_avatar=True)

    inventory = build_inventory_lookup(effective["state"])
    equipment = build_equipment_catalog_lookup(projected)
    armor = present_arcane_armor_state(
        definition, state, inventory_lookup=inventory, equipment_catalog_lookup=equipment,
        source_authority=authority, systems_service=systems_service, item_catalog=effective["item_catalog"],
    )
    attacks = _attack_visibility_with_arcane_armor(projected, effective["item_catalog"], inventory, equipment, armor)
    # Keep the original rejection of malformed retained slot lanes.
    from .character_spell_slots import spell_slot_contributions
    spell_slot_contributions(projected.spellcasting, effective["state"], authority)
    _mark_unavailable_attack_numbers(definition, authority, attacks, warnings)
    result = {"definition": projected, "source_authority": authority, "projection_warnings": warnings}
    if include_roster_values:
        from .character_feature_capacities import resource_roles
        from .character_feature_values import build_feature_value_presentations

        source_definition = effective["source_authority_definition"]
        feature_values = build_feature_value_presentations(source_definition, state, authority, systems_service)
        result["state"] = effective["state"]
        result["capacity_resource_roles"] = resource_roles(source_definition, state, feature_values)
    return result


def _apply_spellcasting_projection(definition, effective_values, *, include_avatar):
    projected = effective_values["definition"]
    authority = effective_values["source_authority"]
    warnings = effective_values["projection_warnings"]
    entries = authority.active_item_effect_entries(projected) if authority is not None else []
    transient = dict(effective_values["transient_effects"].get("spellcasting_adjustments") or {}) if include_avatar else {}
    projected.spellcasting, item_warnings = project_spellcasting_item_effects(
        dict(projected.spellcasting or {}), entries, transient_adjustments=transient,
    )
    warnings.extend(item_warnings)
    if authority is not None:
        projected.spellcasting, property_warnings = authority.project_spell_properties(definition, projected.spellcasting)
        warnings.extend(property_warnings)


def _attack_visibility_with_arcane_armor(definition, item_catalog, inventory, equipment, armor):
    visibility = project_attack_visibility(
        definition, inventory_lookup=inventory, equipment_catalog_lookup=equipment,
        arcane_armor_state=armor, item_catalog=item_catalog,
    )
    visibility.extend(armor.get("attacks", []))
    return visibility


def _mark_unavailable_attack_numbers(definition, authority, visibility, warnings):
    if authority is None:
        return
    suppressed = False
    for projected_attack in visibility:
        attack = projected_attack.get("attack") if isinstance(projected_attack, dict) else None
        if isinstance(attack, dict) and not authority.attack_inputs_effective(attack, definition):
            suppressed = True
            attack["authority_status"] = "NEEDS REPAIR"
            attack["mechanics_suppressed"] = True
            for key in ("attack_bonus", "attack_roll_bonus", "to_hit_bonus",
                        "damage_bonus", "save_dc", "damage_formula", "damage"):
                if key in attack:
                    attack[key] = None
    if suppressed:
        warnings.append({
            "code": "numeric_authority_unknown",
            "message": "Some character totals need manager verification; raw values remain for table reference.",
        })


def _finish_character_mechanics_projection(
    *, campaign, definition, state, systems_service, selected_components,
    selected_derivation_components, include_assignment_observations, effective_values,
):
    projected_definition = effective_values["definition"]
    projected_state = effective_values["state"]
    projection_warnings = effective_values["projection_warnings"]
    preparation_basis = effective_values.get("_avatar_preparation_basis")
    if preparation_basis is not None:
        # Worker variants run this finishing stage once each. Preserve its
        # input warnings before appending scoped item/property/numeric warnings.
        preparation_basis["pre_finish_projection_warnings"] = deepcopy(projection_warnings)
    source_authority = effective_values["source_authority"]
    from .character_infusion_recipes import view as recipe_view
    artificer_recipes = recipe_view(effective_values["source_authority_definition"], state,
                                   source_authority, systems_service)
    feature_value_presentations = {}
    parent_facet_presentations, background_feature_projections = {}, []
    if "sheet_entries" in selected_derivation_components and source_authority is not None:
        from .character_feature_values import build_feature_value_presentations
        feature_value_presentations = build_feature_value_presentations(
            effective_values["source_authority_definition"], state, source_authority, systems_service)
        from .character_parent_facets import presentation as parent_facet_presentation
        parent_facet_presentations, background_feature_projections = parent_facet_presentation(
            effective_values["source_authority_definition"], systems_service, source_authority)
        from .character_feature_history import presentation as history_presentation
        parent_facet_presentations.update(history_presentation(
            effective_values["source_authority_definition"], state, source_authority, systems_service))
    from .character_feature_capacities import resource_roles
    capacity_resource_roles = resource_roles(
        effective_values["source_authority_definition"], state, feature_value_presentations)
    artificer_assignments = {}
    if (include_assignment_observations and source_authority is not None
            and any(row.get("capacity_only") and row.get("available")
                    for row in feature_value_presentations.values())):
        from .character_artificer_assignments import presentation as assignment_presentation
        artificer_assignments = assignment_presentation(
            effective_values["source_authority_definition"], state, source_authority, systems_service,
            capacities=feature_value_presentations, recipe_view=artificer_recipes)
    if (
        not is_xianxia_system(projected_definition.system)
        and selected_derivation_components & {"spellcasting", "spellcasting_math"}
    ):
        _apply_spellcasting_projection(definition, effective_values, include_avatar="divine_avatar" in selected_components)
    spell_metric_presentations = {}
    if source_authority is not None and selected_derivation_components & {"spellcasting", "spellcasting_math"}:
        from .character_spell_metrics import build_spell_metric_presentations
        spell_metric_presentations = build_spell_metric_presentations(
            spellcasting=projected_definition.spellcasting, authority=source_authority,
            raw_definition=definition, systems_service=systems_service)
    divine_avatar_projection_errors = [
        (
            "Divine Avatar mechanics could not be safely projected: "
            f"{str(warning.get('message') or warning.get('code') or 'unknown projection error').strip()}"
        )
        for warning in projection_warnings
        if str(warning.get("code") or "").strip()
        in {"read_time_projection_failed", "transient_mechanics_projection_failed"}
    ]
    divine_avatar_forms_state = (
        present_divine_avatar_forms_state(
            projected_definition,
            projected_state,
            external_errors=divine_avatar_projection_errors,
        )
        if "divine_avatar" in selected_components
        else {}
    )
    needs_inventory_lookup = bool(
        selected_components
        & {"arcane_armor", "attacks", "equipment", "inventory", "item_actions"}
    )
    needs_equipment_lookup = bool(
        selected_components
        & {"arcane_armor", "attacks", "equipment", "item_actions"}
    )
    inventory_lookup = build_inventory_lookup(projected_state) if needs_inventory_lookup else {}
    equipment_catalog_lookup = (
        build_equipment_catalog_lookup(projected_definition)
        if needs_equipment_lookup
        else {}
    )
    arcane_armor_state = (
        present_arcane_armor_state(
            definition,
            state,
            inventory_lookup=inventory_lookup,
            equipment_catalog_lookup=equipment_catalog_lookup,
            source_authority=source_authority, systems_service=systems_service,
            item_catalog=effective_values.get("item_catalog"),
        )
        if "arcane_armor" in selected_components
        else {}
    )
    is_xianxia_character = is_xianxia_system(projected_definition.system)
    xianxia_projection = (
        build_xianxia_mechanics_projection(projected_definition.xianxia)
        if is_xianxia_character and "xianxia" in selected_components
        else {}
    )
    attack_visibility = (
        _attack_visibility_with_arcane_armor(
            projected_definition, effective_values.get("item_catalog"),
            inventory_lookup, equipment_catalog_lookup, arcane_armor_state,
        )
        if "attacks" in selected_components
        else []
    )
    parent_facet_presentations.update(arcane_armor_state.get("summary_presentations", {}))
    visible_attacks = (
        project_visible_attacks(
            attack_visibility,
            campaign_slug=campaign.slug,
        )
        if "attacks" in selected_components
        else []
    )
    attack_reminders = (
        project_attack_reminders(
            dict(getattr(projected_definition, "stats", {}) or {}),
            visible_attacks,
        )
        if "attack_reminders" in selected_components
        else []
    )
    defensive_rules = []
    if "defensive_rules" in selected_components:
        from .character_item_capabilities import compose_defensive_rules
        raw_rules = dict(getattr(projected_definition, "stats", {}) or {}).get("defensive_state") or {}
        defensive_rules = project_defensive_rules({"defensive_state": {"rules": compose_defensive_rules(
            source_authority, definition, list(raw_rules.get("rules") or []),
            current_definition=projected_definition, item_catalog=effective_values["item_catalog"])}})
    from .character_spell_slots import (spell_slot_contributions, spell_slot_totals,
        spell_slot_options_from_contributions)
    slot_contributions = spell_slot_contributions(projected_definition.spellcasting, projected_state, source_authority)
    slot_options = spell_slot_options_from_contributions(slot_contributions)
    item_use_actions = (
        project_item_use_actions(
            campaign,
            projected_definition,
            projected_state,
            inventory_lookup=inventory_lookup,
            equipment_catalog_lookup=equipment_catalog_lookup,
            systems_service=systems_service,
            slot_options=slot_options,
        )
        if "item_actions" in selected_components
        else []
    )

    _mark_unavailable_attack_numbers(definition, source_authority, attack_visibility, projection_warnings)
    if source_authority is not None and not source_authority.field_status("stats.armor_class").is_effective:
        defensive_rules = []

    return {
        "definition": projected_definition,
        "state": projected_state,
        "is_xianxia_character": is_xianxia_character,
        "_avatar_preparation_basis": effective_values.get("_avatar_preparation_basis"),
        "_avatar_item_catalog": effective_values.get("item_catalog") if effective_values.get("_avatar_preparation_basis") else None,
        "inventory_lookup": inventory_lookup,
        "equipment_catalog_lookup": equipment_catalog_lookup,
        "arcane_armor_state": arcane_armor_state,
        "divine_avatar_forms_state": divine_avatar_forms_state,
        "attack_visibility": attack_visibility,
        "visible_attacks": visible_attacks,
        "attack_reminders": attack_reminders,
        "defensive_rules": defensive_rules,
        "item_use_actions": item_use_actions,
        "slot_contributions": slot_contributions,
        "slot_totals": spell_slot_totals(slot_contributions),
        "projection_warnings": projection_warnings,
        "source_authority": source_authority,
        "spell_metric_presentations": spell_metric_presentations,
        "feature_value_presentations": feature_value_presentations,
        "artificer_recipe_view": artificer_recipes,
        "artificer_assignment_view": artificer_assignments,
        "capacity_resource_roles": capacity_resource_roles,
        "parent_facet_presentations": parent_facet_presentations,
        "background_feature_projections": background_feature_projections,
        "source_authority_identity": source_authority.identity if source_authority is not None else "",
        "xianxia": xianxia_projection,
    }


def _avatar_refusal(stage, **details):
    from .character_read_diagnostics import emit_character_preparation_diagnostic

    emit_character_preparation_diagnostic("avatar_variant_refusal", stage=stage, **details)
    return None


def prepare_avatar_numeric_projections(*, campaign, record, projection, systems_service,
        campaign_page_records, components, derivation_components,
        include_assignment_observations=True, allow_scoped_aggregate_downgrade=False):
    """Calculate detached display variants from one actual qualified baseline."""
    from flask import has_request_context
    from .divine_avatar_forms import (qualified_divine_avatar_capability,
        divine_avatar_activation_kind, _mourning_transient_effects)
    if has_request_context():
        raise ValueError("Avatar numeric variants require worker preparation")
    basis = projection.get("_avatar_preparation_basis")
    state = record.state_record.state
    if type(basis) is not dict or divine_avatar_activation_kind(state) not in {"inactive", "active"}:
        return _avatar_refusal("basis_or_activation", components=sorted(components))
    capability = qualified_divine_avatar_capability(basis["definition"], basis["authority"])
    authority = basis["durable_authority"]
    maximum = authority.field_status("stats.max_hp")
    if not capability or not maximum.is_effective or type(maximum.effective) is not int or maximum.effective <= 0:
        return _avatar_refusal("capability_or_max_hp", components=sorted(components))
    outputs = {}
    for kind, effects in (("inactive", {}), ("active", _mourning_transient_effects())):
        direct_effects = effects if "divine_avatar" in components else {}
        candidate = deepcopy(basis["normalized_definition"])
        if direct_effects:
            # Retained item observations require the actual canonical custody
            # frame, not the already suppressed durable display projection.
            candidate = project_definition_with_transient_effects(
                deepcopy(basis["definition"]), direct_effects, derivation_components=derivation_components,
                item_catalog=projection.get("_avatar_item_catalog"), spell_catalog=basis["spell_catalog"],
                systems_service=systems_service, campaign_page_records=campaign_page_records,
                source_authority=authority)
        candidate.spellcasting = authority.annotate_spellcasting(
            dict(candidate.spellcasting or {}), definition=record.definition)
        display = basis["authority"].avatar_scoped_display_numbers(
            candidate, input_definition=basis["definition"], input_state=state,
            baseline_authority=authority, kind=kind,
            allow_scoped_aggregate_downgrade=allow_scoped_aggregate_downgrade,
            item_catalog=projection.get("_avatar_item_catalog"), systems_service=systems_service,
            campaign_page_records=campaign_page_records)
        if display is None:
            return _avatar_refusal("scoped_display", kind=kind, components=sorted(components))
        candidate, numeric_values, numeric_statuses = display
        if kind == "active" and candidate.stats.get("ability_scores", {}).get("wis", {}).get("score") != 26:
            return _avatar_refusal("active_wisdom", kind=kind, components=sorted(components))
        values = {
            "definition": candidate, "state": deepcopy(projection["state"]),
            "projection_warnings": deepcopy(basis["pre_finish_projection_warnings"]),
            "source_authority": authority, "source_authority_definition": basis["definition"],
            "item_catalog": projection.get("_avatar_item_catalog"),
            "campaign_page_records": campaign_page_records, "transient_effects": direct_effects,
        }
        result = _finish_character_mechanics_projection(
            campaign=campaign, definition=record.definition, state=state,
            systems_service=systems_service, selected_components=frozenset(components),
            selected_derivation_components=frozenset(derivation_components),
            include_assignment_observations=include_assignment_observations, effective_values=values)
        result["display_numeric_values"] = numeric_values
        result["display_numeric_statuses"] = numeric_statuses
        result["display_spell_choice_ledger"] = authority.avatar_spell_allowance_display(
            basis["definition"], state, candidate, systems_service=systems_service)
        outputs[kind] = result
    return {"schema_version": 1, **capability, "max_hp": maximum.effective,
            "projections": outputs}


def validate_divine_avatar_proposed_state_projection(
    *,
    campaign: Campaign,
    definition: Any,
    state: dict[str, Any],
    state_revision: int,
    systems_service: Any | None = None,
    campaign_page_records: list[Any] | None = None,
) -> None:
    """Fail before persistence when an Avatar state cannot deliver its projected rules."""
    projection = build_character_mechanics_projection(
        campaign=campaign,
        definition=definition,
        state=state,
        state_revision=state_revision,
        systems_service=systems_service,
        campaign_page_records=campaign_page_records,
    )
    avatar_state = dict(projection.get("divine_avatar_forms_state") or {})
    state_errors = list(avatar_state.get("state_errors") or [])
    if state_errors:
        first_error = state_errors[0]
        if isinstance(first_error, dict):
            first_error = first_error.get("message") or first_error.get("code")
        raise ValueError(
            str(first_error or "Divine Avatar mechanics could not be safely projected.")
        )

    if not avatar_state.get("has_active_form"):
        return
    projected_definition = projection["definition"]
    ability_scores = dict(
        (getattr(projected_definition, "stats", {}) or {}).get("ability_scores") or {}
    )
    wisdom_payload = ability_scores.get("wis")
    wisdom_score = (
        wisdom_payload.get("score") if isinstance(wisdom_payload, dict) else wisdom_payload
    )
    if wisdom_score != 26:
        raise ValueError(
            "Avatar of Mourning activation was not saved because Wisdom 26 could not be safely projected."
        )


def build_inventory_lookup(state: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        build_character_inventory_item_ref(item): dict(item or {})
        for item in list((state or {}).get("inventory") or [])
        if build_character_inventory_item_ref(item)
    }


def build_equipment_catalog_lookup(definition: Any) -> dict[str, dict[str, Any]]:
    return {
        str(item.get("id") or ""): dict(item or {})
        for item in list(getattr(definition, "equipment_catalog", []) or [])
        if str(item.get("id") or "").strip()
    }


def build_character_inventory_item_ref(item: Any) -> str:
    payload = dict(item or {}) if isinstance(item, dict) else {}
    return str(payload.get("catalog_ref") or payload.get("id") or "").strip()


def project_spell_action_state(
    *,
    spell: dict[str, Any],
    row_payload: dict[str, Any],
    spell_level: int | None,
    mark: str,
    always_prepared: bool | None = None,
) -> dict[str, Any]:
    native_projection = spell.get("native_grant_projection") is True
    normalized_mark = normalize_lookup(mark)
    row_mode = str(row_payload.get("spell_mode") or "").strip()
    row_kind = str(row_payload.get("row_kind") or "class").strip() or "class"
    resolved_always_prepared = (
        spell.get("is_always_prepared") is True
        if native_projection else bool(always_prepared)
        if always_prepared is not None
        else _spell_payload_is_always_prepared(dict(spell or {}))
    )
    is_cantrip = spell_level == 0 or "cantrip" in normalized_mark
    prepared_marked = bool(normalized_mark in {"p", "po"} or "prepared" in normalized_mark)
    is_prepared = bool(
        not is_cantrip
        and (
            resolved_always_prepared
            or prepared_marked
        )
    )
    in_spellbook = bool(not is_cantrip and "spellbook" in normalized_mark)
    native_wizard = bool(native_projection and row_kind == "class" and row_mode == "wizard")
    if native_wizard:
        # These fields come from the current qualified choice ledger. Raw marks
        # remain historical observations and are never rewritten for display.
        in_spellbook = bool(not is_cantrip and spell.get("grant_ordinary_spellbook") is True)
        is_prepared = bool(not is_cantrip and (resolved_always_prepared
            or in_spellbook and spell.get("grant_ordinary_prepared") is True))
    is_fixed = (spell.get("grant_fixed") is True if native_projection
                else bool(resolved_always_prepared or spell.get("is_bonus_known")))
    qualified = not native_projection or str(spell.get("authority_status") or "").upper() == "VERIFIED"
    removable_class_choice = bool(
        native_projection
        and spell.get("grant_class_choice_can_remove") is True
        and spell.get("grant_class_choice_state") == "active"
        and spell.get("grant_class_choice_counted") is True
    )
    can_toggle_prepared = bool(
        row_kind == "class"
        and row_mode in {"prepared", "wizard"}
        and not is_cantrip
        and (row_mode != "wizard" or in_spellbook)
        and not resolved_always_prepared
        and qualified
        and (not native_wizard or type(spell.get("grant_ordinary_prepared")) is bool)
    )
    can_remove = bool(
        not is_cantrip
        and (row_kind == "class" or row_mode == "ritual_book")
        and (not is_fixed or removable_class_choice)
        and row_mode != "prepared"
        and qualified
    )
    can_show_in_current_view = bool(
        is_cantrip
        or is_prepared
        or is_fixed
        or row_kind != "class"
        or row_mode in {"known", "ritual_book"}
        or row_mode not in {"prepared", "wizard"}
    )
    return {
        "spell_key": _spell_payload_map_key(dict(spell or {})),
        "is_cantrip": is_cantrip,
        "is_fixed": is_fixed,
        "is_prepared": is_prepared,
        "can_toggle_prepared": can_toggle_prepared,
        "can_show_in_current_view": can_show_in_current_view,
        "can_remove": can_remove,
        "can_remove_class_choice": bool(can_remove and removable_class_choice),
    }


def _project_rule_effects(payload: dict[str, Any]) -> list[dict[str, str]]:
    effects = []
    for effect in list(payload.get("effects") or []):
        effect_payload = dict(effect or {})
        summary = str(effect_payload.get("summary") or "").strip()
        if not summary:
            continue
        effects.append(
            {
                "kind": str(effect_payload.get("kind") or "").strip(),
                "label": str(effect_payload.get("label") or "Rule").strip() or "Rule",
                "summary": summary,
            }
        )
    return effects


def _attack_matches_reminder_scope(attack: dict[str, Any], scope: dict[str, Any]) -> bool:
    categories = {
        normalize_lookup(value)
        for value in list(scope.get("categories") or [])
        if str(value or "").strip()
    }
    damage_types = {
        normalize_lookup(value)
        for value in list(scope.get("damage_types") or [])
        if str(value or "").strip()
    }
    if categories and normalize_lookup(attack.get("category")) not in categories:
        return False
    if damage_types and normalize_lookup(attack.get("damage_type")) not in damage_types:
        return False
    return True


def _metadata_requires_attunement_for_projection(metadata: dict[str, Any]) -> bool:
    raw_value = metadata.get("attunement")
    if raw_value in (None, "", [], {}):
        return False
    if isinstance(raw_value, bool):
        return raw_value
    return "attun" in str(raw_value or "").lower()


def _filter_item_action_slot_options(
    spell_slot_options: list[dict[str, Any]],
    slot_cost: dict[str, Any],
) -> list[dict[str, Any]]:
    allowed_levels: set[int] = set()
    for value in list(slot_cost.get("allowed_levels") or []):
        try:
            level = int(value)
        except (TypeError, ValueError):
            continue
        if level > 0:
            allowed_levels.add(level)
    requested_lane = normalize_spell_slot_lane_id(slot_cost.get("slot_lane_id") or slot_cost.get("lane_id"))
    lane_kind = normalize_lookup(slot_cost.get("lane"))
    filtered_options: list[dict[str, Any]] = []
    for option in list(spell_slot_options or []):
        level = int(dict(option or {}).get("level") or 0)
        lane_id = normalize_spell_slot_lane_id(dict(option or {}).get("slot_lane_id"))
        if allowed_levels and level not in allowed_levels:
            continue
        if requested_lane and lane_id != requested_lane:
            continue
        if lane_kind and lane_kind not in {"spellcasting", "spell slots", "spell_slots"}:
            if normalize_lookup(lane_id) != lane_kind:
                continue
        filtered_options.append(dict(option or {}))
    return filtered_options


def _character_spell_save_dc(spellcasting: dict[str, Any]) -> int | None:
    rows = list(spellcasting.get("class_rows") or [])
    if len(rows) > 1:
        return None
    raw = (dict(rows[0] or {}).get("spell_save_dc") if rows
           else spellcasting.get("spell_save_dc"))
    if raw is None or isinstance(raw, bool):
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def _support_state_label(value: Any) -> str:
    normalized = normalize_lookup(value)
    if normalized in {"modeled", "supported", "approved"}:
        return "Modeled"
    if normalized in {"needs implementation", "needs_implementation"}:
        return "Needs implementation"
    if normalized in {"manual review", "manual_review"}:
        return "Manual review"
    if normalized in {"reference only", "reference_only"}:
        return "Reference only"
    if normalized:
        return str(value or "").strip().replace("_", " ").title()
    return ""


def project_attack_visibility(
    definition: Any,
    *,
    inventory_lookup: dict[str, dict[str, Any]],
    equipment_catalog_lookup: dict[str, dict[str, Any]],
    arcane_armor_state: dict[str, Any],
    item_catalog: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    projected_attacks: list[dict[str, Any]] = []
    for attack in list(getattr(definition, "attacks", []) or []):
        attack_payload = dict(attack or {})
        attack_name = str(attack_payload.get("name") or "Attack")
        linked_item_refs = resolve_attack_linked_item_refs(
            attack_payload,
            inventory_lookup=inventory_lookup,
            equipment_catalog_lookup=equipment_catalog_lookup,
        )
        attack_is_equipped = resolve_attack_equipped_state(
            attack_payload,
            linked_item_refs,
            inventory_lookup=inventory_lookup,
            equipment_catalog_lookup=equipment_catalog_lookup,
            item_catalog=item_catalog,
        )
        hidden_reason = ""
        explicit_item_refs = normalize_attack_equipment_refs(attack_payload)
        if explicit_item_refs and not any(
            item_ref in inventory_lookup and item_ref in equipment_catalog_lookup
            for item_ref in explicit_item_refs
        ):
            hidden_reason = "linked_item_missing"
        elif (
            bool(arcane_armor_state.get("available"))
            and is_guardian_thunder_gauntlets_name(attack_name)
            and not bool(arcane_armor_state.get("thunder_gauntlets_available"))
        ):
            hidden_reason = "arcane_armor_unavailable"
        elif attack_is_equipped is False:
            hidden_reason = "linked_item_not_equipped"

        projected_attacks.append(
            {
                "attack": attack_payload,
                "name": attack_name,
                "linked_item_refs": linked_item_refs,
                "is_equipped": attack_is_equipped,
                "hidden": bool(hidden_reason),
                "hidden_reason": hidden_reason,
            }
        )
    return projected_attacks


def project_visible_attacks(
    attack_visibility: list[dict[str, Any]],
    *,
    campaign_slug: str = "",
) -> list[dict[str, Any]]:
    visible_attacks: list[dict[str, Any]] = []
    for projected_attack in list(attack_visibility or []):
        if bool(dict(projected_attack or {}).get("hidden")):
            continue
        attack = dict(dict(projected_attack or {}).get("attack") or {})
        if not attack:
            continue
        visible_attacks.append(
            {
                "name": str(attack.get("name") or "Attack").strip() or "Attack",
                "category": str(attack.get("category") or "").strip(),
                "damage_type": str(attack.get("damage_type") or "").strip(),
                "systems_ref": dict(attack.get("systems_ref") or {}),
                "page_ref": attack.get("page_ref"),
                "href": build_character_entry_href(
                    campaign_slug,
                    systems_ref=attack.get("systems_ref"),
                    page_ref=attack.get("page_ref"),
                ),
            }
        )
    return visible_attacks


def project_attack_reminders(stats: dict[str, Any], attacks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    reminder_state = dict(stats.get("attack_reminder_state") or {})
    reminders = []
    for rule in list(reminder_state.get("rules") or []):
        rule_payload = dict(rule or {})
        effects = _project_rule_effects(rule_payload)
        if not effects:
            continue
        scope = dict(rule_payload.get("attack_scope") or {})
        scope_label = str(scope.get("label") or "").strip()
        eligible_attacks = dedupe_values(
            attack.get("name")
            for attack in attacks
            if _attack_matches_reminder_scope(attack, scope)
        )
        availability_note = ""
        if scope_label and not eligible_attacks:
            availability_note = f"No visible attacks on this sheet currently match {scope_label.lower()}."
        reminders.append(
            {
                "title": str(rule_payload.get("title") or "Combat reminder").strip() or "Combat reminder",
                "status_label": "Linked attacks" if eligible_attacks else "Reminder only",
                "condition": str(rule_payload.get("condition") or "").strip(),
                "scope_label": scope_label,
                "eligible_attacks": eligible_attacks,
                "availability_note": availability_note,
                "effects": effects,
            }
        )
    return reminders


def project_defensive_rules(stats: dict[str, Any]) -> list[dict[str, Any]]:
    defensive_state = dict(stats.get("defensive_state") or {})
    defensive_rules = []
    for rule in list(defensive_state.get("rules") or []):
        rule_payload = dict(rule or {})
        effects = _project_rule_effects(rule_payload)
        if not effects:
            continue
        is_active = bool(rule_payload.get("active"))
        defensive_rules.append(
            {
                "title": str(rule_payload.get("title") or "Defensive rule").strip() or "Defensive rule",
                "is_active": is_active,
                "status_label": "Active" if is_active else "Inactive",
                "condition": str(rule_payload.get("condition") or "").strip(),
                "inactive_reason": str(rule_payload.get("inactive_reason") or "").strip(),
                "effects": effects,
            }
        )
    return defensive_rules


def project_item_use_actions(
    campaign: Campaign,
    definition: Any,
    state: dict[str, Any],
    *,
    inventory_lookup: dict[str, dict[str, Any]],
    equipment_catalog_lookup: dict[str, dict[str, Any]],
    systems_service: Any | None = None,
    slot_options: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    spell_slot_options = slot_options if slot_options is not None else project_spell_slot_options(
        dict(getattr(definition, "spellcasting", {}) or {}),
        state,
    )
    character_spell_save_dc = _character_spell_save_dc(
        dict(getattr(definition, "spellcasting", {}) or {})
    )
    from .character_equipment_activation import analyze_activation, effective_inventory_rows
    eligible_items = (None if is_xianxia_system(getattr(definition, "system", "")) else
                      {row["id"] for row in analyze_activation(definition, state)["rows"]
                       if row["source"] == "sqlite" and row["status"] == "exact"})
    effective_inventory = {
        str(row.get("catalog_ref") or row.get("id") or "").strip(): row
        for row in effective_inventory_rows(definition, state) if isinstance(row, dict)
    }
    actions: list[dict[str, Any]] = []
    for item_ref, inventory_item in inventory_lookup.items():
        inventory_item = effective_inventory.get(item_ref, {
            **inventory_item, "is_equipped": False, "is_attuned": False, "weapon_wield_mode": ""})
        equipment_item = dict(equipment_catalog_lookup.get(item_ref) or {})
        if not equipment_item:
            continue
        quantity = int(inventory_item["quantity"] if "quantity" in inventory_item else equipment_item.get("default_quantity") or 0)
        if quantity <= 0:
            continue
        item_metadata = resolve_projected_item_metadata(
            campaign,
            equipment_item,
            systems_service=systems_service,
        )
        for raw_action in list(item_metadata.get("item_use_actions") or []):
            action_payload = dict(raw_action or {})
            projected_action = project_item_use_action(
                action_payload,
                item_ref=item_ref,
                item_name=str(inventory_item.get("name") or equipment_item.get("name") or "Item").strip() or "Item",
                inventory_item=inventory_item,
                equipment_item=equipment_item,
                requires_attunement=_metadata_requires_attunement_for_projection(item_metadata),
                spell_slot_options=spell_slot_options,
                character_spell_save_dc=character_spell_save_dc,
                activation_current=eligible_items is None or item_ref in eligible_items,
            )
            if projected_action is not None:
                actions.append(projected_action)
    return actions


def project_item_use_action(
    action_payload: dict[str, Any],
    *,
    item_ref: str,
    item_name: str,
    inventory_item: dict[str, Any],
    equipment_item: dict[str, Any],
    requires_attunement: bool,
    spell_slot_options: list[dict[str, Any]],
    character_spell_save_dc: int | None,
    activation_current: bool = True,
) -> dict[str, Any] | None:
    action_id = str(action_payload.get("id") or "").strip()
    if not action_id:
        return None
    kind = str(action_payload.get("kind") or "").strip()
    if kind != "spell_slot_item_attack":
        return None
    requires_equipped = bool(action_payload.get("requires_equipped", True))
    requires_attunement = bool(action_payload.get("requires_attunement", requires_attunement))
    is_equipped = bool(inventory_item.get("is_equipped", False))
    is_attuned = bool(inventory_item.get("is_attuned", False))
    filtered_slot_options = _filter_item_action_slot_options(
        spell_slot_options,
        dict(action_payload.get("slot_cost") or {}),
    )
    choices = project_item_action_choices(
        action_payload,
        character_spell_save_dc=character_spell_save_dc,
    )
    action = {
        "id": action_id,
        "kind": kind,
        "label": str(action_payload.get("label") or "Use item").strip() or "Use item",
        "item_ref": item_ref,
        "item_name": item_name,
        "requires_equipped": requires_equipped,
        "is_equipped": is_equipped,
        "requires_attunement": requires_attunement,
        "is_attuned": is_attuned,
        "choices": choices,
        "slot_cost": dict(action_payload.get("slot_cost") or {}),
        "slot_options": filtered_slot_options,
    }
    action["disabled_reason"] = _item_action_disabled_reason(action, activation_current)
    action["enabled"] = not action["disabled_reason"]
    return action


_ITEM_ACTION_REPAIR = "Equipment activation needs manager repair before using this action."


def _item_action_disabled_reason(action, activation_current):
    if not activation_current:
        return _ITEM_ACTION_REPAIR
    if action["requires_equipped"] and not action["is_equipped"]:
        return "Equip this item before using this action."
    if action["requires_attunement"] and not action["is_attuned"]:
        return "Attune this item before using this action."
    if not any(int(option.get("available") or 0) > 0 for option in action["slot_options"]):
        return "No matching spell slots are available."
    if not any(bool(choice.get("is_supported")) for choice in action["choices"]):
        return "No modeled choices are available for this action."
    return ""


def project_item_action_slot_usage(action, spell_slot_options):
    """Apply the item action's existing display rules to current slot choices."""
    current = {**action, "slot_options": _filter_item_action_slot_options(
        spell_slot_options, action["slot_cost"])}
    active = action["disabled_reason"] != _ITEM_ACTION_REPAIR
    current["disabled_reason"] = _item_action_disabled_reason(current, active)
    current["enabled"] = not current["disabled_reason"]
    return current


def stock_item_action_slot_usage():
    return all(_function_recipe_matches(recipe, globals().get(name))
               for name, recipe in _ITEM_ACTION_SLOT_RECIPES)


def project_item_action_choices(
    action_payload: dict[str, Any],
    *,
    character_spell_save_dc: int | None,
) -> list[dict[str, Any]]:
    choices: list[dict[str, Any]] = []
    for raw_choice in list(action_payload.get("choices") or []):
        choice = dict(raw_choice or {})
        choice_id = str(choice.get("id") or "").strip()
        label = str(choice.get("label") or choice_id).strip()
        if not choice_id or not label:
            continue
        support_state = str(choice.get("support_state") or choice.get("status") or "modeled").strip()
        is_supported = normalize_lookup(support_state) in {"modeled", "supported", "approved"}
        save_payload = dict(choice.get("save") or {})
        if str(save_payload.get("dc_source") or "").strip() == "character_spell_save_dc":
            save_payload["dc"] = character_spell_save_dc
            if character_spell_save_dc is not None:
                save_payload["label"] = f"{str(save_payload.get('ability') or '').upper()} save DC {character_spell_save_dc}".strip()
            else:
                save_payload["label"] = f"{str(save_payload.get('ability') or '').upper()} save; current DC needs verification".strip()
        choices.append(
            {
                "id": choice_id,
                "label": label,
                "support_state": support_state,
                "support_label": _support_state_label(support_state),
                "is_supported": is_supported,
                "damage_scaling": dict(choice.get("damage_scaling") or {}),
                "save": save_payload,
                "area": dict(choice.get("area") or {}),
                "target_effect": dict(choice.get("target_effect") or {}),
                "condition": dict(choice.get("condition") or {}),
                "summary": str(choice.get("summary") or "").strip(),
            }
        )
    return choices


def project_spell_slot_options(spellcasting: dict[str, Any], state: dict[str, Any], *, source_authority=None) -> list[dict[str, Any]]:
    from .character_spell_slots import spell_slot_contributions, spell_slot_options_from_contributions
    return spell_slot_options_from_contributions(spell_slot_contributions(spellcasting, state, source_authority))

def resolve_projected_item_metadata(
    campaign: Campaign,
    equipment_item: dict[str, Any],
    *,
    systems_service: Any | None = None,
) -> dict[str, Any]:
    systems_ref = dict(equipment_item.get("systems_ref") or {})
    if equipment_item.get("mechanics_suppressed"):
        return {}
    # A linked source that is no longer enabled cannot fall back to copied
    # campaign mechanics embedded in historical definition.yaml.
    if systems_ref and systems_service is None:
        return {}
    entry = None
    if systems_service is not None:
        entry_key = str(systems_ref.get("entry_key") or "").strip()
        slug = str(systems_ref.get("slug") or "").strip()
        if entry_key and hasattr(systems_service, "get_entry_for_campaign"):
            entry = systems_service.get_entry_for_campaign(campaign.slug, entry_key)
        if not entry_key and slug and hasattr(systems_service, "get_entry_by_slug_for_campaign"):
            entry = systems_service.get_entry_by_slug_for_campaign(campaign.slug, slug)
            if entry is not None and (not hasattr(systems_service, "is_entry_enabled_for_campaign")
                                      or not systems_service.is_entry_enabled_for_campaign(campaign.slug, entry)):
                entry = None
        if not systems_ref and entry is None and hasattr(systems_service, "get_campaign_item_entry_by_page_ref"):
            page_ref = normalize_page_ref_slug(equipment_item.get("page_ref"))
            if page_ref:
                entry = systems_service.get_campaign_item_entry_by_page_ref(campaign.slug, page_ref)
                if entry is not None and (not hasattr(systems_service, "is_entry_enabled_for_campaign")
                                          or not systems_service.is_entry_enabled_for_campaign(campaign.slug, entry)):
                    entry = None
    if entry is not None and systems_ref:
        if ((entry_key and str(getattr(entry, "entry_key", "") or "").strip() != entry_key)
                or (slug and str(getattr(entry, "slug", "") or "").strip() != slug)):
            entry = None
    if systems_ref and entry is None:
        return {}
    if entry is not None:
        metadata = dict(getattr(entry, "metadata", {}) or {})
        if metadata:
            return campaign_item_character_metadata(metadata)
    if is_campaign_item_mechanics_metadata(equipment_item):
        return campaign_item_character_metadata(equipment_item)
    return {}


def find_item_use_action(
    item_use_actions: list[dict[str, Any]],
    action_id: Any,
) -> dict[str, Any] | None:
    normalized_action_id = str(action_id or "").strip()
    if not normalized_action_id:
        return None
    for action in list(item_use_actions or []):
        action_payload = dict(action or {})
        if str(action_payload.get("id") or "").strip() == normalized_action_id:
            return action_payload
    return None


def parse_item_action_slot_selection(value: Any) -> tuple[str, int]:
    from .character_spell_slots import parse_spell_slot_selection

    raw_value = str(value or "").strip()
    if not raw_value:
        return "", 0
    if "|" not in raw_value:
        raw_value = "|" + raw_value
    return parse_spell_slot_selection(raw_value)


def resolve_attack_linked_item_refs(
    attack: dict[str, Any],
    *,
    inventory_lookup: dict[str, dict[str, Any]],
    equipment_catalog_lookup: dict[str, dict[str, Any]],
) -> list[str]:
    explicit_refs = normalize_attack_equipment_refs(attack)
    if explicit_refs:
        return explicit_refs
    linked_refs: list[str] = []
    attack_systems_slug = str(dict(attack.get("systems_ref") or {}).get("slug") or "").strip()
    attack_page_slug = normalize_page_ref_slug(attack.get("page_ref"))
    attack_name_candidates = build_attack_name_candidates(attack)
    for item_ref, equipment_item in equipment_catalog_lookup.items():
        if not item_ref:
            continue
        inventory_item = dict(inventory_lookup.get(item_ref) or {})
        item_systems_slug = str(dict(equipment_item.get("systems_ref") or {}).get("slug") or "").strip()
        item_page_slug = normalize_page_ref_slug(equipment_item.get("page_ref"))
        if attack_systems_slug and attack_systems_slug == item_systems_slug:
            linked_refs.append(item_ref)
            continue
        if attack_page_slug and attack_page_slug == item_page_slug:
            linked_refs.append(item_ref)
            continue
        item_name_candidates = build_equipment_name_candidates(equipment_item, inventory_item)
        if attack_name_candidates and item_name_candidates and attack_name_candidates.intersection(item_name_candidates):
            linked_refs.append(item_ref)
    return dedupe_values(linked_refs)


def _attack_matches_weapon_wield_mode(
    attack: dict[str, Any],
    *,
    equipment_item: dict[str, Any],
    inventory_item: dict[str, Any],
    item_catalog: dict[str, Any] | None = None,
) -> bool:
    # An explicit SQLite false remains authoritative even for a stale wield mode.
    if inventory_item.get("is_equipped") is False:
        return False
    support_item = {
        **dict(equipment_item or {}),
        **dict(inventory_item or {}),
    }
    support = describe_equipment_state_support(support_item, item_catalog=item_catalog)
    if not resolve_item_equipped_state(support_item, support=support):
        return False
    if not bool(support.get("supports_weapon_wield_mode")):
        return True

    mode_components = set(_attack_mode_components(_infer_attack_mode_key_from_payload(attack)))
    explicit_mode = explicit_weapon_wield_mode(support_item, support=support)
    if ATTACK_MODE_WEAPON_OFF_HAND in mode_components:
        return explicit_mode == WEAPON_WIELD_MODE_OFF_HAND if explicit_mode else True
    if ATTACK_MODE_WEAPON_TWO_HANDED in mode_components:
        return explicit_mode == WEAPON_WIELD_MODE_TWO_HANDED if explicit_mode else True
    if explicit_mode == WEAPON_WIELD_MODE_TWO_HANDED:
        allowed_modes = {
            str(value).strip()
            for value in list(support.get("weapon_wield_modes") or [])
            if str(value).strip()
        }
        return allowed_modes == {WEAPON_WIELD_MODE_TWO_HANDED}
    return True


def resolve_attack_equipped_state(
    attack: dict[str, Any],
    linked_item_refs: list[str],
    *,
    inventory_lookup: dict[str, dict[str, Any]],
    equipment_catalog_lookup: dict[str, dict[str, Any]],
    item_catalog: dict[str, Any] | None = None,
) -> bool | None:
    if not linked_item_refs:
        return None
    saw_linked_item = False
    for item_ref in linked_item_refs:
        inventory_item = dict(inventory_lookup.get(item_ref) or {})
        equipment_item = dict(equipment_catalog_lookup.get(item_ref) or {})
        quantity = int(
            inventory_item.get("quantity")
            or equipment_item.get("default_quantity")
            or 0
        )
        if quantity <= 0:
            continue
        saw_linked_item = True
        if _attack_matches_weapon_wield_mode(
            attack,
            equipment_item=equipment_item,
            inventory_item=inventory_item,
            item_catalog=item_catalog,
        ):
            return True
    if not saw_linked_item:
        return None
    return False


def present_arcane_armor_state(
    definition: Any,
    state: dict[str, Any],
    *,
    inventory_lookup: dict[str, dict[str, Any]],
    equipment_catalog_lookup: dict[str, dict[str, Any]],
    source_authority=None, systems_service=None, item_catalog=None,
) -> dict[str, Any]:
    from .character_armor_models import projection
    return projection(definition, state, source_authority, systems_service, item_catalog)


def armorer_item_occupies_hand(item: dict[str, Any]) -> bool:
    systems_ref = dict(item.get("systems_ref") or {})
    candidate_values = [
        str(item.get("name") or "").strip(),
        str(systems_ref.get("title") or "").strip(),
        str(systems_ref.get("slug") or "").strip(),
    ]
    return any(normalize_lookup(value) in {"shield", "phb item shield"} for value in candidate_values if value)


def is_guardian_thunder_gauntlets_name(value: Any) -> bool:
    return normalize_feature_name(value) == GUARDIAN_ARMOR_THUNDER_GAUNTLETS_NAME


def is_guardian_defensive_field_name(value: Any) -> bool:
    return normalize_feature_name(value) == GUARDIAN_ARMOR_DEFENSIVE_FIELD_NAME


def build_armorer_combat_availability(
    name: Any,
    arcane_armor_state: dict[str, Any],
    *, feature_id="", systems_ref=None,
) -> dict[str, Any]:
    from .character_armor_models import GAUNTLETS, FIELD
    if dict(systems_ref or {}).get("entry_key") in {GAUNTLETS, FIELD}:
        return dict(arcane_armor_state.get("feature_availability", {}).get(feature_id)
                    or {"available": False, "reason": "The selected model and current wearing need verification."})
    if not bool(arcane_armor_state.get("available")):
        return {"available": True, "reason": ""}
    if is_guardian_thunder_gauntlets_name(name):
        if not bool(arcane_armor_state.get("enabled")):
            return {"available": False, "reason": "Arcane Armor is disabled."}
        if not bool(arcane_armor_state.get("hands_free")):
            return {"available": False, "reason": "Hands are occupied."}
    if is_guardian_defensive_field_name(name) and not bool(arcane_armor_state.get("enabled")):
        return {"available": False, "reason": "Arcane Armor is disabled."}
    return {"available": True, "reason": ""}


def normalize_attack_equipment_refs(attack: dict[str, Any]) -> list[str]:
    raw_refs = attack.get("equipment_refs")
    if raw_refs is None:
        raw_refs = attack.get("equipment_ref")
    if raw_refs is None or raw_refs == "" or raw_refs == [] or raw_refs == ():
        return []
    if isinstance(raw_refs, (list, tuple, set)):
        candidates = list(raw_refs)
    else:
        candidates = [raw_refs]
    return dedupe_values(str(candidate or "").strip() for candidate in candidates if str(candidate or "").strip())


def build_attack_name_candidates(attack: dict[str, Any]) -> set[str]:
    candidates: set[str] = set()
    for value in (
        attack.get("name"),
        dict(attack.get("systems_ref") or {}).get("title"),
        normalize_page_ref_title(attack.get("page_ref")),
    ):
        candidates.update(build_name_lookup_candidates(value))
    return candidates


def build_equipment_name_candidates(
    equipment_item: dict[str, Any],
    inventory_item: dict[str, Any],
) -> set[str]:
    candidates: set[str] = set()
    for value in (
        equipment_item.get("name"),
        inventory_item.get("name"),
        dict(equipment_item.get("systems_ref") or {}).get("title"),
        normalize_page_ref_title(equipment_item.get("page_ref")),
    ):
        candidates.update(build_name_lookup_candidates(value))
    return candidates


def build_name_lookup_candidates(value: Any) -> set[str]:
    clean_value = strip_attack_name_suffixes(value)
    if not clean_value:
        return set()
    candidates = {normalize_lookup(clean_value)}
    if "," in clean_value:
        comma_parts = [part.strip() for part in clean_value.split(",") if part.strip()]
        if len(comma_parts) >= 2:
            candidates.add(normalize_lookup(" ".join([*comma_parts[1:], comma_parts[0]])))
    return {candidate for candidate in candidates if candidate}


def strip_attack_name_suffixes(value: Any) -> str:
    clean_value = str(value or "").strip()
    if not clean_value:
        return ""
    previous_value = None
    while clean_value and previous_value != clean_value:
        previous_value = clean_value
        clean_value = ATTACK_NAME_SUFFIX_PATTERN.sub("", clean_value).strip()
    return clean_value


def normalize_page_ref_slug(page_ref: Any) -> str:
    payload = dict(page_ref or {}) if isinstance(page_ref, dict) else {}
    slug = str(payload.get("slug") or payload.get("page_slug") or "").strip()
    if slug:
        return slug
    return str(page_ref or "").strip()


def normalize_page_ref_title(page_ref: Any) -> str:
    payload = dict(page_ref or {}) if isinstance(page_ref, dict) else {}
    return str(payload.get("title") or "").strip()


def dedupe_values(values: Any) -> list[str]:
    ordered: list[str] = []
    seen: set[str] = set()
    for value in values:
        clean_value = str(value or "").strip()
        if not clean_value or clean_value in seen:
            continue
        seen.add(clean_value)
        ordered.append(clean_value)
    return ordered


def normalize_feature_name(value: Any) -> str:
    return str(value or "").strip().lower()


def build_xianxia_mechanics_projection(xianxia_definition: dict[str, Any]) -> dict[str, Any]:
    return {
        "defense": present_xianxia_defense_derivation(xianxia_definition),
        "actions": present_xianxia_action_count_derivation(xianxia_definition),
        "effort_damage": present_xianxia_effort_damage_derivation(xianxia_definition),
        "check_formula": present_xianxia_check_formula(),
        "difficulty_states": present_xianxia_difficulty_states(),
    }


def present_xianxia_rule_references(
    campaign: Campaign,
    xianxia_definition: dict[str, Any],
    state: dict[str, Any],
    *,
    get_rule,
) -> dict[str, Any]:
    return {
        "honor_interactions": present_xianxia_honor_interactions(campaign, xianxia_definition, get_rule=get_rule),
        "skill_use_guardrails": present_xianxia_skill_use_guardrails(campaign, get_rule=get_rule),
        "rule_text_references": present_xianxia_rule_text_references(campaign, get_rule=get_rule),
        "active_state_reminders": present_xianxia_active_state_reminders(campaign, state, get_rule=get_rule),
        "stance_break": present_xianxia_stance_break_reference(campaign, state, get_rule=get_rule),
    }


def present_xianxia_defense_derivation(xianxia_payload: dict[str, Any]) -> dict[str, Any]:
    payload = dict(xianxia_payload or {})
    attributes = dict(payload.get("attributes") or {})
    durability = dict(payload.get("durability") or {})
    manual_armor_bonus = _coerce_int(durability.get("manual_armor_bonus"), default=0)
    constitution = _coerce_int(attributes.get("con"), default=0)
    value = derive_xianxia_defense(
        attributes=attributes,
        manual_armor_bonus=manual_armor_bonus,
    )
    return {
        "value": value,
        "base": XIANXIA_DEFENSE_BASE,
        "manual_armor_bonus": manual_armor_bonus,
        "constitution": constitution,
        "formula": f"{XIANXIA_DEFENSE_BASE} + {manual_armor_bonus} + {constitution}",
    }


def present_xianxia_action_count_derivation(xianxia_payload: dict[str, Any]) -> dict[str, Any]:
    payload = dict(xianxia_payload or {})
    realm = str(payload.get("realm") or "Mortal").strip() or "Mortal"
    actions_per_turn = derive_xianxia_actions_per_turn(realm)
    return {
        "realm": realm,
        "actions_per_turn": actions_per_turn,
        "formula": f"{realm} -> {actions_per_turn} actions per turn",
    }


def present_xianxia_effort_damage_derivation(xianxia_payload: dict[str, Any]) -> dict[str, Any]:
    payload = dict(xianxia_payload or {})
    efforts = dict(payload.get("efforts") or {})
    damage_strings = derive_xianxia_effort_damage_strings()
    entries = [
        {
            "key": key,
            "label": XIANXIA_EFFORT_LABELS[key],
            "score": _coerce_int(efforts.get(key), default=0),
            "damage": damage_strings[key],
        }
        for key in XIANXIA_EFFORT_KEYS
    ]
    return {"entries": entries}


def present_xianxia_check_formula() -> dict[str, str]:
    return derive_xianxia_check_formula_strings()


def present_xianxia_difficulty_states() -> dict[str, Any]:
    return derive_xianxia_difficulty_state_adjustments()


def present_xianxia_honor_interactions(
    campaign: Campaign,
    xianxia_payload: dict[str, Any],
    *,
    get_rule,
) -> dict[str, Any]:
    payload = dict(xianxia_payload or {})
    presentation = derive_xianxia_honor_interaction_reminders(payload.get("honor"))
    entry = get_rule(XIANXIA_HONOR_RULE_ENTRY_KEY, "honor")

    rule_title = str(getattr(entry, "title", "") or "Honor")
    metadata = dict(getattr(entry, "metadata", {}) or {}) if entry is not None else {}
    body = dict(getattr(entry, "body", {}) or {}) if entry is not None else {}
    support_state = str(
        metadata.get("support_state") or body.get("support_state") or ""
    ).strip()
    presentation.update(
        {
            "status_label": f"Current Honor: {presentation['honor']}",
            "rule_title": rule_title,
            "rule_href": build_systems_entry_href(campaign.slug, {"slug": entry.slug}) if entry else "",
            "support_label": "Reference only" if support_state == "reference_only" else "",
            "reference_lines": (
                _extract_xianxia_rule_reference_lines(entry, facet_name="quick_reference")
                if entry is not None
                else []
            ),
        }
    )
    return presentation


def present_xianxia_skill_use_guardrails(
    campaign: Campaign,
    *,
    get_rule,
) -> dict[str, Any] | None:
    entry = get_rule(XIANXIA_SKILLS_RULE_ENTRY_KEY, "skills")
    if entry is None:
        return None

    reference_lines = _extract_xianxia_rule_facet_lines(
        entry,
        "guardrails",
        fallback_to_body=False,
    )
    if not reference_lines:
        return None

    rule_title = str(getattr(entry, "title", "") or "Skills")
    return {
        "rule_title": rule_title,
        "rule_href": build_systems_entry_href(
            campaign.slug,
            {
                "slug": str(getattr(entry, "slug", "") or "skills"),
                "title": rule_title,
                "entry_type": "rule",
                "source_id": XIANXIA_HOMEBREW_SOURCE_ID,
            },
        ),
        "reference_lines": reference_lines,
    }


def present_xianxia_rule_text_references(
    campaign: Campaign,
    *,
    get_rule,
) -> list[dict[str, Any]]:
    references: list[dict[str, Any]] = []
    for default_title, slug in XIANXIA_RULE_TEXT_REFERENCE_SPECS:
        entry_key = f"xianxia|rule|{XIANXIA_HOMEBREW_SOURCE_ID.lower()}|{slug}"
        entry = get_rule(entry_key, slug)
        if entry is None:
            continue

        reference_lines = _extract_xianxia_rule_reference_lines(entry, facet_name="quick_reference")
        if not reference_lines:
            continue

        metadata = dict(getattr(entry, "metadata", {}) or {})
        body = dict(getattr(entry, "body", {}) or {})
        support_state = str(
            metadata.get("support_state") or body.get("support_state") or ""
        ).strip()
        title = str(getattr(entry, "title", "") or default_title)
        references.append(
            {
                "title": title,
                "support_label": "Reference only"
                if support_state == "reference_only"
                else "",
                "reference_lines": reference_lines,
                "rule_href": build_systems_entry_href(
                    campaign.slug,
                    {
                        "slug": str(getattr(entry, "slug", "") or slug),
                        "title": title,
                        "entry_type": "rule",
                        "source_id": XIANXIA_HOMEBREW_SOURCE_ID,
                    },
                ),
            }
        )

    return references


def present_xianxia_active_state_reminders(
    campaign: Campaign,
    state: dict[str, Any],
    *,
    get_rule,
) -> list[dict[str, Any]]:
    xianxia_state = dict(state.get("xianxia") or {})
    specs = [
        {
            "label": "Stance",
            "state_key": "active_stance",
            "entry_key": XIANXIA_STANCE_ACTIVATION_RULE_ENTRY_KEY,
            "slug": "stance-activation-rules",
        },
        {
            "label": "Aura",
            "state_key": "active_aura",
            "entry_key": XIANXIA_AURA_ACTIVATION_RULE_ENTRY_KEY,
            "slug": "aura-activation-rules",
        },
    ]
    reminders: list[dict[str, Any]] = []
    for spec in specs:
        entry = get_rule(spec["entry_key"], spec["slug"])
        if entry is None:
            continue

        reminder_facet = _xianxia_rule_facet_payload(entry, "active_state_reminders")
        label = str(reminder_facet.get("label") or spec["label"])
        state_key = str(reminder_facet.get("state_key") or spec["state_key"])
        active_record = coerce_xianxia_active_state_record(
            xianxia_state.get(state_key)
        )
        active_name = str(active_record.get("name") or "").strip()
        active_status_template = str(
            reminder_facet.get("active_status_label_template") or f"Active {label}: {{name}}"
        ).strip()
        empty_status_label = str(
            reminder_facet.get("empty_status_label") or f"No active {label} recorded"
        ).strip()
        metadata = dict(getattr(entry, "metadata", {}) or {})
        body = dict(getattr(entry, "body", {}) or {})
        support_state = str(
            metadata.get("support_state") or body.get("support_state") or ""
        ).strip()

        reminders.append(
            {
                "label": label,
                "title": str(getattr(entry, "title", "") or f"{label} Activation Rules"),
                "status_label": (
                    active_status_template.replace("{name}", active_name)
                    if active_name
                    else empty_status_label
                ),
                "support_label": "Reference only"
                if support_state == "reference_only"
                else "",
                "reference_lines": _extract_xianxia_rule_reference_lines(
                    entry,
                    facet_name="active_state_reminders",
                ),
                "rule_href": build_systems_entry_href(
                    campaign.slug,
                    {
                        "slug": str(getattr(entry, "slug", "") or spec["slug"]),
                        "title": str(getattr(entry, "title", "") or ""),
                        "entry_type": "rule",
                        "source_id": XIANXIA_HOMEBREW_SOURCE_ID,
                    },
                ),
            }
        )

    return reminders


def coerce_xianxia_active_state_record(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return dict(value)
    return {}


def _extract_xianxia_rule_reference_lines(
    entry: Any,
    *,
    facet_name: str = "",
    fallback_to_body: bool = True,
) -> list[str]:
    if facet_name:
        facet_lines = _extract_xianxia_rule_facet_lines(
            entry,
            facet_name,
            fallback_to_body=False,
        )
        if facet_lines:
            return facet_lines
        if not fallback_to_body:
            return []

    body = dict(getattr(entry, "body", {}) or {})
    raw_lines: list[str] = []
    summary = str(body.get("summary") or "").strip()
    if summary:
        raw_lines.append(summary)
    for section in list(body.get("sections") or []):
        section_payload = dict(section or {})
        raw_lines.extend(
            str(paragraph or "").strip()
            for paragraph in list(section_payload.get("paragraphs") or [])
        )
        raw_lines.extend(
            str(bullet or "").strip()
            for bullet in list(section_payload.get("bullets") or [])
        )

    lines: list[str] = []
    seen: set[str] = set()
    for line in raw_lines:
        normalized = line.casefold()
        if not line or normalized in seen:
            continue
        seen.add(normalized)
        lines.append(line)
    return lines


def _extract_xianxia_rule_facet_lines(
    entry: Any,
    facet_name: str,
    *,
    fallback_to_body: bool = False,
) -> list[str]:
    facet_payload = _xianxia_rule_facet_payload(entry, facet_name)
    raw_lines = _xianxia_rule_facet_string_list(facet_payload, "reference_lines")
    if not raw_lines:
        raw_lines = _xianxia_rule_facet_string_list(facet_payload, "lines")
    if not raw_lines:
        raw_lines = _xianxia_rule_facet_string_list(facet_payload, "bullets")
    lines = dedupe_values(raw_lines)
    if lines or not fallback_to_body:
        return lines
    return _extract_xianxia_rule_reference_lines(entry)


def _extract_xianxia_rule_break_reference(entry: Any) -> dict[str, Any]:
    facet_payload = _xianxia_rule_facet_payload(entry, "break_reference")
    if not facet_payload:
        return {}
    return {
        "status_label": str(facet_payload.get("status_label") or "").strip(),
        "reference_lines": dedupe_values(
            _xianxia_rule_facet_string_list(facet_payload, "reference_lines")
        ),
        "recovery_lines": dedupe_values(
            _xianxia_rule_facet_string_list(facet_payload, "recovery_lines")
        ),
    }


def _xianxia_rule_facet_payload(entry: Any, facet_name: str) -> dict[str, Any]:
    normalized_name = str(facet_name or "").strip()
    if not normalized_name:
        return {}
    for source in (
        dict(getattr(entry, "metadata", {}) or {}),
        dict(getattr(entry, "body", {}) or {}),
    ):
        facets = source.get("xianxia_rule_facets")
        if not isinstance(facets, dict):
            continue
        payload = facets.get(normalized_name)
        if isinstance(payload, dict):
            return dict(payload)
        if isinstance(payload, list):
            return {"reference_lines": list(payload)}
    return {}


def _xianxia_rule_facet_string_list(payload: Any, key: str) -> list[str]:
    if not isinstance(payload, dict):
        return []
    raw_value = payload.get(key)
    if raw_value in (None, "", [], ()):
        return []
    if isinstance(raw_value, str):
        candidates = [raw_value]
    elif isinstance(raw_value, (list, tuple, set)):
        candidates = list(raw_value)
    else:
        candidates = [raw_value]
    return [str(value or "").strip() for value in candidates if str(value or "").strip()]


def present_xianxia_stance_break_reference(
    campaign: Campaign,
    state: dict[str, Any],
    *,
    get_rule,
) -> dict[str, Any] | None:
    xianxia_state = dict(state.get("xianxia") or {})
    xianxia_vitals = dict(xianxia_state.get("vitals") or {})
    current_stance = _coerce_int(xianxia_vitals.get("current_stance"), default=0)
    if current_stance != 0:
        return None

    entry = get_rule(XIANXIA_STANCE_RULE_ENTRY_KEY, "stance")

    reference_lines: list[str] = []
    recovery_lines: list[str] = []
    status_label = "Current Stance 0"
    if entry is not None:
        break_reference = _extract_xianxia_rule_break_reference(entry)
        reference_lines = list(break_reference.get("reference_lines") or [])
        recovery_lines = list(break_reference.get("recovery_lines") or [])
        status_label = str(break_reference.get("status_label") or status_label).strip()

    if not reference_lines:
        reference_lines.append("Current Stance is 0.")

    return {
        "current_stance": current_stance,
        "status_label": status_label,
        "reference_lines": reference_lines,
        "recovery_lines": recovery_lines,
        "rule_title": str(getattr(entry, "title", "") or "Stance"),
        "rule_href": build_systems_entry_href(campaign.slug, {"slug": entry.slug}) if entry else "",
    }


def build_systems_entry_href(campaign_slug: str, systems_ref: Any) -> str:
    payload = dict(systems_ref or {})
    slug = str(payload.get("slug") or "").strip()
    if not slug or not campaign_slug.strip():
        return ""
    return f"/campaigns/{campaign_slug}/systems/entries/{slug}"


def build_character_entry_href(campaign_slug: str, *, systems_ref: Any = None, page_ref: Any = None) -> str:
    systems_href = build_systems_entry_href(campaign_slug, systems_ref)
    if systems_href:
        return systems_href
    page_slug = normalize_page_ref_slug(page_ref)
    if page_slug and campaign_slug.strip():
        return f"/campaigns/{campaign_slug}/pages/{page_slug}"
    return ""


def spell_level_label(level: int) -> str:
    if int(level or 0) == 0:
        return "Cantrip"
    suffix = "th"
    if int(level) % 10 == 1 and int(level) % 100 != 11:
        suffix = "st"
    elif int(level) % 10 == 2 and int(level) % 100 != 12:
        suffix = "nd"
    elif int(level) % 10 == 3 and int(level) % 100 != 13:
        suffix = "rd"
    return f"{int(level)}{suffix} level"


def _coerce_int(value: Any, *, default: int = 0) -> int:
    if value is None or value == "":
        return int(default)
    try:
        return int(value)
    except (TypeError, ValueError):
        return int(default)


# Skipping the full catalog also skips these ordinary providers. A customized
# provider keeps its complete original input and dispatch.
from . import character_builder_catalogs as _linked_catalogs
from . import character_read_foundation as _linked_read_foundation
from .systems_service import SystemsService, ordinary_reconstruction_systems_service
from .systems_store import SystemsStore
from ._native_read_policy import _capture_function_recipe, _function_recipe_matches

_CHARACTER_MECHANICS_PROJECTION = _capture_function_recipe(build_character_mechanics_projection)
_CHARACTER_MECHANICS_FINISH = _capture_function_recipe(_finish_character_mechanics_projection)


def ordinary_character_mechanics_projection(projector) -> bool:
    return (
        _function_recipe_matches(_CHARACTER_MECHANICS_PROJECTION, projector)
        and _function_recipe_matches(_CHARACTER_MECHANICS_FINISH, _finish_character_mechanics_projection)
    )


_ITEM_ACTION_SLOT_RECIPES = tuple((name, _capture_function_recipe(globals()[name]))
    for name in ("project_item_use_actions", "project_item_use_action", "project_item_action_choices",
                 "project_item_action_slot_usage", "_item_action_disabled_reason",
                 "_filter_item_action_slot_options", "_character_spell_save_dc", "_support_state_label",
                 "_metadata_requires_attunement_for_projection", "resolve_projected_item_metadata",
                 "normalize_page_ref_slug", "campaign_item_character_metadata",
                 "is_campaign_item_mechanics_metadata"))

_LINKED_NUMERIC_FACADES = tuple(
    (name, _capture_function_recipe(globals()[name]))
    for name in ("_build_scoped_item_catalog", "builder_source_reader")
)
_LINKED_NUMERIC_MODULES = sys.modules
_LINKED_NUMERIC_READ_MODULE = _linked_read_foundation.__name__
_LINKED_NUMERIC_READ_NAMESPACE = vars(_linked_read_foundation)
_LINKED_NUMERIC_READ_CATALOG = _capture_function_recipe(_LINKED_NUMERIC_READ_NAMESPACE["build_read_item_catalog"])
_LINKED_NUMERIC_PACKAGE = __package__
_LINKED_NUMERIC_BUILTINS = build_effective_character_values.__builtins__
_LINKED_NUMERIC_IMPORTER = _LINKED_NUMERIC_BUILTINS["__import__"]
_LINKED_NUMERIC_PROVIDERS = tuple(
    (owner, name, _capture_function_recipe(vars(owner)[name]))
    for owner, names in (
        (_linked_read_foundation, ("read_catalog_source",)),
        (_linked_catalogs, ("_list_campaign_enabled_entries",)),
        (SystemsService, (
            "list_enabled_entries_for_campaign", "_list_enabled_entries_for_campaign_library",
            "_combat_detail_preparation",
        )),
        (SystemsStore, ("list_entries_for_campaign", "_sort_entries_for_source_browse")),
    )
    for name in names
)


def _ordinary_linked_numeric_catalog(systems_service):
    # Check stock import bindings without invoking a configured module's
    # attribute resolver. The full path alone resolves a custom provider.
    return (ordinary_reconstruction_systems_service(systems_service)
            and sys.modules is _LINKED_NUMERIC_MODULES
            and sys.modules.get(_LINKED_NUMERIC_READ_MODULE) is _linked_read_foundation
            and type(_linked_read_foundation) is ModuleType
            and vars(_linked_read_foundation) is _LINKED_NUMERIC_READ_NAMESPACE
            and __package__ == _LINKED_NUMERIC_PACKAGE
            and build_effective_character_values.__builtins__ is _LINKED_NUMERIC_BUILTINS
            and _LINKED_NUMERIC_BUILTINS.get("__import__") is _LINKED_NUMERIC_IMPORTER
            and _function_recipe_matches(_LINKED_NUMERIC_READ_CATALOG,
                    _LINKED_NUMERIC_READ_NAMESPACE.get("build_read_item_catalog"))
            and all(_function_recipe_matches(recipe, globals().get(name))
                    for name, recipe in _LINKED_NUMERIC_FACADES)
            and all(_function_recipe_matches(recipe, vars(owner).get(name))
                    for owner, name, recipe in _LINKED_NUMERIC_PROVIDERS))


# These are the actual old imported facades, not catalog-module substitutes.
_NATIVE_READ_CATALOG_RECIPE = tuple((name, globals()[name]) for name in (
    "_build_scoped_item_catalog", "_build_scoped_spell_catalog",
    "normalize_definition_to_native_model",
))


# Bind the actual qualification callbacks at trusted module initialization.
from . import character_source_repair as _qualification_history
_QUALIFIED_PREFIX_RECIPE = tuple((name, globals()[name]) for name in (
    "effective_definition", "build_source_authority", "_normalization_page_records",
))
_QUALIFIED_HISTORY_RECIPE = tuple((name, getattr(_qualification_history, name)) for name in (
    "load_verified_manual_actions", "load_verified_numeric_actions",
))


def ordinary_qualified_prefix():
    return (all(globals().get(name) is original for name, original in _QUALIFIED_PREFIX_RECIPE)
        and all(getattr(_qualification_history, name, None) is original
                for name, original in _QUALIFIED_HISTORY_RECIPE))


# The Session recipe deliberately imports these at use time. A prepared row
# skips those calls, so capture the stock bindings without invoking overrides.
from . import campaign_rules_settings as _score_rules, character_adjustments as _score_adjustments
from . import character_builder_derivation as _score_derivation, character_source_authority as _score_authority
from . import character_read_foundation as _score_catalogs
from . import committed_source_store as _score_history

_CHECKED_SCORE_DEPENDENCIES = tuple(
    (namespace, name, vars(namespace)[name])
    for namespace, names in (
        (_score_rules, ("bind", "resolve", "policy")),
        (_score_adjustments, ("apply_manual_stat_adjustments", "strip_manual_stat_adjustments")),
        (_score_derivation, ("_derive_ability_input_frame", "_derive_definition_skills", "_derive_passive_score_values",
            "_extract_character_effect_keys", "_normalize_feature_payloads", "_proficiency_bonus_for_level",
            "_resolve_native_character_level", "_effect_passive_bonus", "_effect_skill_bonus_map", "_ability_modifier")),
        (_score_authority, ("SourceAuthority", "_qualified_spell_capacity_scores_from_context")),
        (_score_authority.SourceAuthority, ("_numeric_context", "effective_definition", "active_item_effect_entries",
            "_projected_numeric_field_rows", "field_status")),
        (_score_catalogs, ("checked_session_score_catalogs", "reconstruction_artisan_arguments")),
        (_score_history, ("session_score_history_mappings",)),
    ) for name in names
)
_CHECKED_SCORE_ABILITIES = tuple(_score_derivation.PASSIVE_CHECK_ABILITIES.items())


def ordinary_checked_passive_score_inputs():
    callbacks_current = all(vars(namespace).get(name) is original
                            for namespace, name, original in _CHECKED_SCORE_DEPENDENCIES)
    abilities = vars(_score_derivation).get("PASSIVE_CHECK_ABILITIES")
    return callbacks_current and type(abilities) is dict and tuple(abilities.items()) == _CHECKED_SCORE_ABILITIES
