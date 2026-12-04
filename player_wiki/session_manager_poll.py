"""Negotiate DM status polls against the current manager projection inputs."""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import sqlite3
import time

from flask import abort, current_app, render_template, request

from . import auth
from .campaign_page_store import CampaignPageStore
from .campaign_session_service import CampaignSessionService
from .campaign_session_store import CampaignSessionStore
from .combat_observation_cache import _expected_system_epoch_ddl, _system_epoch_ddl
from .committed_publication import _snapshot_connection_supported, active, read_snapshot
from .csrf import get_or_create_csrf_token
from .db import get_db
from .live_presenter import build_unchanged_live_payload, should_short_circuit_live_response
from .migrations import SESSION_MANAGER_REVISION_TABLE_SQL, SESSION_MANAGER_TRIGGER_NAMES, _session_manager_trigger_sql
from .repository_store import RepositoryStore
from .session_presenter import present_session_record
from .systems_service import SystemsService
from .systems_store import SystemsStore


MANAGER_STATE_HEADER = "X-Session-Manager-State"
_TOKEN = re.compile(r"[a-f0-9]{64}")
_MANAGER_SCHEMA = dict(zip(SESSION_MANAGER_TRIGGER_NAMES, (
    sql.replace("CREATE TRIGGER IF NOT EXISTS ", "CREATE TRIGGER ", 1).removesuffix(";")
    for sql in _session_manager_trigger_sql
)))
_MANAGER_SCHEMA["campaign_session_manager_revisions"] = (
    SESSION_MANAGER_REVISION_TABLE_SQL.strip().replace("CREATE TABLE IF NOT EXISTS ", "CREATE TABLE ", 1)
    .removesuffix(";")
)
_STOCK_MANAGER_READERS = {
    kind: tuple((base, dict(vars(base))) for base in kind.__mro__ if base is not object)
    for kind in (CampaignSessionService, CampaignSessionStore, RepositoryStore, CampaignPageStore,
                 SystemsService, SystemsStore)
}
_BOUND_CALLBACKS = (
    "build_campaign_session_live_state", "build_session_live_metadata", "get_campaign_session_service",
    "get_campaign_page_store", "get_systems_service", "load_campaign_context",
)


def bind_manager_poll_dependencies(app, dependencies):
    codes = _callback_codes(dependencies)
    if all(code is not None for code in codes):
        app.extensions["_manager_poll_dependencies"] = dependencies, codes


def _callback_codes(dependencies):
    return tuple(getattr(getattr(dependencies, name), "__code__", None) for name in _BOUND_CALLBACKS)


def _ordinary_reader(receiver, kind):
    if type(receiver) is not kind:
        return False
    declarations = _STOCK_MANAGER_READERS[kind]
    for base, expected in declarations:
        current = vars(base)
        if len(current) != len(expected) or any(current.get(name) is not value for name, value in expected.items()):
            return False
    state = object.__getattribute__(receiver, "__dict__")
    return not any(name in state for _, expected in declarations for name in expected)


def _manager_readers(dependencies):
    extensions = current_app.extensions
    binding = extensions.get("_manager_poll_dependencies")
    if binding is None or dependencies is not binding[0] or current_app.url_default_functions:
        return None
    if binding[1] != _callback_codes(dependencies):
        return None
    service = dependencies.get_campaign_session_service()
    repository = extensions.get("repository_store")
    pages = dependencies.get_campaign_page_store()
    systems = dependencies.get_systems_service()
    if (not _ordinary_reader(service, CampaignSessionService)
            or not _ordinary_reader(service.store, CampaignSessionStore)
            or not _ordinary_reader(repository, RepositoryStore)
            or not _ordinary_reader(pages, CampaignPageStore)
            or not _ordinary_reader(systems, SystemsService)
            or not _ordinary_reader(systems.store, SystemsStore)
            or repository.page_store is not pages or systems.repository_store is not repository):
        return None
    return service


