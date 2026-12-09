"""Connection-owned external facts for one native Character read phase.

These are private, nonpersisted lifetimes. Models, authority, custody and
positive issuances are deliberately outside the immutable source cache.
"""
from __future__ import annotations

from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from dataclasses import fields, is_dataclass
from datetime import datetime, date, time, timedelta, timezone
from pathlib import PurePath
from sqlite3 import Row
from typing import Any
from weakref import WeakSet

import flask

from . import db as _db
from ._native_read_policy import _capture_function_recipe, _function_recipe_matches


class SourceReadConflict(RuntimeError):
    """A source phase cannot establish its required ownership or freshness."""


class SourceReadUnavailable(SourceReadConflict):
    """Predispatch missing-library fallback; never retry completed work."""


class SourceReadBasisChanged(SourceReadConflict):
    """An independent observation differs from the facts used by a source reader."""


_OWNED_READ = object()
_RESERVED_READ = object()
_HISTORY_READ_PHASE = ContextVar("character_history_read_phase", default=None)
_HISTORY_POINT_READ_MIN_GENERATIONS = 128
_SCALAR_FACT_TYPES = (str, bytes, bool, int, datetime, date, time, timedelta, timezone)
_SEQUENCE_FACT_TYPES = (tuple, list, set, frozenset)


def _measure_source_read_component(purpose, component):
    """Fixed request-only spans; offline and other purposes retain no-op timing."""
    if type(purpose) is not str or purpose not in ("roster-card-read", "selected-character-read"):
        return nullcontext()
    from flask import has_request_context
    if not has_request_context():
        return nullcontext()
    from .character_read_diagnostics import measure_character_read_component
    prefix = "roster" if purpose == "roster-card-read" else "selected"
    return measure_character_read_component(f"{prefix}-{component}")


def _measure_source_phase_component(phase, component):
    # Read the original native instance dictionary without invoking extension
    # purpose properties or __getattribute__. Custom phases stay unmeasured.
    if (type(phase) is not _NATIVE_SOURCE_READ_PHASE
            or vars(_NATIVE_SOURCE_READ_PHASE).get("__dict__") is not _NATIVE_SOURCE_PHASE_DICT):
        return nullcontext()
    purpose = _NATIVE_SOURCE_PHASE_DICT.__get__(phase, _NATIVE_SOURCE_READ_PHASE).get("purpose")
    return _measure_source_read_component(purpose, component)


def _require_app_connection(connection):
    if not flask.has_app_context() or getattr(flask.g, "db_connection", None) is not connection:
        raise SourceReadConflict("Source reads require the application's exact current connection.")
    if _db.get_db() is not connection:  # Also refuse a previously quarantined handle.
        raise SourceReadConflict("Source connection ownership is unavailable.")


class PhaseRepositoryStore:
    """A detached one-campaign view, never a live repository reload owner."""

    def __init__(self, phase):
        self.source_read_phase = phase
        self.page_store = phase.page_store()

    def get(self):
        phase = self.source_read_phase
        phase.require_open()
        from .repository import Repository
        return Repository({phase.owner.campaign_slug: phase.campaign()}, phase.page_store())


def freeze(value):
    """Preserve types and order without JSON coercion or mutable aliases."""
    kind = type(value)
    if kind is float:
        return ("float", value.hex())
    if value is None or kind in _SCALAR_FACT_TYPES:
        return ("scalar", kind, value)
    if isinstance(value, PurePath):
        return ("path", kind, str(value))
    if kind is dict:
        return ("dict", tuple((freeze(k), freeze(v)) for k, v in value.items()))
    if kind in _SEQUENCE_FACT_TYPES:
        return ("sequence", kind, tuple(freeze(v) for v in value))
    if is_dataclass(value) and not isinstance(value, type):
        return ("record", kind, tuple((f.name, f.init, freeze(getattr(value, f.name)))
                                      for f in fields(value)))
    raise SourceReadConflict("Unsupported mutable source fact type.")


def thaw(value):
    tag = value[0]
    if tag == "scalar":
        return value[2]
    if tag == "ordered-history":
        return value[1]
    if tag == "float":
        return float.fromhex(value[1])
    if tag == "path":
        return value[1](value[2])
    if tag == "dict":
        return {thaw(k): thaw(v) for k, v in value[1]}
    if tag == "sequence":
        return value[1](thaw(v) for v in value[2])
    if tag == "record":
        result = value[1](**{name: thaw(v) for name, init, v in value[2] if init})
        for name, init, v in value[2]:
            if not init:
                object.__setattr__(result, name, thaw(v))
        return result
    raise SourceReadConflict("Unknown immutable source fact tag.")


def phase_of(value):
    phase = getattr(value, "source_read_phase", None)
    if phase is not None:
        phase.require_open()
    return phase


def source_active(systems_service=None, *, phase=None):
    phase = phase if phase is not None else phase_of(systems_service)
    if phase is not None:
        phase.require_open()
        return True
    from .committed_publication import active
    return active()


