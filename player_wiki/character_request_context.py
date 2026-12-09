"""Selected Character read lifetimes and detached common qualification.

This is request/phase-owned preparation, separate from the external-fact cache.
Presenters still run their own normalization, transient and numeric recipes.
"""
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from dataclasses import fields
from datetime import datetime, date, time, timedelta, timezone
from pathlib import PurePosixPath, PureWindowsPath, PosixPath, WindowsPath
from types import FunctionType, ModuleType

from .character_source_reads import SourceReadBasisChanged, SourceReadConflict, freeze, thaw


def _stock_provider(service, *, page_store=None):
    from .systems_service import ordinary_selected_character_service
    from .character_mechanics_projection import ordinary_qualified_prefix
    from .systems_store import ConnectionReadSystemsStore, ordinary_current_input_store
    if (not _ordinary_provider_declarations()
            or not ordinary_selected_character_service(service) or not ordinary_qualified_prefix()
            or not _ordinary_record_policy() or not _ordinary_page_repository(service, page_store)):
        return False
    # Identity-only existing stock-store admission; no facts/producer are read.
    return ordinary_current_input_store(ConnectionReadSystemsStore(service.store, None, object()))


@contextmanager
def selected_character_read_context(record, *, campaign, systems_service, page_store,
                                    enabled, can_open=None, require_seeded_catalog=False,
                                    retry_on_basis_change=False):
    """Choose fallback before entry; never replay a completed producer."""
    from .committed_publication import CommittedSourceConflict, active
    from .db import get_db
    from .character_source_reads import SourceReadOwner, native_source_phase
    if (not enabled or get_db().in_transaction
            or not _stock_provider(systems_service, page_store=page_store)):
        yield systems_service, page_store
        return
    owner = None
    try:
        if active() and (can_open is None or can_open()):
            owner = SourceReadOwner.owned(get_db(), campaign.slug, record.definition.character_slug)
            with native_source_phase(owner, systems_service=systems_service, campaign=campaign,
                                     record=record, purpose="selected-character-read") as phase:
                if phase is not None and (not require_seeded_catalog or _selected_catalog_ready(phase, campaign)):
                    phase._qualified_context = QualifiedCharacterContext(phase)
                    from .committed_source_store import native_notes_history_mappings
                    with native_notes_history_mappings(phase):
                        yield phase.systems_view(), phase.page_store()
                    return
    except (CommittedSourceConflict, SourceReadConflict) as error:
        if not require_seeded_catalog and not (retry_on_basis_change and isinstance(error, SourceReadBasisChanged)):
            raise
        from flask import abort
        from .auth import campaign_integrity_unavailable_response

        abort(campaign_integrity_unavailable_response())
    finally:
        if owner is not None:
            owner.close()
    yield systems_service, page_store


def _selected_catalog_ready(phase, campaign):
    from .campaign_rules_settings import catalog_ready

    library = phase.systems_view().get_campaign_library_slug(campaign.slug)
    return catalog_ready(phase.connection, library, system=campaign.system)


def character_authoring_source_reads(campaign_slug, systems_service):
    """Share stock read preparation without carrying it into a write phase."""
    from .campaign_rules_settings import catalog_ready
    from .character_mechanics_projection import ordinary_qualified_prefix
    from .committed_publication import active, character_authoring_post_request, reconstruction_source_snapshot
    from .db import SourceReadConnectionFatal, get_db
    from .systems_access import _uses_native_index_providers
    from .systems_service import ordinary_reconstruction_systems_service

    if (not character_authoring_post_request(campaign_slug) or get_db().in_transaction
            or not ordinary_reconstruction_systems_service(systems_service)
            or not _uses_native_index_providers(systems_service) or not ordinary_qualified_prefix()
            or not active()):
        return nullcontext()
    try:
        library = systems_service.get_campaign_library_slug(campaign_slug)
        if catalog_ready(get_db(), library):
            return reconstruction_source_snapshot(campaign_slug)
    except SourceReadConnectionFatal:
        raise
    except (RuntimeError, TypeError, ValueError):
        # The existing preparation owns the ordinary missing-source feedback.
        pass
    return nullcontext()


# These declarations are captured during ordinary app import, before extension
# configuration. Only this fixed freeze/thaw record family is admitted.
from ._native_read_policy import _capture_class_recipe, _class_recipe_matches
from . import character_models as _models, character_source_authority as _authority
from . import character_spell_grants as _grants, character_feature_composition as _composition
from . import campaign_page_store as _pages, models as _page_models
from . import repository_store as _repositories

_SELECTED_PAGE_STORE = _pages.CampaignPageStore
_SELECTED_REPOSITORY_STORE = _repositories.RepositoryStore
_SELECTED_PAGE_RECIPE = _capture_class_recipe(_SELECTED_PAGE_STORE,
    functions=("__init__",),
    inherited=("__new__", "__setattr__", "__getattribute__"),
    absent=("__getattr__",), getsets=("__dict__",))
_SELECTED_REPOSITORY_RECIPE = _capture_class_recipe(_SELECTED_REPOSITORY_STORE,
    functions=("__init__",),
    inherited=("__new__", "__setattr__", "__getattribute__"),
    absent=("__getattr__", "page_store", "campaigns_dir"), getsets=("__dict__",))
_SELECTED_PAGE_DECLARATIONS = tuple(type.__getattribute__(_SELECTED_PAGE_STORE, "__dict__").items())
_SELECTED_REPOSITORY_DECLARATIONS = tuple(type.__getattribute__(_SELECTED_REPOSITORY_STORE, "__dict__").items())
_SELECTED_PAGE_STATE = type.__getattribute__(_SELECTED_PAGE_STORE, "__dict__")["__dict__"]
_SELECTED_REPOSITORY_STATE = type.__getattribute__(_SELECTED_REPOSITORY_STORE, "__dict__")["__dict__"]
_SELECTED_OBJECT_PROTOCOLS = tuple(type.__getattribute__(object, "__dict__"))


