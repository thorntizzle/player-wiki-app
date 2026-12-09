"""Activated config/page authority. Published content comes from committed generations.

The marker is proved against the exact trusted migration schema. The private
operator transition lives in committed_activation, never in a web route.
The retained index file is observed only to verify its exclusion proof.
"""
from __future__ import annotations

import hashlib
import errno
import json
import logging
from marshal import dumps
import os
import sqlite3
import stat
import sys
from abc import ABCMeta
from contextlib import closing, contextmanager
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Lock
from uuid import uuid4
from functools import lru_cache, wraps
from contextvars import ContextVar
from types import FunctionType, ModuleType

import yaml
from flask import current_app, has_app_context, has_request_context, request
from PIL import Image, ImageFile, ImageSequence

from .db import get_db, _InstrumentedConnection, _InstrumentedCursor
from . import campaign_content_service as _image_content_service
from . import combat_observation_cache as _page_observer
from . import db as _page_mapper_db
from . import input_limits as _image_input_limits
from . import raster_media as _image_raster_media
from . import sqlite_read_proof as _sqlite_reader
from .sqlite_read_proof import (
    BATCH_CONNECTION_RECIPE as _SQLITE_BATCH_RECIPE,
    PROVIDER_BINDINGS as _SQLITE_READ_PROVIDER_BINDINGS,
    SNAPSHOT_FACADE_RECIPE as _SQLITE_SNAPSHOT_RECIPE,
    batch_connection_supported as _stock_batch_connection_supported,
    snapshot_facade_supported as _stock_snapshot_facade_supported,
)
from .campaign_content_service import CampaignContentError
from ._native_read_policy import (
    _capture_class_recipe, _capture_function_recipe, _class_recipe_matches, _function_recipe_matches,
)


_SQLITE_READER_MODULE = _sqlite_reader
_SQLITE_DB_MODULE = _page_mapper_db

COMBAT_COMPATIBILITY_ROSTER_READS = frozenset({
    "campaign_combat_live_state",
    "campaign_combat_status_live_state",
    "campaign_combat_character_view",
    "campaign_combat_character_live_state",
})
WIKI_EDIT_RECOVERY_ENDPOINTS = frozenset({
    "campaign_dm_content_create_player_wiki_page", "campaign_dm_content_update_player_wiki_page",
})
VISIBILITY_EDIT_RECOVERY_ENDPOINT = "campaign_control_panel_update_visibility"
DM_CONTENT_FORM_ENDPOINTS = frozenset({
    "campaign_dm_content_upload_statblock", "campaign_dm_content_update_statblock",
    "campaign_dm_content_update_condition_definition", "campaign_dm_content_update_staged_article",
}) | WIKI_EDIT_RECOVERY_ENDPOINTS | {VISIBILITY_EDIT_RECOVERY_ENDPOINT}


_projection_payload = ContextVar("committed_page_projection", default=None)
_read_snapshot_owner = ContextVar("committed_read_snapshot_owner", default=None)
_preparation_page_scope = ContextVar("committed_preparation_page_scope", default=None)
_play_page_basis_observation = ContextVar("committed_play_page_basis_observation", default=None)
_dm_content_form_read = ContextVar("committed_dm_content_form_read", default=None)
_combat_read_proof = ContextVar("committed_combat_read_proof", default=None)
_source_health_activation_owner = ContextVar("source_health_activation_owner", default=None)
_reconstruction_read_snapshot = ContextVar("reconstruction_read_snapshot", default=None)

_PLAY_PAGE_BASIS_REUSE_ROWS = 64
_PLAY_PAGE_BASIS_REUSE_BYTES = 512 * 1024
_PLAY_PAGE_BASIS_CONNECT = sqlite3.connect
_PLAY_PAGE_OBSERVER_BINDINGS = tuple(
    (name, _capture_function_recipe(vars(_page_observer)[name]))
    for name in ("before_snapshot_read", "native_snapshot_observer")
)


class _ReadSnapshotOwner:
    """Lexical ownership, not admission or a reusable positive health verdict."""

    __slots__ = ("connection", "changes", "active")

    def __init__(self, connection):
        self.connection = connection
        self.changes = connection.total_changes
        self.active = True

    def current(self, connection):
        return (self.active and self.connection is connection
                and connection.in_transaction and self.changes == connection.total_changes)


class _ReconstructionSourceSnapshot(_ReadSnapshotOwner):
    __slots__ = ("campaign_slug", "settings", "systems_identities", "transaction_guard")

    def __init__(self, connection, campaign_slug, transaction_guard):
        super().__init__(connection)
        self.campaign_slug = campaign_slug
        self.settings = None
        self.systems_identities = {}
        self.transaction_guard = transaction_guard

    def current(self, connection):
        return not self.transaction_guard.failed and super().current(connection)


class _CombatReadProof(_ReadSnapshotOwner):
    __slots__ = (
        "verified", "settings", "systems_revisions", "systems_entries", "observation", "snapshot",
        "page_basis", "reserved", "character_pages", "setup_sources",
    )

    def __init__(self, connection, snapshot, *, reserved):
        super().__init__(connection)
        self.verified = False
        self.reserved = reserved
        self.observation = snapshot
        self.snapshot = None
        self.settings = {}
        self.systems_revisions = {}
        self.systems_entries = {}
        self.page_basis = None
        self.character_pages = None
        self.setup_sources = False


@contextmanager
def combat_read_proof(connection, snapshot=None, *, reserved=False):
    """Share source proofs inside one native Combat observation."""
    if (not has_request_context() or _combat_read_proof.get() is not None
            or type(connection) is not _InstrumentedConnection
            or not _snapshot_connection_supported(connection)
            or get_db() is not connection or not connection.in_transaction):
        yield
        return
    campaign_slug = (request.view_args or {}).get("campaign_slug")
    if not _combat_source_request(campaign_slug) or not _native_page_proof(campaign_slug):
        yield
        return
    if reserved:
        from .character_store import source_writer_reserved
        from .source_transaction import current_source_guard as _rules_guard
        if (request.endpoint != "campaign_combat_advance_turn"
                or request.method != "POST" or not source_writer_reserved(connection)
                or _rules_guard(connection) is not None):
            yield
            return
    elif connection.execute("PRAGMA query_only").fetchone()[0] != 1:
        yield
        return

    marker = "combat_read_" + uuid4().hex
    connection.execute("SAVEPOINT " + marker)
    proof = _CombatReadProof(connection, snapshot, reserved=reserved)
    token = _combat_read_proof.set(proof)
    try:
        yield
    finally:
        _combat_read_proof.reset(token)
        if (get_db() is not connection or not connection.in_transaction
                or not _snapshot_connection_supported(connection)
                or (not reserved and (not proof.current(connection)
                    or connection.execute("PRAGMA query_only").fetchone()[0] != 1))):
            raise CommittedSourceConflict("Combat source observation lost its read-only snapshot.")
        try:
            connection.execute("RELEASE " + marker)
        except sqlite3.Error as error:
            raise CommittedSourceConflict("Combat source observation lost its read-only snapshot.") from error


def combat_snapshot_systems_cache():
    """Invocation-owned cache identities for Systems reads on this SQL snapshot."""
    proof = _combat_read_proof.get()
    if proof is None or not proof.verified or not proof.current(get_db()):
        return None
    return proof.systems_revisions, proof.systems_entries


def compact_combat_source_snapshot(connection):
    """Recognize the owned read view for compact Combat or stock Setup sources."""
    proof = _combat_read_proof.get()
    if (proof is None or not proof.verified or proof.reserved or not proof.current(connection)
            or not has_request_context() or get_db() is not connection):
        return None
    campaign = (request.view_args or {}).get("campaign_slug")
    if (not _combat_source_request(campaign) or (
            request.endpoint not in {"campaign_play_view", "campaign_play_combat_reference",
                                     "campaign_combat_advance_turn"}
            and not (proof.setup_sources and encounter_setup_read_request(campaign)))):
        return None
    if request.endpoint == "campaign_combat_advance_turn":
        from .play_combat_read import is_play_combat_board_action

        if not is_play_combat_board_action():
            return None
    if connection.execute("PRAGMA query_only").fetchone()[0] != 1:
        return None
    return proof


def proved_play_poll_version(connection):
    """Return the version of this poll or post-Advance query-only snapshot."""
    proof = _combat_read_proof.get()
    if proof is None or not proof.verified or proof.reserved or not proof.current(connection):
        return None
    if (request.endpoint == "campaign_play_combat_reference"
            and request.method in {"GET", "HEAD"} and request.args.get("poll") == "1"):
        return proof.snapshot
    if request.endpoint == "campaign_combat_advance_turn":
        from .play_combat_read import is_play_combat_board_action

        if is_play_combat_board_action():
            return proof.snapshot
    return None


def reconstruction_snapshot_systems_identities(campaign_slug):
    owner = _reconstruction_read_snapshot.get()
    if (owner is None or type(campaign_slug) is not str
            or owner.campaign_slug != campaign_slug or not owner.current(get_db())):
        return None
    return owner.systems_identities


def reuse_combat_character_projection(record, build, *, source_is_native):
    """Use a detached projection for proved current sources in this transaction."""
    proof = _combat_read_proof.get()
    if (proof is None or not proof.verified or proof.observation is None
            or not proof.current(get_db())):
        return build()
    if request.method not in {"GET", "HEAD"}:
        from .play_combat_read import is_play_combat_board_action

        if request.endpoint != "campaign_combat_advance_turn" or not is_play_combat_board_action():
            return build()
    cache, before = proof.observation
    if proof.snapshot is None and (proof.reserved or request.endpoint != "campaign_play_combat_reference"
            or request.args.get("poll") != "1"):
        return build()
    campaign_slug = record.definition.campaign_slug
    character_slug = record.definition.character_slug
    key = (campaign_slug, character_slug, record.committed_revision, record.state_record.revision)
    setup = encounter_setup_read_request(campaign_slug)
    input_version = None
    if request.endpoint in COMBAT_COMPATIBILITY_ROSTER_READS:
        if not source_is_native(proof.connection):
            return build()
        # Compatibility uses an exact database-version hit from stock sources.
        # Other Combat readers can populate their own cache using other providers.
        key = ("compatibility", *key)
    elif setup or request.endpoint in {
        "campaign_play_view", "campaign_play_combat_reference", "campaign_combat_advance_turn",
    }:
        from .character_combat_facts import has_native_rules_basis
        from .combat_observation_cache import combat_character_input_version, native_play_poll_cache

        # Scoped projections require the stock cache and producer under native
        # Rules. Configured producers can still use the database-version cache.
        if (native_play_poll_cache(cache) and source_is_native(proof.connection)
                and has_native_rules_basis(proof.connection, campaign_slug)):
            input_version = combat_character_input_version(proof.connection, campaign_slug, character_slug)

    if proof.reserved or proof.snapshot is None:
        # A reserved writer or a poll without a matching database version can
        # only consume a completed projection with matching scoped inputs.
        # Neither case can publish a projection or reuse a database-version hit.
        saved = cache.find(before, key, input_version) if input_version is not None else None
        return saved if saved is not None else build()

    def validated_build():
        connection = proof.connection
        marker = "combat_projection_" + uuid4().hex
        connection.execute("SAVEPOINT " + marker)
        previous_setup_sources = proof.setup_sources
        # Share pure page and history decoding only for the Setup producer
        # that just proved its current stock Character inputs.
        proof.setup_sources = setup and input_version is not None
        try:
            return build()
        finally:
            proof.setup_sources = previous_setup_sources
            if get_db() is not connection or not proof.current(connection):
                raise CommittedSourceConflict("Combat projection lost its read-only snapshot.")
            try:
                connection.execute("RELEASE " + marker)
            except sqlite3.Error as error:
                raise CommittedSourceConflict("Combat projection lost its read-only snapshot.") from error

    authority = cache.project(before, key, validated_build, input_version=input_version)
    return authority if authority is not None else build()


class CommittedSourceConflict(CampaignContentError):
    """The affected object needs manager repair or a fresh edit."""


class CommittedHardDeleteBlocked(CommittedSourceConflict):
    def __init__(self, blockers):
        self.blockers = tuple(blockers)
        super().__init__("Hard delete blocked for this content page.")


_ACTIVATION_TABLE = "committed_source_activation"
_ACTIVATION_TRIGGER_NAMES = tuple(
    f"{_ACTIVATION_TABLE}_{suffix}"
    for suffix in ("no_insert_active", "no_update_active", "no_delete")
)


@lru_cache(maxsize=2)
def _expected_activation_schema(version: int):
    """Reflect the trusted DDL with the same SQLite engine as the target."""
    from .migrations import SCHEMA_V17_SQL, CURRENT_SCHEMA_SQL

    with closing(sqlite3.connect(":memory:")) as reference:
        reference.executescript(CURRENT_SCHEMA_SQL if version >= 18 else SCHEMA_V17_SQL)
        rows = reference.execute(
            "SELECT type, name, tbl_name, sql FROM main.sqlite_schema "
            "WHERE name = ? OR tbl_name = ? ORDER BY type, name",
            (_ACTIVATION_TABLE, _ACTIVATION_TABLE),
        ).fetchall()
    expected = tuple(tuple(row) for row in rows)
    if (len(expected) != 4 or
            {row[:3] for row in expected} != {
                ("table", _ACTIVATION_TABLE, _ACTIVATION_TABLE),
                *(("trigger", name, _ACTIVATION_TABLE) for name in _ACTIVATION_TRIGGER_NAMES),
            } or any(not isinstance(row[3], str) for row in expected)):
        raise CommittedSourceConflict("Trusted activation schema is unavailable; repair required.")
    return expected


def _activation_schema_matches(connection, *, version=17, absent=False):
    expected = _expected_activation_schema(version)
    names = tuple(row[1] for row in expected)
    placeholders = ", ".join("?" for _ in names)
    actual = connection.execute(
        "SELECT type, name, tbl_name, sql FROM main.sqlite_schema "
        f"WHERE name IN ({placeholders}) OR tbl_name = ? ORDER BY type, name",
        (*names, _ACTIVATION_TABLE),
    ).fetchall()
    observed = tuple(tuple(row) for row in actual)
    return not observed if absent else observed == expected


@contextmanager
def reuse_source_health_activation(campaign_slug):
    """Keep a positive activation proof in one read-only report snapshot."""
    owner = _read_snapshot_owner.get()
    connection = get_db()
    if (not has_request_context() or request.endpoint != "campaign_source_health_view"
            or request.method not in {"GET", "HEAD"}
            or (request.view_args or {}).get("campaign_slug") != campaign_slug
            or _source_health_activation_owner.get() is not None
            or not _snapshot_owner_current(owner, connection)):
        yield False
        return
    was_query_only = connection.execute("PRAGMA query_only").fetchone()[0] == 1
    marker = "source_health_" + uuid4().hex
    token = None
    try:
        if not was_query_only:
            connection.execute("PRAGMA query_only=ON")
        connection.execute("SAVEPOINT " + marker)
        if not active(connection):
            raise CommittedSourceConflict("Source Health activation changed during its read.")
        token = _source_health_activation_owner.set(owner)
        try:
            yield True
        finally:
            if (get_db() is not connection or _read_snapshot_owner.get() is not owner
                    or not _snapshot_owner_current(owner, connection)
                    or connection.execute("PRAGMA query_only").fetchone()[0] != 1):
                raise CommittedSourceConflict("Source Health lost its read-only source snapshot.")
            try:
                connection.execute("RELEASE " + marker)
            except sqlite3.Error as exc:
                raise CommittedSourceConflict("Source Health lost its read-only source snapshot.") from exc
    finally:
        if token is not None:
            _source_health_activation_owner.reset(token)
        if not was_query_only:
            connection.execute("PRAGMA query_only=OFF")


@contextmanager
def reconstruction_source_snapshot(campaign_slug):
    """Share validated source observations in one read-only preparation."""
    from .source_transaction import (current_source_guard as _rules_guard, install_rules_writer_guard,
                                     remove_rules_writer_guard, quarantine_source_read_connection,
                                     rollback_source_read_connection)

    connection = get_db()
    if (_reconstruction_read_snapshot.get() is not None or _rules_guard() is not None
            or type(campaign_slug) is not str
            or type(connection) is not _InstrumentedConnection
            or not _snapshot_owner_supported()
            or not _snapshot_connection_supported(connection)):
        yield
        return

    owned = not connection.in_transaction
    was_query_only = connection.execute("PRAGMA query_only").fetchone()[0] == 1
    marker = "reconstruction_source_" + uuid4().hex
    token = owner = primary = None
    began = marker_open = guarded = False
    try:
        if not was_query_only:
            connection.execute("PRAGMA query_only=ON")
        if owned:
            began = True
            connection.execute("BEGIN")
        connection.execute("SAVEPOINT " + marker)
        marker_open = True
        if not active(connection):
            raise CommittedSourceConflict("Reconstruction source authority is unavailable.")
        guarded = install_rules_writer_guard(connection, read_only=True)
        if not guarded:
            raise CommittedSourceConflict("Reconstruction cannot protect its source transaction.")
        owner = _ReconstructionSourceSnapshot(connection, campaign_slug, _rules_guard(connection))
        token = _reconstruction_read_snapshot.set(owner)
        yield
        if (get_db() is not connection or not owner.current(connection)
                or not _snapshot_owner_supported() or not _snapshot_connection_supported(connection)
                or connection.execute("PRAGMA query_only").fetchone()[0] != 1):
            raise CommittedSourceConflict("Reconstruction lost its read-only source snapshot.")
    except BaseException as exc:
        primary = exc
        raise
    finally:
        if token is not None:
            owner.active = False
            _reconstruction_read_snapshot.reset(token)
        if guarded:
            remove_rules_writer_guard(connection)
        if began:
            rollback_source_read_connection(connection, primary=primary)
        try:
            if get_db() is not connection:
                raise CommittedSourceConflict("Reconstruction source connection changed.")
            if not owned and marker_open and connection.in_transaction:
                connection.execute("RELEASE " + marker)
            query_only = connection.execute("PRAGMA query_only").fetchone()[0] == 1
            if query_only != was_query_only:
                connection.execute("PRAGMA query_only=" + ("ON" if was_query_only else "OFF"))
        except BaseException as cleanup:
            try:
                quarantine_source_read_connection(connection)
            except BaseException as fatal:
                failures = [primary, cleanup] if primary is not None else [cleanup]
                raise fatal from BaseExceptionGroup("Reconstruction source cleanup failed", failures)