class SourceReadOwner:
    """Only owned mode may end transactions; reservation belongs to publisher."""

    def __init__(self, connection, campaign_slug, character_slug, *, _mode):
        if _mode is not _OWNED_READ and _mode is not _RESERVED_READ:
            raise SourceReadConflict("Source owner requires an explicit transaction owner.")
        _require_app_connection(connection)
        self.connection = connection
        self.campaign_slug = str(campaign_slug)
        self.character_slug = str(character_slug)
        self._reserved = _mode is _RESERVED_READ
        self._reserved_changes = connection.total_changes if self._reserved else None
        self._open = True
        self._phase = None
        self._failed = False
        self._rollback_failed = False
        self._owned_transaction_active = False
        self._write_started = False
        self._last_guard = None
        self._declined = False
        self.counts = {"phases": 0, "guards": 0, "source_loads": 0}

    @classmethod
    def owned(cls, connection, campaign_slug, character_slug):
        if connection.in_transaction:
            raise SourceReadConflict("Native source reads require an owned transaction boundary.")
        return cls(connection, campaign_slug, character_slug, _mode=_OWNED_READ)

    @classmethod
    def _after_publication_reserve(cls, connection, campaign_slug, character_slug):
        # The sole caller is lexically after publish_update's successful _reserve.
        if not connection.in_transaction:
            raise SourceReadConflict("Publication source reservation is unavailable.")
        return cls(connection, campaign_slug, character_slug, _mode=_RESERVED_READ)

    @classmethod
    def _after_state_action_reserve(cls, connection, campaign_slug, character_slug):
        # Ordinary actions have captured their durable original after BEGIN
        # IMMEDIATE. This capability never grants publication ownership.
        from .character_store import source_writer_reserved
        if not source_writer_reserved(connection):
            raise SourceReadConflict("State action source reservation is unavailable.")
        owner = cls(connection, campaign_slug, character_slug, _mode=_RESERVED_READ)
        owner._state_action = True
        return owner

    def require_live(self):
        if not self._open or self._failed or self._write_started:
            raise SourceReadConflict("Native source owner is no longer usable.")
        _require_app_connection(self.connection)
        if self._reserved and self.connection.total_changes != self._reserved_changes:
            self._failed = True
            raise SourceReadConflict("Reserved source reads encountered a database write.")

    def _rollback_owned(self):
        if self._rollback_failed:
            from .source_transaction import SourceReadConnectionFatal
            raise SourceReadConnectionFatal("Source rollback already failed; connection requires disposal.")
        try:
            from .source_transaction import rollback_source_read_connection
            rollback_source_read_connection(self.connection)
            self._owned_transaction_active = False
        except BaseException:
            self._failed = True
            self._rollback_failed = True
            raise

    @contextmanager
    def open_phase(self, purpose, *, systems_service, campaign, record=None):
        self.require_live()
        if self._phase is not None:
            raise SourceReadConflict("Positive issuers cannot nest an owned source phase.")
        connection = self.connection
        if self._reserved:
            if not connection.in_transaction:
                raise SourceReadConflict("Publication lost its source reservation.")
        elif connection.in_transaction:
            raise SourceReadConflict("Unowned ambient source transaction.")
        begun = False
        phase = None
        primary = None
        try:
            with _measure_source_read_component(purpose, "phase-open"):
                if not self._reserved:
                    begun = True
                    self._owned_transaction_active = True
                    connection.execute("BEGIN")
                phase = SourceReadPhase(self, purpose, systems_service, campaign, record)
                self._phase = phase
                self.counts["phases"] += 1
            history_token = _HISTORY_READ_PHASE.set(phase)
            try:
                yield phase
            finally:
                _HISTORY_READ_PHASE.reset(history_token)
            with _measure_source_read_component(purpose, "phase-finish"):
                phase.finish()
        except BaseException as exc:
            primary = exc
            if not isinstance(exc, SourceReadUnavailable) or self._reserved:
                self._failed = True
            raise
        finally:
            with _measure_source_read_component(purpose, "phase-cleanup"):
                cleanup = []
                try:
                    if phase is not None:
                        phase.invalidate()
                except BaseException as exc:
                    cleanup.append(exc)
                try:
                    if begun and not self._rollback_failed and self._owned_transaction_active:
                        self._rollback_owned()
                except BaseException as exc:
                    cleanup.append(exc)
                finally:
                    self._phase = None
                if cleanup:
                    self._failed = True
                    from .source_transaction import SourceReadConnectionFatal
                    fatal = next((error for error in cleanup if isinstance(error, SourceReadConnectionFatal)), None)
                    if fatal is not None:
                        others = ([primary] if primary is not None else []) + [error for error in cleanup if error is not fatal]
                        if fatal.__cause__ is not None:
                            others.append(fatal.__cause__)
                        if others:
                            raise fatal from BaseExceptionGroup("Source read primary and cleanup failures", others)
                        raise fatal
                    if primary is not None:
                        details = list(cleanup)
                        if primary.__cause__ is not None:
                            details.append(primary.__cause__)
                        raise primary from BaseExceptionGroup("Source read cleanup failures", details)
                    if len(cleanup) == 1:
                        raise cleanup[0]
                    raise BaseExceptionGroup("Source read cleanup failures", cleanup)

    def before_publication_write(self):
        self.require_live()
        if self._phase is not None:
            raise SourceReadConflict("A source view is still open before publication.")
        self._write_started = True
        self._open = False
        self._last_guard = None

    def before_state_write(self):
        if not getattr(self, "_state_action", False):
            raise SourceReadConflict("State action ownership is unavailable.")
        self.before_publication_write()

    def checkpoint(self):
        """Fresh post-callback guard, never a reusable positive admission."""
        self.require_live()
        if self._declined:
            if self._phase is not None or self.connection.in_transaction:
                raise SourceReadConflict("Unphased fallback left an unknown read transaction.")
            return  # Existing unphased checks apply; no phase proof is claimed.
        if self._phase is not None or self._last_guard is None:
            raise SourceReadConflict("Native issuance lacks a completed source phase.")
        phase, basis, reads = self._last_guard
        phase._fresh_guard(basis, reads)

    def close(self):
        self._open = False
        self._last_guard = None
        phase, self._phase = self._phase, None
        if phase is not None:
            phase.invalidate()


