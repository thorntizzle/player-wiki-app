"""Optional signed DM display rows compiled by the Character worker."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from time import monotonic

from . import prepared_character_store as character_store
from .campaign_rules_settings import ordinary_prepared_rules_basis
from .prepared_character_schema import owned_write
from .prepared_character_signing import section_signature, verify_section


_SECTION = "session_passive_scores"
_RECIPE = "checked-session-passive-scores-v1"
_MAX_BYTES = 16384
_LABELS = ("passive_perception", "passive_insight", "passive_investigation")
_ROW_FIELDS = frozenset(("name", *_LABELS, "projection_warnings", "source_authority_identity"))


def _input_digest(connection, campaign, character, state):
    token = character_store.current_token(connection, campaign, character)
    # The worker calculates with the native rules source. An active prepared
    # rules selection can change the browser's provider or its failure path.
    if token is None or type(state) is not dict or not ordinary_prepared_rules_basis(connection, campaign):
        return None
    # Keep all mechanical state and retained shapes. The checked producer uses
    # equipment, feature and capacity data even when it renders only three
    # numbers. Mask only the established text field, preserving the exact
    # container shape and any retained unfamiliar values.
    score_state = state
    notes = state.get("notes")
    if type(notes) is dict and type(notes.get("player_notes_markdown")) is str:
        score_state = {**state, "notes": {**notes, "player_notes_markdown": ""}}
    try:
        encoded = json.dumps([_RECIPE, token, score_state], allow_nan=False, separators=(",", ":"))
    except (TypeError, ValueError, RecursionError):
        return None
    return hashlib.sha256(encoded.encode()).hexdigest()


def _stored(connection, campaign, character, digest):
    """Return whether there is a signed result, including a supported decline."""
    try:
        row = connection.execute("""SELECT payload_json,signature
           FROM main.prepared_session_passive_scores
           WHERE campaign_slug=? AND character_slug=? AND input_digest=?""",
            (campaign, character, digest)).fetchone()
    except sqlite3.OperationalError as error:
        if character_store._missing_schema(error):
            return False, None
        raise
    if (row is None or type(row[0]) is not str or len(row[0].encode()) > _MAX_BYTES
            or not verify_section(campaign, character, _RECIPE, digest, _SECTION, row[0], row[1])):
        return False, None
    try:
        payload = json.loads(row[0], object_pairs_hook=character_store._unique_object)
    except (ValueError, RecursionError):
        return False, None
    if payload is None:
        return True, None
    if (type(payload) is not dict or payload.keys() != _ROW_FIELDS
            or any(type(payload[key]) is not str for key in ("name", *_LABELS))
            or payload["source_authority_identity"] != ""
            or type(payload["projection_warnings"]) is not list
            or any(type(warning) is not dict or type(warning.get("message")) is not str
                   or type(warning.get("code")) is not str
                   for warning in payload["projection_warnings"])):
        return False, None
    return True, payload


def read_ready(phase, record):
    """Use an already-admitted phase. The caller closes its native proof."""
    from .prepared_character_live_schema import owned_schema_matches
    from .systems_service import ordinary_selected_character_phase

    if (not ordinary_selected_character_phase(phase.systems_view())
            or not owned_schema_matches(phase.connection)):
        return None
    campaign, character = phase.owner.campaign_slug, phase.owner.character_slug
    digest = _input_digest(phase.connection, campaign, character, record.state_record.state)
    if digest is None:
        return None
    _found, row = _stored(phase.connection, campaign, character, digest)
    return (row, digest) if row is not None and row["name"] == record.definition.name else None


def closing_input_current(campaign, character, expected):
    """Recheck the signed row's durable basis after the native closing proof."""
    from .committed_publication import read_snapshot
    from .db import get_db

    @read_snapshot
    def current():
        return _current_digest(get_db(), campaign, character) == expected

    return current()