def _ordinary_provider_declarations():
    # Complete raw snapshots of exactly these two stock classes. Staticmethods
    # remain unbound declarations; additions/removals also disable adoption.
    if (vars(_pages).get("CampaignPageStore") is not _SELECTED_PAGE_STORE
            or vars(_repositories).get("RepositoryStore") is not _SELECTED_REPOSITORY_STORE):
        return False
    for kind, recipe, expected in (
            (_SELECTED_PAGE_STORE, _SELECTED_PAGE_RECIPE, _SELECTED_PAGE_DECLARATIONS),
            (_SELECTED_REPOSITORY_STORE, _SELECTED_REPOSITORY_RECIPE, _SELECTED_REPOSITORY_DECLARATIONS)):
        if not _class_recipe_matches(recipe):
            return False
        namespace = type.__getattribute__(kind, "__dict__")
        if (len(namespace) != len(expected) or any(type(name) is not str for name in namespace)
                or any(name not in namespace or namespace[name] is not value
                       for name, value in expected)):
            return False
    return True


def _ordinary_page_repository(service, page_store):
    """Admit the exact supplied alias without calling replacement providers."""
    if (not _ordinary_provider_declarations() or type(page_store) is not _SELECTED_PAGE_STORE):
        return False
    # Service protocol/storage declarations have already been admitted above.
    repository = vars(service).get("repository_store")
    if type(repository) is not _SELECTED_REPOSITORY_STORE:
        return False
    page_state = _SELECTED_PAGE_STATE.__get__(page_store, _SELECTED_PAGE_STORE)
    repository_state = _SELECTED_REPOSITORY_STATE.__get__(repository, _SELECTED_REPOSITORY_STORE)
    if (type(page_state) is not dict or type(repository_state) is not dict
            or any(type(name) is not str for name in page_state)
            or any(type(name) is not str for name in repository_state)):
        return False
    if (any(name in page_state for name, _value in _SELECTED_PAGE_DECLARATIONS)
            or any(name in repository_state for name, _value in _SELECTED_REPOSITORY_DECLARATIONS)
            or any(name in page_state or name in repository_state for name in _SELECTED_OBJECT_PROTOCOLS)
            or repository_state.get("page_store") is not page_store
            or not any(type(repository_state.get("campaigns_dir")) is kind
                       for kind in (PosixPath, WindowsPath))):
        return False
    return _pages._native_page_mapping(page_store)

_QUALIFIED_RECORD_BINDINGS = (
    (_models, "CharacterDefinition"), (_authority, "SourceAuthority"),
    (_authority, "AuthorityGrant"), (_authority, "AuthorityStatus"),
    (_authority, "EffectiveStatus"), (_grants, "GrantView"),
    (_composition, "FeatureComposition"), (_pages, "CampaignPageRecord"),
    (_page_models, "Page"),
)
_QUALIFIED_RECORD_KINDS = tuple(vars(module)[name] for module, name in _QUALIFIED_RECORD_BINDINGS)
_QUALIFIED_RECORD_RECIPES = tuple(_capture_class_recipe(kind,
    functions=("__init__", "__setattr__", "__delattr__") if kind.__dataclass_params__.frozen else ("__init__",),
    inherited=("__new__", "__getattribute__") if kind.__dataclass_params__.frozen else
              ("__new__", "__getattribute__", "__setattr__", "__delattr__"),
    absent=("__getattr__", "__post_init__", "__dict__"), slots=True,
) for kind in _QUALIFIED_RECORD_KINDS)
_QUALIFIED_FIELD_DECLARATIONS = tuple((vars(kind)["__dataclass_fields__"],
    tuple((name, field, field.name, field.init, field._field_type)
          for name, field in vars(kind)["__dataclass_fields__"].items()))
    for kind in _QUALIFIED_RECORD_KINDS)
_QUALIFIED_CLASS_DECLARATIONS = tuple(tuple(vars(kind).items()) for kind in _QUALIFIED_RECORD_KINDS)
_QUALIFIED_FUNCTION_BODIES = tuple((function, function.__code__, function.__defaults__,
    function.__kwdefaults__, function.__closure__)
    for declarations in _QUALIFIED_CLASS_DECLARATIONS for _name, value in declarations
    for function in ((value,) if type(value) is FunctionType else
        (object.__getattribute__(value, "__func__"),) if type(value) is classmethod or type(value) is staticmethod else ())
    if type(function) is FunctionType)
_QUALIFIED_CLOSURE_BINDINGS = tuple((cell, cell.cell_contents)
    for function, *_rest in _QUALIFIED_FUNCTION_BODIES
    for cell in (function.__closure__ or ()))


def _plain_recipe(value):
    remaining = 4096
    active = set()
    def visit(item, depth=0):
        nonlocal remaining
        remaining -= 1
        kind = type(item)
        if remaining < 0 or depth > 32:
            raise ValueError("Unbounded callback defaults")
        if any(kind is atom for atom in (type(None), str, bytes, bool, int)):
            return (kind, item)
        if kind is float:
            return (kind, item.hex())
        if kind is not tuple and kind is not list and kind is not dict:
            raise ValueError("Custom callback defaults")
        identity = id(item)
        if identity in active:
            raise ValueError("Cyclic callback defaults")
        active.add(identity)
        try:
            return (kind, tuple((visit(k, depth+1), visit(v, depth+1)) for k, v in item.items())
                    if kind is dict else tuple(visit(v, depth+1) for v in item))
        finally:
            active.remove(identity)
    return visit(value)