def _history_basis(rows):
    if type(rows) is list and rows and type(rows[0]) is Row:
        columns = rows[0].keys()
        if (columns and len({name.casefold() for name in columns}) == len(columns)
                and all(type(row) is Row and row.keys() == columns for row in rows)):
            return tuple(columns), tuple(tuple(row) for row in rows)

    # Preserve dict(row) for ambiguous aliases and alternate cursor adapters.
    # Equivalent mappings and SQLite rows must compare equally at close.
    mappings = [dict(row) for row in rows]
    if mappings:
        columns = tuple(mappings[0])
        if all(all(type(key) is str for key in row) and tuple(row) == columns for row in mappings):
            return columns, tuple(tuple(row.values()) for row in mappings)
    return mappings


def _freeze_ordered_history(history):
    # Plain SQLite integers, text, blobs and NULL compare exactly by value.
    # Floats, bools and custom rows need the ordinary typed representation.
    if type(history) is tuple and len(history) == 2:
        columns, rows = history
        if (type(columns) is tuple and columns and all(type(name) is str for name in columns)
                and type(rows) is tuple and all(
                    type(row) is tuple and len(row) == len(columns)
                    and all(value is None or (kind := type(value)) is int or kind is str or kind is bytes
                            for value in row)
                    for row in rows)):
            return ("ordered-history", history)
    return freeze(history)


def _freeze_character_source_basis(basis):
    if (type(basis) is not dict or "character_history" not in basis
            or not all(type(key) is str for key in basis)):
        return freeze(basis)
    return ("dict", tuple(
        (freeze(key), _freeze_ordered_history(value) if key == "character_history" else freeze(value))
        for key, value in basis.items()
    ))


def _can_use_history_point_reads(connection, campaign, character):
    from .character_reconstruction_authority import ordinary_reconstruction_verifier
    from .committed_character_publication import _can_reuse_verified_pair
    from .committed_publication import (
        character_api_campaign_request, character_browser_campaign_request, session_passive_score_read_request,
    )
    from .committed_source_store import _ordinary_history_yaml
    from .db import get_db

    phase = _HISTORY_READ_PHASE.get()
    return (type(phase) is _NATIVE_SOURCE_READ_PHASE and phase._open and not phase.owner._reserved
            and phase.owner._phase is phase and phase.owner.connection is connection
            and phase.owner.campaign_slug == campaign and phase.owner.character_slug == character
            and phase.purpose in {"selected-character-read", "roster-card-read"}
            and any(key == ("scalar", str, "character_history") and value[0] == "ordered-history"
                    and len(value[1][1]) >= _HISTORY_POINT_READ_MIN_GENERATIONS
                    for key, value in phase._basis[1])
            and (character_browser_campaign_request(campaign) or character_api_campaign_request(campaign)
                 or session_passive_score_read_request(campaign))
            and get_db() is connection and connection.in_transaction and connection.total_changes == phase._initial_changes
            and _can_reuse_verified_pair(connection) and _ordinary_history_yaml()
            and ordinary_reconstruction_verifier())