def active(connection=None) -> bool:
    if connection is None and not has_app_context():
        # Standalone helpers must not silently bypass an activated configured DB.
        from .config import Config
        path = Path(Config.DB_PATH)
        if not path.exists():
            return False
        try:
            with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as standalone:
                if active(standalone):
                    raise CommittedSourceConflict("Activated publication requires the configured application context.")
        except sqlite3.Error:
            raise CommittedSourceConflict("Committed source activation proof is unavailable; repair required.") from None
        return False
    connection = connection or get_db()
    reconstruction_owner = _reconstruction_read_snapshot.get()
    if reconstruction_owner is not None and reconstruction_owner.current(connection):
        return True
    proof = _combat_read_proof.get()
    if proof is not None and proof.verified and proof.current(connection):
        return True
    source_health_owner = _source_health_activation_owner.get()
    if (source_health_owner is not None and _read_snapshot_owner.get() is source_health_owner
            and _snapshot_owner_current(source_health_owner, connection)):
        return True
    from .migrations import MigrationError, inspect_migration_ledger

    # Hold the ledger and marker observations in one snapshot. An existing caller
    # transaction remains the caller's to commit or roll back.
    try:
        owned = not connection.in_transaction
        if owned:
            connection.execute("BEGIN")
        try:
            shadow_names = (_ACTIVATION_TABLE, "schema_migrations", *_ACTIVATION_TRIGGER_NAMES)
            placeholders = ", ".join("?" for _ in shadow_names)
            shadow = connection.execute(
                "SELECT 1 FROM sqlite_temp_schema "
                f"WHERE name IN ({placeholders}) OR tbl_name IN (?, ?) LIMIT 1",
                (*shadow_names, _ACTIVATION_TABLE, "schema_migrations"),
            ).fetchone()
            if shadow is not None:
                raise CommittedSourceConflict("Committed source activation proof is shadowed; repair required.")
            ledger = inspect_migration_ledger(connection)
            table = connection.execute(
                "SELECT 1 FROM main.sqlite_schema WHERE type='table' AND name='committed_source_activation'"
            ).fetchone()
            if not ledger.ledger_exists:
                # An empty, not-yet-migrated database is closed. A populated
                # database without its ledger has no trustworthy version proof.
                existing = connection.execute(
                    "SELECT 1 FROM main.sqlite_schema WHERE name NOT LIKE 'sqlite_%' LIMIT 1"
                ).fetchone()
                if existing is not None:
                    raise CommittedSourceConflict("Committed source activation proof is unavailable; repair required.")
                return False
            if ledger.applied_version < 15:
                if table is not None or not _activation_schema_matches(connection, absent=True):
                    raise CommittedSourceConflict("Committed source activation proof is inconsistent; repair required.")
                return False
            if table is None:
                raise CommittedSourceConflict("Committed source activation proof is missing; repair required.")
            if not _activation_schema_matches(connection, version=ledger.applied_version):
                raise CommittedSourceConflict("Committed source activation proof is malformed; repair required.")

            columns = connection.execute("PRAGMA main.table_info(committed_source_activation)").fetchall()
            shape = [(row[1], row[2].upper(), row[3], row[4], row[5]) for row in columns]
            if shape != [
                ("singleton", "INTEGER", 0, None, 1),
                ("activated", "INTEGER", 1, "0", 0),
                ("activated_at", "TEXT", 0, None, 0),
                ("coverage_version", "INTEGER", 1, "0", 0),
                ("schema_version", "INTEGER", 1, "15", 0),
            ]:
                raise CommittedSourceConflict("Committed source activation proof is malformed; repair required.")
            rows = connection.execute(
                "SELECT singleton, activated, activated_at, coverage_version, schema_version "
                "FROM main.committed_source_activation"
            ).fetchall()
            if len(rows) != 1:
                raise CommittedSourceConflict("Committed source activation proof is malformed; repair required.")
            singleton, activated, activated_at, coverage, schema = rows[0]
            if (type(singleton) is not int or singleton != 1 or
                    type(activated) is not int or activated not in (0, 1) or
                    type(coverage) is not int or type(schema) is not int or
                    schema != (18 if ledger.applied_version >= 18 else 15)):
                raise CommittedSourceConflict("Committed source activation proof is malformed; repair required.")
            if activated == 0:
                if activated_at is not None or coverage != 0:
                    raise CommittedSourceConflict("Committed source activation proof is inconsistent; repair required.")
                return False
            if ledger.applied_version < 18 or coverage != 1 or not isinstance(activated_at, str):
                raise CommittedSourceConflict("Committed source activation proof is inconsistent; repair required.")
            try:
                timestamp = datetime.fromisoformat(activated_at)
            except ValueError:
                raise CommittedSourceConflict("Committed source activation proof is inconsistent; repair required.") from None
            if timestamp.tzinfo is None or timestamp.utcoffset() is None:
                raise CommittedSourceConflict("Committed source activation proof is inconsistent; repair required.")
            if proof is not None and proof.current(connection):
                proof.verified = True
                if proof.observation is not None:
                    # Check once, immediately after the first positive database read.
                    # Later commits cannot change this invocation's pinned snapshot.
                    cache, before = proof.observation
                    if cache.observe() is before:
                        proof.snapshot = proof.observation
            return True
        finally:
            if owned:
                connection.rollback()
    except (sqlite3.Error, MigrationError):
        raise CommittedSourceConflict("Committed source activation proof is unavailable; repair required.") from None


def digest(value: bytes | None) -> str | None:
    return hashlib.sha256(value).hexdigest() if value is not None else None


def read_snapshot(function):
    @wraps(function)
    def wrapped(*args, **kwargs):
        connection = kwargs.get("connection") or get_db()
        owned = not connection.in_transaction
        if owned:
            connection.execute("BEGIN")
        owner = token = None
        try:
            if owned:
                if _snapshot_owner_supported() and _snapshot_connection_supported(connection):
                    owner = _MAPPER_OWNER_TYPE(connection)
                token = _read_snapshot_owner.set(owner)
            return function(*args, **kwargs)
        finally:
            if owned:
                try:
                    if owner is not None:
                        _MAPPER_OWNER_ACTIVE.__set__(owner, False)
                    if token is not None:
                        _read_snapshot_owner.reset(token)
                finally:
                    connection.rollback()
    return wrapped


def current(campaign_slug, kind, ref="", *, connection=None, allow_tombstone=False):
    connection = connection or get_db()
    row = connection.execute(
        """SELECT g.* FROM committed_source_current c
        JOIN committed_source_generations g USING(campaign_slug, object_kind, object_ref, revision)
        JOIN committed_source_admission a USING(campaign_slug, object_kind, object_ref)
        WHERE c.campaign_slug=? AND c.object_kind=? AND c.object_ref=?
          AND a.status='admitted' AND a.revision=c.revision""", (campaign_slug, kind, ref)
    ).fetchone()
    return _prove_current_row(row, allow_tombstone=allow_tombstone)


def _prove_current_row(row, *, allow_tombstone=False):
    if row is None:
        return None
    row = dict(row)
    if row["tombstone"]:
        return row if allow_tombstone else None
    if not isinstance(row["primary_bytes"], bytes) or len(row["primary_bytes"]) > 2*1024*1024 or digest(row["primary_bytes"]) != row["primary_sha256"]:
        raise CommittedSourceConflict("Committed source digest failed; manager repair required.")
    return row


def _config_content_entry(primary_bytes):
    """Private parsed content and copy-compatible shape, never a proof result."""
    from .committed_source_store import _decode_mapping, _yaml_mapping_cache_charge

    cache = getattr(request, "_cpw_committed_config_mapping_cache", None)
    if cache is None:
        cache = request._cpw_committed_config_mapping_cache = {}
    if primary_bytes not in cache:
        if len(cache) >= 8:
            del cache[next(iter(cache))]
        value = _decode_mapping(primary_bytes)
        eligible = (type(value) is dict
                    and _yaml_mapping_cache_charge(primary_bytes, value) is not None)
        cache[primary_bytes] = (value, eligible)
    return cache[primary_bytes]


def _decode_config_mapping(primary_bytes):
    """Return a detached mapping; private content never escapes this API."""
    from .committed_source_store import _decode_mapping

    if not has_request_context() or len(primary_bytes) > 64 * 1024:
        return _decode_mapping(primary_bytes)
    value, _eligible = _config_content_entry(primary_bytes)
    try:
        # Callers can normalize nested settings without changing another read.
        return deepcopy(value)
    except RecursionError:
        # Preserve decoding behavior for unusually deep, otherwise valid YAML.
        del request._cpw_committed_config_mapping_cache[primary_bytes]
        return _decode_mapping(primary_bytes)


def config(campaign_slug, *, connection=None):
    reconstruction = _reconstruction_read_snapshot.get()
    if (reconstruction is not None and type(campaign_slug) is str
            and reconstruction.campaign_slug == campaign_slug
            and reconstruction.current(connection if connection is not None else get_db())):
        saved = reconstruction.settings
        if saved is not None:
            source, settings = saved
            return source.copy(), deepcopy(settings)
        source, settings = _read_validated_config(campaign_slug, connection=connection, system_only=False)
        if (has_request_context() and len(source["primary_bytes"]) <= 64 * 1024
                and _page_batch_ordinary_config_cache()):
            reconstruction.settings = (source.copy(), deepcopy(settings))
        return source, settings
    proof = _combat_read_proof.get()
    if (proof is None or not proof.verified or type(campaign_slug) is not str
            or not proof.current(connection if connection is not None else get_db())):
        return _read_validated_config(campaign_slug, connection=connection, system_only=False)
    saved = proof.settings.get(campaign_slug)
    if saved is not None:
        source, settings = saved
        return source.copy(), deepcopy(settings)
    source, settings = _read_validated_config(campaign_slug, connection=connection, system_only=False)
    if (len(proof.settings) < 8 and len(source["primary_bytes"]) <= 64 * 1024
            and _page_batch_ordinary_config_cache()):
        proof.settings[campaign_slug] = (source.copy(), deepcopy(settings))
    return source, settings


def _config_system_code(campaign_slug, *, connection=None):
    return _read_validated_config(campaign_slug, connection=connection, system_only=True)


def _read_validated_config(campaign_slug, *, connection, system_only):
    row, value, system_code = _validated_config_parts(
        campaign_slug, connection=connection, system_only=system_only,
    )
    return system_code if system_only else (row, value)


def _validated_config_parts(campaign_slug, *, connection, system_only):
    from .committed_source_store import _validate_config_payload
    row = current(campaign_slug, "config", connection=connection)
    if row is None:
        raise CommittedSourceConflict("Campaign settings need committed-source repair.")
    primary_bytes = row["primary_bytes"]
    if system_only and has_request_context() and len(primary_bytes) <= 64 * 1024:
        value, eligible = _config_content_entry(primary_bytes)
        if not eligible:
            value = _decode_config_mapping(primary_bytes)
    else:
        value = _decode_config_mapping(primary_bytes)
    error, validated = _validate_config_payload(value, campaign_slug)
    if error:
        raise CommittedSourceConflict("Campaign settings proof is invalid; repair required.")
    return row, value, validated.system_code if system_only else None


def _expected_page_payload(campaign_slug, ref, primary_bytes, updated_at):
    """Reuse pure construction only; callers still prove each current row."""
    from .campaign_page_refresh import build_page_payload
    from .repository import parse_frontmatter

    def build():
        metadata, body = parse_frontmatter(primary_bytes.decode("utf-8"))
        return build_page_payload(campaign_slug, ref, metadata=metadata,
                                  body_markdown=body, updated_at=updated_at)

    if not has_request_context() or len(primary_bytes) > 128 * 1024:
        return build()
    cache = getattr(request, "_cpw_expected_page_payloads", None)
    if cache is None:
        cache = request._cpw_expected_page_payloads = {}
        request._cpw_expected_page_payload_bytes = 0
    key = (campaign_slug, ref, primary_bytes, updated_at)
    if key in cache:
        return deepcopy(cache[key][0])
    value = build()
    # Charge text conservatively at four bytes per character, plus bounded
    # container overhead. Never retain a parser, source row or proof verdict.
    charge = len(primary_bytes) + 4 * (len(campaign_slug) + len(ref)) + 256
    charge += sum(4 * len(item) if isinstance(item, str) else
                  len(item) if isinstance(item, bytes) else 32
                  for item in value.values()) + 64 * len(value)
    if charge <= 16 * 1024 * 1024:
        while cache and (len(cache) >= 512 or
                request._cpw_expected_page_payload_bytes + charge > 16 * 1024 * 1024):
            _old, old_charge = cache.pop(next(iter(cache)))
            request._cpw_expected_page_payload_bytes -= old_charge
        cache[key] = (value, charge)
        request._cpw_expected_page_payload_bytes += charge
    return deepcopy(value)


@read_snapshot
def page_row(campaign_slug, ref, *, connection=None):
    """Prove the full projection against the exact immutable generation."""
    connection = connection or get_db()
    system_code = _config_system_code(campaign_slug, connection=connection)
    generation = current(campaign_slug, "page", ref, connection=connection)
    if not _page_generation_matches(generation, system_code):
        return None
    row = connection.execute("SELECT * FROM campaign_pages WHERE campaign_slug=? AND page_ref=?",
                             (campaign_slug, ref)).fetchone()
    return _prove_page_projection(campaign_slug, ref, generation, row)


def _page_generation_matches(generation, system_code):
    if generation is None:
        return False
    from .system_policy import normalize_system_code
    if normalize_system_code(generation["system_code"]) != system_code:
        raise CommittedSourceConflict("Page and campaign system proof differ; manager repair required.")
    return True


def _prove_page_projection(campaign_slug, ref, generation, row):
    if row is None:
        raise CommittedSourceConflict("Committed page projection is missing; repair required.")
    expected = _expected_page_payload(campaign_slug, ref, generation["primary_bytes"],
                                      row["updated_at"])
    if any(row[key] != value for key, value in expected.items()):
        raise CommittedSourceConflict("Committed page projection differs; repair required.")
    return row


@read_snapshot
def page_rows(campaign_slug, *, connection=None):
    connection = connection if connection is not None else get_db()
    rows = connection.execute("SELECT object_ref FROM committed_source_current WHERE campaign_slug=? AND object_kind='page'",
                            (campaign_slug,)).fetchall()
    if _page_batch_supported(campaign_slug, connection):
        facts = _batch_page_facts(campaign_slug, connection, rows, include_sources=False)
        if facts is not None:
            return facts
    return _singular_page_rows(campaign_slug, connection, rows)


def _singular_page_rows(campaign_slug, connection, rows):
    result = []
    for row in rows:
        try:
            proved = page_row(campaign_slug, row[0], connection=connection)
        except (CommittedSourceConflict, ValueError, TypeError, UnicodeError, yaml.YAMLError, OverflowError, RecursionError):
            continue  # One unhealthy object cannot expose itself or suppress others.
        if proved is not None:
            result.append(proved)
    return result


@read_snapshot
def _page_row_facts(campaign_slug, *, connection=None):
    """Complete facts for one existing snapshot; never a reusable proof token."""
    connection = connection if connection is not None else get_db()
    if _page_batch_supported(campaign_slug, connection):
        refs = connection.execute("SELECT object_ref FROM committed_source_current WHERE campaign_slug=? AND object_kind='page'",
                                  (campaign_slug,)).fetchall()
        facts = _batch_page_facts(campaign_slug, connection, refs, include_sources=True)
        if facts is not None:
            return facts
    # Keep custom public providers and their original call/error ordering.
    rows = [dict(row) for row in page_rows(campaign_slug, connection=connection)]
    return [(row, current(campaign_slug, "page", row["page_ref"], connection=connection))
            for row in rows]


@contextmanager
def preparation_page_reads(app, campaign_slug, connection, *, source_owner=None):
    """Share page config proof only in snapshots owned by a named worker read."""
    if (has_request_context() or not has_app_context()
            or current_app._get_current_object() is not app):
        raise RuntimeError("Page preparation requires the worker application context.")
    token = _preparation_page_scope.set((app, campaign_slug, connection, source_owner))
    try:
        yield
    finally:
        _preparation_page_scope.reset(token)