def _capture_qualification_bodies():
    # The same closed callback family already owned by the qualifier, captured
    # at module import rather than blessed again at a later request.
    from . import character_builder as builder, character_reconstruction_authority as reconstruction
    from . import character_reconstruction_proficiencies as proficiencies, character_reconstruction_instruments as instruments
    from . import character_ability_inputs as abilities, character_profile as profile
    from . import character_source_authority as authority, character_builder_equipment as equipment
    from . import character_read_foundation as foundation, character_feature_proficiency_grants as grants
    from . import character_current_proficiencies as current_proficiencies
    from . import character_authority_projection as authority_projection
    from . import character_skill_adoptions as skills, character_language_electives as languages
    from . import character_mechanics_projection as projection, character_source_repair as history
    rows = []
    for module, recipe_name in tuple((module, "_CURRENT_INPUT_RECIPE") for module in (
            builder, reconstruction, proficiencies, instruments, abilities, profile, authority,
            equipment, foundation, grants, skills, languages, current_proficiencies, authority_projection)) + (
            (projection, "_QUALIFIED_PREFIX_RECIPE"), (history, None)):
        recipe = (tuple((name, vars(history)[name]) for name in (
            "load_verified_manual_actions", "load_verified_numeric_actions"))
            if recipe_name is None else vars(module)[recipe_name])
        for name, value in recipe:
            if type(value) is FunctionType:
                rows.append((module, name, value, value.__code__, value.__defaults__,
                             value.__kwdefaults__, value.__closure__))
    return tuple(rows)


_QUALIFICATION_BODIES = _capture_qualification_bodies()
_QUALIFICATION_DEFAULTS = tuple(_plain_recipe((function.__defaults__, function.__kwdefaults__,
    tuple(cell.cell_contents for cell in function.__closure__) if function.__closure__ else None))
    for _module, _name, function, *_rest in _QUALIFICATION_BODIES)
_QUALIFICATION_MODULES = tuple({id(row[0]): row[0] for row in _QUALIFICATION_BODIES}.values())


def _ordinary_qualification_bodies():
    if any(type(module) is not ModuleType or any(type(key) is not str for key in vars(module))
           for module in _QUALIFICATION_MODULES):
        return False
    if not all(vars(module).get(name) is function and function.__code__ is code
        and function.__defaults__ is defaults and function.__kwdefaults__ is keywords
        and function.__closure__ is closure
        for module, name, function, code, defaults, keywords, closure in _QUALIFICATION_BODIES):
        return False
    try:
        return all(_plain_recipe((function.__defaults__, function.__kwdefaults__,
            tuple(cell.cell_contents for cell in function.__closure__) if function.__closure__ else None)) == expected
            for (_module, _name, function, *_rest), expected in zip(_QUALIFICATION_BODIES, _QUALIFICATION_DEFAULTS))
    except (TypeError, ValueError, RecursionError):
        return False


def _ordinary_record_policy():
    for kind, declarations in zip(_QUALIFIED_RECORD_KINDS, _QUALIFIED_CLASS_DECLARATIONS):
        namespace = type.__getattribute__(kind, "__dict__")
        # copyreg lazily publishes its native slot-name list on slotted classes.
        # It is bookkeeping, with exactly the already-admitted slot vocabulary.
        slotnames = namespace.get("__slotnames__")
        extra = "__slotnames__" in namespace and not any(name == "__slotnames__" for name, _ in declarations)
        if (extra and (type(slotnames) is not list
                or any(type(name) is not str for name in slotnames)
                or tuple(slotnames) != namespace.get("__slots__"))):
            return False
        if (len(namespace) != len(declarations) + int(extra) or any(type(name) is not str for name in namespace)
                or any(namespace.get(name) is not value for name, value in declarations)):
            return False
    if any(function.__code__ is not code or function.__defaults__ is not defaults
           or function.__kwdefaults__ is not keywords or function.__closure__ is not closure
           for function, code, defaults, keywords, closure in _QUALIFIED_FUNCTION_BODIES):
        return False
    if any(cell.cell_contents is not expected for cell, expected in _QUALIFIED_CLOSURE_BINDINGS):
        return False
    for (module, name), kind, recipe, (declaration, expected) in zip(
            _QUALIFIED_RECORD_BINDINGS, _QUALIFIED_RECORD_KINDS,
            _QUALIFIED_RECORD_RECIPES, _QUALIFIED_FIELD_DECLARATIONS):
        if (vars(module).get(name) is not kind or not _class_recipe_matches(recipe)
                or vars(kind).get("__dataclass_fields__") is not declaration
                or type(declaration) is not dict or len(declaration) != len(expected)):
            return False
        for (actual_name, actual_field), (key, field, field_name, init, field_type) in zip(
                declaration.items(), expected):
            if (actual_name is not key or actual_field is not field
                    or field.name is not field_name or field.init is not init
                    or field._field_type is not field_type):
                return False
    return True


def _record_kinds():
    return _QUALIFIED_RECORD_KINDS


