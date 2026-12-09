"""Exact-state prepared values for the versioned roster and DM score responses."""

import sqlite3
from time import monotonic

from . import prepared_character_store as store
from .campaign_rules_settings import ordinary_prepared_rules_basis
from .committed_publication import read_snapshot
from .db import get_db
from .prepared_character_live_schema import owned_schema_matches
from .systems_service import ordinary_selected_character_phase


_ROSTER_FIELDS = frozenset({
    "slug", "name", "class_level_text", "species", "background", "current_hp", "max_hp",
    "temp_hp", "hit_dice", "resource_preview", "source_authority_identity",
    "projection_warnings", "numeric_owner", "search_text",
})
_SCORE_LABELS = ("passive_perception", "passive_insight", "passive_investigation")
_SCORE_FIELDS = frozenset(("name", *_SCORE_LABELS, "source_authority_identity", "projection_warnings"))


def versioned_values(record, live_observation, values):
    return {
        "committed_revision": record.committed_revision,
        "live_observation": list(live_observation),
        "values": values,
    }


def _versioned_values(phase, record, kind, fields):
    campaign, character = phase.owner.campaign_slug, phase.owner.character_slug
    purpose = "roster-card-read" if kind == "roster" else "selected-character-read"
    if phase.purpose != purpose or not ordinary_selected_character_phase(phase.systems_view()):
        return None
    connection = phase.connection
    if not owned_schema_matches(connection) or not ordinary_prepared_rules_basis(connection, campaign):
        return None
    item = store.read_section(connection, campaign, character, store.VERSIONED_API_SECTION)
    if (type(item) is not dict or type(item.get("committed_revision")) is not int
            or item["committed_revision"] != record.committed_revision):
        return None
    live = store.current_live_observation(connection, campaign, character)
    if (live is None or live[1] != record.state_record.revision
            or item.get("live_observation") != list(live)):
        return None
    candidates = item.get("values")
    if type(candidates) is not dict:
        return None
    values = candidates.get(kind)
    if (type(values) is not dict or values.keys() != fields or values["name"] != record.definition.name
            or type(values["source_authority_identity"]) is not str
            or len(values["source_authority_identity"]) != 64
            or type(values["projection_warnings"]) is not list):
        return None
    token = store.current_token(connection, campaign, character)
    return (values, (token, live)) if token is not None else None


def read_versioned_roster(phase, record):
    result = _versioned_values(phase, record, "roster", _ROSTER_FIELDS)
    if (result is None or result[0]["slug"] != record.definition.character_slug
            or result[0]["numeric_owner"] != "current_source_authority"):
        return None
    return result


def read_versioned_ready(phase, record):
    result = _versioned_values(phase, record, "scores", _SCORE_FIELDS)
    if result is None or any(type(result[0][label]) is not str for label in _SCORE_LABELS):
        return None
    return result


@read_snapshot
def closing_versioned_input_current(campaign, character, expected):
    """Recheck the exact state and source token after the native source phase."""
    connection = get_db()
    return (ordinary_prepared_rules_basis(connection, campaign)
            and (store.current_token(connection, campaign, character),
                 store.current_live_observation(connection, campaign, character)) == expected)


def _compile_current(app, connection, campaign, character, evidence):
    from .character_mechanics_projection import build_dnd_passive_score_projection
    from .character_presenter import prepare_versioned_roster_card
    from .character_request_context import QualifiedCharacterContext
    from .character_source_authority import preparation_authority_row_indexes
    from .character_source_reads import SourceReadConflict, native_character_source_context
    from .committed_publication import preparation_page_reads
    from .committed_source_store import preparation_history_mappings
    from .prepared_character_compiler import _native_services, _require_worker_context
    from .rich_text import preparation_rich_html_cache
    from .session_presenter import (
        _passive_score_inputs_supported, _passive_score_row, ordinary_versioned_passive_score_recipe,
    )
    from .systems_store import preparation_catalog_content

    if _require_worker_context(app) is not connection:
        raise SourceReadConflict("Versioned Character worker source is unavailable.")
    _, token, live = evidence
    repository, service = _native_services(app)
    record = repository.get_character(campaign, character)
    if record is None or record.state_record.revision != live[1]:
        raise SourceReadConflict("Versioned Character worker source changed.")
    values = {}
    # Both phases still read and close against current source facts. Share
    # only interpretation of identical catalog rows and sanitized strings.
    with preparation_catalog_content(app, connection), preparation_rich_html_cache():
        if ordinary_versioned_passive_score_recipe() and _passive_score_inputs_supported(record):
            with native_character_source_context(record, systems_service=service, purpose="selected-character-read",
                    include_page_records=False) as (phase, reader, _pages, owner):
                if (phase is not None and phase.connection is connection and ordinary_selected_character_phase(reader)
                        and store.current_token(connection, campaign, character) == token
                        and store.current_live_observation(connection, campaign, character) == live):
                    phase._qualified_context = QualifiedCharacterContext(phase, preparation=True)
                    with (preparation_page_reads(app, campaign, connection, source_owner=owner),
                          preparation_authority_row_indexes(), preparation_history_mappings(phase)):
                        projection = build_dnd_passive_score_projection(phase.campaign(), record, systems_service=reader,
                            campaign_page_records=phase.character_pages(sections={"Mechanics", "Items", "Spells"}))
                        values["scores"] = _passive_score_row(record, projection, checked_passive_scores=False)
        roster = prepare_versioned_roster_card(campaign, record, systems_service=service, connection=connection)
        if roster is not None and roster.get("numeric_owner") == "current_source_authority":
            values["roster"] = roster
    return versioned_values(record, live, values)


def refresh_one(app, connection, targets, retry, stop_event):
    """Refresh one exact API observation without scheduling an ordinary sheet rebuild."""
    from .character_source_reads import SourceReadConflict
    from .db import SourceReadConnectionFatal
    from .prepared_character_compiler import PreparedCompileError, _retryable_sqlite_contention

    @read_snapshot
    def pending(*, connection):
        for campaign, character in targets:
            if stop_event.is_set():
                break
            token = store.current_token(connection, campaign, character)
            if token is None or not ordinary_prepared_rules_basis(connection, campaign):
                continue
            version = store.versioned_api_head(connection, campaign, character, token)
            live = store.current_live_observation(connection, campaign, character)
            if version is None or live is None:
                continue
            evidence = (version, token, live)
            prior, due = retry.get((campaign, character), (None, 0))
            if evidence == prior and monotonic() < due:
                continue
            row = store.read_section(connection, campaign, character, store.VERSIONED_API_SECTION)
            if type(row) is not dict or row.get("live_observation") != list(live):
                return (campaign, character), evidence
        return None

    try:
        work = pending(connection=connection)
    except sqlite3.OperationalError as error:
        if not (store._missing_schema(error) or _retryable_sqlite_contention(error)):
            raise
        return None
    if work is None:
        return None
    target, evidence = work
    try:
        values = _compile_current(app, connection, *target, evidence)
        published = (not stop_event.is_set()
                     and store.refresh_versioned_api_section(connection, *target, evidence, values))
    except (SourceReadConflict, PreparedCompileError):
        published = False
    except SourceReadConnectionFatal:
        raise
    except Exception as error:
        app.logger.warning("Prepared versioned Character refresh deferred (%s)", type(error).__name__)
        published = False
    retry[target] = (evidence, float("inf") if published else monotonic() + 5)
    return target