def _preparation_owns_page_snapshot(owner, campaign_slug, connection):
    if owner is None:
        return _snapshot_owner_current(_read_snapshot_owner.get(), connection)
    if (type(owner) is not _PHASE_PAGE_OWNER or not _class_recipe_matches(_PHASE_PAGE_OWNER_RECIPE)
            or "require_live" in vars(owner) or owner.connection is not connection
            or owner.campaign_slug != campaign_slug or owner._owned_transaction_active is not True
            or owner._reserved is not False or not _snapshot_connection_supported(connection)):
        return False
    owner.require_live()
    return True


def _page_batch_supported(campaign_slug, connection):
    if not has_request_context():
        scope = _preparation_page_scope.get()
        return (scope is not None and has_app_context() and type(campaign_slug) is str
                and current_app._get_current_object() is scope[0] and campaign_slug == scope[1]
                and connection is scope[2] and _phase_page_providers_current()
                and get_db is _PAGE_BATCH_GET_DB and get_db() is connection
                and _preparation_owns_page_snapshot(scope[3], campaign_slug, connection)
                and _native_page_proof(campaign_slug) and _stock_page_row_providers())
    rest_post = (request.method == "POST" and request.endpoint == "character_session_rest"
                 and (request.view_args or {}).get("rest_type") == "long")
    equipment_post = (request.method == "POST"
                      and request.endpoint == "character_equipment_state_update")
    native_read_post = (rest_post or equipment_post or character_state_form_request(campaign_slug)
                        or character_authoring_post_request(campaign_slug) or manager_edit_form_read_request(campaign_slug))
    if (request.method not in {"GET", "HEAD"} and not native_read_post
            or not _native_page_proof(campaign_slug)
            or not _page_batch_ordinary_config_cache()):
        return False
    # Native POST read phases may batch only their existing lexical read snapshot.
    # A writer or changed snapshot retains the ordinary point-read path.
    if native_read_post and not _snapshot_owner_current(_read_snapshot_owner.get(), connection):
        return False
    return _page_batch_connection_supported(connection)


def _page_batch_external_providers_current():
    return all(type(module) is ModuleType and vars(module).get(name) is provider
               for module, name, provider in _PAGE_BATCH_EXTERNAL_PROVIDERS)


def _native_page_proof(campaign_slug):
    return (type(campaign_slug) is str
            and all(globals()[name] is provider for name, provider in _PAGE_BATCH_PROVIDERS)
            and _page_batch_external_providers_current()
            and _page_batch_yaml_policy_matches())


def _combat_source_request(campaign_slug):
    if not has_request_context() or type(campaign_slug) is not str:
        return False
    endpoint = request.endpoint
    if endpoint == "campaign_play_view":
        if request.args.get("view") != "combat":
            return False
    elif endpoint not in COMBAT_COMPATIBILITY_ROSTER_READS and endpoint not in {
        "campaign_play_combat_reference", "campaign_combat_dm_view",
        "campaign_combat_dm_live_state", "campaign_combat_advance_turn",
        "api.combat_state", "api.combat_live_state",
    }:
        return False
    return ((request.view_args or {}).get("campaign_slug") == campaign_slug
            and (request.method in {"GET", "HEAD"}
                 or (request.method == "POST" and endpoint == "campaign_combat_advance_turn")))


def campaign_catalog_request():
    return (has_request_context() and request.method in {"GET", "HEAD"}
            and request.endpoint in {
                "home", "campaign_picker", "api.campaigns", "admin_dashboard", "admin_user_detail",
                "admin_activity_export", "admin_user_activity_export",
            })


SYSTEMS_DOCUMENT_ENDPOINTS = frozenset({
    "campaign_systems_entry_detail", "campaign_systems_mechanics_impact_queue",
    "campaign_systems_mechanics_impact_detail",
})


def systems_document_request(campaign_slug):
    return (has_request_context() and type(campaign_slug) is str
            and request.endpoint in SYSTEMS_DOCUMENT_ENDPOINTS
            and (request.view_args or {}).get("campaign_slug") == campaign_slug
            and request.method in {"GET", "HEAD"}
            and not (request.method == "HEAD" and (request.content_length or request.environ.get("wsgi.input_terminated"))))


MANAGER_CONTENT_API_ENDPOINTS = frozenset({
    "api.content_page_list", "api.content_page_detail", "api.dm_content_state", "api.session_article_image",
})


def manager_content_read_request(campaign_slug, *, api_only=False):
    if (not has_request_context() or type(campaign_slug) is not str
            or (request.view_args or {}).get("campaign_slug") != campaign_slug
            or request.method not in {"GET", "HEAD"}
            or (request.method == "HEAD" and (request.content_length or request.environ.get("wsgi.input_terminated")))):
        return False
    if request.endpoint in MANAGER_CONTENT_API_ENDPOINTS:
        return True
    if api_only:
        return False
    if request.endpoint == "campaign_dm_content_edit_player_wiki_page":
        return True
    return (request.endpoint == "campaign_dm_content_subpage_view"
            and (request.view_args or {}).get("dm_content_subpage") == "player-wiki")


def manager_campaign_read_request(campaign_slug):
    from .systems_access import native_systems_management_request

    if manager_edit_recovery_request(campaign_slug):
        return True
    return (has_request_context() and type(campaign_slug) is str
            and request.method in {"GET", "HEAD"}
            and (request.view_args or {}).get("campaign_slug") == campaign_slug
            and (request.endpoint in {
                "campaign_manager_tools_view", "campaign_session_readiness_view",
                "campaign_control_panel_view", "campaign_rules_settings",
                "campaign_dm_content_preview_player_wiki_page",
            } or (request.endpoint == "campaign_session_log_view"
                  and not (request.method == "HEAD"
                           and (request.content_length or request.environ.get("wsgi.input_terminated"))))
                or session_closeout_read_request(campaign_slug)
                or systems_document_request(campaign_slug)
                or manager_content_read_request(campaign_slug)
                or native_systems_management_request(campaign_slug)))


def systems_browser_campaign_request(campaign_slug, *, browse_only=False):
    if (not has_request_context() or type(campaign_slug) is not str
            or request.method not in {"GET", "HEAD"}
            or (request.view_args or {}).get("campaign_slug") != campaign_slug):
        return False
    if request.endpoint not in {
        "campaign_systems_index", "campaign_systems_search",
        "campaign_systems_source_detail", "campaign_systems_source_type_detail",
    } and (browse_only or request.endpoint != "campaign_systems_entry_detail"):
        return False

    from .systems_access import _uses_native_index_providers

    service = current_app.extensions.get("systems_service")
    return (_uses_native_index_providers(service)
            and service.repository_store is current_app.extensions.get("repository_store"))


def systems_api_index_campaign_request(campaign_slug):
    if (not has_request_context() or type(campaign_slug) is not str
            or request.method not in {"GET", "HEAD"} or request.endpoint != "api.systems_index"
            or (request.view_args or {}).get("campaign_slug") != campaign_slug
            or not request.args.get("q", "").strip()
            or (request.method == "HEAD" and (request.content_length or request.environ.get("wsgi.input_terminated")))):
        return False

    from .systems_access import _uses_native_index_providers

    service = current_app.extensions.get("systems_service")
    return (_uses_native_index_providers(service)
            and service.repository_store is current_app.extensions.get("repository_store"))


def character_browser_campaign_request(campaign_slug):
    if (not has_request_context() or type(campaign_slug) is not str
            or request.method not in {"GET", "HEAD"}
            or (request.view_args or {}).get("campaign_slug") != campaign_slug):
        return False
    # Preserve the ordinary access and form-validation order for HEAD bodies.
    if request.method == "HEAD" and (request.content_length or request.environ.get("wsgi.input_terminated")):
        return False
    if request.endpoint in {"character_roster_view", "character_create_view", "character_level_up_view"}:
        return True
    if request.endpoint not in {"character_read_view", "campaign_play_view"}:
        return False
    if request.endpoint == "campaign_play_view" and (
            request.args.get("view") != "character" or "combatant" in request.args
            or "refresh_after_rest" in request.args):
        return False
    return request.args.get("manage") != "1" and not request.args.get("confirm_rest")


def character_api_campaign_request(campaign_slug):
    return (has_request_context() and type(campaign_slug) is str
            and request.method in {"GET", "HEAD"}
            and (request.view_args or {}).get("campaign_slug") == campaign_slug
            and request.endpoint in {"api.character_list", "api.character_detail",
                                     "api.content_character_list", "api.content_character_detail"})


def character_equipment_read_request(campaign_slug):
    return (character_browser_campaign_request(campaign_slug)
            and request.endpoint == "character_read_view"
            and request.args.get("page", "").strip().lower() == "equipment")


def character_quick_source_read_request(campaign_slug):
    """The ordinary Quick sheet, including the bare Level Up redirect."""
    return (character_browser_campaign_request(campaign_slug)
            and request.endpoint == "character_read_view" and request.method == "GET"
            and not (request.content_length or request.environ.get("wsgi.input_terminated"))
            and tuple(request.args.items(multi=True)) in ((), (("page", "quick"),)))


def encounter_setup_read_request(campaign_slug):
    return (has_request_context() and type(campaign_slug) is str
            and request.endpoint in {"campaign_combat_dm_view", "campaign_combat_dm_live_state"}
            and (request.view_args or {}).get("campaign_slug") == campaign_slug
            and request.method in {"GET", "HEAD"}
            and not (request.method == "HEAD" and (request.content_length or request.environ.get("wsgi.input_terminated")))
            and request.args.get("view", "").strip().lower() == "controls")


def combat_table_facts_request(campaign_slug):
    if (not has_request_context() or type(campaign_slug) is not str
            or (request.view_args or {}).get("campaign_slug") != campaign_slug):
        return False
    if request.method in {"GET", "HEAD"}:
        if request.method == "HEAD" and (request.content_length or request.environ.get("wsgi.input_terminated")):
            return False
        return (request.endpoint == "campaign_combat_search_systems_monsters"
                or (encounter_setup_read_request(campaign_slug) and request.args.get("preset_mode") == "apply"))
    if request.method != "POST":
        return False
    if request.endpoint in {
        "campaign_combat_preset_apply", "campaign_combat_add_statblock_npc",
        "campaign_combat_add_systems_monster", "api.combat_advance_turn",
    }:
        return True
    from .play_npcs import is_play_npc_action

    return is_play_npc_action()


def dm_content_campaign_read_request(campaign_slug):
    if (not has_request_context() or type(campaign_slug) is not str
            or request.method not in {"GET", "HEAD"}
            or (request.view_args or {}).get("campaign_slug") != campaign_slug
            or (request.method == "HEAD" and (request.content_length or request.environ.get("wsgi.input_terminated")))):
        return False
    if request.endpoint in {
        "campaign_dm_content_view", "campaign_dm_content_edit_player_wiki_page",
        "campaign_dm_content_new_player_wiki_page_from_session_article",
    }:
        return True
    if request.endpoint != "campaign_dm_content_subpage_view":
        return False

    from .dm_content_routes import stock_dm_content_subpage

    return stock_dm_content_subpage(request.view_args.get("dm_content_subpage", "")) in {
        "statblocks", "conditions", "staged-articles", "player-wiki",
    }


@contextmanager
def dm_content_form_read(campaign_slug, *, recovery=False):
    """Reuse verified campaign facts across a form's read-only checks or recovery."""
    if (not has_request_context() or request.method != "POST"
            or type(campaign_slug) is not str or (request.view_args or {}).get("campaign_slug") != campaign_slug
            or request.endpoint not in DM_CONTENT_FORM_ENDPOINTS):
        yield
        return
    token = _dm_content_form_read.set((request._get_current_object(), campaign_slug, recovery))
    try:
        yield
    finally:
        _dm_content_form_read.reset(token)


def dm_content_form_read_request(campaign_slug, *, recovery=False):
    observed = _dm_content_form_read.get()
    return (observed is not None and type(campaign_slug) is str and has_request_context()
            and observed[0] is request._get_current_object() and observed[1] == campaign_slug
            and (not recovery or observed[2]))


def dm_content_recovery_read_request(campaign_slug):
    return dm_content_form_read_request(campaign_slug, recovery=True)


def manager_edit_form_read_request(campaign_slug, *, recovery=False):
    return (dm_content_form_read_request(campaign_slug, recovery=recovery)
            and (request.endpoint in WIKI_EDIT_RECOVERY_ENDPOINTS
                 or request.endpoint == VISIBILITY_EDIT_RECOVERY_ENDPOINT))


def manager_edit_recovery_request(campaign_slug):
    return manager_edit_form_read_request(campaign_slug, recovery=True)


def document_campaign_request(campaign_slug):
    if session_management_action_request(campaign_slug, {"campaign_session_start", "campaign_session_reveal_article"}):
        return True
    if (not has_request_context() or type(campaign_slug) is not str
            or request.method not in {"GET", "HEAD"}
            or (request.view_args or {}).get("campaign_slug") != campaign_slug
            or (request.method == "HEAD" and (request.content_length or request.environ.get("wsgi.input_terminated")))):
        return False
    if request.endpoint == "campaign_help_view":
        return True
    if request.endpoint == "campaign_session_view":
        return True
    if request.endpoint == "campaign_session_dm_view":
        from .session_routes import SESSION_DM_VIEW_KEYS

        return (request.args.get("dm_view") or "").strip() in SESSION_DM_VIEW_KEYS
    if encounter_setup_read_request(campaign_slug):
        return True
    if request.endpoint != "campaign_play_view":
        return False
    pane = request.args.get("view")
    if pane in {None, ""}:
        return "combatant" not in request.args
    return pane in {"session", "combat", "npcs"}


def session_article_read_request(campaign_slug):
    return (has_request_context() and type(campaign_slug) is str
            and request.endpoint in {"campaign_session_article_image", "campaign_session_search_article_sources"}
            and request.method in {"GET", "HEAD"}
            and (request.view_args or {}).get("campaign_slug") == campaign_slug
            and not (request.method == "HEAD" and (request.content_length or request.environ.get("wsgi.input_terminated"))))


def session_passive_score_read_request(campaign_slug):
    return (has_request_context() and type(campaign_slug) is str
            and request.method in {"GET", "HEAD"}
            and (request.view_args or {}).get("campaign_slug") == campaign_slug
            and not (request.method == "HEAD" and (request.content_length or request.environ.get("wsgi.input_terminated")))
            and (request.endpoint == "api.session_state"
                 or (request.endpoint == "campaign_session_dm_view" and request.args.get("dm_view") == "tools")))


def session_passive_score_roster_request(campaign_slug):
    return (session_passive_score_read_request(campaign_slug)
            and (request.endpoint == "api.session_state"
                 or request.args.get("passive_scores") == "1"
                 or request.args.get("passive_score_batch") == "1"))


def session_message_post_request(campaign_slug):
    return (has_request_context() and type(campaign_slug) is str
            and request.endpoint == "campaign_session_post_message" and request.method == "POST"
            and (request.view_args or {}).get("campaign_slug") == campaign_slug)


_SESSION_MANAGEMENT_ACTIONS = frozenset({
    "campaign_session_start", "campaign_session_reveal_article", "campaign_session_close",
    "campaign_session_closeout_open",
})


def session_closeout_read_request(campaign_slug):
    return (has_request_context() and type(campaign_slug) is str and request.method in {"GET", "HEAD"}
            and request.endpoint in {"campaign_session_closeouts_view", "campaign_session_closeout_view"}
            and (request.view_args or {}).get("campaign_slug") == campaign_slug
            and not (request.method == "HEAD" and (request.content_length or request.environ.get("wsgi.input_terminated"))))


def session_management_action_request(campaign_slug, endpoints=_SESSION_MANAGEMENT_ACTIONS):
    return (has_request_context() and type(campaign_slug) is str and request.method == "POST"
            and request.endpoint in endpoints and (request.view_args or {}).get("campaign_slug") == campaign_slug)


def character_state_form_request(campaign_slug):
    return (has_request_context() and type(campaign_slug) is str and request.method == "POST"
            and request.endpoint in {"character_session_notes", "character_session_vitals"}
            and (request.view_args or {}).get("campaign_slug") == campaign_slug)


def character_authoring_request(campaign_slug):
    return (has_request_context() and type(campaign_slug) is str
            and request.endpoint in {"character_create_view", "character_level_up_view"}
            and (request.view_args or {}).get("campaign_slug") == campaign_slug
            and (request.method == "POST" or character_browser_campaign_request(campaign_slug)))


def character_authoring_post_request(campaign_slug):
    return character_authoring_request(campaign_slug) and request.method == "POST"


def campaign_asset_read_request(campaign_slug):
    return (has_request_context() and type(campaign_slug) is str
            and request.endpoint in {"campaign_asset", "api.content_asset_detail"}
            and request.method in {"GET", "HEAD"}
            and (request.view_args or {}).get("campaign_slug") == campaign_slug
            and not (request.method == "HEAD" and (request.content_length or request.environ.get("wsgi.input_terminated"))))


