"""Scoped native DM status polling and its guarded Advance command."""

from contextlib import contextmanager
from dataclasses import asdict
from hashlib import sha256
import hmac
import json
import sqlite3
from time import perf_counter

from flask import abort, current_app, g, jsonify, request, url_for

from . import campaign_combat_service as _combat_service_module
from . import combat_models as _combat_models_module
from ._native_read_policy import _capture_function_recipe, _function_recipe_matches
from .auth import (
    can_access_campaign_scope, can_access_own_character, can_manage_campaign_combat,
    clear_campaign_visibility_cache, get_campaign_access_facts, get_current_auth_source,
    get_current_session_record, get_current_user,
)
from .campaign_combat_service import (
    CampaignCombatService, CampaignCombatValidationError, MOVEMENT_VALUE_PATTERN, parse_combat_movement_total,
)
from .campaign_combat_store import CampaignCombatStore
from .character_combat_facts import observe, order_for_native_advance
from .character_store import source_writer_reserved
from .combat_models import (
    COMBAT_SOURCE_KIND_CHARACTER, COMBAT_SOURCE_KIND_MANUAL_NPC, CampaignCombatTrackerRecord,
)
from .combat_presenter import COMBAT_SOURCE_LABELS, format_signed, present_combat_tracker
from .committed_publication import CommittedSourceConflict, _snapshot_connection_supported, active
from .db import get_db, quarantine_source_read_connection, rollback_source_read_connection
from .live_presenter import (
    build_unchanged_live_payload, should_short_circuit_live_response, should_skip_selected_combatant_detail_render,
)
from .prepared_character_runtime import _access_observation


HEADER = "X-Combat-Prepared-Status"
ORDER_FIELD = "displayed_order"


class _Unavailable(Exception):
    pass


class _Compatibility(Exception):
    pass


def bind_renderers(app, status_renderer, response_renderer):
    app.extensions["_prepared_dm_renderers"] = (status_renderer, response_renderer)


def enabled(campaign_slug):
    return campaign_slug in current_app.config["PREPARED_DM_STATUS_CAMPAIGNS"]


def requested(campaign_slug):
    return enabled(campaign_slug) and request.headers.get(HEADER) == "1"


def _recipes(kind, *names):
    return tuple((name, _capture_function_recipe(vars(kind)[name])) for name in names)


_SERVICE = _recipes(CampaignCombatService,
    "_build_player_character_snapshot", "_current_turn_order", "_refresh_combatant_turn_resources",
    "get_tracker", "list_combatants", "get_live_revision", "advance_turn",
    "list_conditions_by_combatant", "list_resource_counters_by_combatant", "list_resource_notes_by_combatant")
_STORE = _recipes(CampaignCombatStore,
    "get_tracker", "list_combatants", "_map_tracker", "_map_combatant",
    "list_conditions", "_map_condition", "list_resource_counters", "list_resource_notes",
    "_map_resource_counter", "_map_resource_note")
_TURN_PROJECTION = (
    (_combat_service_module, _recipes(_combat_service_module, "project_player_combatant", "build_character_combat_snapshot")),
    (_combat_models_module, _recipes(_combat_models_module, "combat_turn_order_key")),
)


def _stock(receiver, kind, recipes):
    return type(receiver) is kind and all(
        name not in vars(receiver) and _function_recipe_matches(recipe, vars(kind).get(name))
        for name, recipe in recipes
    )


def _native(service):
    e = current_app.extensions
    return (_stock(service, CampaignCombatService, _SERVICE)
            and _stock(service.store, CampaignCombatStore, _STORE)
            and all(_function_recipe_matches(recipe, vars(module).get(name))
                    for module, recipes in _TURN_PROJECTION for name, recipe in recipes)
            and service is e["campaign_combat_service"]
            and service.store is e["campaign_combat_store"]
            and service.character_repository is e["character_repository"]
            and service.character_state_service is e["character_state_service"])


@contextmanager
def _owned_read(connection):
    if (connection.in_transaction or not _snapshot_connection_supported(connection)
            or connection.execute("PRAGMA query_only").fetchone()[0] != 0):
        raise _Compatibility("connection")
    opened = False
    changes = connection.total_changes
    primary = None
    try:
        connection.execute("PRAGMA query_only=ON")
        connection.execute("BEGIN")
        opened = True
        if connection.execute("PRAGMA query_only").fetchone()[0] != 1:
            quarantine_source_read_connection(connection)
        yield
    except BaseException as error:
        primary = error
        raise
    finally:
        if g.get("_source_read_fatal_connection") is None:
            if opened and (get_db() is not connection or not connection.in_transaction
                           or connection.total_changes != changes
                           or connection.execute("PRAGMA query_only").fetchone()[0] != 1):
                quarantine_source_read_connection(connection)
            if connection.in_transaction:
                rollback_source_read_connection(connection, primary=primary)
            try:
                connection.execute("PRAGMA query_only=OFF")
                restored = connection.execute("PRAGMA query_only").fetchone()[0] == 0
            except sqlite3.Error:
                restored = False
            if not restored:
                quarantine_source_read_connection(connection)