class SourceReadPhase:
    def __init__(self, owner, purpose, service, campaign, record):
        self.owner = owner
        self.purpose = str(purpose)
        self._open = True
        self._finished = False
        self._cache = {}
        self._readset = {}
        self._catalog_eligibility = {}
        self._read_catalog_inputs = WeakSet()
        self._service = service
        self._campaign_path = None
        self._basis = None
        self._roster_projections = None
        self._initial_changes = owner.connection.total_changes
        try:
            if campaign is not None and campaign.slug != owner.campaign_slug:
                raise SourceReadConflict("Source campaign ownership differs.")
            from pathlib import Path
            # The path supplies existing hydration roots only, never file content.
            self._campaign_path = Path(service.repository_store.campaigns_dir) / owner.campaign_slug / "campaign.yaml"
            basis = self._observe_basis()
            self._basis = _freeze_character_source_basis(basis)
            if not owner._reserved and self.purpose in {"roster-card-read", "selected-character-read"}:
                self._roster_projections = self._shared_roster_projections(basis["pages"])
            self._page_index = self._index_page_basis(basis)
            from .systems_store import ConnectionReadSystemsStore
            self.store = ConnectionReadSystemsStore(service.store, owner.connection, self)
            previous = owner._last_guard
            if previous is not None:
                if self._basis != previous[1]:
                    raise SourceReadBasisChanged("Source facts changed between native read phases.")
                # Comparison material is never reused as a cache value. Repeat
                # actual reads in the new snapshot before consuming prior
                # issued model facts, even if the revision token is unchanged.
                for method, args, kwargs, observation in previous[2]:
                    if freeze(getattr(self.store, method)(*thaw(args), **thaw(kwargs))) != observation:
                        raise SourceReadConflict("Systems facts changed between native read phases.")
            from .systems_service import PhaseCharacterReadSystemsService
            self._view = PhaseCharacterReadSystemsService(service, self)
            actual_campaign = self._quick_campaign_settings(basis)
            if actual_campaign is None:
                actual_campaign = self.campaign()
            if campaign is not None and any(getattr(campaign, key) != getattr(actual_campaign, key) for key in (
                    "slug", "title", "summary", "system", "current_session", "source_wiki_root",
                    "player_content_dir", "assets_dir", "systems_library_slug", "systems_source_defaults")):
                raise SourceReadConflict("Supplied campaign differs from captured committed settings.")
            library_slug = self._view.get_campaign_library_slug(owner.campaign_slug)
            if not library_slug or self.store.get_library(library_slug) is None:
                raise SourceReadUnavailable("Missing Systems library requires unphased initialization.")
            if record is not None:
                self.bind_record(record, retry_if_advanced=self.purpose == "selected-character-read")
        except BaseException:
            self.invalidate()
            raise

    @property
    def connection(self):
        self.require_open()
        return self.owner.connection

    def require_open(self):
        self.owner.require_live()
        if not self._open or not self.owner.connection.in_transaction:
            raise SourceReadConflict("Source phase has ended or lost its snapshot.")

    def resolve(self, namespace, key, loader, *, domain_errors=(), _projection_cache=None):
        self.require_open()
        try:
            cache = self._cache if _projection_cache is None else _projection_cache
            identity = (namespace, freeze(key))
            if identity not in cache:
                cache[identity] = freeze(loader())
                self.owner.counts["source_loads"] += 1
            return thaw(cache[identity])
        except BaseException as exc:
            if not isinstance(exc, domain_errors):
                self.owner._failed = True
            raise

    def store_read(self, method, args, kwargs, loader):
        self.require_open()
        identity = (method, freeze(args), freeze(kwargs))
        result = self.resolve("store", (method, args, kwargs), loader)
        if identity not in self._readset:
            self._readset[identity] = (method, freeze(args), freeze(kwargs), freeze(result))
        return result

    def store_fact_read(self, method, args, kwargs, loader):
        """Private ordinary-store signature; share generic cache and guard identity."""
        self.require_open()
        try:
            identity = ("store", freeze((method, args, kwargs)))
            if identity not in self._cache:
                self._cache[identity] = loader()
                self.owner.counts["source_loads"] += 1
            observation = self._cache[identity]
            from . import systems_feature_read_model as feature_model
            policy = feature_model._plain_catalog_policy()
            previous = self._catalog_eligibility.get(identity)
            if (policy is not None and previous is not None
                    and previous[0] is observation and previous[1] is policy):
                eligible = previous[2]
                with _measure_source_phase_component(self, "catalog-shape-reuse"):
                    pass  # A completed reuse count, not time for the preceding work.
            else:
                with _measure_source_phase_component(self, "catalog-shape-check"):
                    eligible = feature_model._plain_catalog(observation)
                if policy is not None and feature_model._plain_catalog_policy() is policy:
                    self._catalog_eligibility[identity] = (observation, policy, eligible)
            if eligible:
                read_key = (method, freeze(args), freeze(kwargs))
                self._readset.setdefault(read_key, (method, read_key[1], read_key[2], observation))
            # A nonplain catalog stays in the SAME ordinary store cache. The
            # legacy facade consumes it once, registers its post-thaw readset
            # observation and preserves all original constructor callbacks.
            return observation, eligible
        except BaseException:
            self.owner._failed = True
            raise

    def _observe_basis(self):
        from .committed_publication import active, config, _page_row_facts, _source_phase_page_row_facts
        from .committed_character_publication import exact_character
        from .character_native_requalification import source_identity, _audit_prefix
        connection = self.owner.connection
        campaign, character = self.owner.campaign_slug, self.owner.character_slug
        if not active(connection):
            raise SourceReadConflict("Native source phase requires committed activation.")
        settings_source, settings = config(campaign, connection=connection)
        generation = exact_character(campaign, character, connection=connection)
        state = connection.execute("SELECT * FROM character_state WHERE campaign_slug=? AND character_slug=?",
                                   (campaign, character)).fetchone()
        if generation is None or state is None:
            raise SourceReadConflict("Native character generation/state is unavailable.")
        page_facts = _source_phase_page_row_facts(self.owner, campaign, connection=connection,
            config_source=settings_source, settings=settings)
        if page_facts is None:
            page_facts = _page_row_facts(campaign, connection=connection)
        pages = [(dict(row), source) for row, source in page_facts]
        basis = {"config": (settings_source, settings), "generation": generation,
                "state": dict(state), "pages": pages,
                "identity": source_identity(connection, campaign, character),
                "audit": _audit_prefix(connection, campaign, character)}
        if self.purpose in {"selected-character-read", "roster-card-read", "ordinary-state-action", "state-normalization"}:
            # Numeric witnesses read history outside the Systems readset.
            # Capture the column names once and retain every value in revision order.
            history = connection.execute(
                "SELECT * FROM committed_source_generations WHERE campaign_slug=? "
                "AND object_kind='character' AND object_ref=? ORDER BY revision",
                (campaign, character))
            basis["character_history"] = _history_basis(history.fetchall())
        return basis

    def facts(self):
        self.require_open()
        return thaw(self._basis)

    def fact(self, name):
        return self.fact_value(name)

    def fact_value(self, name, *path):
        """Detach a small facet of the already captured, fully guarded basis."""
        self.require_open()
        for key, value in self._basis[1]:
            if thaw(key) == name:
                if path and value[0] == "ordered-history":
                    value = freeze(value[1])
                for part in path:
                    if value[0] == "sequence":
                        value = value[2][part]
                    elif value[0] == "dict":
                        selected = freeze(part)
                        value = next(child for child_key, child in value[1] if child_key == selected)
                    else:
                        raise SourceReadConflict("Unknown source phase facet.")
                return thaw(value)
        raise SourceReadConflict("Unknown source phase fact.")

    def _index_page_basis(self, basis):
        from flask import request
        from .committed_publication import (
            character_browser_campaign_request, character_state_form_request, session_passive_score_read_request,
        )

        slug = self.owner.campaign_slug
        selected_request = self.purpose == "selected-character-read" and (
            (session_passive_score_read_request(slug) and request.endpoint == "campaign_session_dm_view")
            or (character_browser_campaign_request(slug) and request.endpoint == "character_read_view"
                and tuple(request.args.items(multi=True)) == (("page", "notes"),))
        )
        notes_write = (self.purpose == "ordinary-state-action" and character_state_form_request(slug)
                       and request.endpoint == "character_session_notes")
        comparison = (self.purpose == "roster-card-read" and self._roster_projections is not None
                      and character_browser_campaign_request(slug)
                      and request.endpoint == "campaign_play_view" and request.args.get("compare") == "1")
        if (type(self) is _NATIVE_SOURCE_READ_PHASE and (selected_request or notes_write or comparison)
                and self._stock_campaign_projections()
                and all(type(fact) is dict and all(type(key) is str and type(value) in _PAGE_INDEX_SCALARS
                                                  for key, value in fact.items())
                        for pair in basis["pages"] for fact in pair)):
            self.require_open()
            # The opening observation already froze each pair. Keep the same
            # immutable facts without rebuilding the full detached page list.
            pages = dict(self._basis[1])[("scalar", str, "pages")][2]
            return {row["page_ref"]: fact for (row, _), fact in zip(basis["pages"], pages, strict=True)}
        return {row["page_ref"]: freeze((row, source)) for row, source in self.fact("pages")}

    def page_fact(self, ref):
        self.require_open()
        value = self._page_index.get(ref)
        return thaw(value) if value is not None else None

    def page_source(self, ref):
        value = self.page_fact(ref)
        return value[1] if value is not None else None

    def bind_record(self, record, *, retry_if_advanced=False):
        from .character_models import CharacterDefinition, CharacterImportMetadata
        from .committed_source_store import _decode_mapping
        from .auth_store import parse_timestamp
        import json
        generation, state = self.fact("generation"), self.fact("state")
        if (record.definition.campaign_slug != self.owner.campaign_slug
                or record.definition.character_slug != self.owner.character_slug
                or record.state_record.campaign_slug != self.owner.campaign_slug
                or record.state_record.character_slug != self.owner.character_slug):
            raise SourceReadConflict("Supplied native record belongs to a different character.")
        revisions = (record.committed_revision, record.state_record.revision)
        captured = (generation["revision"], state["revision"])
        if (retry_if_advanced and captured != revisions
                and all(type(value) is int for value in revisions)
                and all(current >= prior for current, prior in zip(captured, revisions))):
            raise SourceReadBasisChanged("Character revisions advanced before the source phase opened.")
        if (revisions != captured
                or freeze(record.definition.to_dict()) != freeze(CharacterDefinition.from_dict(
                    _decode_mapping(generation["primary_bytes"])).to_dict())
                or freeze(record.import_metadata.to_dict()) != freeze(CharacterImportMetadata.from_dict(
                    _decode_mapping(generation["secondary_bytes"])).to_dict())
                or record.state_record.updated_at != parse_timestamp(state["updated_at"])
                or record.state_record.updated_by_user_id != state["updated_by_user_id"]
                or freeze(record.state_record.state) != freeze(json.loads(state["state_json"]))):
            raise SourceReadConflict("Supplied native record differs from the captured generation.")

    def character_pages(self, *, sections=None):
        return [record for record in self.page_records(include_body=True, sections=sections)
                if str(record.page.section or "").strip() != "Sessions"]

    def bind_pages(self, supplied, *, sections=None):
        selected = [record for record in supplied or []
                    if sections is None or str(record.page.section or "").strip() in sections]
        actual = self.character_pages(sections=sections)
        if [record.page_ref for record in selected] != [record.page_ref for record in actual]:
            raise SourceReadConflict("Supplied source page membership differs from captured inputs.")
        for record in selected:
            self.bind_page_record(record)
        return actual

    def bind_page_record(self, record):
        """Compare all rule-facing fields, including detached Page projections."""
        self.require_open()
        if record.campaign_slug != self.owner.campaign_slug:
            raise SourceReadConflict("Supplied page belongs to another campaign.")
        if not self._page_record_matches(record):
            raise SourceReadConflict("Supplied page differs from captured source facts.")

    def _page_record_matches(self, record):
        """Comparison only; an unsupported private recipe may stay ordinary."""
        self.require_open()
        include_body = bool(record.page.content_loaded)

        def load_expected():
            return self.page_store().get_page_record(self.owner.campaign_slug, record.page_ref, include_body=include_body)

        shared = self._roster_projections
        if shared is not None and type(record.page_ref) is str and self._stock_campaign_projections():
            expected = self.resolve("expected-page-record", (record.page_ref, include_body), load_expected,
                                    _projection_cache=shared)
        else:
            expected = load_expected()
        def semantic(value):
            if value is None:
                return None
            rendered_only = {"body_html", "html_loaded", "resolved_links", "backlinks"}
            page = {field.name: getattr(value.page, field.name)
                    for field in fields(value.page) if field.name not in rendered_only}
            return (value.campaign_slug, value.page_ref, value.relative_path, value.metadata,
                    value.updated_at, value.body_markdown, page)
        return freeze(semantic(record)) == freeze(semantic(expected))

    def systems_view(self):
        self.require_open()
        return self._view

    def _shared_roster_projections(self, pages):
        from flask import has_request_context, request
        from .committed_publication import (
            character_api_campaign_request, character_browser_campaign_request, session_passive_score_roster_request,
        )

        slug = self.owner.campaign_slug
        if not has_request_context():
            return None
        if self.purpose == "roster-card-read":
            enabled = ((request.endpoint == "api.character_list" and character_api_campaign_request(slug))
                       or (request.endpoint == "campaign_play_view" and request.args.get("compare") == "1"
                           and character_browser_campaign_request(slug)))
        else:
            enabled = session_passive_score_roster_request(slug)
        if not enabled or len(pages) > 512 or any(type(row) is not dict for pair in pages for row in pair):
            return None
        # All facts were proved by this phase. Hold only one bounded generation
        # of the campaign-only input, never a Character or its derived values.
        charge = sum(len(value) * (4 if type(value) is str else 1)
                     for pair in pages for row in pair for value in row.values()
                     if type(value) is str or type(value) is bytes)
        if charge > 12 * 1024 * 1024:
            return None
        sources = tuple(pair for pair in self._basis[1] if pair[0] in {
            ("scalar", str, "config"), ("scalar", str, "pages"),
        })
        connection = self.owner.connection
        repository = self._service.repository_store
        saved = getattr(request, "_cpw_roster_campaign_projections", None)
        if (saved is None or saved[0] is not connection or saved[1] is not repository
                or saved[2] != self._campaign_path or saved[3] != sources):
            saved = request._cpw_roster_campaign_projections = connection, repository, self._campaign_path, sources, {}
        return saved[4]

    def _stock_campaign_projections(self):
        from .campaign_page_store import (
            _native_page_record_mapping, _ordinary_phase_page_projections, _stock_page_memo_providers,
        )
        from .repository_store import _ordinary_wiki_store, _stock_wiki_graph_providers

        repository = self._service.repository_store
        return (type(self) is _NATIVE_SOURCE_READ_PHASE
                and not any(name in vars(self) for name, _recipe in _ROSTER_PHASE_PAGE_PROVIDERS)
                and all(_function_recipe_matches(recipe, vars(type(self)).get(name))
                        for name, recipe in _ROSTER_PHASE_PAGE_PROVIDERS)
                and _ordinary_frozen_record_policy()
                and _ordinary_wiki_store(repository) and _stock_wiki_graph_providers()
                and _native_page_record_mapping(repository.page_store)
                and _stock_page_memo_providers(repository.page_store)
                and _ordinary_phase_page_projections())

    def _quick_campaign_settings(self, basis):
        """The opening Quick check compares settings only. Load the graph on use."""
        import json
        from flask import request
        from . import committed_publication, repository
        from .campaign_page_store import ordinary_equipment_page_phase
        from .db import _InstrumentedConnection

        connection = self.owner.connection
        if (self.owner._reserved or type(connection) is not _InstrumentedConnection
                or not committed_publication.character_quick_source_read_request(self.owner.campaign_slug)
                or request.view_args.get("character_slug") != self.owner.character_slug
                or "campaign" in vars(self)
                or not _function_recipe_matches(_QUICK_CAMPAIGN_RECIPE, vars(type(self)).get("campaign"))
                or not committed_publication._phase_page_providers_current()
                or not committed_publication._page_batch_yaml_policy_matches()
                or not committed_publication._snapshot_connection_supported(connection)
                or not ordinary_equipment_page_phase(self, self.owner.campaign_slug)
                or any(not _function_recipe_matches(recipe, vars(repository).get(name))
                       for name, recipe in _QUICK_GRAPH_PROVIDERS)):
            return None
        # Hydration checks duplicate routes for the whole proved catalog, even
        # for invisible pages. Preserve its ordinary refusal for unusual rows.
        routes = [row["route_slug"] for row, _ in basis["pages"]]
        if any(type(route) is not str for route in routes) or len(set(routes)) != len(routes):
            return None
        # The full graph can also refuse a duplicate visible redirect. Use
        # its normal redirect normalization and defer to it on any collision.
        redirects = set()
        for row, _ in basis["pages"]:
            raw = row["metadata_json"]
            if type(raw) is not str:
                return None
            if '"redirect_from"' not in raw:
                continue
            try:
                metadata = json.loads(raw)
                if type(metadata) is not dict:
                    return None
                page = repository.build_page_from_content(
                    source_path=f"db://{self.owner.campaign_slug}/{row['page_ref']}",
                    default_slug=row["page_ref"], metadata=metadata,
                    body_markdown="", raw_link_targets=[],
                )
                candidates = {repository.slugify(target) for target in page.redirect_from} - {""}
            except (TypeError, ValueError, RecursionError):
                return None
            if not redirects.isdisjoint(candidates):
                return None
            redirects.update(candidates)
        _, settings = self.fact("config")
        path = self._campaign_path
        spec = repository.CampaignConfig(path, settings,
                                        path.parent / settings.get("player_content_dir", "content"),
                                        settings["slug"], ())
        return repository.hydrate_campaign(path, spec, [])

    def campaign(self):
        with _measure_source_phase_component(self, "campaign"):
            self.require_open()
            from .repository import CampaignConfig, hydrate_campaign, build_alias_index, resolve_campaign_links
            from .repository_store import _ordinary_wiki_store, _stock_wiki_graph_providers

            def build():
                settings = self.fact("config")[1]
                spec = CampaignConfig(self._campaign_path, settings,
                                      self._campaign_path.parent / settings.get("player_content_dir", "content"),
                                      settings["slug"], ())
                result = hydrate_campaign(
                    self._campaign_path, spec, self.page_store().list_pages(self.owner.campaign_slug),
                )
                result.alias_index = build_alias_index(result)
                resolve_campaign_links(result)
                return result

            if (self.purpose in {"roster-card-read", "selected-character-read"}
                    and _ordinary_wiki_store(self._service.repository_store) and _stock_wiki_graph_providers()):
                shared = (self._roster_projections if self._roster_projections is not None
                          and self._stock_campaign_projections() else None)
                return self.resolve("campaign-graph", self.owner.campaign_slug, build, _projection_cache=shared)
            return build()

    def page_store(self):
        self.require_open()
        from .campaign_page_store import PhaseCampaignPageStore
        return PhaseCampaignPageStore(self, self._service.repository_store.page_store)

    def page_records(self, *, include_body=True, sections=None):
        with _measure_source_phase_component(self, "pages"):
            self.require_open()
            from .models import page_sort_key
            _, settings = self.fact("config")
            sections = frozenset(sections) if sections is not None else None
            def load():
                page_store = self.page_store()
                scope = {"sections": sections} if sections is not None else {}
                records = page_store.list_page_records(self.owner.campaign_slug, include_body=include_body, **scope)
                return sorted((record for record in records
                               if record.page.published and not record.page.is_deprecated_wiki_overview
                               and record.page.reveal_after_session <= int(settings.get("current_session", 0))),
                              key=lambda record: (*page_sort_key(record.page), record.page_ref))
            shared = (self._roster_projections if self._roster_projections is not None
                      and self._stock_campaign_projections() else None)
            return self.resolve("visible-character-pages", (include_body, sections), load, _projection_cache=shared)

    def finish(self):
        if self._finished:
            self.owner.require_live()
            return
        self.require_open()
        if self.owner.connection.total_changes != self._initial_changes:
            self.owner._failed = True
            raise SourceReadConflict("A source phase performed a database write.")
        expected = self._basis
        reads = tuple(self._readset.values())
        self.invalidate()
        self._fresh_guard(expected, reads, closing_snapshot=True)
        self.owner._last_guard = (self, expected, reads)
        self._finished = True

    def _fresh_guard(self, expected, reads, *, closing_snapshot=False):
        self.owner.require_live()
        connection = self.owner.connection
        owns_cleanup = False
        primary = None
        try:
            if not self.owner._reserved:
                if closing_snapshot:
                    self.owner._rollback_owned()
                elif connection.in_transaction:
                    raise SourceReadConflict("Native postphase guard cannot borrow another transaction.")
                owns_cleanup = True
                self.owner._owned_transaction_active = True
                connection.execute("BEGIN")
            elif not connection.in_transaction:
                raise SourceReadConflict("Native guard lost publication reservation.")
            self.owner.require_live()
            if _freeze_character_source_basis(self._observe_basis()) != expected:
                raise SourceReadBasisChanged("Native source facts changed after the read phase.")
            from .systems_store import ConnectionReadSystemsStore, _fresh_guard_observation
            reader = ConnectionReadSystemsStore(self._service.store, connection, None)
            for method, args, kwargs, observation in reads:
                actual, direct = _fresh_guard_observation(reader, method, args, kwargs)
                if direct:
                    with _measure_source_phase_component(self, "guard-catalog-direct"):
                        pass  # Completed direct observation count, not operation timing.
                if actual != observation:
                    raise SourceReadConflict("Captured Systems facts changed after the read phase.")
            self.owner.counts["guards"] += 1
        except BaseException as exc:
            primary = exc
            self.owner._failed = True
            raise
        finally:
            if owns_cleanup and not self.owner._rollback_failed:
                try:
                    self.owner._rollback_owned()
                except BaseException as cleanup:
                    if primary is not None:
                        details = [primary]
                        if cleanup.__cause__ is not None:
                            details.append(cleanup.__cause__)
                        raise cleanup from BaseExceptionGroup("Source guard primary and cleanup failures", details)
                    raise

    def invalidate(self):
        self._open = False
        self._basis = None
        self._roster_projections = None
        self._page_index = {}
        errors = []
        context = getattr(self, "_qualified_context", None)
        if context is not None:
            context.close()
            self._qualified_context = None
        for catalog in list(self._read_catalog_inputs):
            try:
                catalog.close()
            except BaseException as exc:
                errors.append(exc)
        self._read_catalog_inputs.clear()
        view = getattr(self, "_view", None)
        caches = [self._cache, self._readset, self._catalog_eligibility]
        if view is not None:
            caches.append(view._phase_subsets)
            model = view._feature_read_model
            if model is not None:
                model.close()
            view._feature_read_model = None
        for cache in caches:
            try:
                cache.clear()
            except BaseException as exc:
                errors.append(exc)
        if errors:
            self.owner._failed = True
            if len(errors) == 1:
                raise errors[0]
            raise BaseExceptionGroup("Source cache invalidation failures", errors)