def _campaign_page_basis_request(campaign_slug):
    if (_combat_source_request(campaign_slug) or combat_table_facts_request(campaign_slug)
            or dm_content_form_read_request(campaign_slug)
            or session_message_post_request(campaign_slug) or session_management_action_request(campaign_slug)
            or character_state_form_request(campaign_slug)
            or character_authoring_post_request(campaign_slug)):
        return True
    if (not has_request_context() or type(campaign_slug) is not str
            or request.method not in {"GET", "HEAD"}):
        return False
    if (campaign_catalog_request() or manager_campaign_read_request(campaign_slug)
            or systems_browser_campaign_request(campaign_slug) or systems_api_index_campaign_request(campaign_slug)
            or character_browser_campaign_request(campaign_slug)
            or character_api_campaign_request(campaign_slug) or campaign_asset_read_request(campaign_slug)
            or document_campaign_request(campaign_slug) or dm_content_campaign_read_request(campaign_slug)
            or session_article_read_request(campaign_slug)):
        return True
    if (request.view_args or {}).get("campaign_slug") != campaign_slug:
        return False
    if request.endpoint == "campaign_play_view":
        view = request.args.get("view")
        if view in {"session", "npcs"}:
            return True
        return not view and "combatant" not in request.args
    return request.endpoint in {
        "campaign_session_live_state", "campaign_session_chat_state", "api.session_state",
        "campaign_global_search", "campaign_global_search_preview",
        "api.campaign_detail", "campaign_source_health_view",
    }


@contextmanager
def observe_play_campaign_page_basis(campaign_slug):
    """Observe before an owned read so Play can reuse a request's exact witness."""
    if (not has_request_context() or getattr(request, "_cpw_large_campaign_basis", None) != campaign_slug
            or (request.view_args or {}).get("campaign_slug") != campaign_slug
            or (request.method not in {"GET", "HEAD"} and not dm_content_form_read_request(campaign_slug))
            or (request.method == "HEAD" and (request.content_length or request.environ.get("wsgi.input_terminated")))):
        yield
        return
    endpoint = request.endpoint
    if not ((endpoint == "campaign_play_view" and (document_campaign_request(campaign_slug)
                                                   or character_browser_campaign_request(campaign_slug)))
            or (endpoint == "character_read_view" and character_browser_campaign_request(campaign_slug))
            or (endpoint in {"campaign_session_view", "campaign_session_dm_view"}
                and document_campaign_request(campaign_slug))
            or encounter_setup_read_request(campaign_slug)
            or dm_content_campaign_read_request(campaign_slug)
            or dm_content_form_read_request(campaign_slug)
            or session_article_read_request(campaign_slug)):
        yield
        return
    if not _native_play_page_basis_observer():
        yield
        return
    connection = get_db()
    observation = None if connection.in_transaction else _page_observer.before_snapshot_read(connection, campaign_pages=True)
    if observation is None:
        yield
        return
    cache, version = observation
    token = _play_page_basis_observation.set(
        (request._get_current_object(), campaign_slug, connection, connection.total_changes, cache, version)
    )
    try:
        yield
    finally:
        _play_page_basis_observation.reset(token)


def _native_play_page_basis_observer():
    return (_page_observer.sqlite3 is sqlite3 and sqlite3.connect is _PLAY_PAGE_BASIS_CONNECT
            and _function_recipe_matches(_PLAY_PAGE_BASIS_HASH, _hash_campaign_page_basis)
            and all(_function_recipe_matches(recipe, vars(_page_observer).get(name))
                    for name, recipe in _PLAY_PAGE_OBSERVER_BINDINGS))


def _proved_play_page_basis_version(campaign_slug, connection):
    observation = _play_page_basis_observation.get()
    if observation is None:
        return None
    owner_request, slug, observed_connection, changes, cache, version = observation
    if (has_request_context() and owner_request is request._get_current_object() and slug == campaign_slug
            and observed_connection is connection is get_db() and changes == connection.total_changes
            and _snapshot_owner_current(_read_snapshot_owner.get(), connection)
            and _native_play_page_basis_observer() and _page_observer.native_snapshot_observer(cache)
            and cache.observe() is version):
        return observation
    return None


def committed_campaign_page_basis(campaign_slug, connection):
    """Take a bounded exact observation of the current page and config inputs."""
    if not _campaign_page_basis_request(campaign_slug):
        return None
    return _committed_campaign_page_basis(campaign_slug, connection)


def _committed_campaign_page_basis(campaign_slug, connection):
    if (not connection.in_transaction
            or not _snapshot_connection_supported(connection)
            or not _native_page_proof(campaign_slug)
            or any(globals()[name] is not provider
                   for name, provider in (*_MAPPER_PAGE_PROVIDERS, *_MAPPER_STAMP_PROVIDERS))):
        return None
    proof = _combat_read_proof.get()
    if (proof is not None and proof.verified and proof.current(connection)
            and proof.page_basis is not None and proof.page_basis[0] == campaign_slug):
        return proof.page_basis
    try:
        if connection.execute("SELECT 1 FROM sqlite_temp_schema LIMIT 1").fetchone():
            return None
        # Pin main before comparing its observer version with the pre-BEGIN
        # version. A commit in that interval requires the ordinary exact hash.
        schema = connection.execute("PRAGMA main.schema_version").fetchone()[0]
        version = _proved_play_page_basis_version(campaign_slug, connection)
        if version is not None:
            saved = getattr(request, "_cpw_play_page_basis", None)
            _, _, _, changes, cache, database_version = version
            if (saved is not None and saved[0] is connection and saved[1] == changes
                    and saved[2] is cache and saved[3] is database_version and saved[4][:2] == (campaign_slug, schema)):
                return saved[4]
        hashed = _hash_campaign_page_basis(campaign_slug, connection, schema)
        if hashed is None:
            return None
        basis, rows, size = hashed
        if rows >= _PLAY_PAGE_BASIS_REUSE_ROWS or size >= _PLAY_PAGE_BASIS_REUSE_BYTES:
            request._cpw_large_campaign_basis = campaign_slug
            if version is not None:
                request._cpw_play_page_basis = connection, changes, cache, database_version, basis
        elif getattr(request, "_cpw_large_campaign_basis", None) == campaign_slug:
            request._cpw_large_campaign_basis = None
            request._cpw_play_page_basis = None
        if proof is not None and proof.verified and proof.current(connection):
            proof.page_basis = basis
        return basis
    except (sqlite3.Error, UnicodeError):
        # The ordinary reader owns errors and per-page omission semantics.
        return None


def _hash_campaign_page_basis(campaign_slug, connection, schema, *, full_generations=False):
    generation_columns = "g.*" if full_generations else "g.primary_bytes,g.primary_sha256,g.system_code,g.tombstone"
    cursor = connection.execute(
        f"""SELECT c.object_kind,c.object_ref,c.revision,
                      a.revision,a.status,{generation_columns},
                      p.*
               FROM main.committed_source_current c
               LEFT JOIN main.committed_source_admission a
                 ON a.campaign_slug=c.campaign_slug AND a.object_kind=c.object_kind AND a.object_ref=c.object_ref
               LEFT JOIN main.committed_source_generations g
                 ON g.campaign_slug=c.campaign_slug AND g.object_kind=c.object_kind
                    AND g.object_ref=c.object_ref AND g.revision=c.revision
               LEFT JOIN main.campaign_pages p
                 ON c.object_kind='page' AND p.campaign_slug=c.campaign_slug AND p.page_ref=c.object_ref
               WHERE c.campaign_slug=? AND c.object_kind IN ('config','page')
               ORDER BY c.object_kind,c.object_ref LIMIT 1025""",
        (campaign_slug,),
    )
    signature = hashlib.sha256()
    count = size = 0
    while chunk := cursor.fetchmany(16):
        for row in chunk:
            # Native SQLite values only. Format 2 encodes types and values
            # without object-reference sharing between equal inputs.
            encoded = dumps(tuple(row), 2)
            count += 1
            size += len(encoded)
            if count > 1024 or size > 32 * 1024 * 1024:
                return None
            signature.update(encoded)
    return (campaign_slug, schema, signature.digest()), count, size


_PLAY_PAGE_BASIS_HASH = _capture_function_recipe(_hash_campaign_page_basis)
_REQUEST_PAGE_BASIS_SHA256 = hashlib.sha256


def _sqlite_reader_binding_current(name, function, recipe):
    return (_page_mapper_db is _SQLITE_DB_MODULE
            and _sqlite_reader is _SQLITE_READER_MODULE and type(_sqlite_reader) is ModuleType
            and vars(_sqlite_reader).get(name) is function
            and _function_recipe_matches(recipe, function))


def _page_batch_connection_supported(connection):
    return (_sqlite_reader_binding_current(
                "batch_connection_supported", _stock_batch_connection_supported, _SQLITE_BATCH_RECIPE)
            and _stock_batch_connection_supported(connection, _InstrumentedConnection))


def _snapshot_connection_supported(connection):
    return (_sqlite_reader_binding_current(
                "snapshot_facade_supported", _stock_snapshot_facade_supported, _SQLITE_SNAPSHOT_RECIPE)
            and _stock_snapshot_facade_supported(connection, _InstrumentedConnection, _InstrumentedCursor)
            and _page_batch_connection_supported(connection))


def _snapshot_owner_supported():
    return (_ReadSnapshotOwner is _MAPPER_OWNER_TYPE
            and _class_recipe_matches(_MAPPER_OWNER_RECIPE))


def _snapshot_owner_current(owner, connection):
    if (type(owner) is not _MAPPER_OWNER_TYPE or not _snapshot_owner_supported()
            or not _snapshot_connection_supported(connection)):
        return False
    return _MAPPER_OWNER_CURRENT(owner, connection)


def _page_batch_ordinary_config_cache():
    """Inspect existing content only; unknown objects must reach no protocol."""
    cache = getattr(request, "_cpw_committed_config_mapping_cache", None)
    if type(cache) is not dict or not 0 < len(cache) <= 8:
        return False
    pending, entries = [], []
    remaining = 32768
    for raw, entry in cache.items():
        if (type(raw) is not bytes or len(raw) > 64 * 1024
                or type(entry) is not tuple or len(entry) != 2
                or type(entry[0]) is not dict or entry[1] is not True):
            return False
        remaining -= 3  # Raw key, entry envelope and the exact True flag.
        entries.append((raw, entry[0]))
        pending.append((entry[0], 0))
    seen = set()
    while pending:
        value, depth = pending.pop()
        remaining -= 1  # Count edges even when a container was already seen.
        if remaining < 0 or depth > 64:
            return False
        kind = type(value)
        if any(kind is scalar for scalar in (type(None), bool, int, float, str, bytes)):
            continue
        if kind is not dict and kind is not list:
            return False
        identity = id(value)
        if identity in seen:
            continue
        seen.add(identity)
        width = len(value) * 2 if kind is dict else len(value)
        if width > remaining - len(pending):
            return False
        if kind is dict:
            for key, child in value.items():
                pending.append((key, depth + 1))
                pending.append((child, depth + 1))
        else:
            pending.extend((child, depth + 1) for child in value)
    # Only proven built-in graphs may reach this helper's sizeof/type checks.
    return all(_page_batch_source_store._yaml_mapping_cache_charge(raw, value) is not None
               for raw, value in entries)


def _batch_page_facts(campaign_slug, connection, refs, *, include_sources, mapper=None):
    """Prove shared config once; retain ordered point reads for every page."""
    ordered = [row[0] for row in refs]
    if any(type(ref) is not str for ref in ordered) or len(set(ordered)) != len(ordered):
        return None
    if not ordered:
        return []  # The singular reader does not inspect config for an empty list.
    try:
        if mapper is None:
            system_code = _config_system_code(campaign_slug, connection=connection)
        else:
            settings, _value, system_code = _validated_config_parts(
                campaign_slug, connection=connection, system_only=True,
            )
            mapper.retain_config(settings)
    except (CommittedSourceConflict, ValueError, TypeError, UnicodeError, yaml.YAMLError, OverflowError, RecursionError):
        return []  # Same invalid config would omit every row in this snapshot.
    result = []
    for ref in ordered:
        try:
            # Keep point reads in original ref order: eagerly fetching a later
            # corrupt SQLite row must not mask an earlier payload exception.
            generation = current(campaign_slug, "page", ref, connection=connection)
            if not _page_generation_matches(generation, system_code):
                continue
            row = connection.execute("SELECT * FROM campaign_pages WHERE campaign_slug=? AND page_ref=?",
                                     (campaign_slug, ref)).fetchone()
            row = _prove_page_projection(campaign_slug, ref, generation, row)
        except (CommittedSourceConflict, ValueError, TypeError, UnicodeError, yaml.YAMLError, OverflowError, RecursionError):
            continue
        result.append((row, generation) if include_sources else row)
        if mapper is not None:
            mapper.retain_page(generation)
    return result


def _mapper_row_charge(row):
    """Bound only native scalar rows; never invoke a custom value protocol."""
    if type(row) is not dict or len(row) > 32:
        return None
    charge = 512
    for key, value in row.items():
        if type(key) is not str:
            return None
        charge += 128 + 4 * len(key)
        kind = type(value)
        if kind is str:
            charge += 64 + 4 * len(value)
        elif kind is bytes:
            charge += 64 + len(value)
        elif any(kind is scalar for scalar in (type(None), bool, int, float)):
            charge += 64
        else:
            return None
    return charge


class _MapperPageFacts:
    """Ephemeral raw rows for the original default mapper in one owned read."""

    __slots__ = ("owner", "connection", "settings", "sources", "charge")

    def __init__(self, owner, connection):
        self.owner, self.connection = owner, connection
        self.settings, self.sources, self.charge = None, [], 0

    def _retain(self, row):
        if self.sources is None:
            return False
        charge = _mapper_row_charge(row)
        if charge is None or self.charge + charge > 8 * 1024 * 1024:
            # The ordinary projection list is already produced. Dropping only
            # optional stamps preserves the old path without replaying proofs.
            self.settings, self.sources, self.charge = None, None, 0
            return False
        self.charge += charge
        return True

    def retain_config(self, row):
        if self._retain(row):
            self.settings = row

    def retain_page(self, row):
        if self._retain(row):
            self.sources.append(row)

    def prove_stamps(self, index):
        if (any(globals()[name] is not provider for name, provider in _MAPPER_STAMP_PROVIDERS)
                or not _snapshot_owner_current(self.owner, self.connection)):
            raise CommittedSourceConflict("Committed page snapshot changed; reload required.")
        if self.sources is None:
            return None  # Retention declined; caller retains original point reads.
        source = _prove_current_row(self.sources[index])
        settings = _prove_current_row(self.settings)
        return source, settings


def _mapper_page_rows(campaign_slug, *, connection):
    """Decline before producing rows unless the existing lexical owner is native."""
    owner = _read_snapshot_owner.get()
    from flask import g
    from . import db
    if (type(connection) is not _InstrumentedConnection
            or not has_app_context() or g.get("db_connection") is not connection
            or db.get_db is not get_db or get_db is not _PAGE_BATCH_GET_DB
            or not _snapshot_owner_current(owner, connection)
            or any(globals()[name] is not provider for name, provider in _MAPPER_PAGE_PROVIDERS)
            or not _page_batch_supported(campaign_slug, connection)):
        return None
    refs = connection.execute("SELECT object_ref FROM committed_source_current WHERE campaign_slug=? AND object_kind='page'",
                              (campaign_slug,)).fetchall()
    mapper = _MapperPageFacts(owner, connection)
    rows = _batch_page_facts(campaign_slug, connection, refs, include_sources=False, mapper=mapper)
    if rows is None:
        # This check rejects only duplicate/non-string refs, before page/config
        # interpretation, just as page_rows falls back to its singular reader.
        mapper.settings, mapper.sources, mapper.charge = None, None, 0
        rows = _singular_page_rows(campaign_slug, connection, refs)
    if not _snapshot_owner_current(owner, connection):
        raise CommittedSourceConflict("Committed page snapshot changed; reload required.")
    # Keep the entered owner even when optional raw retention declined. Later
    # drift must refuse rather than silently enter a newly configured callback.
    return rows, mapper


# Only ordinary application providers share the lexical batch config proof. A custom
# provider retains the original singular calls instead of being probed/replayed.
_PAGE_BATCH_PROVIDERS = tuple((name, globals()[name]) for name in (
    "current", "page_row", "page_rows", "_config_system_code", "_read_validated_config",
    "_config_content_entry", "_decode_config_mapping", "_expected_page_payload", "digest",
    "_prove_current_row", "_page_generation_matches", "_prove_page_projection",
    "_page_batch_external_providers_current", "_sqlite_reader_binding_current",
))
_MAPPER_PAGE_PROVIDERS = tuple((name, globals()[name]) for name in (
    "_validated_config_parts", "_batch_page_facts", "read_snapshot", "active", "_mapper_page_rows",
    "_snapshot_owner_supported", "_snapshot_owner_current",
))
_MAPPER_STAMP_PROVIDERS = tuple((name, globals()[name]) for name in (
    "current", "config", "digest", "_prove_current_row", "active", "read_snapshot", "_snapshot_connection_supported",
    "_snapshot_owner_supported", "_snapshot_owner_current",
))
_STOCK_PAGE_ROW_RECIPES = tuple(
    (name, _capture_function_recipe(globals()[name]))
    for name in ("_batch_page_facts", "_singular_page_rows")
)


def _stock_page_row_providers():
    return all(_function_recipe_matches(recipe, globals().get(name))
               for name, recipe in _STOCK_PAGE_ROW_RECIPES)