def _detached_fact(value):
    """Admit only stock records/plain containers before established freeze/thaw."""
    if not _ordinary_record_policy():
        raise SourceReadConflict("Qualified record declarations changed.")
    allowed = _record_kinds()
    active = set()
    remaining = 32768

    def check(item, depth=0):
        nonlocal remaining
        remaining -= 1
        if remaining < 0 or depth > 64:
            raise SourceReadConflict("Qualified input exceeds its bounded representation.")
        kind = type(item)
        container = any(kind is candidate for candidate in (dict, list, tuple, set, frozenset))
        record = any(kind is candidate for candidate in allowed)
        if container or record:
            identity = id(item)
            if identity in active:
                raise SourceReadConflict("Cyclic qualified input is unsupported.")
            active.add(identity)
            try:
                if kind is dict:
                    for key, child in item.items():
                        check(key, depth + 1)
                        check(child, depth + 1)
                elif record:
                    for field in fields(item):
                        check(getattr(item, field.name), depth + 1)
                else:
                    for child in item:
                        check(child, depth + 1)
            finally:
                active.remove(identity)
        elif not any(kind is candidate for candidate in (
                type(None), str, bytes, bool, int, float, datetime, date, time,
                timedelta, timezone, PurePosixPath, PureWindowsPath, PosixPath, WindowsPath)):
            raise SourceReadConflict("Custom qualified values retain ordinary evaluation.")
        elif (kind is datetime or kind is time) and item.tzinfo is not None and type(item.tzinfo) is not timezone:
            raise SourceReadConflict("Custom qualified timezones retain ordinary evaluation.")
        # No custom copying or path-conversion protocol is invoked.

    check(value)
    return freeze(value)


class QualifiedCharacterContext:
    def __init__(self, phase, *, preparation=False):
        from .character_current_inputs import _actor
        from flask import has_request_context
        from .character_state_normalization import native_normalization_phase
        normalizing = native_normalization_phase(phase)
        if type(preparation) is not bool or (preparation and (
                has_request_context() or not (phase.purpose == "selected-character-read" or normalizing))):
            raise SourceReadConflict("Preparation qualification requires an actual worker phase.")
        self.preparation = preparation
        from .character_source_reads import SourceReadPhase
        ordinary_state = ((phase.purpose == "ordinary-state-action"
                           and getattr(phase.owner, "_state_action", False))
                          or (normalizing and preparation))
        if (type(phase) is not SourceReadPhase
                or (phase.owner._reserved and not ordinary_state)
                or phase.purpose not in {"selected-character-read", "ordinary-state-action", "state-normalization"}
                or (phase.purpose == "state-normalization" and not (normalizing and preparation))):
            raise SourceReadConflict("Qualified Character context requires an owned selected read.")
        phase.require_open()
        self.phase = phase
        self.actor = _actor()
        self.basis = phase._basis
        self.cache = {}

    def close(self):
        self.cache.clear()
        self.actor = self.basis = self.phase = None

    def resolve(self, key, producer, *, prepare_pages=False):
        from .character_current_inputs import _actor, _ordinary_recipes
        from .systems_service import ordinary_selected_character_phase
        from .character_mechanics_projection import ordinary_qualified_prefix
        phase = self.phase
        if phase is None:
            raise SourceReadConflict("Qualified Character context has closed.")
        phase.require_open()
        actor = _actor()
        if self.preparation:
            from flask import has_request_context
            if has_request_context() or actor is not None or self.actor is not None:
                raise SourceReadConflict("A worker qualification cannot become an HTTP capability.")
        elif (self.actor is None or actor is None or len(actor) != len(self.actor)
                or any(a is not b for a, b in zip(actor[:-1], self.actor[:-1]))
                or actor[-1] != self.actor[-1]):
            raise SourceReadConflict("Qualified Character request ownership changed.")
        if phase._basis is not self.basis or phase._qualified_context is not self:
            raise SourceReadConflict("Qualified Character phase ownership changed.")
        if (not ordinary_selected_character_phase(phase.systems_view())
                or not _ordinary_recipes() or not ordinary_qualified_prefix()
                or not _ordinary_qualification_bodies()
                or not _ordinary_record_policy()):
            return producer()
        prepare_pages = prepare_pages and phase.purpose in {"selected-character-read", "state-normalization"}
        if prepare_pages and (type(key) is not tuple or len(key) != 5
                or type(key[4]) is not list
                or any(type(record) is not _pages.CampaignPageRecord
                       or type(record.page) is not _page_models.Page for record in key[4])):
            return producer()
        try:
            memo_key = key
            if prepare_pages:
                # Admit all supplied fields; authority instead consumes the
                # complete immutable source pages owned by this exact phase.
                _detached_fact(key[4])
                memo_key = (*key[:4], ("complete-phase-source-pages", id(self.basis)))
            identity = _detached_fact((memo_key, phase.systems_view().get_cache_context(
                phase.owner.campaign_slug)))
        except (SourceReadConflict, TypeError, ValueError, RecursionError):
            return producer()
        if identity in self.cache:
            if prepare_pages:
                phase.bind_pages(key[4], sections={"Mechanics", "Items", "Spells"})
            return thaw(self.cache[identity])
        result = producer(True) if prepare_pages else producer()
        # An entered producer is never replayed on representation decline.
        try:
            from .character_source_authority import SourceAuthority
            if type(result) is not tuple or len(result) != 3:
                return result
            authority = result[2]
            if authority is not None and (type(authority) is not SourceAuthority
                    or authority.modifier_history_retention is not None):
                return result
            frozen = _detached_fact(result)
        except (SourceReadConflict, TypeError, ValueError, RecursionError):
            return result
        self.cache[identity] = frozen
        return result