# Capture native diagnostic access before extension configuration. This is not
# source authority or recipe admission and never invokes a phase provider.
_NATIVE_SOURCE_READ_PHASE = SourceReadPhase
_PAGE_INDEX_SCALARS = (str, bytes, int, bool, type(None))
_NATIVE_SOURCE_PHASE_DICT = vars(SourceReadPhase)["__dict__"]

_FROZEN_RECORD_RECIPES = tuple(_capture_function_recipe(function)
                               for function in (freeze, thaw, fields, is_dataclass))
_ROSTER_PHASE_PAGE_PROVIDERS = tuple((name, _capture_function_recipe(vars(SourceReadPhase)[name]))
    for name in ("page_store", "page_fact", "fact", "fact_value"))
from . import repository as _quick_repository
_QUICK_CAMPAIGN_RECIPE = _capture_function_recipe(SourceReadPhase.campaign)
_QUICK_GRAPH_PROVIDERS = tuple((name, _capture_function_recipe(vars(_quick_repository)[name]))
    for name in ("hydrate_campaign", "build_alias_index", "build_page_redirect_index",
                 "build_page_from_content", "resolve_campaign_links", "resolve_link_targets"))


def _ordinary_frozen_record_policy():
    return all(_function_recipe_matches(recipe, function)
               for recipe, function in zip(_FROZEN_RECORD_RECIPES, (freeze, thaw, fields, is_dataclass)))


