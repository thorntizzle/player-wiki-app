"""Invocation-owned compact Combat display; never refresh saved tracker rows."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import contextmanager, suppress
from dataclasses import astuple, dataclass
from typing import Any

from flask import abort, current_app, flash, url_for, g, request
from yaml import YAMLError

from . import auth as _auth
from ._native_read_policy import _capture_function_recipe, _function_recipe_matches
from .auth import (_current_request_credential_active, campaign_systems_search_visibilities, can_access_own_character,
                   can_access_campaign_scope, can_manage_campaign_dm_content,
                   can_manage_campaign_combat, campaign_scope_access_required, get_current_user, get_authenticated_user,
                   get_current_memberships, get_auth_store, clear_campaign_visibility_cache,
                   get_campaign_access_facts, get_campaign_role, get_current_auth_source)
from .auth_store import AuthStore
from .campaign_combat_service import CampaignCombatService, CampaignCombatValidationError, project_player_combatant
from .campaign_combat_store import CampaignCombatStore
from .character_models import CharacterRecord
from .character_store import CharacterStateConflictError
from .combat_models import CampaignCombatantRecord, CampaignCombatTrackerRecord, combat_turn_order_key
from .committed_publication import (
    active, combat_read_proof, committed_campaign_page_basis, CommittedSourceConflict, proved_play_poll_version,
)
from .db import (get_db, rollback_source_read_connection, quarantine_source_read_connection)
from .system_policy import supports_combat_tracker
from .character_source_reads import SourceReadConflict
from .live_presenter import should_short_circuit_live_response
from .play_npcs import combat_npc_detail_arguments, native_play_npc_sources


_CHARACTER_READ_FAILURES = (
    CommittedSourceConflict, CharacterStateConflictError, OSError, TypeError, ValueError, YAMLError,
)


_PLAY_BOARD_MUTATIONS = frozenset({
    "campaign_combat_advance_turn", "campaign_combat_set_current_turn",
    "campaign_combat_update_turn_value", "campaign_combat_update_vitals",
    "campaign_combat_update_resources", "campaign_combat_add_condition",
    "campaign_combat_update_condition", "campaign_combat_delete_condition",
    "campaign_combat_delete_combatant",
})

_PLAY_POLL_METHODS = tuple(
    (kind, tuple((name, _capture_function_recipe(vars(kind)[name])) for name in methods))
    for kind, methods in (
        (CampaignCombatService, ("list_conditions_by_combatant",)),
        (CampaignCombatStore, ("get_tracker", "list_combatants", "list_conditions",
                               "_map_tracker", "_map_combatant", "_map_condition")),
        (AuthStore, ("get_character_assignment", "_map_assignment")),
    )
)
_PLAY_POLL_PROJECT = _capture_function_recipe(project_player_combatant)
_PLAY_POLL_OWN = _capture_function_recipe(can_access_own_character)
_PLAY_POLL_VISIBILITY_METHODS = tuple(
    (name, _capture_function_recipe(vars(AuthStore)[name]))
    for name in ("list_campaign_visibility_settings", "_map_visibility_setting")
)
_PLAY_POLL_SCOPE_POLICY = tuple(
    (name, _capture_function_recipe(vars(_auth)[name]))
    for name in (
        "campaign_scope_access_required", "can_access_campaign_route_scope", "can_access_campaign_scope",
        "get_campaign_access_facts", "get_repository_store", "get_auth_store",
        "get_effective_campaign_visibility", "get_campaign_scope_visibility", "get_campaign_visibility_settings",
        "get_campaign_default_scope_visibility", "get_campaign_default_visibility_settings",
        "build_default_campaign_visibility_by_scope", "most_private_visibility", "role_satisfies_visibility",
        "get_current_user", "get_campaign_role", "get_current_memberships", "access_decision",
        "campaign_integrity_unavailable_response",
    )
)


@campaign_scope_access_required("combat")
def admit_play_combat_route(*, campaign_slug):
    """Run the ordinary route gate and return only its denial response."""


def native_play_combat_poll_scope(campaign_slug):
    """Only move stock visibility reads into the query-only board snapshot."""
    from .committed_publication import _native_page_proof, _snapshot_connection_supported

    connection = get_db()
    store = get_auth_store()
    return (not connection.in_transaction and _snapshot_connection_supported(connection)
            and _native_page_proof(campaign_slug) and not current_app.url_default_functions
            and all(_function_recipe_matches(recipe, vars(_auth).get(name))
                    for name, recipe in _PLAY_POLL_SCOPE_POLICY)
            and type(store) is AuthStore and "__getattribute__" not in vars(AuthStore)
            and "__getattr__" not in vars(AuthStore)
            and all(name not in vars(store) and _function_recipe_matches(recipe, vars(AuthStore).get(name))
                    for name, recipe in _PLAY_POLL_VISIBILITY_METHODS))


@dataclass(frozen=True, slots=True)
class PlayCombatPollReceipt:
    revision: int
    token: str
    manager: bool
    portraits: tuple[tuple[str, str], ...] = ()
    player_basis: tuple | None = None

    def matches(self, headers):
        return should_short_circuit_live_response(
            headers, live_revision=self.revision, live_view_token=self.token,
        )


def _play_poll_binding(
    connection, service, auth_store, campaign_slug, actor, authenticated, manager,
    *, can_browse_npcs, npc_visibilities,
):
    from .combat_observation_cache import native_play_poll_cache

    pin = proved_play_poll_version(connection)
    if pin is None or type(service) is not CampaignCombatService or current_app.url_default_functions:
        return None
    cache, version = pin
    if not native_play_poll_cache(cache):
        return None
    for receiver, (kind, methods) in zip((service, service.store, auth_store), _PLAY_POLL_METHODS):
        if (type(receiver) is not kind or any(name in vars(receiver)
                or not _function_recipe_matches(recipe, vars(kind).get(name))
                for name, recipe in methods)):
            return None
    if (not _function_recipe_matches(_PLAY_POLL_PROJECT, project_player_combatant)
            or not _function_recipe_matches(_PLAY_POLL_OWN, can_access_own_character)
            or (can_browse_npcs and not native_play_npc_sources(npc_visibilities))
            or not current_app.extensions["_play_combat_poll_sources_native"](connection)):
        return None
    viewer = (campaign_slug, getattr(authenticated, "id", None), getattr(actor, "id", None),
              manager, can_browse_npcs, npc_visibilities, request.url_root, current_app.config["CAMPAIGNS_DIR"])
    return cache, version, viewer


def _play_poll_portraits_current(connection, campaign_slug, portraits):
    if not portraits:
        return True
    from .character_assets import resolve_character_portrait_asset_path
    from .character_repository import load_campaign_character_config

    try:
        campaign = load_campaign_character_config(
            current_app.config["CAMPAIGNS_DIR"], campaign_slug, connection=connection,
        )
        for character_slug, asset in portraits:
            resolve_character_portrait_asset_path(campaign.campaign_dir, character_slug, asset)
    except (CommittedSourceConflict, OSError, RuntimeError, ValueError):
        # The full Character read owns error classification and the response.
        return False
    return True


def _play_poll_portrait_proofs_current(connection, campaign_slug, portraits):
    # A different database version previously caused the full Character read,
    # including current raster validation. Keep that validation for portraits.
    from .committed_character_publication import portrait_bytes

    try:
        for character_slug, asset in portraits:
            proved = portrait_bytes(campaign_slug, character_slug, connection=connection)
            if proved is None or proved[0] != asset:
                return False
    except _CHARACTER_READ_FAILURES:
        return False
    return True


def _play_board_inputs(service, campaign_slug):
    tracker = service.store.get_tracker(campaign_slug) or CampaignCombatTrackerRecord.empty(campaign_slug)
    combatants = service.store.list_combatants(campaign_slug)
    conditions = service.list_conditions_by_combatant(
        campaign_slug, combatant_ids=[row.id for row in combatants],
    )
    return tracker, combatants, conditions


def _player_poll_basis(connection, campaign_slug, board_inputs, owned):
    from .character_combat_facts import has_native_rules_basis
    from .combat_observation_cache import combat_character_input_version

    tracker, combatants, conditions = board_inputs
    if len(combatants) > 64 or sum(map(len, conditions.values())) > 256 or len(owned) > 16:
        return None
    # Rules overrides have a separate authority chain. Continue using the
    # database-wide receipt for those campaigns and for the manager board.
    try:
        if not has_native_rules_basis(connection, campaign_slug):
            return None
        pages = committed_campaign_page_basis(campaign_slug, connection)
        if pages is None:
            return None
        sources = tuple(combat_character_input_version(connection, campaign_slug, slug) for slug in owned)
    except sqlite3.Error:
        return None
    if None in sources:
        return None
    return (
        astuple(tracker), tuple(astuple(row) for row in combatants),
        tuple((key, tuple(astuple(row) for row in rows)) for key, rows in sorted(conditions.items())),
        tuple(owned.items()), pages, sources,
    )


def is_play_combat_board_action():
    return (request.method == "POST" and request.endpoint in _PLAY_BOARD_MUTATIONS
            and request.form.get("return_view") == "play-combat-board")


def play_combat_editor_fields(row, conditions, *, state_revision=None):
    fields = dict(
        is_npc=row.is_npc, combatant_revision=row.revision,
        state_revision=state_revision, initiative_priority=row.initiative_priority,
        movement_remaining=row.movement_remaining, movement_total=row.movement_total,
        has_action=row.has_action, has_bonus_action=row.has_bonus_action,
        has_reaction=row.has_reaction,
        condition_rows=[{"id": condition.id, "name": condition.name,
                         "duration": condition.duration_text} for condition in conditions],
    )
    if row.is_npc:
        fields["player_detail_visible"] = row.player_detail_visible
    return fields


@contextmanager
def _combat_read_view(connection):
    if connection.in_transaction:
        abort(409, description="Combat read requires a fresh read view.")
    from .combat_observation_cache import before_combat_read
    from .committed_publication import COMBAT_COMPATIBILITY_ROSTER_READS, _combat_source_request
    from flask import has_request_context, request

    campaign = (request.view_args or {}).get("campaign_slug") if has_request_context() else None
    snapshot = None
    if _combat_source_request(campaign):
        if request.endpoint in {"api.combat_state", "api.combat_live_state"}:
            snapshot = before_combat_read(connection, api_poll=True)
        elif request.endpoint in COMBAT_COMPATIBILITY_ROSTER_READS:
            snapshot = before_combat_read(connection, compatibility=True)
        else:
            snapshot = before_combat_read(connection)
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
        with combat_read_proof(connection, snapshot):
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


@dataclass(slots=True)
class CombatReadObservation:
    tracker: CampaignCombatTrackerRecord
    combatants: list[CampaignCombatantRecord]
    character_records: dict[str, CharacterRecord]
    character_snapshots: dict[int, tuple[Any | None, bool]]
    source_token: str


def observe_combat_roster(campaign_slug: str, service) -> CombatReadObservation:
    connection = get_db()
    try:
        with _combat_read_view(connection) as read_character:
            activated = active(connection)
            tracker = service.get_tracker(campaign_slug)
            combatants = []
            records = {}
            character_snapshots = {}
            source_facts = []
            for row in service.store.list_combatants(campaign_slug):
                if not row.is_player_character:
                    combatants.append(row)
                    continue
                record = None
                authority = None
                projected = row
                historical = True
                if row.character_slug:
                    try:
                        if activated:
                            record, authority = read_character(campaign_slug, row.character_slug)
                        else:
                            record = service.character_repository.get_combat_seed_character(
                                campaign_slug, row.character_slug,
                            )
                        if record is not None:
                            projected = project_player_combatant(row, record, source_authority=authority)
                            historical = False
                    except _CHARACTER_READ_FAILURES:
                        # The paired read can fail numeric qualification after loading
                        # the visible Character. Recover that seed inside this read view.
                        if activated and record is None:
                            if (get_db() is not connection or not connection.in_transaction
                                    or connection.execute("PRAGMA query_only").fetchone()[0] != 1):
                                raise SourceReadConflict("Combat read lost its owned snapshot.")
                            with suppress(*_CHARACTER_READ_FAILURES):
                                record = service.character_repository.get_combat_seed_character(
                                    campaign_slug, row.character_slug,
                                )
                    if record is not None:
                        records[row.character_slug] = record
                character_snapshots[row.id] = (authority, historical)
                combatants.append(projected)
                source_facts.append((
                    row.id, projected.display_name, projected.initiative_bonus, projected.dexterity_modifier,
                    projected.current_hp, projected.max_hp, projected.temp_hp, projected.movement_total,
                    projected.movement_remaining, historical,
                    record.committed_revision if record is not None else None,
                    record.state_record.revision if record is not None else None,
                    getattr(authority, "identity", ""),
                ))
            source_token = ""
            if source_facts:
                combatants.sort(key=combat_turn_order_key)
                source_token = hashlib.sha256(json.dumps(source_facts, separators=(",", ":")).encode()).hexdigest()
            return CombatReadObservation(tracker, combatants, records, character_snapshots, source_token)
    except (CommittedSourceConflict, SourceReadConflict):
        abort(409, description="Current Combat Character sources are unavailable.")
    except sqlite3.OperationalError as error:
        if "readonly" not in str(error).lower():
            raise
        abort(409, description="Current Combat Character sources need manager review.")


@contextmanager
def play_committed_linked_character_view(campaign_slug: str):
    """Choose the serving branch from verified activation inside the read view."""
    from .auth import campaign_integrity_unavailable_response, get_repository_store
    from .character_store import CharacterStateConflictError

    connection = get_db()
    try:
        with _combat_read_view(connection) as read_character:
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
    """Return scalar display data from one read view."""
    _, context = _read_play_combat(campaign_slug)
    return context


def poll_play_combat_read(campaign_slug, headers, *, check_route_access=False):
    receipt, context = _read_play_combat(
        campaign_slug, poll_headers=headers, check_route_access=check_route_access,
    )
    return receipt, None if receipt.matches(headers) else context


def _read_play_combat(campaign_slug, *, poll_headers=None, check_route_access=False):
    connection = get_db()
    binding = None
    promote = False

    def observe(read_character):
        nonlocal binding, promote
        if check_route_access:
            clear_campaign_visibility_cache(campaign_slug)
            denial = admit_play_combat_route(campaign_slug=campaign_slug)
            if denial is not None:
                abort(denial)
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
        if not check_route_access:
            clear_campaign_visibility_cache(campaign_slug)
        campaign = get_campaign_access_facts(campaign_slug)
        if campaign is None:
            abort(404)
        if not supports_combat_tracker(campaign.system):
            if poll_headers is not None:
                flash(f"Combat tracker support for {campaign.system or 'this system'} is not available yet.", "error")
            abort(404)
        if not can_access_campaign_scope(campaign_slug, "combat"):
            abort(403)
        manager = can_manage_campaign_combat(campaign_slug)
        can_browse_npcs = manager and can_manage_campaign_dm_content(campaign_slug)
        npc_visibilities = campaign_systems_search_visibilities(campaign_slug) if can_browse_npcs else ()
        service = current_app.extensions["campaign_combat_service"]
        binding = _play_poll_binding(
            connection, service, store, campaign_slug, actor, authenticated, manager,
            can_browse_npcs=can_browse_npcs, npc_visibilities=npc_visibilities,
        )
        board_inputs = None
        owned = None
        player_basis = None
        use_player_basis = (not manager and actor is not None and actor == authenticated
                            and get_campaign_role(campaign_slug) == "player"
                            and get_current_auth_source() == "browser_session")

        def player_inputs():
            nonlocal board_inputs, owned, player_basis
            board_inputs = _play_board_inputs(service, campaign_slug)
            owned = {row.character_slug: can_access_own_character(campaign_slug, row.character_slug)
                     for row in board_inputs[1] if row.is_player_character and row.character_slug}
            player_basis = _player_poll_basis(connection, campaign_slug, board_inputs, owned)

        if poll_headers is not None and binding is not None:
            cache, version, viewer = binding
            cached = cache.play_poll_receipt(version, viewer)
            if cached is not None:
                saved_version, saved = cached
                if saved.matches(poll_headers) and _play_poll_portraits_current(connection, campaign_slug, saved.portraits):
                    if saved_version is version:
                        return saved, None
                    if use_player_basis and saved.player_basis is not None:
                        player_inputs()
                        if (player_basis == saved.player_basis
                                and _play_poll_portrait_proofs_current(connection, campaign_slug, saved.portraits)):
                            if not _current_request_credential_active(actor.id, store):
                                abort(403)
                            promote = True
                            return saved, None
        if board_inputs is None:
            if binding is not None and use_player_basis:
                player_inputs()
            else:
                board_inputs = _play_board_inputs(service, campaign_slug)
        tracker, combatants, conditions = board_inputs
        npc_details = combat_npc_detail_arguments(
            campaign_slug, combatants, visible_to=npc_visibilities, is_admin=bool(actor and actor.is_admin),
        ) if can_browse_npcs else {}

        display_rows = []
        portraits = []
        for row in combatants:
            name = row.display_name
            hp, maximum, temporary = row.current_hp, row.max_hp, row.temp_hp
            historical = False
            state_revision = None
            if row.is_player_character:
                if not row.character_slug:
                    raise ValueError("Tracked Character identity is unavailable.")
                record, authority = read_character(campaign_slug, row.character_slug)
                if record is None:
                    raise ValueError("Tracked Character is unavailable.")
                name = record.definition.name
                state_revision = record.state_record.revision
                if binding is not None:
                    asset = str(record.definition.profile.get("portrait_asset_ref") or "").strip()
                    if asset:
                        portraits.append((row.character_slug, asset))
                try:
                    row = project_player_combatant(row, record, source_authority=authority)
                except CampaignCombatValidationError:
                    # Account for admitted historical PCs the same way as the
                    # standalone tracker, without making their values effective.
                    historical = True
                    binding = None
                else:
                    hp, maximum, temporary = row.current_hp, row.max_hp, row.temp_hp
            visible = manager or row.is_player_character or row.player_detail_visible
            href = ""
            if (row.is_player_character and row.character_slug
                    and (manager or (owned[row.character_slug] if owned is not None
                                     else can_access_own_character(campaign_slug, row.character_slug)))):
                href = url_for("campaign_play_view", campaign_slug=campaign_slug,
                    view="character", character=row.character_slug, combatant=row.id, page="overview")
            npc_args = npc_details.get(row.id)
            npc_href = ""
            if row.is_npc and manager:
                npc_href = url_for("campaign_play_view", campaign_slug=campaign_slug, view="npcs",
                                  combatant=row.id)
            row_conditions = conditions.get(row.id, ())
            display = {"id": row.id, "name": name, "turn_value": row.turn_value,
                "character_href": href, "npc_href": npc_href,
                "current": row.id == tracker.current_combatant_id,
                "hp": hp if visible else None, "max_hp": maximum if visible else None,
                "temp_hp": temporary if visible else None,
                "historical": historical and visible,
                "conditions": [condition.name for condition in row_conditions]}
            if npc_args is not None:
                display["npc_source_unavailable"] = not npc_args
                display["npc_has_statblock"] = bool(npc_args)
            if manager:
                display.update(play_combat_editor_fields(row, row_conditions, state_revision=state_revision))
            display_rows.append((row, display))
        if any(row.is_player_character for row, _ in display_rows):
            display_rows.sort(key=lambda pair: combat_turn_order_key(pair[0]))
        rows = [display for _, display in display_rows]
        revision = tracker.revision
        round_number = tracker.round_number
        # Character and NPC source changes can change the visible board
        # without bumping the tracker revision.
        token = hashlib.sha256(json.dumps({"version": "play-read-1", "campaign": campaign_slug,
            "actor": actor.id if actor is not None else None, "manager": manager, "round": round_number,
            "rows": rows}, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()
        receipt = PlayCombatPollReceipt(revision, token, manager, tuple(portraits), player_basis)
        return receipt, {
            "play_combat_campaign_slug": campaign_slug, "play_combat_round": round_number,
            "play_combat_rows": rows, "play_combat_manager": manager,
            "play_combat_metadata": {"live_revision": revision, "live_view_token": token},
        }

    try:
        with _combat_read_view(connection) as read_character:
            receipt, context = observe(read_character)
        if binding is not None and (context is not None or promote):
            cache, version, viewer = binding
            cache.remember_play_poll(version, viewer, receipt)
        return receipt, context
    except (ValueError, CampaignCombatValidationError, CommittedSourceConflict, SourceReadConflict):
        abort(409, description="Current Combat Character values are unavailable. Refresh or ask the manager to review the Character.")
    except sqlite3.OperationalError as error:
        if "readonly" not in str(error).lower():
            raise
        # A missing catalog may try to seed through the ordinary provider.
        # Reads never repair it or retry outside the read-only view.
        abort(409, description="Current Combat sources need manager review.")
