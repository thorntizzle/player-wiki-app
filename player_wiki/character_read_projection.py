from __future__ import annotations

from collections import OrderedDict
from contextlib import contextmanager
from copy import deepcopy
import hashlib
import json
import re
from threading import Event, RLock
from typing import Any, Callable
from weakref import WeakKeyDictionary

from .character_builder_catalogs import (
    _bind_revision_key,
    _cache_key_is_current,
    _builder_normalization_page_key,
    _builder_static_revision_key,
)
from .character_builder_constants import CHARACTER_BUILDER_VERSION
from .character_mechanics_projection import (
    NORMALIZATION_SYSTEMS_ENTRY_TYPES,
    build_character_mechanics_projection,
)
from .character_spell_slots import spell_slot_lanes_from_spellcasting
from .system_policy import is_dnd_5e_system


_CACHE_MAX_ENTRIES = 256
_PROJECTION_CACHE: OrderedDict[tuple[Any, ...], dict[str, Any]] = OrderedDict()
_PROJECTION_FLIGHTS: dict[tuple[Any, ...], "_ProjectionFlight"] = {}
_PROJECTION_CACHE_LOCK = RLock()
_SYSTEMS_SERVICE_CACHE_TOKENS: WeakKeyDictionary[Any, int] = WeakKeyDictionary()
_SYSTEMS_SERVICE_CACHE_TOKEN_COUNTER = 0
_NOTES_SHELLS: OrderedDict[tuple[Any, ...], dict[str, Any]] = OrderedDict()
_NOTES_SHELL_LIMIT = 64
_DND_READ_SHELL_COMPONENTS = frozenset({"divine_avatar"})
_DND_READ_SHELL_CATALOGS = frozenset()
_DND_READ_SHELL_DERIVATION_COMPONENTS = frozenset(
    {
        "item_ability_minimums",
        "item_resource_bonuses",
        "item_spell_grants",
        "sheet_entries",
        "spellcasting",
    }
)
_READ_PROJECTION_RECIPE = (
    CHARACTER_BUILDER_VERSION,
    tuple(sorted(_DND_READ_SHELL_COMPONENTS)),
    tuple(sorted(_DND_READ_SHELL_CATALOGS)),
    tuple(sorted(_DND_READ_SHELL_DERIVATION_COMPONENTS)),
)


class _ProjectionFlight:
    def __init__(self) -> None:
        self.event = Event()
        self.value: dict[str, Any] | None = None
        self.error: BaseException | None = None


def _freeze(value: Any) -> Any:
    if isinstance(value, dict):
        return tuple(sorted((str(key), _freeze(item)) for key, item in value.items()))
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(item) for item in value)
    if isinstance(value, (set, frozenset)):
        return tuple(sorted((_freeze(item) for item in value), key=repr))
    try:
        hash(value)
    except TypeError:
        return repr(value)
    return value