def _manager_token(connection, campaign_slug):
    names = json.dumps(SESSION_MANAGER_TRIGGER_NAMES)
    schema = dict(connection.execute(
        """SELECT name, sql FROM main.sqlite_schema
           WHERE (type = 'table' AND name = 'campaign_session_manager_revisions')
              OR (type = 'trigger' AND name IN (SELECT value FROM json_each(?)))""",
        (names,),
    ).fetchall())
    if schema != _MANAGER_SCHEMA or _system_epoch_ddl(connection) != _expected_system_epoch_ddl():
        return ""
    row = connection.execute(
        """SELECT systems.token, COALESCE(manager.token, '') AS manager
           FROM main.systems_revision AS systems
           LEFT JOIN main.campaign_session_manager_revisions AS manager ON manager.campaign_slug = ?
           WHERE systems.singleton = 1""", (campaign_slug,),
    ).fetchone()
    secret = current_app.secret_key
    actor = auth.get_authenticated_user()
    viewer = auth.get_current_user()
    if row is None or not secret or actor is None or viewer is None:
        return ""
    payload = [
        "session-manager-v1", current_app.config["APP_BUILD_ID"], campaign_slug, tuple(row),
        actor.id, actor.auth_version, viewer.id, viewer.auth_version,
        auth.get_current_auth_source(), auth.get_campaign_role(campaign_slug),
        request.url_root, get_or_create_csrf_token(),
    ]
    key = secret.encode() if isinstance(secret, str) else secret
    return hmac.new(key, json.dumps(payload, separators=(",", ":")).encode(), hashlib.sha256).hexdigest()


def read_manager_poll(campaign_slug, dependencies):
    """Return a coherent bounded poll, or defer to full ordinary rendering."""
    service = _manager_readers(dependencies)
    connection = get_db()
    if service is None or connection.in_transaction or not _snapshot_connection_supported(connection):
        return None
    prior = connection.execute("PRAGMA query_only").fetchone()[0]
    try:
        connection.execute("PRAGMA query_only = ON")
        return _read_manager_snapshot(campaign_slug, dependencies, service, connection=connection)
    except sqlite3.OperationalError as error:
        # The stock full projection can provision an unprepared catalog.
        # Let its ordinary request own that write without lending it a token.
        if "readonly" not in str(error).lower():
            raise
        return None
    finally:
        connection.execute(f"PRAGMA query_only = {prior}")


@read_snapshot
def _read_manager_snapshot(campaign_slug, dependencies, service, *, connection):
    state_started = time.perf_counter()
    if not active(connection):
        return None
    auth.clear_campaign_visibility_cache(campaign_slug)
    if not auth.has_current_request_read_identity() or not auth.can_manage_campaign_session(campaign_slug):
        abort(403)
    token = _manager_token(connection, campaign_slug)
    if not token:
        return None
    metadata = dependencies.build_session_live_metadata(campaign_slug, "dm")
    state_ms = (time.perf_counter() - state_started) * 1000
    supplied = request.headers.get(MANAGER_STATE_HEADER, "")
    matched = bool(_TOKEN.fullmatch(supplied) and hmac.compare_digest(token, supplied))
    if matched and should_short_circuit_live_response(request.headers, **metadata):
        return build_unchanged_live_payload(**metadata), state_ms, 0.0

    render_started = time.perf_counter()
    if matched:
        active_session = service.get_active_session(campaign_slug)
        summary = None
        if active_session is not None:
            summary = present_session_record(
                active_session, message_count=service.count_visible_messages(active_session.id, can_manage_session=True),
            )
        payload = {
            "changed": True, **metadata,
            "active_session_id": active_session.id if active_session is not None else None,
            "status_html": render_template("_session_status_card.html", active_session=summary, session_subpage="dm"),
        }
    else:
        connection.execute("SAVEPOINT session_manager_render")
        payload = dependencies.build_campaign_session_live_state(campaign_slug, session_subpage="dm", **metadata)
        connection.execute("RELEASE session_manager_render")
        payload["manager_projection_token"] = token
    return payload, state_ms, (time.perf_counter() - render_started) * 1000
