"""Scoped process-worker scheduling; native compiler/store retain every proof.

Runtime ownership and child restart belong to the supervisor. This module never
starts an application or another process and never clears a failed token.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import signal
import sqlite3
import stat
import sys
import threading
import time

from flask import has_request_context

from . import prepared_character_store as store
from .prepared_character_signing import producer_identity_available, recipe_identity


def configured_targets(app) -> tuple[tuple[str, str], ...] | None:
    """Return an explicit diagnostic scope, or discover admitted pairs."""
    keys = ("PREPARED_CHARACTER_CAMPAIGNS", "PREPARED_CHARACTER_SLUGS")
    if all(app.config.get(key, ()) == () for key in keys):
        return None
    scopes = []
    for key in keys:
        raw = app.config.get(key)
        if (type(raw) not in (tuple, list) or not raw
                or any(type(value) is not str or not value or value.strip() != value for value in raw)):
            raise ValueError("Prepared workers require explicit nonempty typed scopes.")
        values = tuple(dict.fromkeys(raw))
        if len(values) > store.WORKER_TARGET_BATCH:
            raise ValueError("Prepared worker scope exceeds 256 target pairs.")
        scopes.append(values)
    campaigns, characters = scopes
    if len(campaigns) * len(characters) > store.WORKER_TARGET_BATCH:
        raise ValueError("Prepared worker scope exceeds 256 target pairs.")
    return tuple((campaign, character) for campaign in campaigns for character in characters)


def start_parent_control(parent_pid: int) -> threading.Event:
    """Stop cooperatively on the owned pipe command; exit on unexpected EOF."""
    if type(parent_pid) is not int or parent_pid <= 0 or os.getppid() != parent_pid:
        raise ValueError("Prepared worker parent identity does not match.")
    stream = sys.stdin
    try:
        pipe = stream is not None and not stream.closed and stat.S_ISFIFO(os.fstat(stream.fileno()).st_mode)
    except (OSError, ValueError, AttributeError):
        pipe = False
    if not pipe:
        raise ValueError("Prepared worker requires its parent's stdin pipe.")
    stop = threading.Event()

    def read_control():
        try:
            while True:
                line = stream.readline(64)
                if not line:
                    if stop.is_set():
                        return
                    # No parent can reap this orphan. Release OS handles even
                    # if a native compile is currently holding the main thread.
                    os._exit(0)
                if line == "stop\n":
                    stop.set()
                else:
                    # Unknown control input grants no permission to keep working.
                    stop.set()
                    return
        except (OSError, ValueError):
            if not stop.is_set():
                os._exit(0)

    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, lambda _signum, _frame: stop.set())
    threading.Thread(target=read_control, name="prepared-parent-control", daemon=True).start()
    return stop


def _worker_id(value):
    if (type(value) is not str or len(value) != 32
            or any(char not in "0123456789abcdef" for char in value)):
        raise ValueError("Prepared worker identity must contain 32 lowercase hexadecimal characters.")


def _ready_targets(app, connection, targets, summary_retry, verified_campaigns, stop_event):
    for campaign in dict.fromkeys(campaign for campaign, _ in targets):
        if stop_event.is_set():
            return ()
        if campaign not in verified_campaigns and summary_retry.prepare(app, connection, campaign):
            verified_campaigns.add(campaign)
    return tuple(target for target in targets if target[0] in verified_campaigns)


def _refresh_optional(app, connection, configured, cursor, summary_retry, verified_campaigns,
                      stop_event, refresh, retry):
    # Optional queues have their own continuation. Their timers cannot tie them
    # to whichever primary batch happens to be active on a refresh tick.
    if configured is None:
        candidates = store.worker_targets(connection, after=cursor)
        if cursor is not None and not candidates:
            candidates = store.worker_targets(connection)
    else:
        start = (configured.index(cursor) + 1) if cursor in configured else 0
        candidates = configured[start:] + configured[:start]
    ready = _ready_targets(app, connection, candidates, summary_retry, verified_campaigns, stop_event)
    attempted = refresh(app, connection, ready, retry, stop_event) if ready and not stop_event.is_set() else None
    if attempted is not None:
        return attempted, True
    if configured is None:
        return candidates[-1] if candidates else None, False
    return cursor, False


def run_worker(app, *, worker_id: str, stop_event: threading.Event) -> None:
    """Round-robin native attempts with token-bound stale backoff, in this child."""
    from .db import get_db
    from .prepared_campaign_availability import RECIPE_VERSION as CAMPAIGN_RECIPE_VERSION
    from .prepared_character_api import refresh_one as refresh_api_values
    from .prepared_character_compiler import CampaignSummaryRetry, _attempt_pending_head, _native_services
    from .prepared_session_scores import refresh_one as refresh_passive_score
    from .systems_store import preparation_catalog_content

    if has_request_context():
        raise RuntimeError("Prepared workers cannot run in an HTTP request.")
    _worker_id(worker_id)
    if not isinstance(stop_event, threading.Event):
        raise ValueError("Prepared worker requires a stop event.")
    configured = configured_targets(app)
    if not producer_identity_available(app.config):
        raise ValueError("Prepared workers require a canonical commit identity.")
    if os.name == "posix":
        try:
            os.nice(5)
        except OSError:
            # Scheduling priority is advisory; source and publication guards
            # remain native regardless of the operating system's permission.
            pass
    schedule = {}
    score_backoff = {}
    score_cursor = None
    next_score_check = 0.0
    api_retry = {}
    api_cursor = None
    next_api_check = 0.0
    with app.app_context():
        connection = get_db()
        _native_services(app)
        summary_retry = CampaignSummaryRetry()
        verified_campaigns = set()
        previous_observation = None
        after = None
        discovered = ()
        while not stop_event.is_set():
            # data_version sees other connections. Schema and own writes also
            # discard the scheduling hint before the next use.
            revision = connection.execute(
                "SELECT data_version,schema_version FROM pragma_data_version, pragma_schema_version"
            ).fetchone()
            observation = (*tuple(revision), connection.total_changes, recipe_identity(CAMPAIGN_RECIPE_VERSION))
            changed = observation != previous_observation
            if changed:
                verified_campaigns.clear()
                previous_observation = observation
            if configured is None:
                if changed or after is not None:
                    continuing = after is not None
                    discovered = store.worker_targets(connection, after=after)
                    if continuing and not discovered:
                        discovered = store.worker_targets(connection)
                        continuing = False
                    after = discovered[-1] if continuing or len(discovered) == store.WORKER_TARGET_BATCH else None
                targets = discovered
            else:
                targets = configured
            # An unavailable numerical head still needs an independent campaign directory.
            ready_targets = _ready_targets(app, connection, targets, summary_retry, verified_campaigns, stop_event)
            if stop_event.is_set():
                break
            heads = store.observe_worker_heads(connection, ready_targets)
            refresh_remaining = False
            for target in ready_targets:
                if stop_event.is_set():
                    break
                # Once real work has run, refresh each later target as reached.
                # Its inputs may have changed during the preceding attempt.
                if refresh_remaining:
                    heads = store.observe_worker_heads(connection, (target,))
                campaign, character = target
                token, pending = heads.get(target, (None, False))
                old_token, delay, due = schedule.get(target, (None, 0.0, 0.0))
                if token != old_token:
                    schedule.pop(target, None)
                    delay, due = 0.0, 0.0
                if not pending:
                    schedule.pop(target, None)
                    continue
                if time.monotonic() < due:
                    continue
                # A scheduler observation is a hint. Recheck the summary and
                # use the ordinary claim and publication proofs for a real attempt.
                outcome = "skipped"
                _native_services(app)
                if summary_retry.prepare(app, connection, campaign):
                    with preparation_catalog_content(app, connection):
                        outcome = _attempt_pending_head(app, connection, campaign, character, token, worker_id)
                else:
                    verified_campaigns.discard(campaign)
                refresh_remaining = True
                delay = min(30.0, 2.0 if not delay else delay * 2.0) if outcome == "stale" else 0.0
                if delay:
                    schedule[target] = token, delay, time.monotonic() + delay
                else:
                    schedule.pop(target, None)
                result = dict.fromkeys(("stale", "failed", "published", "skipped"), 0)
                result[outcome] = 1
                print(json.dumps({"event": "prepared_character_batch", "examined": 1,
                                  "claimed": int(outcome != "skipped"), **result},
                                 sort_keys=True), flush=True)
            if not stop_event.is_set() and (refresh_remaining or time.monotonic() >= next_score_check):
                # Optional score work gets a bounded slice after ordinary
                # sheets publish. Its retry state never marks a sheet failed.
                score_cursor, attempted = _refresh_optional(app, connection, configured, score_cursor,
                    summary_retry, verified_campaigns, stop_event, refresh_passive_score, score_backoff)
                next_score_check = time.monotonic() + (0.5 if attempted else 5.0)
            if not stop_event.is_set() and time.monotonic() >= next_api_check:
                # A busy browser-score queue keeps its first slice without
                # indefinitely deferring exact API values for live-only edits.
                api_cursor, _ = _refresh_optional(app, connection, configured, api_cursor,
                    summary_retry, verified_campaigns, stop_event, refresh_api_values, api_retry)
                next_api_check = time.monotonic() + 5.0
            stop_event.wait(0.5)


def head_status(app) -> dict[str, int]:
    """Read aggregate signed-metadata status, not full readiness or permission."""
    configured = configured_targets(app)
    counts = dict.fromkeys(("current_metadata", "pending", "building", "failed", "unavailable"), 0)
    counts["configured"] = len(configured or ())
    identified = producer_identity_available(app.config)
    connection = None
    try:
        # get_db() can create a missing database/change its journal mode. Status
        # instead uses a genuinely read-only handle and the native store readers.
        uri = Path(app.config["DB_PATH"]).absolute().as_uri() + "?mode=ro"
        with app.app_context():
            connection = sqlite3.connect(uri, uri=True, timeout=0.25, isolation_level=None)
            connection.execute("PRAGMA query_only = ON")
            connection.execute("BEGIN")
            for campaign, character in _status_targets(connection, configured):
                if configured is None:
                    counts["configured"] += 1
                kind = "unavailable"
                try:
                    token = store.current_token(connection, campaign, character) if identified else None
                    if token is not None:
                        head = connection.execute("""SELECT input_token,failed_token,
                            lease_owner,lease_until,unixepoch('now'),error_code
                            FROM main.prepared_character_heads
                            WHERE campaign_slug=? AND character_slug=?""",
                            (campaign, character)).fetchone()
                        metadata = store.read_section(connection, campaign, character, "metadata")
                        if (type(metadata) is dict and metadata.get("campaign_slug") == campaign
                                and metadata.get("character_slug") == character
                                and metadata.get("recipe_version") == store.RECIPE_VERSION):
                            kind = "current_metadata"
                        elif head is not None and head[0] != token:
                            if head[1] == token and head[5] != store.CAMPAIGN_PREREQUISITE_ERROR:
                                kind = "failed"
                            elif type(head[2]) is str and type(head[3]) is int and head[3] > head[4]:
                                kind = "building"
                            else:
                                kind = "pending"
                except (sqlite3.Error, ValueError, TypeError, RecursionError):
                    kind = "unavailable"
                counts[kind] += 1
    except (sqlite3.Error, OSError, ValueError):
        # A failed connection/snapshot cannot establish any current head.
        counts = {key: 0 for key in counts}
        counts["configured"] = counts["unavailable"] = len(configured or ())
    finally:
        if connection is not None:
            try:
                connection.rollback()
            finally:
                connection.close()
    return counts


def _status_targets(connection, configured):
    if configured is not None:
        yield from configured
        return
    after = None
    while True:
        targets = store.worker_targets(connection, after=after)
        yield from targets
        if len(targets) < store.WORKER_TARGET_BATCH:
            return
        after = targets[-1]