def _manager(connection, campaign_slug):
    if get_current_auth_source() != "browser_session" or get_current_session_record() is None:
        raise _Compatibility("browser-auth")
    clear_campaign_visibility_cache(campaign_slug)
    if _access_observation(connection, campaign_slug) is None or not can_manage_campaign_combat(campaign_slug):
        abort(403)
    facts = get_campaign_access_facts(campaign_slug)
    if facts is None or facts.system != "DND-5E":
        raise _Compatibility("campaign-system")
    return facts


def _linked(combatants):
    linked = []
    for row in combatants:
        if row.is_player_character and row.character_slug and row.source_kind == COMBAT_SOURCE_KIND_CHARACTER:
            linked.append(row.character_slug)
        elif row.character_slug or not row.is_npc:
            raise _Compatibility("combatant-source")
    if len(linked) != len(set(linked)) or len(combatants) > 256:
        raise _Compatibility("encounter-size")
    return linked


def _serialize(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode()


def _digest(value):
    return sha256(_serialize(value)).hexdigest()


def _order_token(campaign_slug, tracker, combatants, order):
    for row in combatants:
        if row.is_player_character:
            fact = order[row.character_slug]
            if row.display_name != fact.name or row.dexterity_modifier != fact.dexterity_modifier:
                raise _Compatibility("order-drift")
    principal = get_current_user()
    browser_session = get_current_session_record()
    key = current_app.secret_key
    if isinstance(key, str):
        key = key.encode()
    if not isinstance(key, bytes) or not key or principal is None or browser_session is None:
        raise _Compatibility("order-signing")
    basis = (
        "combat-displayed-order-v1", campaign_slug, principal.id, browser_session.id,
        tracker.revision, tracker.round_number, tracker.current_combatant_id,
        [(row.id, row.character_slug, row.display_name, row.turn_value, row.dexterity_modifier,
          row.initiative_priority, order[row.character_slug].committed_revision if row.is_player_character else None)
         for row in combatants],
    )
    return hmac.new(key, _serialize(basis), sha256).hexdigest()


class DisplayedOrderConflict(CampaignCombatValidationError):
    pass


def verify_advance(connection, campaign_slug, service, tracker, combatants, supplied):
    """Called only under the native Advance writer, before any side effect."""
    try:
        if (not enabled(campaign_slug) or not source_writer_reserved(connection)
                or tracker is None or not _native(service) or not isinstance(supplied, str)
                or len(supplied) != 64 or any(c not in "0123456789abcdef" for c in supplied)):
            raise _Unavailable("order-proof")
        _manager(connection, campaign_slug)
        linked = _linked(combatants)
        order = order_for_native_advance(connection, campaign_slug, linked) if linked else {}
        if order is None or not hmac.compare_digest(_order_token(campaign_slug, tracker, combatants, order), supplied):
            raise _Unavailable("order-stale")
    except (_Unavailable, _Compatibility, CommittedSourceConflict) as exc:
        raise DisplayedOrderConflict("Turn order changed. Refresh DM status and review before advancing.") from exc


def _poll(connection, campaign_slug, deps, service, requested_id, detail_header, start):
    if not active(connection):
        raise _Compatibility("inactive-storage")
    campaign = _manager(connection, campaign_slug)
    store = service.store
    tracker = store.get_tracker(campaign_slug)
    combatants = store.list_combatants(campaign_slug)
    if tracker is None:
        if combatants:
            raise _Unavailable("tracker-missing")
        tracker = CampaignCombatTrackerRecord.empty(campaign_slug)
    selected = next((row for row in combatants if row.id == requested_id), None)
    if selected is None and combatants:
        selected = next((row for row in combatants if row.id == tracker.current_combatant_id), combatants[0])
    if selected is not None and selected.is_npc and selected.source_kind != COMBAT_SOURCE_KIND_MANUAL_NPC:
        raise _Compatibility("npc-source")
    linked = _linked(combatants)
    selected_slug = selected.character_slug if selected and selected.is_player_character else None
    if linked:
        facts = observe(connection, campaign_slug, linked, selected_slug=selected_slug)
        if facts is None:
            raise _Unavailable("character-facts")
        order, quick = facts
    else:
        order, quick = {}, None
    if quick is not None:
        if MOVEMENT_VALUE_PATTERN.search(quick.speed) is None:
            raise _Unavailable("movement")
        speed = parse_combat_movement_total(quick.speed)
        if selected.movement_total != speed or selected.movement_remaining > speed:
            raise _Compatibility("movement-drift")
    order_token = _order_token(campaign_slug, tracker, combatants, order)
    selected_id = selected.id if selected else None
    can_link = selected_slug is not None and (
        can_access_campaign_scope(campaign_slug, "characters")
        or can_access_own_character(campaign_slug, selected_slug)
    )
    # Native status uses the same encounter rows in both open and closed Session.
    # The Character link is the standalone authorized sheet, not a Session action.
    selected_basis = None if selected is None else (
        selected.id, selected.revision, selected.source_kind, selected.player_detail_visible,
        asdict(quick) if quick is not None else None, can_link,
    )
    state_token = "prepared-v1:" + _digest((order_token, requested_id, selected_basis))
    revision = tracker.revision
    check_time = (perf_counter() - start) * 1000
    kwargs = dict(view_name="combat-dm", live_revision=revision, state_check_ms=check_time)
    if should_short_circuit_live_response(request.headers, live_revision=revision, live_view_token=state_token):
        payload = build_unchanged_live_payload(live_revision=revision, live_view_token=state_token)
        return deps.build_live_json_response(payload, changed=False, render_ms=0.0, **kwargs)

    rendered = perf_counter()
    ids = [row.id for row in combatants]
    conditions = service.list_conditions_by_combatant(campaign_slug, combatant_ids=ids)
    npc_ids = [selected_id] if selected is not None and selected.is_npc else []
    counters = service.list_resource_counters_by_combatant(campaign_slug, combatant_ids=npc_ids)
    notes = service.list_resource_notes_by_combatant(campaign_slug, combatant_ids=npc_ids)
    view = present_combat_tracker(tracker, combatants, conditions, counters, notes,
                                character_records_by_slug={}, owned_character_slugs=frozenset(),
                                can_manage_combat=True)
    detail = None
    for row in view["combatants"]:
        if row["character_slug"] in order:
            row["subtitle"] = order[row["character_slug"]].subtitle
            row["current_hp"] = row["max_hp"] = row["temp_hp"] = None
            if row["id"] == selected_id:
                row.update(
                    current_hp=quick.current_hp, max_hp=quick.max_hp, temp_hp=quick.temp_hp,
                    state_revision=quick.state_revision, initiative_bonus_label=format_signed(quick.initiative_bonus),
                    speed_label=quick.speed, hit_dice=quick.hit_dice,
                    historical_snapshot=False, snapshot_note="", can_edit_vitals=True,
                    can_edit_movement=True,
                    can_edit_hit_dice=any(pool["can_edit"] for pool in quick.hit_dice["pools"]),
                )
        if row["id"] == selected_id:
            detail = row
    source_kind = selected.source_kind if selected else ""
    detail_token = "prepared-v1:" + _digest((state_token, detail)) if detail else ""
    context = dict(
        campaign=campaign, combat_tracker=view, selected_combatant=detail,
        selected_combatant_id=selected_id, requested_combatant_id=requested_id,
        combat_subpage="dm", combat_dm_view="status", combat_return_view="dm",
        combat_live_state_token=state_token, combat_status_state_token=detail_token,
        can_manage_combat=True, show_clear_tracker_in_summary=False,
        prepared_displayed_order=order_token if combatants else "",
        combat_status_source_mode=source_kind, prepared_linked_character=selected_slug is not None,
        combat_status_source_label=COMBAT_SOURCE_LABELS.get(source_kind, ""),
        combat_status_source_unavailable_message="This combatant was added manually, so there is no linked source detail to inspect yet.",
        can_view_full_character_sheet=can_link,
        full_character_sheet_url=url_for("character_read_view", campaign_slug=campaign_slug, character_slug=selected_slug)
            if can_link else "",
    )
    payload = deps.build_campaign_combat_dm_live_state(
        campaign_slug, selected_combatant_id=selected_id, combat_dm_view="status", live_revision=revision,
        live_view_token=state_token, context=context,
        include_selected_detail=not should_skip_selected_combatant_detail_render(
            requested_detail_state_token=detail_header, selected_detail_state_token=detail_token,
        ),
    )
    return deps.build_live_json_response(payload, changed=True, render_ms=(perf_counter()-rendered)*1000, **kwargs)


def poll(campaign_slug, deps, selected_id, detail_header):
    """Return admitted/pending explicitly, or a separately labeled compatible legacy call."""
    start = perf_counter()
    service = deps.get_campaign_combat_service()
    expected = current_app.extensions["_prepared_dm_renderers"]
    if (not _native(service) or len(expected) != 2
            or deps.build_campaign_combat_dm_live_state is not expected[0]
            or deps.build_live_json_response is not expected[1]):
        return None, "native-provider"
    try:
        with _owned_read(get_db()):
            response = _poll(get_db(), campaign_slug, deps, service, selected_id, detail_header, start)
    except _Compatibility as exc:
        return None, str(exc)
    except (_Unavailable, CommittedSourceConflict) as exc:
        response = jsonify(changed=False)
        response.status_code = 503
        response.headers["Cache-Control"] = "private, no-store"
        response.headers[HEADER] = str(exc) if isinstance(exc, _Unavailable) else "source-conflict"
        return response, None
    finally:
        clear_campaign_visibility_cache(campaign_slug)
    response.headers[HEADER] = "admitted"
    return response, None