def qualified_character_prefix(service, key, producer, *, prepare_pages=False):
    from .systems_service import PhaseCharacterReadSystemsService
    # Legacy/custom/write contexts acquire no new provider capability probe.
    if type(service) is not PhaseCharacterReadSystemsService:
        return producer()
    phase = service.source_read_phase
    if phase.purpose not in {"selected-character-read", "ordinary-state-action", "state-normalization"}:
        return producer()
    phase.require_open()
    if phase.systems_view() is not service:
        raise SourceReadConflict("Qualified Character reader belongs to another view.")
    context = phase._qualified_context
    return context.resolve(key, producer, prepare_pages=prepare_pages) if context is not None else producer()


_STATE_ACTION = ContextVar("character_state_observation", default=None)

# These aliases are not re-adopted from mutable module bindings at request time.
_HP_RECORD_KINDS = (_models.CharacterRecord, _models.CharacterStateRecord)
_HP_RECORD_RECIPES = tuple(_capture_class_recipe(kind, functions=("__init__",),
    inherited=("__new__", "__getattribute__", "__setattr__", "__delattr__"),
    absent=("__getattr__", "__dict__"), slots=True) for kind in _HP_RECORD_KINDS)
_HP_RECORD_INIT_BODIES = tuple((vars(kind)["__init__"], vars(kind)["__init__"].__code__)
                              for kind in _HP_RECORD_KINDS)


def _capture_checked_hp_provider(functions, receivers, *, systems_service, page_store,
                                 native_provider_methods):
    """Capture the finite native HP recipe during stock app construction.

    This is not provider discovery: no callable is invoked as an admission
    probe, and an extension installed later cannot become a trusted producer.
    """
    from .character_state_service import CharacterStateService
    from .character_models import CharacterRecord, CharacterStateRecord
    from .character_source_authority import SourceAuthority, EffectiveStatus
    from . import character_state_service as state_module
    if (CharacterRecord is not _HP_RECORD_KINDS[0] or CharacterStateRecord is not _HP_RECORD_KINDS[1]
            or not _ordinary_record_policy()):
        return None
    # App-local functions are created just before registration. Class methods
    # additionally must match their earlier trusted module-import declarations.
    try:
        for name, declaration, function, code, defaults, keywords, values, closure, cells in state_module._NATIVE_CHECKED_HP_METHODS:
            actual = (vars(CharacterStateService.update_vitals).get("__wrapped__")
                      if name == "_update_vitals_body" else vars(CharacterStateService).get(name))
            if (actual is not declaration or function.__code__ is not code
                    or function.__defaults__ is not defaults or function.__kwdefaults__ is not keywords
                    or _plain_recipe(tuple((keywords or {}).items())) != _plain_recipe(values)
                    or function.__closure__ is not closure
                    or any(cell.cell_contents is not value for cell, value in cells)):
                return None
        for kind, name, declaration, function, code, defaults, keywords, values, closure, cells in native_provider_methods:
            if (vars(kind).get(name) is not declaration or function.__code__ is not code
                    or function.__defaults__ is not defaults or function.__kwdefaults__ is not keywords
                    or _plain_recipe(tuple((keywords or {}).items())) != _plain_recipe(values)
                    or function.__closure__ is not closure
                    or any(cell.cell_contents is not value for cell, value in cells)):
                return None
    except (TypeError, ValueError, RecursionError):
        return None
    method_names = ("current_authority", "_require_field", "update_vitals",
                    "_apply_vitals_update", "_apply_final_hp_transition", "_replace_state")
    methods = tuple((name, vars(CharacterStateService)[name]) for name in method_names)
    body = vars(methods[2][1]).get("__wrapped__")
    connection = vars(CharacterStateService)["state_store_connection"]
    if type(connection) is not staticmethod or type(body) is not FunctionType:
        return None
    receiver_bindings = []
    all_functions = [*functions, *(function for _name, function in methods), body,
                     connection.__func__, vars(SourceAuthority)["identity"].fget,
                     vars(EffectiveStatus)["is_effective"].fget]
    for receiver, kind, names in receivers:
        if type(receiver) is not kind:
            return None
        receiver_recipe = _capture_class_recipe(kind,
            inherited=("__new__", "__getattribute__", "__setattr__", "__delattr__"),
            absent=("__getattr__",), getsets=("__dict__",))
        if receiver_recipe is None:
            return None
        aliases = tuple((name, vars(kind).get(name)) for name in names)
        if any(name in vars(receiver) for name in names):
            return None
        receiver_bindings.append((receiver, kind, receiver_recipe, aliases))
        all_functions.extend(function.__func__ if type(function) is staticmethod else function
                             for _name, function in aliases)
    aliases = tuple((name, vars(state_module).get(name)) for name in (
        "deepcopy", "is_dnd_5e_system", "is_xianxia_system", "validate_state"))
    all_functions.extend(function for _name, function in aliases)
    if any(type(function) is not FunctionType for function in all_functions):
        return None
    try:
        bodies = tuple((function, function.__code__, function.__defaults__, function.__kwdefaults__,
            function.__closure__, _plain_recipe((function.__defaults__, function.__kwdefaults__)),
            tuple((cell, cell.cell_contents) for cell in function.__closure__ or ()))
            for function in all_functions)
    except (TypeError, ValueError, RecursionError):
        return None
    service_recipe = _capture_class_recipe(CharacterStateService,
        inherited=("__new__", "__getattribute__", "__setattr__", "__delattr__"),
        absent=("__getattr__",), getsets=("__dict__",))
    record_recipes = tuple(zip(_HP_RECORD_KINDS, _HP_RECORD_RECIPES))
    return (functions[0], bodies, tuple(receiver_bindings), methods, body, connection,
            service_recipe, record_recipes, aliases, (systems_service, page_store))


