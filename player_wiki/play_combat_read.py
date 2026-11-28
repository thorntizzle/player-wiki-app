"""Invocation-owned compact Combat display; never refresh saved tracker rows."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import contextmanager
from flask import abort, current_app, url_for, g

from .auth import (can_access_own_character, can_access_campaign_scope,
                   can_manage_campaign_combat, get_current_user, get_authenticated_user,
                   get_current_memberships, get_auth_store, clear_campaign_visibility_cache,
                   get_campaign_access_facts)
from .campaign_combat_service import build_character_combat_snapshot, CampaignCombatValidationError
from .committed_publication import active, CommittedSourceConflict
from .db import (get_db, rollback_source_read_connection, quarantine_source_read_connection)
from .system_policy import supports_combat_tracker
from .character_source_reads import SourceReadConflict


@contextmanager
def _compact_read_view(connection):
    if connection.in_transaction:
        abort(409, description="Combat read requires a fresh read view.")
    prior = int(connection.execute("PRAGMA query_only").fetchone()[0])
    primary = None
    opened = False

    def read_character(campaign_slug, character_slug, *, linked=False):
        if not opened or get_db() is not connection or not connection.in_transaction:
            raise SourceReadConflict("Play Character read lost its owned snapshot.")
        pair = current_app.extensions["_play_combat_character_read_pair"](
            connection, campaign_slug, character_slug, linked=linked,
        )
        if get_db() is not connection or not connection.in_transaction:
            raise SourceReadConflict("Play Character read lost its owned snapshot.")
        return pair

    try:
        connection.execute("PRAGMA query_only = ON")
        connection.execute("BEGIN")
        opened = True
        yield read_character
        if not connection.in_transaction:
            raise SourceReadConflict("Combat read lost its owned snapshot.")
    except BaseException as error:
        primary = error
        raise
    finally:
        opened = False
        # A setup delegate may raise after SQLite applies ON or BEGIN. Cleanup
        # owns these effects even when setup did not return successfully.
        try:
            if connection.in_transaction:
                rollback_source_read_connection(connection, primary=primary)
            if g.get("_source_read_fatal_connection") is None:
                connection.execute(f"PRAGMA query_only = {prior}")
        except BaseException as cleanup:
            if g.get("_source_read_fatal_connection") is None:
                try:
                    quarantine_source_read_connection(connection)
                except BaseException as fatal:
                    raise fatal from BaseExceptionGroup("Combat read and cleanup failures",
                        ([primary] if primary is not None else []) + [cleanup])
            raise


@contextmanager
def play_committed_linked_character_view(campaign_slug: str):
    """Choose the serving branch from verified activation inside the read view."""
    from .auth import campaign_integrity_unavailable_response, get_repository_store
    from .character_store import CharacterStateConflictError

    connection = get_db()
    try:
        with _compact_read_view(connection) as read_character:
            try:
                activated = active(connection)
            except CommittedSourceConflict:
                abort(campaign_integrity_unavailable_response())
            if not activated:
                yield None  # The legacy caller runs only after this view closes.
                return
            g.committed_play_linked_attempt = True
            with get_repository_store().play_committed_character_read(campaign_slug):
                clear_campaign_visibility_cache(campaign_slug)
                try:
                    yield read_character
                finally:
                    clear_campaign_visibility_cache(campaign_slug)
    except (CommittedSourceConflict, SourceReadConflict, CharacterStateConflictError, ValueError):
        abort(409, description="Current Combat Character sources are unavailable.")
    except sqlite3.OperationalError as error:
        if "readonly" not in str(error).lower():
            raise
        abort(409, description="Current Combat Character sources need manager review.")


def build_play_combat_read(campaign_slug: str) -> dict[str, object]:
    """Return scalar display data from one read view, with no retained authority.

    Full numeric authority remains intentional: this slice removes write-side
    synchronization, not the checks needed to establish current effective HP.
    A fresh overlay is observed even for a conditional poll.
    """
    connection = get_db()
    def observe(read_character):
        # Do not infer source authority from a mode flag or a cached verdict.
        activated = active(connection)
        if not activated:
            # A SQL snapshot cannot pin legacy file authority. Never silently
            # serve stale tracker HP or introduce a file-based fallback here.
            raise ValueError("Current committed Character authority is unavailable.")
        actor = get_current_user()
        store = get_auth_store()
        authenticated = get_authenticated_user()
        if authenticated is not None and store.get_user_by_id(authenticated.id) != authenticated:
            abort(403)
        if actor is not None and (store.get_user_by_id(actor.id) != actor
                or store.list_memberships_for_user(actor.id) != get_current_memberships()):
            abort(403)
        clear_campaign_visibility_cache(campaign_slug)
        campaign = get_campaign_access_facts(campaign_slug)
        if campaign is None or not supports_combat_tracker(campaign.system):
            abort(404)
        if not can_access_campaign_scope(campaign_slug, "combat"):
            abort(403)
        manager = can_manage_campaign_combat(campaign_slug)
        service = current_app.extensions["campaign_combat_service"]
        tracker = service.store.get_tracker(campaign_slug)  # Never ensure/create.
        combatants = service.store.list_combatants(campaign_slug)
        conditions = service.list_conditions_by_combatant(
            campaign_slug, combatant_ids=[row.id for row in combatants],
        )
        rows = []
        for row in combatants:
            name = row.display_name
            hp, maximum, temporary = row.current_hp, row.max_hp, row.temp_hp
            if row.is_player_character:
                if not row.character_slug:
                    raise ValueError("Tracked Character identity is unavailable.")
                record, authority = read_character(campaign_slug, row.character_slug)
                if record is None:
                    raise ValueError("Tracked Character is unavailable.")
                # Preserve native validation (including max/current/temp bounds),
                # rather than trusting stale saved tracker HP or raw sheet stats.
                values = build_character_combat_snapshot(record, source_authority=authority)
                name = record.definition.name
                hp, maximum, temporary = values["current_hp"], values["max_hp"], values["temp_hp"]
            visible = manager or row.is_player_character or row.player_detail_visible
            href = ""
            if (row.is_player_character and row.character_slug
                    and (manager or can_access_own_character(campaign_slug, row.character_slug))):
                href = url_for("campaign_play_view", campaign_slug=campaign_slug,
                    view="character", character=row.character_slug, combatant=row.id, page="overview")
            rows.append({"id": row.id, "name": name, "turn_value": row.turn_value,
                "character_href": href,
                "current": tracker is not None and row.id == tracker.current_combatant_id,
                "hp": hp if visible else None, "max_hp": maximum if visible else None,
                "temp_hp": temporary if visible else None,
                "conditions": [condition.name for condition in conditions.get(row.id, [])]})
        revision = tracker.revision if tracker is not None else 0
        round_number = tracker.round_number if tracker is not None else 1
        # Output and access identity are observed together. Character changes
        # need not bump the old tracker revision to change this display token.
        token = hashlib.sha256(json.dumps({"version": "play-read-1", "campaign": campaign_slug,
            "actor": actor.id if actor is not None else None, "manager": manager, "round": round_number,
            "rows": rows}, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()
        return {"play_combat_round": round_number, "play_combat_rows": rows,
            "play_combat_metadata": {"live_revision": revision, "live_view_token": token}}

    try:
        with _compact_read_view(connection) as read_character:
            return observe(read_character)
    except (ValueError, CampaignCombatValidationError, CommittedSourceConflict, SourceReadConflict):
        abort(409, description="Current Combat Character values are unavailable. Refresh or ask the manager to review the Character.")
    except sqlite3.OperationalError as error:
        if "readonly" not in str(error).lower():
            raise
        # A missing catalog may try to seed through the ordinary provider.
        # Reads never repair it or retry outside the read-only view.
        abort(409, description="Current Combat sources need manager review.")