def _stock_page_rows_supported(campaign_slug, connection):
    return _page_batch_supported(campaign_slug, connection) and _stock_page_row_providers()


_MAPPER_OWNER_TYPE = _ReadSnapshotOwner
_MAPPER_OWNER_RECIPE = _capture_class_recipe(
    _ReadSnapshotOwner, functions=("__init__", "current"),
    inherited=("__new__", "__setattr__", "__getattribute__"),
    absent=("__getattr__", "__dict__"), slots=True,
)
_MAPPER_OWNER_NAMESPACE = (type.__getattribute__(_ReadSnapshotOwner, "__dict__")
                           if _MAPPER_OWNER_RECIPE is not None else {})
_MAPPER_OWNER_CURRENT = _MAPPER_OWNER_NAMESPACE.get("current") if _MAPPER_OWNER_RECIPE is not None else None
_MAPPER_OWNER_ACTIVE = _MAPPER_OWNER_NAMESPACE.get("active") if _MAPPER_OWNER_RECIPE is not None else None
_PAGE_BATCH_GET_DB = get_db

from . import committed_source_store as _page_batch_source_store
from . import repository as _page_batch_repository
from . import campaign_page_refresh as _page_batch_refresh

_PAGE_BATCH_EXTERNAL_PROVIDERS = _SQLITE_READ_PROVIDER_BINDINGS + tuple(
    (module, name, getattr(module, name)) for module, names in (
        (_page_batch_source_store, ("_validate_config_payload", "_decode_mapping", "_load_committed_yaml",
                                    "_parse_yaml_bytes_uncached", "_yaml_mapping_cache_charge")),
        (_page_batch_repository, ("parse_frontmatter",)),
        (_page_batch_refresh, ("build_page_payload",)),
        (yaml, ("safe_load", "SafeLoader")),
    ) for name in names
)
_PAGE_BATCH_YAML_POLICY = tuple(
    (name, getattr(yaml.SafeLoader, name), tuple(
        (key, value, tuple(value) if type(value) is list else None)
        for key, value in getattr(yaml.SafeLoader, name).items()))
    for name in ("yaml_constructors", "yaml_multi_constructors", "yaml_implicit_resolvers", "yaml_path_resolvers")
)


def _page_batch_yaml_policy_matches():
    """Decline configured YAML callbacks before coalescing config evaluation."""
    for name, original, entries in _PAGE_BATCH_YAML_POLICY:
        mapping = getattr(yaml.SafeLoader, name)
        if (mapping is not original or type(mapping) is not dict or len(mapping) != len(entries)
                or any(key is not None and type(key) is not str for key in mapping)):
            return False
        for key, value, items in entries:
            current_value = mapping.get(key)
            if current_value is not value:
                return False
            if items is not None and (len(current_value) != len(items)
                    or any(old is not new for old, new in zip(items, current_value))):
                return False
    return True


# This entry is private to SourceReadPhase's complete basis observations. Its
# finite declarations are captured at ordinary module import, before extensions.
from . import character_source_reads as _phase_page_reads
from . import pure_observations as _phase_page_observations

_PHASE_PAGE_OWNER = _phase_page_reads.SourceReadOwner
_PHASE_PAGE_OWNER_RECIPE = _capture_class_recipe(
    _PHASE_PAGE_OWNER, functions=("__init__", "require_live"),
    inherited=("__new__", "__getattribute__", "__setattr__"),
    absent=("__getattr__", "connection", "campaign_slug", "_reserved", "_owned_transaction_active",
            "_open", "_failed", "_write_started", "_reserved_changes"),
    getsets=("__dict__",),
)


def _phase_page_function_state(function):
    """Direct code/default/closure bindings for this fixed provider set only."""
    if type(function) is not FunctionType:
        return None
    defaults, keywords = function.__defaults__, function.__kwdefaults__
    if ((defaults is not None and type(defaults) is not tuple)
            or (keywords is not None and type(keywords) is not dict)):
        return None
    try:
        cells = tuple(cell.cell_contents for cell in function.__closure__ or ())
    except ValueError:
        return None
    return (function.__code__, defaults, tuple((keywords or {}).items()), cells)


_PHASE_PAGE_BINDINGS = (
    tuple((globals(), name) for name, _provider in _PAGE_BATCH_PROVIDERS)
    + tuple((vars(module), name) for module, name, provider in _PAGE_BATCH_EXTERNAL_PROVIDERS
            if type(provider) is FunctionType)
    + tuple((globals(), name) for name in (
        "_batch_page_facts", "_validated_config_parts", "_page_row_facts",
        "_snapshot_connection_supported", "_page_batch_yaml_policy_matches",
        "_page_batch_ordinary_config_cache", "get_db"))
    + tuple((vars(_page_batch_source_store), name) for name in (
        "_validated_character_dir", "normalize_system_code"))
    + ((vars(_phase_page_observations), "load_yaml_text"),
       (vars(_phase_page_reads), "_require_app_connection"),
       (vars(_PHASE_PAGE_OWNER), "__init__"),
       (vars(_PHASE_PAGE_OWNER), "require_live"))
)
_PHASE_PAGE_FUNCTIONS = tuple(
    (namespace, name, namespace[name], _phase_page_function_state(namespace[name]))
    for namespace, name in _PHASE_PAGE_BINDINGS
)
# read_snapshot's wrapped function is an actual reached provider too. Keep this
# one declared decorator layer; do not discover a transitive callback graph.
_PHASE_PAGE_FUNCTIONS += tuple(
    (vars(function), "__wrapped__", vars(function)["__wrapped__"],
     _phase_page_function_state(vars(function)["__wrapped__"]))
    for _namespace, _name, function, _state in _PHASE_PAGE_FUNCTIONS
    if type(function) is FunctionType and "__wrapped__" in vars(function)
)
_PHASE_PAGE_MODULES = tuple((module.__name__, module) for module in (
    _page_batch_source_store, _phase_page_reads, _phase_page_observations,
))


def _phase_page_providers_current():
    if (type(sys.modules) is not dict
            or any(sys.modules.get(name) is not module for name, module in _PHASE_PAGE_MODULES)):
        return False
    for namespace, name, function, expected in _PHASE_PAGE_FUNCTIONS:
        if namespace.get(name) is not function or expected is None:
            return False
        actual = _phase_page_function_state(function)
        if (actual is None or actual[0] is not expected[0] or actual[1] is not expected[1]
                or len(actual[2]) != len(expected[2]) or len(actual[3]) != len(expected[3])
                or any(k is not old_k or v is not old_v
                       for (k, v), (old_k, old_v) in zip(actual[2], expected[2]))
                or any(value is not old for value, old in zip(actual[3], expected[3]))):
            return False
    return True


def _source_phase_page_row_facts(owner, campaign_slug, *, connection, config_source, settings):
    """None declines before batch work; [] is a completed empty observation."""
    if (type(_phase_page_reads) is not ModuleType
            or vars(_phase_page_reads).get("SourceReadOwner") is not _PHASE_PAGE_OWNER
            or type(owner) is not _PHASE_PAGE_OWNER
            or not _class_recipe_matches(_PHASE_PAGE_OWNER_RECIPE)
            or any(globals().get(name) is not provider for name, provider in _PAGE_BATCH_PROVIDERS)
            or not _page_batch_external_providers_current()
            or not _phase_page_providers_current()):
        return None
    if (not _page_batch_yaml_policy_matches() or not _snapshot_connection_supported(connection)
            or get_db is not _PAGE_BATCH_GET_DB or _page_mapper_db.get_db is not _PAGE_BATCH_GET_DB
            or not has_app_context() or type(campaign_slug) is not str
            or "require_live" in vars(owner) or owner.connection is not connection
            or type(owner.campaign_slug) is not str or owner.campaign_slug != campaign_slug
            or not connection.in_transaction
            or not (owner._reserved is True or owner._owned_transaction_active is True)):
        return None
    # Valid also before owner._phase is assigned and after phase.invalidate().
    # require_live proves the exact app connection and reservation/write state.
    owner.require_live()
    if has_request_context():
        if not _page_batch_ordinary_config_cache():
            return None
    else:
        if type(config_source) is not dict or type(settings) is not dict:
            return None
        raw = config_source.get("primary_bytes")
        if (type(raw) is not bytes
                or _page_batch_source_store._yaml_mapping_cache_charge(raw, settings) is None):
            return None
    refs = connection.execute(
        "SELECT object_ref FROM committed_source_current WHERE campaign_slug=? AND object_kind='page'",
        (campaign_slug,)).fetchall()
    if (not owner._reserved
            and ((session_passive_score_read_request(campaign_slug)
                  and request.endpoint == "campaign_session_dm_view")
                 or (type(connection) is _InstrumentedConnection
                     and len(refs) >= _PLAY_PAGE_BASIS_REUSE_ROWS
                     and character_quick_source_read_request(campaign_slug)
                     and request.view_args.get("character_slug") == owner.character_slug))
            and hashlib.sha256 is _REQUEST_PAGE_BASIS_SHA256
            and _function_recipe_matches(_PLAY_PAGE_BASIS_HASH, _hash_campaign_page_basis)):
        return _request_phase_page_facts(campaign_slug, connection, refs)
    return _batch_page_facts(campaign_slug, connection, refs, include_sources=True)


def _request_phase_page_facts(campaign_slug, connection, refs):
    """Reuse stock page proof only after a fresh observation of every input."""
    try:
        if not connection.execute("SELECT 1 FROM sqlite_temp_schema LIMIT 1").fetchone():
            schema = connection.execute("PRAGMA main.schema_version").fetchone()[0]
            observed = _hash_campaign_page_basis(campaign_slug, connection, schema, full_generations=True)
        else:
            observed = None
    except (sqlite3.Error, UnicodeError):
        observed = None  # Leave the ordinary reader's per-page error behavior in place.
    if observed is None:
        return _batch_page_facts(campaign_slug, connection, refs, include_sources=True)

    basis = observed[0], tuple(row[0] for row in refs)
    saved = getattr(request, "_cpw_request_phase_page_facts", None)
    if saved is not None and saved[0] is connection and saved[1] == basis:
        return [(dict(row), dict(generation)) for row, generation in saved[2]]
    facts = _batch_page_facts(campaign_slug, connection, refs, include_sources=True)
    if facts is not None:
        request._cpw_request_phase_page_facts = (
            connection, basis, tuple((tuple(dict(row).items()), tuple(generation.items())) for row, generation in facts),
        )
    return facts


def revision(campaign_slug, kind, ref="", *, connection=None):
    row = current(campaign_slug, kind, ref, connection=connection, allow_tombstone=True)
    return int(row["revision"]) if row else None


def _append(connection, campaign_slug, kind, ref, primary, *, expected, system, actor=None):
    from .committed_source_store import _now, append_publication_rows
    prior = current(campaign_slug, kind, ref, connection=connection, allow_tombstone=True)
    actual = int(prior["revision"]) if prior else None
    # A blocked current pointer must not be mistaken for an unoccupied object.
    pointer = connection.execute("SELECT revision FROM committed_source_current WHERE campaign_slug=? AND object_kind=? AND object_ref=?",
                                 (campaign_slug, kind, ref)).fetchone()
    if pointer is not None and prior is None:
        raise CommittedSourceConflict("Source admission is blocked; manager repair required.")
    if actual != expected:
        raise CommittedSourceConflict("This source changed; reload before saving.")
    timestamp = _now()
    operation = uuid4().hex
    after_generation = None
    if kind == "config" and primary is not None:
        from .campaign_rules_settings import stamp

        def after_generation(number):
            stamp(connection, campaign_slug, number, primary)

    return append_publication_rows(
        connection, campaign_slug=campaign_slug, kind=kind, ref=ref, previous=prior,
        system=system, primary=primary, actor=actor, timestamp=timestamp,
        operation_id=lambda: operation, after_generation=after_generation,
    )


def _reserve(connection, *, source_read_cleanup=False):
    from .committed_source_store import _legacy_enum_values_valid
    if type(source_read_cleanup) is not bool:
        raise TypeError("Reservation cleanup mode must be explicit.")
    if source_read_cleanup:
        from .character_source_reads import _require_app_connection
        _require_app_connection(connection)
    if connection.in_transaction:
        raise CommittedSourceConflict("Committed publication needs its own transaction.")
    # WAL NORMAL does not promise power-loss durability at acknowledgement.
    # Set this outside the transaction; SQLite FULL syncs the committed WAL.
    begin_attempted = False
    admission_started = False
    try:
        connection.execute("PRAGMA synchronous = FULL")
        if int(connection.execute("PRAGMA synchronous").fetchone()[0]) < 2:
            raise CommittedSourceConflict("Durable SQLite publication is unavailable.")
        # Mark before dispatch: a delegate/metric failure can occur after SQLite
        # has begun the transaction. This connection was quiescent at entry.
        begin_attempted = True
        connection.execute("BEGIN IMMEDIATE")
        admission_started = True
        if not active(connection) or not _legacy_enum_values_valid(connection):
            raise CommittedSourceConflict("Committed publication proof is unavailable; repair required.")
    except BaseException as primary:
        if source_read_cleanup and begin_attempted:
            from .source_transaction import rollback_source_read_connection
            rollback_source_read_connection(connection, primary=primary)
        elif admission_started:
            # Default callers retain their original admission-only cleanup.
            connection.rollback()
        raise


def publish_config(campaigns_dir, campaign_slug, updates):
    from .campaign_content_service import CampaignConfigRecord, _dump_yaml, _normalize_campaign_config_updates
    from .committed_source_store import _validate_config_payload
    if not isinstance(updates, dict):
        raise CommittedSourceConflict("Campaign config updates must be an object.")
    if any(key not in ("current_session", "allow_artificer_infusion_deactivation")
           and not isinstance(value, str) for key, value in updates.items()):
        raise CommittedSourceConflict("Campaign text settings must be strings.")
    previous, value = config(campaign_slug)
    if "current_session" in updates and (isinstance(updates["current_session"], bool) or
            not isinstance(updates["current_session"], (int, str))):
        raise CommittedSourceConflict("current_session must be a nonnegative integer.")
    normalized = _normalize_campaign_config_updates(updates)
    for key in ("system", "systems_library", "source_wiki_root"):
        if key in normalized and normalized[key] != value.get(key, ""):
            raise CommittedSourceConflict("This settings change requires manager impact and compatibility review.")
    value = dict(value, **normalized)
    if _validate_config_payload(value,campaign_slug)[0]:
        raise CommittedSourceConflict("Campaign settings are invalid.")
    payload = (_dump_yaml(value)+"\n").encode("utf-8")
    if len(payload)>2*1024*1024:
        raise CommittedSourceConflict("Campaign settings are too large.")
    connection=get_db()
    _reserve(connection)
    try:
        locked = current(campaign_slug, "config", connection=connection)
        if locked is None or locked["revision"] != previous["revision"]:
            raise CommittedSourceConflict("Campaign settings changed; reload before saving.")
        number = _append(
            connection, campaign_slug, "config", "", payload,
            expected=previous["revision"], system=value["system"],
        )
        published = current(campaign_slug, "config", connection=connection)
        if published is None or published["revision"] != number:
            raise CommittedSourceConflict("The published campaign settings could not be verified.")
        record = CampaignConfigRecord(
            campaign_slug, Path(campaigns_dir) / campaign_slug / "campaign.yaml",
            value, published["committed_at"], number,
        )
        connection.commit()
    except sqlite3.IntegrityError as exc:
        connection.rollback()
        if 'prepared rules settings' in str(exc):
            raise CommittedSourceConflict(str(exc)) from exc
        raise
    except BaseException:
        connection.rollback(); raise
    attempt_mirror_replay(campaigns_dir, campaign_slug=campaign_slug)
    return record