@contextmanager
def native_source_phase(owner, *, systems_service, campaign, record, purpose):
    """Missing-library dispatch is chosen before any consumer is invoked."""
    if owner._declined:
        owner.require_live()
        if owner._reserved or owner.connection.in_transaction:
            raise SourceReadConflict("Unphased dispatch is unavailable in a reservation.")
        yield None
        return
    entered = False
    try:
        with owner.open_phase(purpose, systems_service=systems_service,
                              campaign=campaign, record=record) as phase:
            entered = True
            yield phase
    except SourceReadUnavailable:
        if entered or owner._reserved or owner._failed:
            raise
        owner._declined = True
        # No model/producer/callback ran. The caller follows its old path once.
        yield None


@contextmanager
def native_character_source_context(record, *, source_read_owner=None, systems_service=None,
                                    campaign=None, purpose="native-consumer", source_read_phase=None,
                                    include_page_records=True):
    """Explicit scope for consumers that need service and page inputs together."""
    if source_read_phase is not None:
        source_read_phase.require_open()
        if source_read_owner is not None and source_read_phase.owner is not source_read_owner:
            raise SourceReadConflict("Read consumer received different phase ownership.")
        source_read_phase.bind_record(record)
        yield (source_read_phase, source_read_phase.systems_view(),
               source_read_phase.character_pages() if include_page_records else None, source_read_phase.owner)
        return  # Read consumers do not finish or issue a nested phase.
    from .db import get_db
    if systems_service is None:
        from .auth import get_systems_service
        systems_service = get_systems_service().character_read_view()
    owned = source_read_owner is None
    owner = source_read_owner if source_read_owner is not None else SourceReadOwner.owned(
        get_db(), record.definition.campaign_slug, record.definition.character_slug)
    try:
        with native_source_phase(owner, systems_service=systems_service, campaign=campaign,
                                 record=record, purpose=purpose) as phase:
            if phase is not None:
                yield phase, phase.systems_view(), phase.character_pages() if include_page_records else None, owner
            else:
                from .character_page_records import list_visible_character_page_records
                if campaign is None:
                    campaign = systems_service._get_campaign(record.definition.campaign_slug)
                pages = list_visible_character_page_records(systems_service.repository_store.page_store,
                    record.definition.campaign_slug, campaign, include_body=True, excluded_sections={"Sessions"})
                yield None, systems_service, pages, owner
    finally:
        if owned:
            owner.close()