def _checked_hp_bindings(service, recipe):
    from flask import current_app
    from . import character_state_service as state_module
    from .character_state_service import CharacterStateService
    from .character_current_inputs import _ordinary_recipes
    from .character_read_catalogs import _COPY_FUNCTION
    if (type(service) is not CharacterStateService or type(recipe) is not tuple or len(recipe) != 10
            or not _class_recipe_matches(recipe[6]) or not _ordinary_recipes()
            or not _ordinary_record_policy() or not _ordinary_qualification_bodies()
            or _models.CharacterRecord is not _HP_RECORD_KINDS[0]
            or _models.CharacterStateRecord is not _HP_RECORD_KINDS[1]
            or any(function.__code__ is not code for function, code in _HP_RECORD_INIT_BODIES)):
        return False
    provider, bodies, receivers, methods, body, connection, _service, records, aliases, providers = recipe
    extensions = current_app.extensions
    if (vars(service).get("authority_provider") is not provider
            or extensions.get("_native_character_state_authority_provider") is not provider
            or extensions.get("_native_checked_hp_authority_recipe") is not recipe
            or extensions.get("character_state_service") is not service
            or extensions.get("character_repository") is not receivers[0][0]
            or extensions.get("repository_store") is not receivers[1][0]
            or extensions.get("systems_service") is not providers[0]
            or extensions.get("campaign_page_store") is not providers[1]
            or vars(service).get("state_store") is not extensions.get("character_state_store")
            or vars(state_module).get("deepcopy") is not _COPY_FUNCTION
            or any(vars(state_module).get(name, builtin) is not builtin
                   for name, builtin in (("dict", dict), ("int", int), ("str", str), ("bool", bool)))
            or vars(CharacterStateService).get("state_store_connection") is not connection
            or "state_store_connection" in vars(service)
            or any(vars(state_module).get(name) is not value for name, value in aliases)):
        return False
    if (vars(methods[2][1]).get("__wrapped__") is not body
            or any(name in vars(service) or vars(CharacterStateService).get(name) is not function
                   for name, function in methods)
            or any(not _class_recipe_matches(record_recipe) for _kind, record_recipe in records)):
        return False
    for receiver, kind, receiver_recipe, names in receivers:
        if type(receiver) is not kind or not _class_recipe_matches(receiver_recipe) or any(name in vars(receiver)
                or vars(kind).get(name) is not function for name, function in names):
            return False
    if not _stock_provider(extensions.get("systems_service"),
                           page_store=extensions.get("campaign_page_store")):
        return False
    try:
        return all(function.__code__ is code and function.__defaults__ is defaults
            and function.__kwdefaults__ is keywords and function.__closure__ is closure
            and _plain_recipe((defaults, keywords)) == default_values
            and all(cell.cell_contents is value for cell, value in cells)
            for function, code, defaults, keywords, closure, default_values, cells in bodies)
    except (TypeError, ValueError, RecursionError):
        return False


def _begin_checked_hp_authority(service, record, *, hp_values, excluded_values, clear_temp_hp):
    """Admit before the first provider; custom inputs retain native evaluation."""
    from flask import current_app
    from threading import get_ident
    from .character_models import CharacterRecord, CharacterStateRecord
    from .character_store import source_writer_reserved
    from .db import get_db
    observation = _STATE_ACTION.get()
    if (observation is None or observation.service is not service or observation.record is not record
            or observation.closed or observation.declined or observation.phase is not None
            or observation.thread != get_ident()
            or not any(value is not None for value in hp_values[:2])
            or any(type(value) not in (type(None), int, str) for value in hp_values)
            or any(value is not None for value in excluded_values)
            or type(clear_temp_hp) is not bool):
        return None
    recipe = current_app.extensions.get("_native_checked_hp_authority_recipe")
    if (not _checked_hp_bindings(service, recipe) or not source_writer_reserved(get_db())
            or type(record) is not _HP_RECORD_KINDS[0]
            or type(record.state_record) is not _HP_RECORD_KINDS[1]):
        return None
    try:
        # SourceAuthority.identity is not a deep immutability certificate.
        # Admit the real record's bounded native representation before copying.
        key = _detached_fact((record.definition, record.state_record.state,
                              record.state_record.revision, record.committed_revision))
    except (SourceReadConflict, TypeError, ValueError, RecursionError):
        return None
    observation.hp_recipe, observation.hp_original = recipe, key
    return observation


def _consume_checked_hp_authority(service, record, state):
    observation = _STATE_ACTION.get()
    if observation is None or observation.service is not service or observation.hp_claim is None:
        return None
    claim, observation.hp_claim = observation.hp_claim, None  # One consumer, including declines.
    # HP zero can enter the automatic Avatar-end producer. That entire branch
    # retains ordinary authority evaluation and its existing error order.
    vitals = state.get("vitals") if type(state) is dict else None
    if type(vitals) is not dict or type(vitals.get("current_hp")) is not int or vitals["current_hp"] <= 0:
        return None
    authority, identity, detached, phase, basis = claim
    if (observation.closed or observation.declined or record is not observation.record
            or observation.phase is not phase or phase._basis is not basis
            or not _checked_hp_bindings(service, observation.hp_recipe)):
        raise SourceReadConflict("Checked HP authority ownership or recipe changed.")
    observation._check_final_bindings()
    phase.require_open()
    from .character_store import source_writer_reserved
    if (not source_writer_reserved(phase.owner.connection)
            or observation.key != observation.hp_original
            or authority is not observation.hp_issued or authority.identity != identity
            or _detached_fact(authority) != detached):
        raise SourceReadConflict("Checked HP authority or original record changed.")
    # Complete current basis/history/Systems proof, never an epoch-only guard.
    phase._fresh_guard(phase._basis, tuple(phase._readset.values()))
    observation._check_final_bindings()
    if (not _checked_hp_bindings(service, observation.hp_recipe)
            or phase._basis is not basis or authority.identity != identity
            or _detached_fact(authority) != detached):
        raise SourceReadConflict("Checked HP authority changed during its guard.")
    return authority