def publish_page(reconciler, campaign, prepared, *, operation_kind, prepared_image=None,
                 audit_event_type=None, audit_actor_user_id=None, audit_metadata=None,
                 expected_page_snapshot=None, guard_page_snapshot=False, delete_record=None,
                 force_delete=False):
    from .campaign_content_service import build_campaign_page_file_record, validated_campaign_asset_media_type
    from .managed_wiki_images import is_canonical_managed_wiki_image_ref
    from .player_wiki_reconciliation import capture_page_publication_snapshot, PlayerWikiCreateConflict, PlayerWikiStalePageConflict
    from .campaign_page_refresh import build_page_payload
    from .repository import parse_frontmatter
    connection = get_db()
    slug = campaign.slug
    ref = delete_record.page_ref if delete_record else prepared.page_ref
    from .campaign_page_refresh import normalize_page_ref
    if normalize_page_ref(ref) != ref:
        raise CommittedSourceConflict("Invalid canonical page reference.")
    config_generation, settings = config(slug)
    expected = prepared.committed_revision if prepared is not None else revision(slug,"page",ref)
    if prepared is not None and prepared.committed_config_revision != config_generation["revision"]:
        raise CommittedSourceConflict("Campaign settings changed during page preparation.")
    observed = capture_page_publication_snapshot(slug,ref)
    if observed is not None and page_row(slug,ref) is None:
        raise CommittedSourceConflict("Existing page needs committed-source repair.")
    if prepared is not None and prepared.expected_updated_at is not None and (
            observed is None or observed.updated_at != prepared.expected_updated_at):
        raise PlayerWikiStalePageConflict("This page changed; reload before saving.")
    if guard_page_snapshot and observed != expected_page_snapshot:
        raise PlayerWikiStalePageConflict("This page changed; reload before saving.")
    if delete_record and (observed is None or observed.updated_at != delete_record.updated_at):
        raise PlayerWikiStalePageConflict("This page changed; reload before deleting.")
    payload = None
    image = None
    if prepared is not None:
        if prepared.campaign_slug != slug or len(prepared.rendered_markdown)>2*1024*1024:
            raise CommittedSourceConflict("Invalid page publication input.")
        metadata,body = parse_frontmatter(prepared.rendered_markdown.decode("utf-8"))
        from .rich_text import sanitize_rich_markdown
        from .input_limits import validate_markdown_value
        validate_markdown_value(body)
        if sanitize_rich_markdown(body.strip()) != body.strip():
            raise CommittedSourceConflict("Page content must be sanitized before publication.")
        payload = build_page_payload(slug,ref,metadata=metadata,body_markdown=body,updated_at="")
        image_ref=payload["image_path"]
        if is_canonical_managed_wiki_image_ref(image_ref):
            if prepared_image is not None:
                if prepared_image.asset_ref != image_ref:
                    raise CommittedSourceConflict("Managed image does not match the page.")
                image=prepared_image.data_blob
            else:
                prior=current(slug,"page",ref)
                if prior:
                    row=connection.execute("SELECT image_bytes,sha256 FROM committed_page_images WHERE campaign_slug=? AND page_ref=? AND revision=? AND asset_ref=?",
                        (slug,ref,prior["revision"],image_ref)).fetchone()
                    if row and digest(row[0])==row[1]: image=row[0]
            if image is None:
                raise CommittedSourceConflict("Managed image lacks committed proof; manager repair required.")
            if not validated_campaign_asset_media_type(Path(image_ref), data_blob=image):
                raise CommittedSourceConflict("Managed image bytes are invalid.")
        elif prepared_image is not None or str(image_ref).startswith("wiki-managed"):
            raise CommittedSourceConflict("Managed image reference is invalid.")
    if operation_kind not in {"create", "update", "unpublish", "api_upsert", "browser_delete", "api_delete"}:
        raise CommittedSourceConflict("Invalid committed publication operation.")
    if delete_record and operation_kind not in {"browser_delete", "api_delete"}:
        raise CommittedSourceConflict("Invalid committed deletion operation.")
    if operation_kind == "browser_delete" and audit_event_type is None:
        raise CommittedSourceConflict("Browser deletion requires audit metadata.")
    audit = reconciler._prepare_audit(audit_event_type,audit_actor_user_id,audit_metadata)
    _reserve(connection)
    try:
        from .legacy_page_exclusion import has_exclusion_claim
        if has_exclusion_claim(connection, slug, ref):
            raise CommittedSourceConflict("The excluded legacy page cannot be changed.")
        locked=current(slug,"config",connection=connection)
        if locked is None or locked["revision"]!=config_generation["revision"] or capture_page_publication_snapshot(slug,ref)!=observed:
            raise PlayerWikiStalePageConflict("Publication inputs changed; reload before saving.")
        pointer = connection.execute(
            "SELECT revision FROM committed_source_current WHERE campaign_slug=? AND object_kind='page' AND object_ref=?",
            (slug, ref),
        ).fetchone()
        existing = current(slug, "page", ref, connection=connection, allow_tombstone=True)
        projection = connection.execute(
            "SELECT 1 FROM campaign_pages WHERE campaign_slug=? AND page_ref=?", (slug, ref)
        ).fetchone()
        if pointer is not None and existing is None:
            raise CommittedSourceConflict("Page admission is blocked; manager repair required.")
        if existing is not None and not existing["tombstone"]:
            page_row(slug, ref, connection=connection)
        elif projection is not None:
            raise CommittedSourceConflict("Page projection lacks current proof; manager repair required.")
        if operation_kind == "update" and (
            existing is None or existing["tombstone"] or existing["revision"] != expected
        ):
            raise PlayerWikiStalePageConflict("The saved page changed before the edit could be published.")
        if delete_record is not None and not force_delete:
            try:
                blockers = _locked_hard_delete_blockers(
                    reconciler.page_store, campaign, ref,
                    campaigns_dir=reconciler.repository_store.campaigns_dir,
                )
            except CommittedHardDeleteBlocked:
                raise
            except (CommittedSourceConflict, ValueError, TypeError, UnicodeError, yaml.YAMLError) as exc:
                raise CommittedHardDeleteBlocked(("Reference proof is unavailable.",)) from exc
            if blockers:
                raise CommittedHardDeleteBlocked(blockers)
        if operation_kind=="create" and observed is not None:
            raise PlayerWikiCreateConflict("This page is already occupied.")
        if payload is not None:
            occupied=connection.execute("SELECT 1 FROM campaign_pages WHERE campaign_slug=? AND route_slug=? AND page_ref<>?",
                (slug,payload["route_slug"],ref)).fetchone()
            if occupied: raise PlayerWikiCreateConflict("That wiki page slug is already in use.")
            source=payload["source_ref"]
            if source.startswith("session-article:"):
                duplicate=connection.execute("SELECT 1 FROM campaign_pages WHERE campaign_slug=? AND source_ref=? AND page_ref<>?",(slug,source,ref)).fetchone()
                if duplicate: raise PlayerWikiCreateConflict("This session article already has a wiki page.")
        number=_append(connection,slug,"page",ref,prepared.rendered_markdown if prepared else None,
                       expected=expected,system=settings["system"],actor=audit_actor_user_id)
        if payload is None:
            reconciler.page_store._advance_page_revision(slug,delete_record.updated_at)
            connection.execute("DELETE FROM campaign_pages WHERE campaign_slug=? AND page_ref=?",(slug,ref))
        else:
            projection_token = _projection_payload.set((slug, tuple(sorted(payload.items()))))
            try:
                reconciler.page_store._persist_page_payload(slug,payload)
            finally:
                _projection_payload.reset(projection_token)
            if image is not None:
                mismatch = connection.execute("SELECT 1 FROM committed_page_images WHERE campaign_slug=? AND asset_ref=? AND sha256<>? LIMIT 1",
                                              (slug,payload["image_path"],digest(image))).fetchone()
                if mismatch:
                    raise CommittedSourceConflict("Managed image identity already belongs to different bytes.")
                connection.execute("INSERT INTO committed_page_images(campaign_slug,page_ref,revision,asset_ref,sha256,image_bytes) VALUES (?,?,?,?,?,?)",
                                   (slug,ref,number,payload["image_path"],digest(image),image))
        if audit[0]:
            reconciler.auth_store.insert_audit_event(event_type=audit[0],actor_user_id=audit[1],campaign_slug=slug,
                metadata=json.loads(audit[2]),commit=False)
        result = delete_record
        if result is None:
            committed_row = connection.execute(
                "SELECT * FROM campaign_pages WHERE campaign_slug=? AND page_ref=?", (slug, ref),
            ).fetchone()
            record = reconciler.page_store._map_record(committed_row, include_body=True)
            result = build_campaign_page_file_record(campaign, record)
            published_campaign = replace(campaign, current_session=int(settings.get("current_session", 0)))
            result.committed_revision = number
            result.committed_visibility = published_campaign.is_page_visible(record.page)
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    attempt_mirror_replay(reconciler.repository_store.campaigns_dir,campaign_slug=slug)
    return result


def committed_character_page_reference_records(campaign_slug, *, connection):
    """Prove current definition references independently of import provenance."""
    from types import SimpleNamespace
    from .committed_source_store import _decode_mapping

    characters = []
    character_pointers = connection.execute(
        "SELECT object_ref FROM committed_source_current WHERE campaign_slug=? AND object_kind='character'",
        (campaign_slug,),
    ).fetchall()
    for pointer in character_pointers:
        source = current(campaign_slug, "character", pointer[0], connection=connection, allow_tombstone=True)
        if source is None:
            raise CommittedSourceConflict("Character reference proof is unavailable.")
        if source["tombstone"]:
            continue
        if (not isinstance(source["secondary_bytes"], bytes) or
                digest(source["secondary_bytes"]) != source["secondary_sha256"]):
            raise CommittedSourceConflict("Character reference proof is unavailable.")
        definition = _decode_mapping(source["primary_bytes"])
        if (definition is None or definition.get("campaign_slug") != campaign_slug or
                definition.get("character_slug") != pointer[0]):
            raise CommittedSourceConflict("Character reference proof is unavailable.")
        characters.append(SimpleNamespace(definition=SimpleNamespace(
            name=definition.get("name", ""), character_slug=pointer[0],
            to_dict=lambda value=definition: value,
        )))
    return characters


def _proved_index_reference_targets(connection, campaign, campaigns_dir):
    from .campaign_page_refresh import StaleCampaignRefreshPlan, ancestor_witnesses, validate_witnesses
    from .legacy_page_exclusion import proved_exclusions
    from .repository import extract_obsidian_targets

    path = Path(campaign.player_content_dir).absolute() / "index.md"
    try:
        relative = path.relative_to(Path(campaigns_dir).absolute()).as_posix()
        _safe_mirror_path(path)
        witness = ancestor_witnesses(path)
        source = _mirror_bytes(path)
        _safe_mirror_path(path)
        validate_witnesses(witness)
    except (ValueError, OSError, StaleCampaignRefreshPlan):
        return None
    if not source:
        return None
    proof = proved_exclusions(
        connection, {relative: (len(source), digest(source))},
        source_contents={relative: source}, visible_campaigns={campaign.slug},
    )
    if (campaign.slug, "page", "index") not in proof:
        return None
    row = connection.execute(
        "SELECT body_markdown FROM campaign_pages WHERE campaign_slug=? AND page_ref='index'",
        (campaign.slug,),
    ).fetchone()
    if row is None:
        return None
    return tuple(extract_obsidian_targets(row["body_markdown"]))


def _locked_hard_delete_blockers(page_store, campaign, page_ref, *, campaigns_dir):
    """Read proved references under the caller's writer reservation."""
    from types import SimpleNamespace
    from .campaign_wiki_safety import build_dm_player_wiki_removal_safety_index
    connection = get_db()
    if not connection.in_transaction:
        raise CommittedSourceConflict("Deletion safety requires a writer reservation.")
    campaign_slug = campaign.slug
    retained_index_targets = ()
    for kind in ("page", "character"):
        blocked = connection.execute(
            "SELECT object_ref FROM committed_source_admission WHERE campaign_slug=? "
            "AND object_kind=? AND status<>'admitted' LIMIT 2",
            (campaign_slug, kind),
        ).fetchall()
        if blocked:
            retained_targets = (
                _proved_index_reference_targets(connection, campaign, campaigns_dir)
                if kind == "page" and len(blocked) == 1 and blocked[0]["object_ref"] == "index"
                else None
            )
            if retained_targets is None:
                raise CommittedHardDeleteBlocked((f"{kind.title()} reference proof is unavailable.",))
            retained_index_targets = retained_targets
        if connection.execute(
            """SELECT 1 FROM committed_source_admission a LEFT JOIN committed_source_current c
               ON c.campaign_slug=a.campaign_slug AND c.object_kind=a.object_kind AND c.object_ref=a.object_ref
               WHERE a.campaign_slug=? AND a.object_kind=? AND a.status='admitted'
                 AND (c.revision IS NULL OR c.revision<>a.revision) LIMIT 1""",
            (campaign_slug, kind),
        ).fetchone():
            raise CommittedHardDeleteBlocked((f"{kind.title()} reference proof is unavailable.",))
    records = []
    page_pointers = connection.execute(
        "SELECT object_ref FROM committed_source_current WHERE campaign_slug=? AND object_kind='page'",
        (campaign_slug,),
    ).fetchall()
    for pointer in page_pointers:
        source = current(campaign_slug, "page", pointer[0], connection=connection, allow_tombstone=True)
        if source is None:
            raise CommittedHardDeleteBlocked(("Page reference proof is unavailable.",))
        if source["tombstone"]:
            continue
        row = page_row(campaign_slug, pointer[0], connection=connection)
        if row is None:
            raise CommittedHardDeleteBlocked(("Page reference proof is unavailable.",))
        records.append(page_store._map_record(row, include_body=True))
    article_rows = connection.execute(
        "SELECT id,title,status,source_page_ref FROM campaign_session_articles WHERE campaign_slug=?",
        (campaign_slug,),
    ).fetchall()
    if any(not isinstance(row["source_page_ref"], str) or not isinstance(row["status"], str)
           or not isinstance(row["title"], str) for row in article_rows):
        raise CommittedHardDeleteBlocked(("Session reference proof is unavailable.",))
    articles = [SimpleNamespace(**dict(row)) for row in article_rows]
    try:
        characters = committed_character_page_reference_records(campaign_slug, connection=connection)
    except CommittedSourceConflict as exc:
        raise CommittedHardDeleteBlocked(("Character reference proof is unavailable.",)) from exc
    safety = build_dm_player_wiki_removal_safety_index(
        campaign_slug, None, records, session_articles=articles, character_records=characters,
        retained_index_targets=retained_index_targets,
    ).get(page_ref)
    if safety is None:
        raise CommittedHardDeleteBlocked(("Page reference proof is unavailable.",))
    return tuple(safety["hard_delete_blockers"])


_MIRROR_QUEUE_INDEX = "committed_source_outbox_work"
_MIRROR_CAMPAIGN_QUEUE_INDEX = "committed_source_outbox_campaign_work"
# Match the partial-index predicate added by migration 34.
_MIRROR_QUEUE_STATES = "(state IN ('pending', 'retry') OR (state = 'conflict' AND object_kind = 'page'))"
_MIRROR_PAGE_CONFLICT = "state = 'conflict' AND object_kind = 'page'"
_MIRROR_QUEUE_COLUMNS = "id,state,attempt_count,updated_at"


class CommittedMirrorRecovery:
    """Own the request-wide sweep and the startup page-conflict retry."""

    def __init__(self, campaigns_dir):
        self.campaigns_dir = campaigns_dir
        self._conflict_retry_guard = Lock()
        self._conflict_retry_available = True

    def recover_pending(self, *, limit):
        with self._conflict_retry_guard:
            if self._conflict_retry_available:
                existing = get_db().execute(
                    f"SELECT 1 FROM committed_source_outbox INDEXED BY {_MIRROR_QUEUE_INDEX} "
                    f"WHERE {_MIRROR_QUEUE_STATES} AND {_MIRROR_PAGE_CONFLICT} LIMIT 1"
                ).fetchone()
                self._conflict_retry_available = existing is not None
            if self._conflict_retry_available:
                outcome = replay_mirrors(self.campaigns_dir, limit=limit, retry_conflicts=True)
                if outcome.pop("_conflict_retry_selected"):
                    self._conflict_retry_available = False
                return outcome
        return replay_mirrors(self.campaigns_dir, limit=limit)


def attempt_mirror_replay(campaigns_dir, *, campaign_slug):
    # The durable generation is the publication success boundary. The replay
    # runner still propagates global errors to callers that require a verdict.
    try:
        outcome = replay_mirrors(campaigns_dir, campaign_slug=campaign_slug)
    except Exception as exc:
        _mirror_logger.warning("postcommit_mirror_replay_failed exception_type=%s", type(exc).__name__)
    else:
        if outcome["conflict"] or outcome["pending"]:
            _mirror_logger.warning(
                "postcommit_mirror_replay_attention conflict=%d pending=%d",
                outcome["conflict"], outcome["pending"],
            )


_MIRROR_RETRY_DELAY = timedelta(seconds=30)
_mirror_logger = logging.getLogger(__name__)


def _select_mirror_work(connection, *, campaign_slug, retry_before, limit, retry_conflicts):
    if campaign_slug is None:
        index, scope = _MIRROR_QUEUE_INDEX, ""
    else:
        index, scope = _MIRROR_CAMPAIGN_QUEUE_INDEX, " AND campaign_slug = :campaign_slug"
    work = (f"SELECT {_MIRROR_QUEUE_COLUMNS} FROM committed_source_outbox INDEXED BY {index} "
            f"WHERE {_MIRROR_QUEUE_STATES}{scope}")
    # SQLite merges two ordered index ranges. The retry range skips work
    # that is still cooling down, even when it predates pending work.
    selection = f"""
        {work} AND state = 'pending'
        UNION ALL
        {work} AND state = 'retry' AND updated_at <= :retry_before
        ORDER BY updated_at, id LIMIT :limit
    """
    if retry_conflicts:
        # One statement keeps both categories in the same snapshot. At most
        # two batches reach the final sort, with regular work taking priority.
        conflicts = f"""
            {work} AND {_MIRROR_PAGE_CONFLICT}
            ORDER BY updated_at, id LIMIT :limit
        """
        selection = f"""
            SELECT {_MIRROR_QUEUE_COLUMNS} FROM (
                SELECT *, 0 AS conflict_priority FROM ({selection})
                UNION ALL
                SELECT *, 1 AS conflict_priority FROM ({conflicts})
            )
            ORDER BY conflict_priority, updated_at, id LIMIT :limit
        """
    return connection.execute(selection, {
        "campaign_slug": campaign_slug, "retry_before": retry_before, "limit": limit,
    }).fetchall()