class BuilderPhaseReader:
    """Cache-incapable builder helper reader, NEVER an authority/digest service.

    None is the existing builder cache-unavailable capability sentinel. Actual
    semantic reads stay bound to the real phase service. A callable durable
    method preserves the builders' selected-entry re-fetch branch.
    """

    __slots__ = ("_service",)

    def __init__(self, service):
        self._service = service

    @property
    def source_read_phase(self):
        return phase_of(self._service)

    def character_read_view(self):
        self.source_read_phase.require_open()
        return self

    def get_durable_revision(self):
        self.source_read_phase.require_open()
        return None

    def get_builder_static_revision(self, *args, **kwargs):
        self.source_read_phase.require_open()
        return None

    def build_class_feature_progression_for_class_entry(self, *args, **kwargs):
        self.source_read_phase.require_open()
        return self._service.build_class_feature_progression_for_class_entry(*args, **kwargs)

    def build_subclass_feature_progression_for_subclass_entry(self, *args, **kwargs):
        self.source_read_phase.require_open()
        return self._service.build_subclass_feature_progression_for_subclass_entry(*args, **kwargs)

    def collect_attained_deterministic_feature_entries(self, *args, **kwargs):
        self.source_read_phase.require_open()
        return self._service.collect_attained_deterministic_feature_entries(*args, **kwargs)

    def has_unique_class_progression_member(self, *args, **kwargs):
        self.source_read_phase.require_open()
        return self._service.has_unique_class_progression_member(*args, **kwargs)

    def get_cache_context(self, *args, **kwargs):
        self.source_read_phase.require_open()
        return self._service.get_cache_context(*args, **kwargs)

    def get_campaign_library(self, *args, **kwargs):
        self.source_read_phase.require_open()
        return self._service.get_campaign_library(*args, **kwargs)

    def get_campaign_library_slug(self, *args, **kwargs):
        self.source_read_phase.require_open()
        return self._service.get_campaign_library_slug(*args, **kwargs)

    def get_entry_by_slug_for_campaign(self, *args, **kwargs):
        self.source_read_phase.require_open()
        return self._service.get_entry_by_slug_for_campaign(*args, **kwargs)

    def get_entry_for_campaign(self, *args, **kwargs):
        self.source_read_phase.require_open()
        return self._service.get_entry_for_campaign(*args, **kwargs)

    def is_entry_enabled_for_campaign(self, *args, **kwargs):
        self.source_read_phase.require_open()
        return self._service.is_entry_enabled_for_campaign(*args, **kwargs)

    def list_campaign_source_states(self, *args, **kwargs):
        self.source_read_phase.require_open()
        return self._service.list_campaign_source_states(*args, **kwargs)

    def list_enabled_entries_for_campaign(self, *args, **kwargs):
        self.source_read_phase.require_open()
        return self._service.list_enabled_entries_for_campaign(*args, **kwargs)

    def list_entries_for_campaign_source(self, *args, **kwargs):
        self.source_read_phase.require_open()
        return self._service.list_entries_for_campaign_source(*args, **kwargs)

    def search_entries_for_campaign(self, *args, **kwargs):
        self.source_read_phase.require_open()
        return self._service.search_entries_for_campaign(*args, **kwargs)

def builder_source_reader(service):
    if isinstance(service, BuilderPhaseReader) or phase_of(service) is None:
        return service
    return BuilderPhaseReader(service)


# Closed builder interface used by private read preparation; unrelated benign
# class caches do not alter these specific capabilities.
_NATIVE_BUILDER_READ_CLASS = BuilderPhaseReader
_NATIVE_BUILDER_READ_MISSING = object()
_NATIVE_BUILDER_READ_BASES = BuilderPhaseReader.__bases__
_NATIVE_BUILDER_READ_RECIPE = {name: vars(BuilderPhaseReader).get(name, _NATIVE_BUILDER_READ_MISSING) for name in (
    "__init__", "__getattribute__", "_service", "source_read_phase",
    "get_durable_revision", "get_builder_static_revision", "get_cache_context",
    "list_enabled_entries_for_campaign", "get_entry_for_campaign",
    "get_entry_by_slug_for_campaign", "get_campaign_library", "get_campaign_library_slug",
    "list_campaign_source_states", "is_entry_enabled_for_campaign",
    "build_class_feature_progression_for_class_entry",
    "build_subclass_feature_progression_for_subclass_entry",
    "collect_attained_deterministic_feature_entries",
    "has_unique_class_progression_member",
)}