class _StateActionObservation:
    """Lazy, original-record authority within one captured state reservation.

    One admitted HP field check can supply the adjacent proposed state
    validation. Stock Notes and absolute Vitals may recheck the exact issued
    authority against current inputs before the final raw guard. Equivalent
    qualification is shared by the existing prefix context. No positive fact survives
    the first store write or an exceptional action exit.
    """

    def __init__(self, service, record, *, recheck_issued_authority=False):
        from threading import get_ident
        self.service, self.record = service, record
        self.service_id = id(service)
        self.thread = get_ident()
        self.owner = self.phase = self.scope = None
        self.key = self.actor = self.policy = self.authority = None
        self.notes_authority = None
        self.recheck_issued_authority = recheck_issued_authority
        self.provider = None
        self.hp_recipe = self.hp_original = self.hp_issued = self.hp_claim = None
        self.entered = False
        self.declined = self.closed = False

    def resolve(self, record, *, campaign, systems_service, page_store, producer):
        from threading import get_ident
        from .character_current_inputs import _actor, _ordinary_recipes
        from .character_source_reads import SourceReadOwner, SourceReadUnavailable
        from .db import get_db
        if self.closed or self.thread != get_ident():
            raise SourceReadConflict("State observation ownership has ended.")
        if self.declined:
            return producer(None)
        actor = _actor()
        native = (actor is not None and _ordinary_recipes() and _ordinary_qualification_bodies()
                  and _stock_provider(systems_service, page_store=page_store))
        if self.phase is None and not native:
            self.declined = True
            return producer(None)
        if not native:
            raise SourceReadConflict("State source provider changed during the action.")
        try:
            key = _detached_fact((record.definition, record.state_record.state,
                                  record.state_record.revision, record.committed_revision))
            original = _detached_fact((self.record.definition, self.record.state_record.state,
                                       self.record.state_record.revision, self.record.committed_revision))
        except (SourceReadConflict, TypeError, ValueError, RecursionError):
            if self.phase is not None:
                raise SourceReadConflict("State original record representation changed.")
            self.declined = True
            return producer(None)
        if key != original:
            raise SourceReadConflict("State observation received another original record.")
        if self.phase is None:
            self.owner = SourceReadOwner._after_state_action_reserve(
                get_db(), record.definition.campaign_slug, record.definition.character_slug)
            self.scope = self.owner.open_phase("ordinary-state-action", systems_service=systems_service,
                                               campaign=campaign, record=record)
            try:
                self.phase = self.scope.__enter__()
                self.entered = True
            except SourceReadUnavailable:
                # Construction declined before any numeric producer entered.
                # The caller's writer reservation remains owned and untouched.
                self.owner.close()
                self.owner = self.scope = None
                self.declined = True
                return producer(None)
            self.phase._qualified_context = QualifiedCharacterContext(self.phase)
            self.actor, self.key = actor, key
            self.policy = systems_service, page_store
            self.provider = vars(self.service).get("authority_provider")
        else:
            self.phase.require_open()
            if (key != self.key or any(a is not b for a, b in zip(self.actor[:-1], actor[:-1]))
                    or self.actor[-1] != actor[-1]
                    or systems_service is not self.policy[0] or page_store is not self.policy[1]):
                raise SourceReadConflict("State observation inputs or actor changed.")
            # Fresh uncached basis, complete history and Systems readset under
            # the still-held writer reservation, before consuming a prior result.
            self.phase._fresh_guard(self.phase._basis, tuple(self.phase._readset.values()))
        from .committed_source_store import native_notes_history_mappings
        with native_notes_history_mappings(self.phase):
            result = producer(self.phase)
        if self.hp_recipe is not None and self.hp_issued is None:
            self.hp_issued = result
        if self.recheck_issued_authority:
            from flask import current_app
            from .character_source_authority import SourceAuthority

            self.recheck_issued_authority = False
            recipe = current_app.extensions.get("_native_checked_hp_authority_recipe")
            if type(result) is SourceAuthority and _checked_hp_bindings(self.service, recipe):
                try:
                    self.authority = (result, _detached_fact(result), recipe)
                except (SourceReadConflict, TypeError, ValueError, RecursionError):
                    pass  # Unsupported representations retain the ordinary provider recheck.
        return result

    def recheck_authority(self, record, authority):
        from flask import request
        from .prepared_character_writes import _native_notes_policies

        claim, self.authority = self.authority, None
        if claim is None or self.closed or self.declined or self.phase is None or self.record is not record:
            return False
        issued, contents, recipe = claim
        if authority is not issued or not _checked_hp_bindings(self.service, recipe):
            return False
        self._check_final_bindings()
        if _detached_fact(issued) != contents:
            raise SourceReadConflict("Issued Character authority changed during validation.")
        if request.endpoint == "character_session_notes" and _native_notes_policies(self.service):
            # The stock Notes action reaches the existing full source guard
            # immediately before its store write, under this same reservation.
            self.notes_authority = claim
            return True
        self.phase._fresh_guard(self.phase._basis, tuple(self.phase._readset.values()))
        self._check_final_bindings()
        if not _checked_hp_bindings(self.service, recipe) or _detached_fact(issued) != contents:
            raise SourceReadConflict("Issued Character authority changed during its recheck.")
        return True

    def bind_checked_hp(self, authority):
        from .character_source_authority import SourceAuthority
        if (self.hp_recipe is None or self.phase is None or self.closed or self.declined
                or type(authority) is not SourceAuthority or authority is not self.hp_issued):
            return
        if not _checked_hp_bindings(self.service, self.hp_recipe):
            raise SourceReadConflict("Checked HP provider changed during field validation.")
        self._check_final_bindings()
        try:
            detached = _detached_fact(authority)
        except (SourceReadConflict, TypeError, ValueError, RecursionError):
            return  # No producer is skipped for an unsupported returned representation.
        self.hp_claim = (authority, authority.identity, detached, self.phase, self.phase._basis)

    def _check_final_bindings(self):
        from threading import get_ident
        from flask import current_app
        from .character_current_inputs import _actor, _ordinary_recipes
        actor = _actor()
        extensions = current_app.extensions
        if (self.thread != get_ident() or actor is None
                or len(actor) != len(self.actor)
                or any(a is not b for a, b in zip(actor[:-1], self.actor[:-1]))
                or actor[-1] != self.actor[-1]
                or vars(self.service).get("authority_provider") is not self.provider
                or extensions.get("systems_service") is not self.policy[0]
                or extensions.get("campaign_page_store") is not self.policy[1]
                or not _ordinary_recipes()
                or not _ordinary_qualification_bodies()
                or not _stock_provider(self.policy[0], page_store=self.policy[1])
                or _detached_fact((self.record.definition, self.record.state_record.state,
                    self.record.state_record.revision, self.record.committed_revision)) != self.key):
            raise SourceReadConflict("State observation ownership or recipe changed before saving.")

    def close(self, *exc, _before_write=False):
        if self.closed:
            return
        self.closed = True
        try:
            if self.scope is not None and self.phase is not None:
                if _before_write:
                    try:
                        self._check_final_bindings()
                    except BaseException:
                        import sys
                        self.scope.__exit__(*sys.exc_info())
                        raise
                self.scope.__exit__(*(exc or (None, None, None)))
                if _before_write:
                    self._check_final_bindings()
                    if self.notes_authority is not None:
                        issued, contents, recipe = self.notes_authority
                        from .prepared_character_writes import _native_notes_policies
                        if (not _native_notes_policies(self.service) or not _checked_hp_bindings(self.service, recipe)
                                or _detached_fact(issued) != contents):
                            raise SourceReadConflict("Issued Notes authority changed before saving.")
                    self.owner.before_state_write()
        finally:
            if self.owner is not None:
                self.owner.close()
            self.authority = self.actor = self.key = self.policy = None
            self.notes_authority = None
            self.phase = self.scope = self.record = self.service = None
            self.provider = None
            self.hp_recipe = self.hp_original = self.hp_issued = self.hp_claim = None

    def before_write(self):
        # Finish invalidates every live cache and performs the final raw guard.
        # No caller-owned transaction is committed or rolled back here.
        self.close(_before_write=True)