def replay_mirrors(campaigns_dir, *, campaign_slug=None, limit=64, retry_conflicts=False):
    """Advance eligible rows independently while the committed store is trustworthy."""
    from .character_path_safety import CharacterPathSafetyError
    from .committed_source_store import _now

    connection = get_db()
    if connection.in_transaction:
        raise CommittedSourceConflict("Mirror replay needs its own transaction.")
    if not active(connection):
        raise CommittedSourceConflict("Committed mirror replay requires activated authority.")
    # Store timestamps are canonical UTC ISO strings. Order eligible work by
    # its last progress so a retry neither monopolizes nor starves in the queue.
    retry_before = (datetime.now(UTC) - _MIRROR_RETRY_DELAY).isoformat()
    limit = max(1, min(int(limit), 64))
    rows = _select_mirror_work(
        connection, campaign_slug=campaign_slug, retry_before=retry_before,
        limit=limit, retry_conflicts=retry_conflicts,
    )
    counts = {"recovered": 0, "conflict": 0, "pending": 0, "aborted": 0}
    if retry_conflicts:
        counts["_conflict_retry_selected"] = sum(item["state"] == "conflict" for item in rows)
    for item in rows:
        # The reservation serializes publishers and replay. A concurrent
        # sweeper may have consumed the same selection before we acquired it.
        connection.execute("BEGIN IMMEDIATE")
        try:
            row = connection.execute(
                "SELECT * FROM committed_source_outbox "
                "WHERE id=? AND state=? AND attempt_count=? AND updated_at=?", tuple(item),
            ).fetchone()
            if row is None:
                connection.rollback()
                continue
            if not active(connection):
                raise CommittedSourceConflict("Committed mirror replay requires activated authority.")
            connection.execute("SAVEPOINT mirror_entry")
            try:
                state, error = _replay_mirror_entry(connection, campaigns_dir, row)
            except (CommittedSourceConflict, CharacterPathSafetyError, OSError) as exc:
                # Roll back entry metadata before recording a bounded receipt.
                # Any filesystem progress remains under this row's retained
                # custody and can be resumed when the entry becomes due.
                connection.execute("ROLLBACK TO mirror_entry")
                state = "retry"
                error = "mirror_io" if isinstance(exc, OSError) else "source_proof"
            connection.execute("RELEASE mirror_entry")
            if error == "superseded":
                connection.execute(
                    "UPDATE committed_source_outbox SET state='complete',error_code=? WHERE id=?",
                    (error, row["id"]),
                )
            else:
                connection.execute(
                    "UPDATE committed_source_outbox SET state=?,attempt_count=attempt_count+1,"
                    "error_code=?,updated_at=? WHERE id=?",
                    (state, error, _now(), row["id"]),
                )
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        if error != "superseded":
            counts[{"complete": "recovered", "conflict": "conflict", "retry": "pending"}[state]] += 1
    return counts


def _replay_mirror_entry(connection, campaigns_dir, row):
    slug, kind, ref = row["campaign_slug"], row["object_kind"], row["object_ref"]
    if kind == "character":
        from .committed_character_publication import exact_character
        latest = exact_character(slug, ref, connection=connection, allow_tombstone=True)
    else:
        latest = current(slug, kind, ref, connection=connection, allow_tombstone=True)
    if latest is None:
        raise CommittedSourceConflict("Mirror source needs repair.")
    if latest["revision"] > row["revision"]:
        return "complete", "superseded"
    if latest["revision"] < row["revision"]:
        raise CommittedSourceConflict("Mirror source revision is behind the selected entry.")
    _, settings = config(slug, connection=connection)
    if kind == "character":
        from .committed_character_publication import replay_character_mirror
        return replay_character_mirror(connection, campaigns_dir, row, latest, settings), None
    return _replay_page_or_config(connection, campaigns_dir, row, latest, settings), None


def _replay_page_image(connection, slug, ref, revision):
    from .managed_wiki_images import is_canonical_managed_wiki_image_ref

    try:
        page = page_row(slug, ref, connection=connection)
    except (ValueError, TypeError, yaml.YAMLError, OverflowError, RecursionError) as exc:
        raise CommittedSourceConflict("Committed page projection proof failed.") from exc
    if page is None:
        raise CommittedSourceConflict("Committed page projection proof is missing.")

    asset_ref = page["image_path"]
    proof_rows = connection.execute(
        "SELECT asset_ref,sha256 FROM committed_page_images "
        "WHERE campaign_slug=? AND page_ref=? AND revision=? LIMIT 2",
        (slug, ref, revision),
    ).fetchall()
    if not is_canonical_managed_wiki_image_ref(asset_ref):
        if proof_rows or str(asset_ref).startswith("wiki-managed"):
            raise CommittedSourceConflict("Committed image identity proof failed.")
        return None
    if len(proof_rows) != 1 or proof_rows[0]["asset_ref"] != asset_ref:
        raise CommittedSourceConflict("Committed image identity proof failed.")
    payload, reason = _proved_page_image(slug, ref, revision, asset_ref)
    if reason is not None:
        raise CommittedSourceConflict("Committed image payload proof failed.")
    data, _media_type = payload
    return asset_ref, proof_rows[0]["sha256"], data


def _replay_page_image_file(asset_root, asset_ref, sha256, data):
    from .file_publication import atomic_write_bytes_no_replace
    from .managed_wiki_images import managed_wiki_image_path

    reason = _image_mirror_reason(asset_root, asset_ref, sha256)
    if reason != "missing":
        return reason is not None

    try:
        image_path = managed_wiki_image_path(asset_root, asset_ref)
        _safe_mirror_path(image_path, create_parents=True)
        managed_wiki_image_path(asset_root, asset_ref)
        atomic_write_bytes_no_replace(image_path, data)
    except FileExistsError:
        pass  # Compare the competing file below.
    except CampaignContentError:
        return True
    except OSError as exc:
        try:
            managed_wiki_image_path(asset_root, asset_ref)
        except CampaignContentError:
            return True
        if exc.errno in {errno.ELOOP, errno.EISDIR, errno.ENOTDIR}:
            return True
        raise
    return _image_mirror_reason(asset_root, asset_ref, sha256) is not None


def _replay_page_or_config(connection, campaigns_dir, row, latest, settings):
    from .committed_source_store import _now
    from .file_publication import atomic_move_file, atomic_write_bytes_no_replace

    slug, kind, ref = row["campaign_slug"], row["object_kind"], row["object_ref"]
    root = Path(campaigns_dir) / slug
    path = root / "campaign.yaml" if kind == "config" else (
        root / settings.get("player_content_dir", "content") / (ref + ".md")
    )
    desired = latest["primary_bytes"]
    image = None
    if kind == "page" and desired is not None:
        image = _replay_page_image(connection, slug, ref, row["revision"])

    # Move the old inode into deterministic retained custody before
    # comparing it. A later editor-created file wins the no-replace
    # publication and is never overwritten. A crash retains the old
    # inode and replay resumes using the same outbox identity.
    path = _safe_mirror_path(path, create_parents=True)
    retained = path.with_name(path.name + f".committed-{row['id']}.draft")
    actual = _mirror_bytes(path)
    state = "complete"
    if digest(actual) != digest(desired):
        if path.exists() and not retained.exists():
            if digest(actual) != row["expected_primary_sha256"]:
                state = "conflict"
            else:
                atomic_move_file(path, retained)
        captured = _mirror_bytes(retained) if retained.exists() else actual
        if state != "conflict" and digest(captured) != row["expected_primary_sha256"]:
            state = "conflict"
        if state == "conflict":
            if not path.exists() and captured is not None:
                atomic_write_bytes_no_replace(path, captured)
            actual = _mirror_bytes(path) if path.exists() else captured
        elif desired is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            try:
                atomic_write_bytes_no_replace(path, desired)
            except FileExistsError:
                actual = _mirror_bytes(path)
                if digest(actual) != digest(desired):
                    state = "conflict"
        elif path.exists():
            actual = _mirror_bytes(path)
            state = "conflict"
    if image is not None:
        asset_ref, sha256, image_bytes = image
        asset_root = root / settings.get("asset_dir", "assets")
        if _replay_page_image_file(asset_root, asset_ref, sha256, image_bytes):
            state = "conflict"
    # Publication may have replaced or removed the original inode.
    # Observe the final safe path, including a competing editor's
    # file, rather than recording the pre-publication local value.
    actual = _mirror_bytes(path)
    if digest(actual) != digest(desired):
        state = "conflict"
    connection.execute(
        """INSERT INTO committed_source_mirrors
           (campaign_slug,object_kind,object_ref,expected_primary_sha256,mirrored_revision,
            state,draft_primary_bytes,observed_primary_sha256,updated_at)
           VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(campaign_slug,object_kind,object_ref) DO UPDATE SET
           expected_primary_sha256=excluded.expected_primary_sha256,mirrored_revision=excluded.mirrored_revision,
           state=excluded.state,draft_primary_bytes=excluded.draft_primary_bytes,
           observed_primary_sha256=excluded.observed_primary_sha256,updated_at=excluded.updated_at""",
        (slug, kind, ref, digest(desired), row["revision"], "matching" if state == "complete" else "conflict",
         actual if state == "conflict" and digest(actual) != digest(desired) else None, digest(actual), _now()),
    )
    return state


def reobserve_config_mirror(campaign_slug, *, expected_revision,
                            expected_primary_sha256, expected_mirror,
                            expected_outbox):
    """Private operator action: observe one completed config, never republish it.

    Matching authority and quiesced external file writers are caller
    preconditions. This is deliberately unavailable during a web request and
    is not called by startup/replay. A successful observation describes this
    instant, not immunity from later filesystem changes.
    """
    from flask import current_app
    from .committed_source_store import _now

    if not has_app_context() or has_request_context():
        raise CommittedSourceConflict("Config mirror observation requires a private operator context.")
    if (type(campaign_slug) is not str or not campaign_slug
            or campaign_slug != campaign_slug.strip() or campaign_slug.endswith(".")
            or campaign_slug in {".", ".."} or len(campaign_slug) > 240
            or any(c in campaign_slug for c in "/\\:")
            or any(ord(c) < 32 for c in campaign_slug)
            or type(expected_revision) is not int or expected_revision < 1
            or type(expected_primary_sha256) is not str or len(expected_primary_sha256) != 64
            or any(c not in "0123456789abcdef" for c in expected_primary_sha256)
            or type(expected_mirror) is not dict or type(expected_outbox) is not dict):
        raise CommittedSourceConflict("Exact config mirror observation inputs are required.")
    path = Path(current_app.config["CAMPAIGNS_DIR"]) / campaign_slug / "campaign.yaml"
    connection = get_db()
    _reserve(connection)
    try:
        source, _ = config(campaign_slug, connection=connection)
        if (source["revision"] != expected_revision
                or source["primary_sha256"] != expected_primary_sha256):
            raise CommittedSourceConflict("Campaign settings changed; inspect before observing the mirror.")
        mirror = connection.execute(
            "SELECT * FROM committed_source_mirrors WHERE campaign_slug=? "
            "AND object_kind='config' AND object_ref=''", (campaign_slug,),
        ).fetchone()
        outbox = connection.execute(
            "SELECT * FROM committed_source_outbox WHERE campaign_slug=? "
            "AND object_kind='config' AND object_ref='' AND revision=?",
            (campaign_slug, expected_revision),
        ).fetchone()

        def exact(row, expected):
            return (row is not None and set(row.keys()) == set(expected)
                    and all(type(row[key]) is type(expected[key])
                            and row[key] == expected[key] for key in row.keys()))

        if not exact(mirror, expected_mirror) or not exact(outbox, expected_outbox):
            raise CommittedSourceConflict("Config mirror or outbox preimage changed; inspect again.")
        if (mirror["state"] != "matching" or mirror["mirrored_revision"] != expected_revision
                or mirror["expected_primary_sha256"] != expected_primary_sha256
                or any(mirror[key] is not None for key in (
                    "expected_secondary_sha256", "observed_secondary_sha256",
                    "draft_primary_bytes", "draft_secondary_bytes"))
                or outbox["state"] != "complete" or outbox["attempt_count"] < 1
                or outbox["error_code"] is not None):
            raise CommittedSourceConflict("Only a completed, otherwise matching config mirror may be observed.")
        publications = connection.execute(
            "SELECT state,desired_primary_bytes,desired_primary_sha256 "
            "FROM committed_source_publications WHERE campaign_slug=? "
            "AND object_kind='config' AND object_ref='' AND committed_revision=?",
            (campaign_slug, expected_revision),
        ).fetchall()
        if (len(publications) != 1 or publications[0]["state"] != "committed"
                or publications[0]["desired_primary_bytes"] != source["primary_bytes"]
                or publications[0]["desired_primary_sha256"] != expected_primary_sha256):
            raise CommittedSourceConflict("The completed config publication proof is unavailable.")
        prior_hash = outbox["expected_primary_sha256"]
        if prior_hash is not None and prior_hash != expected_primary_sha256:
            retained = path.with_name(path.name + f".committed-{outbox['id']}.draft")
            if digest(_mirror_bytes(retained)) != prior_hash:
                raise CommittedSourceConflict("The retained prior config mirror proof is unavailable.")
        for table, predicate in (
            ("committed_source_publications", "state IN ('prepared','conflict')"),
            ("committed_source_outbox", "state != 'complete'"),
            ("committed_source_mirrors", "state != 'matching'"),
            ("character_operation_holds", "1"),
            ("player_wiki_reconciliation_operations", "state IN ('prepared','repository_pending','conflict')"),
            ("player_wiki_deletion_operations", "state IN ('prepared','repository_pending','conflict')"),
        ):
            if connection.execute(
                f"SELECT 1 FROM {table} WHERE campaign_slug=? AND {predicate} LIMIT 1",
                (campaign_slug,),
            ).fetchone() is not None:
                raise CommittedSourceConflict("Pending campaign recovery prevents mirror observation.")
        observed = digest(_mirror_bytes(path))
        if observed != expected_primary_sha256:
            raise CommittedSourceConflict("The actual config mirror differs; no observation was changed.")
        if mirror["observed_primary_sha256"] == observed:
            connection.rollback()
            return {"changed": False, "revision": expected_revision, "observed_primary_sha256": observed}
        changed = connection.execute(
            "UPDATE committed_source_mirrors SET observed_primary_sha256=?,updated_at=? "
            "WHERE campaign_slug=? AND object_kind='config' AND object_ref='' "
            "AND mirrored_revision=? AND expected_primary_sha256=? "
            "AND observed_primary_sha256 IS ? AND updated_at=?",
            (observed, _now(), campaign_slug, expected_revision, expected_primary_sha256,
             mirror["observed_primary_sha256"], mirror["updated_at"]),
        ).rowcount
        if changed != 1:
            raise CommittedSourceConflict("Config mirror observation changed concurrently.")
        connection.commit()
        return {"changed": True, "revision": expected_revision, "observed_primary_sha256": observed}
    except BaseException:
        connection.rollback()
        raise


def _browser_asset_image_rows(campaign_slug, asset_ref):
    from .auth import get_repository_store
    from .repository_store import has_reusable_committed_campaign_facts

    if (not campaign_asset_read_request(campaign_slug) or request.endpoint != "campaign_asset"
            or (request.view_args or {}).get("asset_path") != asset_ref
            or not has_reusable_committed_campaign_facts(get_repository_store(), campaign_slug)):
        return None
    connection = get_db()
    if (not _stock_page_rows_supported(campaign_slug, connection)
            or connection.execute("SELECT 1 FROM sqlite_temp_schema LIMIT 1").fetchone() is not None):
        return None
    matching = {row[0] for row in connection.execute(
        "SELECT page_ref FROM campaign_pages WHERE campaign_slug=? AND image_path=? COLLATE BINARY",
        (campaign_slug, asset_ref),
    ).fetchall()}
    if not matching:
        return []
    # Match page_rows' pointer order, then independently prove each candidate.
    # An out-of-date projection does not qualify an image or a visible page.
    refs = connection.execute(
        "SELECT object_ref FROM committed_source_current WHERE campaign_slug=? AND object_kind='page'",
        (campaign_slug,),
    ).fetchall()
    return _batch_page_facts(campaign_slug, connection, [row for row in refs if row[0] in matching], include_sources=False)


@read_snapshot
def image_payload(campaign_slug, asset_ref, *, manager=False):
    from .managed_wiki_images import is_canonical_managed_wiki_image_ref
    from .models import is_deprecated_wiki_identity

    if not is_canonical_managed_wiki_image_ref(asset_ref):
        return None
    _,settings=config(campaign_slug)
    rows = _browser_asset_image_rows(campaign_slug, asset_ref)
    if rows is None:
        rows = page_rows(campaign_slug)
    for page in rows:
        if page["image_path"] != asset_ref:
            continue
        if not manager and (not page["published"] or page["reveal_after_session"]>int(settings.get("current_session", 0))
                            or is_deprecated_wiki_identity(page["section"],page["page_type"])):
            continue
        ref = page["page_ref"]
        source = current(campaign_slug, "page", ref)
        if source is not None:
            payload, _ = _proved_page_image(campaign_slug, ref, source["revision"], asset_ref)
            if payload is not None:
                return payload
    return None