def _compile(app, campaign, character, expected):
    from .character_builder import CharacterBuildError
    from .character_request_context import QualifiedCharacterContext
    from .character_source_authority import preparation_authority_row_indexes
    from .character_source_reads import SourceReadConflict, native_character_source_context
    from .committed_publication import preparation_page_reads
    from .prepared_character_compiler import _native_services
    from .prepared_character_live_schema import owned_schema_matches
    from .rich_text import preparation_rich_html_cache
    from .session_presenter import (
        _passive_score_inputs_supported, _passive_score_row, build_checked_dnd_passive_scores,
        ordinary_prepared_score_recipe,
    )
    from .systems_service import ordinary_selected_character_phase
    from .systems_store import preparation_catalog_content

    repository, service = _native_services(app)
    record = repository.get_character(campaign, character)
    if record is None:
        raise SourceReadConflict("Prepared passive score source is unavailable.")
    with native_character_source_context(record, systems_service=service, purpose="selected-character-read",
            include_page_records=False) as (phase, reader, _pages, owner):
        if (phase is None or not ordinary_prepared_score_recipe() or not ordinary_selected_character_phase(reader)
                or not owned_schema_matches(phase.connection)
                or _input_digest(phase.connection, campaign, character, record.state_record.state) != expected):
            raise SourceReadConflict("Prepared passive score inputs changed.")
        if not _passive_score_inputs_supported(record):
            return None
        phase._qualified_context = QualifiedCharacterContext(phase, preparation=True)
        with (preparation_page_reads(app, campaign, phase.connection, source_owner=owner),
              preparation_catalog_content(app, phase.connection), preparation_rich_html_cache(),
              preparation_authority_row_indexes()):
            try:
                projection = build_checked_dnd_passive_scores(phase.campaign(), record,
                    systems_service=reader,
                    campaign_page_records=phase.character_pages(sections={"Mechanics", "Items", "Spells"}))
                return _passive_score_row(record, projection, checked_passive_scores=True)
            except (CharacterBuildError, TypeError, ValueError):
                # Unsupported retained inputs continue through the ordinary route.
                return None


def _current_digest(connection, campaign, character):
    live = character_store.current_live_state(connection, campaign, character, strict=True)
    return _input_digest(connection, campaign, character, live["state"]) if live is not None else None


def _publish(connection, campaign, character, expected, row):
    try:
        payload = character_store._encode(row)
    except (TypeError, ValueError, RecursionError):
        payload = "null"
    if len(payload.encode()) > _MAX_BYTES:
        payload = "null"
    with owned_write(connection):
        if _current_digest(connection, campaign, character) != expected:
            return False
        found, _ = _stored(connection, campaign, character, expected)
        if not found:
            connection.execute("""INSERT INTO main.prepared_session_passive_scores
                (campaign_slug,character_slug,input_digest,payload_json,signature) VALUES(?,?,?,?,?)
                ON CONFLICT(campaign_slug,character_slug) DO UPDATE SET
                  input_digest=excluded.input_digest,payload_json=excluded.payload_json,signature=excluded.signature""",
                (campaign, character, expected, payload,
                 section_signature(campaign, character, _RECIPE, expected, _SECTION, payload)))
    return True


def refresh_one(app, connection, targets, backoff, stop_event):
    """Refresh at most one score row after the worker's ordinary sheet work."""
    from .character_source_reads import SourceReadConflict
    from .committed_publication import read_snapshot
    from .db import SourceReadConnectionFatal
    from .prepared_character_compiler import PreparedCompileError, _retryable_sqlite_contention

    @read_snapshot
    def pending(*, connection):
        for campaign, character in targets:
            if stop_event.is_set():
                break
            target = (campaign, character)
            digest = _current_digest(connection, campaign, character)
            prior, due = backoff.get(target, (None, 0))
            if (digest is not None and (digest != prior or monotonic() >= due)
                    and not _stored(connection, campaign, character, digest)[0]):
                return target, digest
        return None

    try:
        work = pending(connection=connection)
    except sqlite3.OperationalError as error:
        if not _retryable_sqlite_contention(error):
            raise
        return None
    if work is None:
        return None
    (campaign, character), digest = work
    try:
        row = _compile(app, campaign, character, digest)
        published = _publish(connection, campaign, character, digest, row)
    except (SourceReadConflict, PreparedCompileError):
        published = False
    except SourceReadConnectionFatal:
        raise
    except Exception as error:
        app.logger.warning("Prepared passive score refresh deferred (%s)", type(error).__name__)
        published = False
    if published:
        backoff.pop((campaign, character), None)
    else:
        backoff[campaign, character] = (digest, monotonic() + 5)
    return campaign, character