@contextmanager
def ordinary_state_action_observation(service, record, *, enabled, recheck_issued_authority=False):
    import sys
    observation = (_StateActionObservation(service, record, recheck_issued_authority=recheck_issued_authority)
                   if enabled else None)
    token = _STATE_ACTION.set(observation)
    try:
        yield
    except BaseException as error:
        if observation is not None:
            observation.close(*sys.exc_info())
        if observation is not None and observation.entered and isinstance(error, SourceReadConflict):
            from .character_store import CharacterStateConflictError
            raise CharacterStateConflictError(str(error)) from error
        raise
    else:
        if observation is not None:
            observation.close()
    finally:
        _STATE_ACTION.reset(token)


def has_state_action_observation(service):
    observation = _STATE_ACTION.get()
    return observation is not None and observation.service_id == id(service)


def can_reuse_checked_resource_authority(service, authority):
    """Reuse only the adjacent native pool check, before any state mutation."""
    from flask import current_app
    from .character_source_authority import SourceAuthority
    from .character_state_service import CharacterStateService, _RESOURCE_AUTHORITY_METHODS
    observation = _STATE_ACTION.get()
    if (type(service) is not CharacterStateService or type(authority) is not SourceAuthority
            or observation is None or observation.service is not service
            or observation.closed or observation.declined or observation.phase is None):
        return False
    provider = vars(service).get("authority_provider")
    if (provider is not current_app.extensions.get("_native_character_state_authority_provider")
            or provider is not observation.provider):
        return False
    for name, function, code in _RESOURCE_AUTHORITY_METHODS:
        if (name in vars(service) or vars(CharacterStateService).get(name) is not function
                or function.__code__ is not code):
            return False
    observation.phase.require_open()
    return True


def state_action_authority(service, record, *, campaign, systems_service, page_store, producer):
    observation = _STATE_ACTION.get()
    if observation is not None and observation.closed and observation.service_id == id(service):
        raise SourceReadConflict("State observation already crossed its write boundary.")
    if observation is None or observation.service is not service:
        return producer(None)
    return observation.resolve(record, campaign=campaign, systems_service=systems_service,
                               page_store=page_store, producer=producer)


def before_state_observation_write(service):
    observation = _STATE_ACTION.get()
    if observation is not None and observation.service is service:
        observation.before_write()


def recheck_state_action_authority(service, record, proposed, authority):
    from flask import request

    observation = _STATE_ACTION.get()
    if observation is None or observation.service is not service or observation.authority is None:
        return False
    if request.endpoint == "character_session_vitals":
        vitals = proposed.get("vitals") if type(proposed) is dict else None
        if type(vitals) is not dict or type(vitals.get("current_hp")) is not int or vitals["current_hp"] <= 0:
            return False
    return observation.recheck_authority(record, authority)