def image_bytes(campaign_slug, asset_ref, *, manager=False):
    payload = image_payload(campaign_slug, asset_ref, manager=manager)
    return payload[0] if payload is not None else None


@read_snapshot
def page_image_payload(campaign_slug, page_ref, page_revision, config_revision, asset_ref):
    """Return only the selected page generation's proved managed image."""
    _require_visible_page_image(campaign_slug, page_ref, page_revision, config_revision, asset_ref)
    return _require_page_image_payload(campaign_slug, page_ref, page_revision, asset_ref)


@read_snapshot
def page_image_media_type(campaign_slug, page_ref, page_revision, config_revision, asset_ref):
    """Discover image metadata under the same page and visibility proof as a pull."""
    from .repository_store import reuse_public_wiki_image_media_type

    decoder_basis = _native_page_image_decoder_basis()
    if decoder_basis is None:
        return page_image_payload(campaign_slug, page_ref, page_revision, config_revision, asset_ref)[1]

    _require_visible_page_image(campaign_slug, page_ref, page_revision, config_revision, asset_ref)

    def prove():
        return _require_page_image_payload(campaign_slug, page_ref, page_revision, asset_ref)[1]

    return reuse_public_wiki_image_media_type(
        campaign_slug, page_ref, page_revision, asset_ref, decoder_basis, prove,
    )


def _require_visible_page_image(campaign_slug, page_ref, page_revision, config_revision, asset_ref):
    from .managed_wiki_images import is_canonical_managed_wiki_image_ref
    from .models import is_deprecated_wiki_identity

    if not is_canonical_managed_wiki_image_ref(asset_ref):
        raise CommittedSourceConflict("Managed image reference is invalid; manager repair required.")
    settings_source, settings = config(campaign_slug)
    source = current(campaign_slug, "page", page_ref)
    page = page_row(campaign_slug, page_ref)
    if (source is None or page is None or source["revision"] != page_revision
            or settings_source["revision"] != config_revision
            or page["image_path"] != asset_ref or not page["published"]
            or page["reveal_after_session"] > int(settings.get("current_session", 0))
            or is_deprecated_wiki_identity(page["section"], page["page_type"])):
        raise CommittedSourceConflict("Selected wiki page or image changed; refresh and retry.")


def _require_page_image_payload(campaign_slug, page_ref, page_revision, asset_ref):
    payload, reason = _proved_page_image(campaign_slug, page_ref, page_revision, asset_ref)
    if reason == "managed_image_bytes_invalid":
        raise CommittedSourceConflict("Committed page image bytes are invalid; manager repair required.")
    if payload is None:
        raise CommittedSourceConflict("Committed page image proof failed; manager repair required.")
    return payload


def _proved_page_image(campaign_slug, page_ref, revision, asset_ref):
    from .campaign_content_service import validated_campaign_asset_media_type
    from .input_limits import MAX_INGRESS_FILE_BYTES

    row = get_db().execute(
        """SELECT image_bytes,sha256 FROM committed_page_images
           WHERE campaign_slug=? AND page_ref=? AND revision=? AND asset_ref=?""",
        (campaign_slug, page_ref, revision, asset_ref),
    ).fetchone()
    if row is None:
        other = get_db().execute(
            "SELECT 1 FROM committed_page_images WHERE campaign_slug=? AND page_ref=? AND revision=? LIMIT 1",
            (campaign_slug, page_ref, revision),
        ).fetchone()
        return None, "managed_image_ref_mismatch" if other else "managed_image_proof_missing"
    data = row["image_bytes"]
    if not isinstance(data, bytes) or not isinstance(row["sha256"], str):
        return None, "managed_image_digest_invalid"
    if not 0 < len(data) <= MAX_INGRESS_FILE_BYTES:
        return None, "managed_image_bytes_invalid"
    if digest(data) != row["sha256"]:
        return None, "managed_image_digest_invalid"
    media_type = validated_campaign_asset_media_type(Path(asset_ref), data_blob=data)
    if media_type is None:
        return None, "managed_image_bytes_invalid"
    return (data, media_type), None


_NATIVE_PAGE_IMAGE_PAYLOAD = page_image_payload
_NATIVE_PAGE_IMAGE_PAYLOAD_CODE = page_image_payload.__code__
_NATIVE_PAGE_IMAGE_PROOF_RECIPES = tuple(
    (namespace, name, _capture_function_recipe(namespace[name]))
    for namespace, names in (
        (globals(), ("_require_page_image_payload", "_proved_page_image", "digest")),
        (vars(_image_content_service), ("validated_campaign_asset_media_type", "validated_raster_media_type")),
        (vars(_image_raster_media), ("validated_raster_media_type", "_gif_within_decode_limits")),
        (vars(Image), ("open",)),
    )
    for name in names
)
_NATIVE_PAGE_IMAGE_MEDIA_TYPES = dict(_image_raster_media.CAMPAIGN_ASSET_MEDIA_TYPE_BY_EXTENSION)
_NATIVE_PAGE_IMAGE_FORMATS = dict(_image_raster_media.CAMPAIGN_ASSET_FORMAT_BY_EXTENSION)
_NATIVE_PAGE_IMAGE_MAX_BYTES = _image_input_limits.MAX_INGRESS_FILE_BYTES
_NATIVE_PAGE_IMAGE_MAX_PIXELS = Image.MAX_IMAGE_PIXELS
_NATIVE_PAGE_IMAGE_TRUNCATION = ImageFile.LOAD_TRUNCATED_IMAGES
_NATIVE_PAGE_IMAGE_ITERATOR = ImageSequence.Iterator
_NATIVE_PIL_DECODER_MODULES = frozenset(f"PIL.{name}" for name in Image._plugins)


def _native_page_image_proof():
    """Reuse only the stock managed image and raster interpretation."""
    media_types = _image_raster_media.CAMPAIGN_ASSET_MEDIA_TYPE_BY_EXTENSION
    formats = _image_raster_media.CAMPAIGN_ASSET_FORMAT_BY_EXTENSION
    return (page_image_payload is _NATIVE_PAGE_IMAGE_PAYLOAD
            and page_image_payload.__code__ is _NATIVE_PAGE_IMAGE_PAYLOAD_CODE
            and _image_input_limits.MAX_INGRESS_FILE_BYTES == _NATIVE_PAGE_IMAGE_MAX_BYTES
            and Image.MAX_IMAGE_PIXELS == _NATIVE_PAGE_IMAGE_MAX_PIXELS
            and ImageFile.LOAD_TRUNCATED_IMAGES is _NATIVE_PAGE_IMAGE_TRUNCATION
            and ImageSequence.Iterator is _NATIVE_PAGE_IMAGE_ITERATOR
            and type(media_types) is dict and media_types == _NATIVE_PAGE_IMAGE_MEDIA_TYPES
            and type(formats) is dict and formats == _NATIVE_PAGE_IMAGE_FORMATS
            and all(_function_recipe_matches(recipe, namespace.get(name))
                    for namespace, name, recipe in _NATIVE_PAGE_IMAGE_PROOF_RECIPES))


def _native_page_image_decoder_basis():
    """Capture Pillow's actual ordered decoder registry without loading plugins."""
    if not _native_page_image_proof() or type(Image.ID) is not list or type(Image.OPEN) is not dict:
        return None
    decoders = []
    for image_format in tuple(Image.ID):
        if type(image_format) is not str:
            return None
        registration = Image.OPEN.get(image_format)
        if type(registration) is not tuple or len(registration) != 2:
            return None
        factory, accept = registration
        if not _native_pillow_decoder(factory) or (accept is not None and not _native_pillow_decoder(accept)):
            return None
        decoders.append((image_format, factory, accept))
    return tuple(decoders)


def _native_pillow_decoder(handler):
    kind = type(handler)
    if kind is FunctionType:
        module_name = handler.__module__
    elif kind in (type, ABCMeta):
        module_name = vars(handler).get("__module__")
    else:
        return False
    if type(module_name) is not str or module_name not in _NATIVE_PIL_DECODER_MODULES:
        return False
    module = sys.modules.get(module_name)
    if type(module) is not ModuleType:
        return False
    namespace = vars(module)
    return (namespace.get(handler.__name__) is handler
            and (kind is not FunctionType or handler.__globals__ is namespace))


def _image_repair_reason(campaign_slug, page, source):
    from .managed_wiki_images import is_canonical_managed_wiki_image_ref

    asset_ref = str(page["image_path"] or "")
    if not is_canonical_managed_wiki_image_ref(asset_ref):
        return "managed_image_ref_invalid" if asset_ref.startswith("wiki-managed") else None
    _, reason = _proved_page_image(campaign_slug, page["page_ref"], source["revision"], asset_ref)
    return reason


def _valid_committed_image(image):
    from .input_limits import MAX_INGRESS_FILE_BYTES
    value = image["image_bytes"]
    return (isinstance(value, bytes) and 0 < len(value) <= MAX_INGRESS_FILE_BYTES
            and isinstance(image["sha256"], str) and digest(value) == image["sha256"])


def _image_mirror_reason(asset_root, asset_ref, expected_sha256):
    """Classify one current managed file without returning its path or bytes."""
    from .input_limits import MAX_INGRESS_FILE_BYTES
    from .managed_wiki_images import managed_wiki_image_path

    try:
        path = _safe_mirror_path(managed_wiki_image_path(asset_root, asset_ref))
    except (CommittedSourceConflict, CampaignContentError, ValueError, RuntimeError):
        return "unsafe"
    try:
        flags = (os.O_RDONLY | getattr(os, "O_BINARY", 0) |
                 getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
        descriptor = os.open(path, flags)
    except FileNotFoundError:
        try:
            managed_wiki_image_path(asset_root, asset_ref)
        except CampaignContentError:
            return "unsafe"
        return "missing"
    except OSError as exc:
        if exc.errno in {errno.ELOOP, errno.EISDIR, errno.ENOTDIR}:
            return "unsafe"
        raise
    try:
        stream = os.fdopen(descriptor, "rb")
    except BaseException:
        os.close(descriptor)
        raise
    with stream:
        before = os.fstat(stream.fileno())
        if (not stat.S_ISREG(before.st_mode) or
                int(getattr(before, "st_file_attributes", 0)) & 0x400 or
                before.st_size > MAX_INGRESS_FILE_BYTES):
            return "unsafe"
        observed = stream.read(MAX_INGRESS_FILE_BYTES + 1)
        after = os.fstat(stream.fileno())
    try:
        managed_wiki_image_path(asset_root, asset_ref)
        path = _safe_mirror_path(path)
        named = path.lstat()
        managed_wiki_image_path(asset_root, asset_ref)
    except FileNotFoundError:
        try:
            managed_wiki_image_path(asset_root, asset_ref)
        except CampaignContentError:
            return "unsafe"
        return "unsafe"
    except (CommittedSourceConflict, CampaignContentError):
        return "unsafe"
    if (len(observed) > MAX_INGRESS_FILE_BYTES or
            (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) !=
            (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns) or
            (after.st_dev, after.st_ino) != (named.st_dev, named.st_ino)):
        return "unsafe"
    return None if digest(observed) == expected_sha256 else "different"


def _current_page_image_mirror_reason(campaign_slug, ref, source, asset_root):
    if source is None or source["tombstone"]:
        return None
    images = get_db().execute(
        "SELECT asset_ref,image_bytes,sha256 FROM committed_page_images "
        "WHERE campaign_slug=? AND page_ref=? AND revision=? ORDER BY asset_ref",
        (campaign_slug, ref, source["revision"]),
    ).fetchall()
    for image in images:
        if not _valid_committed_image(image):
            return "managed_image_proof_invalid"
        reason = _image_mirror_reason(asset_root, image["asset_ref"], image["sha256"])
        if reason is not None:
            return "managed_image_mirror_" + reason
    return None


def inspect_page_mirrors(campaign_slug, content_dir, asset_root):
    """Return mismatched refs for manager diagnostics without importing drafts."""
    from .campaign_page_refresh import normalize_page_ref
    refs = {row[0] for row in get_db().execute(
        "SELECT object_ref FROM committed_source_current WHERE campaign_slug=? AND object_kind='page'", (campaign_slug,)).fetchall()}
    root = Path(content_dir)
    conflicts = []
    try:
        if root.is_dir():
            refs.update(normalize_page_ref(path.relative_to(root).as_posix()) for path in root.rglob("*.md"))
    except (OSError, ValueError):
        conflicts.append("content_root_unavailable")
    for ref in sorted(refs):
        try:
            source = current(campaign_slug, "page", ref, allow_tombstone=True)
            expected = source["primary_sha256"] if source else None
            path = root / (ref + ".md")
            observed = digest(_mirror_bytes(path))
            if expected != observed:
                conflicts.append(ref)
            elif source is not None and _current_page_image_mirror_reason(campaign_slug, ref, source, asset_root):
                conflicts.append(ref)
        except (OSError, ValueError, CommittedSourceConflict):
            conflicts.append(ref)
    return tuple(conflicts)


def _safe_mirror_path(path, *, create_parents=False):
    import stat
    path = Path(path).absolute()
    if "\0" in os.fspath(path):
        raise CommittedSourceConflict("Mirror path is unsafe; manager repair required.")
    for parent in reversed(path.parents):
        try:
            details = parent.lstat()
        except FileNotFoundError:
            if not create_parents:
                continue
            parent.mkdir()
            details = parent.lstat()
        if not stat.S_ISDIR(details.st_mode) or stat.S_ISLNK(details.st_mode) or int(getattr(details, "st_file_attributes", 0)) & 0x400:
            raise CommittedSourceConflict("Mirror path is unsafe; manager repair required.")
    try:
        details = path.lstat()
    except FileNotFoundError:
        return path
    if not stat.S_ISREG(details.st_mode) or stat.S_ISLNK(details.st_mode) or int(getattr(details, "st_file_attributes", 0)) & 0x400:
        raise CommittedSourceConflict("Mirror file is unsafe; manager repair required.")
    return path


def _mirror_bytes(path):
    path = _safe_mirror_path(path)
    try:
        with path.open("rb") as stream:
            data = stream.read(2*1024*1024 + 1)
    except FileNotFoundError:
        return None
    if len(data) > 2*1024*1024:
        raise CommittedSourceConflict("Mirror draft exceeds the retained payload bound; file preserved.")
    return data


@read_snapshot
def page_repairs(campaign_slug, asset_root):
    """Manager-only non-payload inventory, including unadmitted legacy rows."""
    from .repository_store import manager_content_page_proofs

    proved = {}
    if (manager_content_read_request(campaign_slug, api_only=True) and request.endpoint == "api.content_page_list"
            and native_manager_page_repairs()):
        store = current_app.extensions.get("repository_store")
        proved = {row["page_ref"]: (row, {"revision": number, "tombstone": False})
                  for row, number in manager_content_page_proofs(store, campaign_slug) or ()}
    refs = {row[0] for row in get_db().execute("SELECT page_ref FROM campaign_pages WHERE campaign_slug=?", (campaign_slug,)).fetchall()}
    refs.update(row[0] for row in get_db().execute("SELECT object_ref FROM committed_source_admission WHERE campaign_slug=? AND object_kind='page'", (campaign_slug,)).fetchall())
    result=[]
    for ref in sorted(refs):
        reason = "committed_source_repair_required"
        try:
            if ref in proved:
                row, source = proved[ref]
            else:
                row = page_row(campaign_slug, ref)
                source = current(campaign_slug, "page", ref, allow_tombstone=True)
            if row is not None and source is not None:
                reason = _image_repair_reason(campaign_slug, row, source)
                if reason is None:
                    reason = _current_page_image_mirror_reason(campaign_slug, ref, source, asset_root)
                if reason is None:
                    outbox = get_db().execute(
                        "SELECT state FROM committed_source_outbox WHERE campaign_slug=? "
                        "AND object_kind='page' AND object_ref=? AND revision=? ORDER BY id DESC LIMIT 1",
                        (campaign_slug, ref, source["revision"]),
                    ).fetchone()
                    if outbox is not None and outbox["state"] in {"conflict", "retry"}:
                        reason = "mirror_" + outbox["state"]
                if reason is None:
                    continue
            elif source is not None and source["tombstone"]:
                continue
        except OSError:
            reason = "managed_image_mirror_unavailable"
        except (CommittedSourceConflict, ValueError, TypeError, UnicodeError, yaml.YAMLError, OverflowError, RecursionError):
            pass
        result.append({"page_ref":ref,"reason":reason})
    return result


def native_manager_page_repairs():
    return (page_repairs is _MANAGER_PAGE_REPAIRS
            and page_repairs.__code__ is _MANAGER_PAGE_REPAIRS_CODE
            and _function_recipe_matches(_MANAGER_PAGE_REPAIRS_BODY, page_repairs.__wrapped__)
            and all(_function_recipe_matches(recipe, globals().get(name))
                    for name, recipe in _MANAGER_PAGE_REPAIR_READERS))


_MANAGER_PAGE_REPAIRS = page_repairs
_MANAGER_PAGE_REPAIRS_CODE = page_repairs.__code__
_MANAGER_PAGE_REPAIRS_BODY = _capture_function_recipe(page_repairs.__wrapped__)
_MANAGER_PAGE_REPAIR_READERS = tuple((name, _capture_function_recipe(globals()[name])) for name in (
    "_image_repair_reason", "_current_page_image_mirror_reason", "_proved_page_image",
))