def _definition_digest(definition: Any) -> str:
    payload = definition.to_dict() if hasattr(definition, "to_dict") else definition
    serialized = json.dumps(
        payload,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _systems_service_cache_token(
    systems_service: Any,
) -> tuple[str, str, int] | None:
    global _SYSTEMS_SERVICE_CACHE_TOKEN_COUNTER
    with _PROJECTION_CACHE_LOCK:
        try:
            token = _SYSTEMS_SERVICE_CACHE_TOKENS.get(systems_service)
            if token is None:
                _SYSTEMS_SERVICE_CACHE_TOKEN_COUNTER += 1
                token = _SYSTEMS_SERVICE_CACHE_TOKEN_COUNTER
                _SYSTEMS_SERVICE_CACHE_TOKENS[systems_service] = token
        except TypeError:
            return None
    return (
        type(systems_service).__module__,
        type(systems_service).__qualname__,
        token,
    )


def _page_manifest_key(
    page_records: list[Any],
) -> tuple[tuple[str, str, int, str, str], ...]:
    return _builder_normalization_page_key(page_records)


_FORBIDDEN_PROJECTION_KEYS = frozenset(
    {
        "actor",
        "actor_id",
        "catalog",
        "catalogs",
        "href",
        "html",
        "record",
        "records",
        "session",
        "session_id",
        "url",
        "user",
        "user_id",
    }
)
_HTML_TAG_PATTERN = re.compile(r"</?[a-z][^>]*>", re.IGNORECASE)
_URL_VALUE_PATTERN = re.compile(r"(?:https?://|^/campaigns/)", re.IGNORECASE)


def _sanitize_projection_value(value: Any, *, path: str = "projection") -> Any:
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        if _HTML_TAG_PATTERN.search(value) or _URL_VALUE_PATTERN.search(value):
            raise TypeError(f"{path} contains rendered HTML or URL data.")
        return value
    if isinstance(value, list):
        return [
            _sanitize_projection_value(item, path=f"{path}[{index}]")
            for index, item in enumerate(value)
        ]
    if isinstance(value, dict):
        sanitized: dict[str, Any] = {}
        for raw_key, item in value.items():
            if not isinstance(raw_key, str):
                raise TypeError(f"{path} contains a non-string projection key.")
            normalized_key = raw_key.strip().casefold()
            if (
                normalized_key in _FORBIDDEN_PROJECTION_KEYS
                or normalized_key.endswith("_href")
                or normalized_key.endswith("_html")
                or normalized_key.endswith("_url")
            ):
                raise TypeError(
                    f"{path}.{raw_key} is not safe character-read projection metadata."
                )
            sanitized[raw_key] = _sanitize_projection_value(
                item,
                path=f"{path}.{raw_key}",
            )
        return sanitized
    raise TypeError(
        f"{path} contains unsupported cached value type {type(value).__name__}."
    )


def build_character_read_projection_cache_key(
    kind: str,
    *,
    campaign_slug: str,
    record: Any,
    systems_service: Any,
    campaign_page_records: list[Any],
    campaign_current_session: int,
    effective_visibility: Any,
) -> tuple[Any, ...] | None:
    from .committed_publication import active
    from .system_policy import is_dnd_5e_system

    # Read-shell and header projections depend on source liveness and private
    # audit witnesses in addition to the saved definition/state revisions.
    # Rebuild activated DND projections until those inputs have a shared,
    # transaction-bound cache version. Closed and Xianxia caches keep their
    # existing behavior.
    try:
        activated = active()
    except RuntimeError:
        # An offline projection has no committed read snapshot to version.
        return None
    if activated and is_dnd_5e_system(getattr(getattr(record, "definition", None), "system", "")):
        return None
    systems_revision = _builder_static_revision_key(
        systems_service,
        campaign_slug,
        entry_types=NORMALIZATION_SYSTEMS_ENTRY_TYPES,
    )
    if systems_revision is None:
        return None
    systems_service_token = _systems_service_cache_token(systems_service)
    if systems_service_token is None:
        return None
    state_record = getattr(record, "state_record", None)
    return _bind_revision_key((
        "character-read-projection",
        str(kind or "").strip(),
        _READ_PROJECTION_RECIPE,
        systems_service_token,
        str(campaign_slug or "").strip(),
        _definition_digest(getattr(record, "definition", None)),
        int(getattr(state_record, "revision", 0) or 0),
        int(campaign_current_session or 0),
        _freeze(effective_visibility),
        _page_manifest_key(campaign_page_records),
        _freeze(systems_revision),
    ), systems_revision)


def load_cached_character_read_projection(
    cache_key: tuple[Any, ...] | None,
    build_projection: Callable[[], dict[str, Any]],
) -> dict[str, Any]:
    if cache_key is None or not _cache_key_is_current(cache_key):
        return deepcopy(
            _sanitize_projection_value(dict(build_projection() or {}))
        )

    with _PROJECTION_CACHE_LOCK:
        cached = _PROJECTION_CACHE.get(cache_key)
        if cached is not None:
            _PROJECTION_CACHE.move_to_end(cache_key)
            return deepcopy(cached)
        flight = _PROJECTION_FLIGHTS.get(cache_key)
        is_builder = flight is None
        if flight is None:
            flight = _ProjectionFlight()
            _PROJECTION_FLIGHTS[cache_key] = flight

    if not is_builder:
        flight.event.wait()
        if flight.error is not None:
            raise flight.error
        if not _cache_key_is_current(cache_key):
            return deepcopy(_sanitize_projection_value(dict(build_projection() or {})))
        return deepcopy(dict(flight.value or {}))

    try:
        value = _sanitize_projection_value(dict(build_projection() or {}))
        current = _cache_key_is_current(cache_key)
    except BaseException as exc:
        with _PROJECTION_CACHE_LOCK:
            flight.error = exc
            if _PROJECTION_FLIGHTS.get(cache_key) is flight:
                _PROJECTION_FLIGHTS.pop(cache_key, None)
            flight.event.set()
        raise

    with _PROJECTION_CACHE_LOCK:
        flight.value = deepcopy(value)
        if _PROJECTION_FLIGHTS.get(cache_key) is flight and current:
            _PROJECTION_CACHE[cache_key] = deepcopy(value)
            _PROJECTION_CACHE.move_to_end(cache_key)
            while len(_PROJECTION_CACHE) > _CACHE_MAX_ENTRIES:
                _PROJECTION_CACHE.popitem(last=False)
        if _PROJECTION_FLIGHTS.get(cache_key) is flight:
            _PROJECTION_FLIGHTS.pop(cache_key, None)
        flight.event.set()
    return deepcopy(value)


def build_dnd_character_read_shell_projection(
    campaign: Any,
    record: Any,
    *,
    systems_service: Any,
    campaign_page_records: list[Any],
) -> dict[str, Any]:
    mechanics_projection = _build_dnd_character_read_shell_mechanics(
        campaign, record, systems_service=systems_service, campaign_page_records=campaign_page_records,
    )
    return _dnd_character_read_shell_from_projection(mechanics_projection)


def _build_dnd_character_read_shell_mechanics(campaign, record, *, systems_service, campaign_page_records):
    if not is_dnd_5e_system(getattr(record.definition, "system", "")):
        raise ValueError("The DND Character read shell projection requires a DND-5E character.")
    return build_character_mechanics_projection(
        campaign=campaign,
        definition=record.definition,
        state=record.state_record.state or {},
        state_revision=record.state_record.revision,
        systems_service=systems_service,
        campaign_page_records=campaign_page_records,
        components=_DND_READ_SHELL_COMPONENTS,
        catalog_components=_DND_READ_SHELL_CATALOGS,
        derivation_components=_DND_READ_SHELL_DERIVATION_COMPONENTS,
    )


def _dnd_character_read_shell_from_projection(
    mechanics_projection: dict[str, Any],
) -> dict[str, Any]:
    definition = mechanics_projection["definition"]
    state = dict(mechanics_projection.get("state") or {})
    spellcasting = dict(definition.spellcasting or {})
    has_feature_spell_manager = any(
        dict(feature or {}).get("spell_manager")
        for feature in list(definition.features or [])
    )
    death_saves = dict(dict(state.get("vitals") or {}).get("death_saves") or {})
    successes = int(death_saves.get("successes") or 0)
    failures = int(death_saves.get("failures") or 0)
    death_save_summary = None
    if successes or failures:
        death_save_summary = (
            f"{successes} success{'' if successes == 1 else 'es'}, "
            f"{failures} failure{'' if failures == 1 else 's'}"
        )
    return {
        "include_spellcasting": bool(
            spellcasting.get("spells")
            or spell_slot_lanes_from_spellcasting(spellcasting)
            or has_feature_spell_manager
        ),
        "death_save_summary": death_save_summary,
        "divine_avatar_forms_state": deepcopy(
            dict(mechanics_projection.get("divine_avatar_forms_state") or {})
        ),
    }


def _native_notes_shell_token(connection, campaign_slug, character_slug):
    from .character_combat_facts import has_native_rules_basis
    from .combat_observation_cache import _system_epoch_ddl, _expected_system_epoch_ddl
    from .prepared_character_live_schema import owned_schema_matches
    from .prepared_character_store import current_token

    if (not owned_schema_matches(connection) or _system_epoch_ddl(connection) != _expected_system_epoch_ddl()
            or not has_native_rules_basis(connection, campaign_slug)):
        return None
    return current_token(connection, campaign_slug, character_slug)


@contextmanager
def native_notes_shell_observation():
    """Publish a shell only after its selected phase and scoped inputs close."""
    staged = {}
    yield staged
    if not staged:
        return
    from flask import abort
    from .auth import campaign_integrity_unavailable_response
    from .committed_publication import read_snapshot
    from .db import get_db
    from .prepared_character_store import current_live_observation

    @read_snapshot
    def closing_inputs():
        target = get_db(), staged["campaign"], staged["character"]
        return _native_notes_shell_token(*target), current_live_observation(*target)

    if closing_inputs() != staged["observation"]:
        abort(campaign_integrity_unavailable_response())
    if staged.get("shell") is not None:
        with _PROJECTION_CACHE_LOCK:
            _NOTES_SHELLS[staged["key"]] = {"shell": staged["shell"], "notes": staged.get("notes")}
            _NOTES_SHELLS.move_to_end(staged["key"])
            while len(_NOTES_SHELLS) > _NOTES_SHELL_LIMIT:
                _NOTES_SHELLS.popitem(last=False)


def build_native_notes_read_shell(campaign, record, *, systems_service, page_store, campaign_page_records,
                                  effective_visibility, build_shell, staged):
    """Reuse only shell values, holding Notes text and the sheet body outside the cache."""
    from flask import g, request
    from .prepared_character_store import _encode, current_live_observation

    arguments = {"systems_service": systems_service, "campaign_page_records": campaign_page_records}
    if (build_shell is not build_dnd_character_read_shell_projection
            or tuple(request.args.items(multi=True)) != (("page", "notes"),)
            or not _ordinary_session_equipment_shell_counts(
                campaign, record, systems_service=systems_service, page_store=page_store)):
        return build_shell(campaign, record, **arguments)
    phase = systems_service.source_read_phase
    target = phase.connection, campaign.slug, record.definition.character_slug
    token = _native_notes_shell_token(*target)
    live = current_live_observation(*target)
    provider = _systems_service_cache_token(phase._service)
    state = record.state_record.state
    notes = state.get("notes") if type(state) is dict else None
    if (token is None or live is None or live[1] != record.state_record.revision or provider is None
            or type(notes) is not dict or type(notes.get("player_notes_markdown")) is not str):
        return build_shell(campaign, record, **arguments)
    try:
        mechanical_state = {**state, "notes": {**notes, "player_notes_markdown": ""}}
        state_digest = hashlib.sha256(_encode(mechanical_state).encode("utf-8")).hexdigest()
    except (TypeError, ValueError, RecursionError):
        return build_shell(campaign, record, **arguments)
    viewer = (getattr(g.get("current_user"), "id", None), getattr(g.get("authenticated_user"), "id", None),
              g.get("current_auth_source"))
    key = (provider, campaign.slug, record.definition.character_slug, token, state_digest,
           viewer, _freeze(effective_visibility))
    with _PROJECTION_CACHE_LOCK:
        saved = _NOTES_SHELLS.get(key)
        if saved is not None:
            _NOTES_SHELLS.move_to_end(key)
    if saved is not None:
        staged.update(campaign=campaign.slug, character=record.definition.character_slug, observation=(token, live),
                      key=key, shell=saved["shell"], notes=saved["notes"])
        return deepcopy(saved["shell"])

    projection = _build_dnd_character_read_shell_mechanics(campaign, record, **arguments)
    value = _dnd_character_read_shell_from_projection(projection)
    if (projection.get("source_authority") is not None and not any(row.get("code") in {
            "read_time_projection_failed", "transient_mechanics_projection_failed",
    } for row in projection.get("projection_warnings", []))):
        try:
            detached = _sanitize_projection_value(value)
        except (TypeError, RecursionError):
            return value
        staged.update(campaign=campaign.slug, character=record.definition.character_slug,
                      observation=(token, live), key=key, shell=detached)
    return value


def present_native_notes_read(campaign, record, *, systems_service, campaign_page_records, build_section, staged):
    """Render the saved note and reference links from the current read phase."""
    from flask import current_app
    from . import character_presenter as presenter
    from ._native_read_policy import _function_recipe_matches
    from .prepared_character_store import _encode

    arguments = {"systems_service": systems_service, "campaign_page_records": campaign_page_records}
    if (not staged or current_app.url_default_functions or build_section is not presenter.present_dnd_character_section
            or not all(_function_recipe_matches(recipe, vars(presenter).get(name))
                       for name, recipe in _NATIVE_NOTES_PRESENTERS)):
        return build_section(campaign, record, section="notes", **arguments)
    cached = staged.get("notes")
    if cached is not None:
        import json

        body, references = json.loads(cached)
        body["projection_fields"] = tuple(body["projection_fields"])
        text = record.state_record.state["notes"]["player_notes_markdown"]
        body.update(state_revision=record.state_record.revision, player_notes_markdown=text,
                    player_notes_html=presenter.render_campaign_markdown(campaign, text) if text.strip() else "",
                    reference_sections=presenter.build_reference_sections(campaign, references, record.state_record.state))
        return body

    references = {}
    body = presenter.present_dnd_notes_with_reference_inputs(campaign, record, reference_inputs=references, **arguments)
    if (not body.get("source_authority_identity") or any(item.get("code") in {
            "read_time_projection_failed", "transient_mechanics_projection_failed",
    } for item in body.get("projection_warnings", []))):
        return body
    fields = {name: value for name, value in body.items() if name not in {
        "source_authority_identity", "state_revision", "player_notes_markdown", "player_notes_html", "reference_sections",
    }}
    fields["projection_fields"] = list(fields["projection_fields"])
    try:
        encoded = _encode([fields, references])
    except (TypeError, ValueError, RecursionError):
        return body
    if len(encoded.encode("utf-8")) <= 64 * 1024:
        staged["notes"] = encoded
    return body


def _build_session_equipment_shell_counts(
    campaign: Any,
    record: Any,
    *,
    systems_service: Any,
    campaign_page_records: list[Any],
) -> dict[str, Any]:
    """One lexical native counts projection; only detached DTOs escape."""
    projection = _session_counts_presenter._build_dnd_character_section_counts_projection(
        campaign, record, systems_service=systems_service,
        campaign_page_records=campaign_page_records,
    )
    shell = _dnd_character_read_shell_from_projection(projection)
    counts = _session_counts_presenter._dnd_character_section_counts_from_projection(
        campaign, projection, systems_service=systems_service,
    )
    return {**shell, "section_counts": counts}


def _ordinary_session_equipment_shell_counts(
    campaign: Any, record: Any, *, systems_service: Any, page_store: Any,
) -> bool:
    # This is admission only. Never probe a producer or replay an entered one.
    from .character_current_inputs import _actor, _ordinary_recipes
    from .character_request_context import (
        QualifiedCharacterContext, _ordinary_qualification_bodies, _ordinary_record_policy,
    )
    from .character_models import (
        CharacterRecord, CharacterDefinition, CharacterStateRecord, CharacterImportMetadata,
    )
    from .character_source_reads import SourceReadPhase, SourceReadOwner, SourceReadConflict
    from .campaign_page_store import PhaseCampaignPageStore
    from .systems_service import ordinary_selected_character_phase, PhaseCharacterReadSystemsService
    from .db import get_db
    if (not _session_shell_counts_recipe_matches()
            or type(systems_service) is not PhaseCharacterReadSystemsService
            or not ordinary_selected_character_phase(systems_service)
            or not _ordinary_recipes() or not _ordinary_qualification_bodies()
            or not _ordinary_record_policy() or not _session_counts_mechanics.ordinary_qualified_prefix()
            or type(record) is not CharacterRecord or type(record.definition) is not CharacterDefinition
            or type(record.state_record) is not CharacterStateRecord
            or type(record.import_metadata) is not CharacterImportMetadata):
        return False
    phase = systems_service.source_read_phase
    if (type(phase) is not SourceReadPhase or type(phase.owner) is not SourceReadOwner
            or phase.purpose != "selected-character-read" or phase.owner._reserved
            or phase.owner._phase is not phase or phase.owner._failed
            or phase.owner.connection is not get_db()
            or type(page_store) is not PhaseCampaignPageStore
            or page_store.source_read_phase is not phase
            or page_store._mapper is not phase._service.repository_store.page_store):
        return False
    phase.require_open()
    context = phase._qualified_context
    if (type(context) is not QualifiedCharacterContext or context.preparation
            or context.phase is not phase or context.basis is not phase._basis
            or phase.systems_view() is not systems_service):
        return False
    actor = _actor()
    if (context.actor is None or actor is None or len(actor) != len(context.actor)
            or any(a is not b for a, b in zip(actor[:-1], context.actor[:-1]))
            or actor[-1] != context.actor[-1]):
        raise SourceReadConflict("Selected Character request ownership changed.")
    if campaign.slug != phase.owner.campaign_slug:
        raise SourceReadConflict("Selected Character campaign ownership changed.")
    phase.bind_record(record)
    return True


# Fixed native shell/count recipe, captured on ordinary module import before
# extensions. Existing qualifier guards own the source/normalization family;
# these declarations cover the changed reducers and shared numeric finishing.
from . import character_models as _session_counts_models
from . import character_request_context as _session_counts_context
from . import character_presenter as _session_counts_presenter
from . import character_builder_foundation as _session_counts_builder_foundation
from . import character_profile as _session_counts_profile
from . import character_mechanics_projection as _session_counts_mechanics
from . import character_spell_slots as _session_counts_slots
from . import character_infusion_recipes as _session_counts_infusions
from . import character_feature_values as _session_counts_features
from . import character_parent_facets as _session_counts_facets
from . import character_feature_history as _session_counts_history
from . import character_feature_capacities as _session_counts_capacities
from . import character_spell_metrics as _session_counts_metrics
from . import character_spell_grants as _session_counts_spell_grants
from .character_request_context import _plain_recipe as _session_counts_plain_recipe
from ._native_read_policy import _capture_class_recipe, _capture_function_recipe, _class_recipe_matches
from types import FunctionType as _SessionCountsFunction, ModuleType as _SessionCountsModule
import sys as _session_counts_sys

_NATIVE_NOTES_PRESENTERS = tuple((name, _capture_function_recipe(vars(_session_counts_presenter)[name]))
    for name in ("present_dnd_character_section", "present_dnd_notes_with_reference_inputs", "_present_character_detail",
                 "build_reference_sections", "render_campaign_markdown"))

_SESSION_SHELL_COUNTS_FUNCTIONS = tuple(
    (module, name, declaration, function, function.__code__, function.__defaults__,
     function.__kwdefaults__, function.__closure__,
     _session_counts_plain_recipe((function.__defaults__, function.__kwdefaults__,
         tuple(cell.cell_contents for cell in function.__closure__) if function.__closure__ else None)))
    for module, names in (
        (_session_counts_sys.modules[__name__], (
            "build_dnd_character_read_shell_projection", "_dnd_character_read_shell_from_projection",
            "_build_dnd_character_read_shell_mechanics",
            "_build_session_equipment_shell_counts", "_ordinary_session_equipment_shell_counts",
            "build_character_mechanics_projection", "spell_slot_lanes_from_spellcasting", "is_dnd_5e_system")),
        (_session_counts_presenter, (
            "present_dnd_character_section_counts", "_build_dnd_character_section_counts_projection",
            "_dnd_character_section_counts_from_projection", "build_character_mechanics_projection",
            "_count_presented_dnd_spells", "_count_presented_dnd_features", "_count_projected_dnd_item_actions",
            "_display_class_spell_rows", "_exact_spellcasting_entry", "profile_class_row_by_id",
            "profile_primary_class_ref", "profile_primary_subclass_ref",
            "_spellcasting_mode_for_class", "_spellcasting_mode_from_progression",
            "_count_presented_reference_sections", "_campaign_markdown_has_rendered_output",
            "resolve_projected_item_metadata", "resolve_linked_systems_entry", "spell_presentation_level",
            "project_spell_action_state", "is_dnd_5e_system")),
        (_session_counts_builder_foundation, (
            "_spellcasting_mode_for_class", "_spellcasting_mode_from_progression",
            "_effective_spellcasting_profile_for_row", "_class_spell_progression", "_subclass_spell_progression",
            "_uses_phb_2014_spell_progression", "_overlay_spell_progression", "_legacy_imported_slot_placeholder",
            "_spellcasting_profile_is_active_at_level", "_spellcasting_profile_start_level",
            "_normalize_caster_progression", "_native_entry_type", "slugify", "normalize_lookup")),
        (_session_counts_spell_grants, ("_exact_entry", "publication_identity", "_ref")),
        (_session_counts_profile, (
            "profile_class_row_by_id", "profile_primary_class_ref", "profile_primary_subclass_ref",
            "profile_primary_class_row", "ensure_profile_class_rows", "profile_class_rows",
            "_copy_ref", "_looks_populated_ref", "_default_class_row_id", "_clean_text", "_coerce_level")),
        (_session_counts_mechanics, (
            "build_character_mechanics_projection", "build_effective_character_values",
            "_finish_character_mechanics_projection", "_build_targeted_item_support_catalog",
            "_normalized_definition_cache_key", "_normalized_definition_from_cache",
            "normalize_definition_to_native_model", "merge_state_with_definition",
            "project_legacy_read_state", "project_quarantined_activation_read_state",
            "active_divine_avatar_transient_effects", "project_definition_with_transient_effects",
            "project_spellcasting_item_effects", "present_divine_avatar_forms_state",
            "build_inventory_lookup", "build_equipment_catalog_lookup", "present_arcane_armor_state",
            "project_defensive_rules", "source_active", "builder_source_reader")),
        (_session_counts_slots, ("spell_slot_lanes_from_spellcasting", "bind_class_slot_observations", "spell_slot_contributions",
            "spell_slot_totals", "spell_slot_options_from_contributions")),
        (_session_counts_infusions, ("view",)),
        (_session_counts_features, ("build_feature_value_presentations",)),
        (_session_counts_facets, ("presentation",)),
        (_session_counts_history, ("presentation",)),
        (_session_counts_capacities, ("resource_roles",)),
        (_session_counts_metrics, ("build_spell_metric_presentations",)),
        (_session_counts_context.QualifiedCharacterContext, ("__init__", "resolve")),
        (_session_counts_models.CharacterRecord, ("__init__",)),
        (_session_counts_models.CharacterStateRecord, ("__init__",)),
        (_session_counts_models.CharacterImportMetadata, ("__init__", "to_dict", "from_dict")),
    )
    for name in names for declaration in (vars(module)[name],)
    for function in (declaration.__func__ if type(declaration) is classmethod else declaration,)
)
_SESSION_SHELL_COUNTS_CONSTANTS = tuple(
    (module, name, vars(module)[name])
    for module, names in (
        (_session_counts_sys.modules[__name__], ("_DND_READ_SHELL_COMPONENTS", "_DND_READ_SHELL_CATALOGS",
            "_DND_READ_SHELL_DERIVATION_COMPONENTS", "NORMALIZATION_SYSTEMS_ENTRY_TYPES")),
        (_session_counts_models, ("CharacterRecord", "CharacterStateRecord", "CharacterImportMetadata")),
        (_session_counts_context, ("QualifiedCharacterContext",)),
        (_session_counts_presenter, ("_load_phb_class_progression", "GrantContractError")),
        (_session_counts_builder_foundation, ("_load_phb_class_progression", "_load_phb_subclass_spell_progression",
            "NATIVE_SOURCE_MATRIX_SUBCLASS_ENTRY_TYPES", "PHB_SOURCE_ID")),
        (_session_counts_spell_grants, ("GrantContractError",)),
        (_session_counts_mechanics, ("ITEM_SUPPORT_DERIVATION_COMPONENTS", "FULL_CHARACTER_MECHANICS_COMPONENTS",
            "FULL_CHARACTER_MECHANICS_CATALOGS", "FULL_DND_DERIVATION_COMPONENTS",
            "DND_DERIVATION_COMPONENTS", "NORMALIZATION_SYSTEMS_ENTRY_TYPES", "BUILDER_STATIC_ENTRY_TYPES")),
    ) for name in names
)

_SESSION_SHELL_COUNTS_RECORDS = tuple(
    _capture_class_recipe(kind, functions=("__init__",) + (("to_dict",) if metadata else ()),
        inherited=("__new__", "__getattribute__", "__setattr__", "__delattr__"),
        absent=("__getattr__", "__dict__"), slots=True)
    for kind, metadata in ((_session_counts_models.CharacterRecord, False),
        (_session_counts_models.CharacterStateRecord, False),
        (_session_counts_models.CharacterImportMetadata, True))
)


def _session_shell_counts_recipe_matches() -> bool:
    if (any(type(module) not in (_SessionCountsModule, type)
            or any(type(name) is not str for name in vars(module))
            for module, *_rest in _SESSION_SHELL_COUNTS_FUNCTIONS)
            or not all(_class_recipe_matches(recipe) for recipe in _SESSION_SHELL_COUNTS_RECORDS)):
        return False
    if not all(vars(module).get(name) is declaration and type(function) is _SessionCountsFunction
            and function.__code__ is code and function.__defaults__ is defaults
            and function.__kwdefaults__ is keywords and function.__closure__ is closure
            for module, name, declaration, function, code, defaults, keywords, closure, _values
            in _SESSION_SHELL_COUNTS_FUNCTIONS):
        return False
    if not all(vars(module).get(name) is value for module, name, value in _SESSION_SHELL_COUNTS_CONSTANTS):
        return False
    try:
        return all(_session_counts_plain_recipe((function.__defaults__, function.__kwdefaults__,
            tuple(cell.cell_contents for cell in function.__closure__) if function.__closure__ else None)) == values
            for _module, _name, _declaration, function, _code, _defaults, _keywords, _closure, values
            in _SESSION_SHELL_COUNTS_FUNCTIONS)
    except (TypeError, ValueError, RecursionError):
        return False
