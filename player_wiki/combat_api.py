from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from typing import Any

from flask import Blueprint, abort, current_app, jsonify, request, url_for
from flask.json.provider import DefaultJSONProvider

from ._native_read_policy import _capture_function_recipe, _function_recipe_matches
from .auth import (
    can_access_campaign_scope, can_manage_campaign_combat, clear_campaign_visibility_cache,
    get_authenticated_user, get_current_auth_source, get_current_user, get_repository, has_current_request_read_identity,
)
from .campaign_combat_service import (
    CampaignCombatRevisionConflictError, CampaignCombatService, CampaignCombatValidationError,
)
from .campaign_combat_store import CampaignCombatStore
from .campaign_dm_content_service import CampaignDMContentService
from .campaign_dm_content_store import CampaignDMContentStore
from .character_presenter import (
    ordinary_character_detail_formatter,
    present_combat_character_summary,
    present_combat_serializer_context,
)
from .character_profile import profile_class_level_text
from .character_repository import CharacterRepository
from .character_service import CharacterStateValidationError
from .character_store import CharacterStateConflictError
from .character_workspace_sections import build_combat_character_workspace_sections_payload
from .combat_presenter import DND_5E_CONDITION_OPTIONS, present_combat_tracker
from .combat_observation_cache import before_combat_read
from .committed_publication import CommittedSourceConflict, active
from .db import get_db
from .combat_npc_resources import (
    build_npc_resource_seeds_from_markdown,
    build_npc_resource_seeds_from_systems_entry,
)
from .combat_api_routes import (
    CombatApiReadDependencies,
    CombatCombatantDeleteApiDependencies,
    CombatConditionApiDependencies,
    CombatCustomNpcCreateApiDependencies,
    CombatNpcResourcesUpdateApiDependencies,
    CombatTurnControlApiDependencies,
    register_combat_api_read_routes,
    register_combat_combatant_delete_api_route,
    register_combat_condition_api_routes,
    register_combat_custom_npc_create_api_route,
    register_combat_npc_resources_update_api_route,
    register_combat_turn_control_api_routes,
)
from .live_presenter import (
    build_combat_live_view_token as build_shared_combat_live_view_token,
    build_unchanged_live_payload,
    should_short_circuit_live_response,
)
from .play_combat_read import native_play_combat_poll_scope, observe_combat_roster
from .repository_store import combat_table_campaign_facts
from .system_policy import is_dnd_5e_system, supports_combat_tracker
from .systems_service import ordinary_reconstruction_systems_service


_COMBAT_SERIALIZER_RECIPE = _capture_function_recipe(build_combat_character_workspace_sections_payload)
_API_POLL_PROVIDERS = tuple(
    (name, _capture_function_recipe(globals()[name]))
    for name in ("get_repository", "present_combat_character_summary",
                 "build_combat_character_workspace_sections_payload")
)


def _ordinary_response_providers():
    return (ordinary_character_detail_formatter()
            and all(_function_recipe_matches(recipe, globals().get(name)) for name, recipe in _API_POLL_PROVIDERS))


_API_POLL_JSON_METHODS = tuple(
    (name, _capture_function_recipe(vars(DefaultJSONProvider)[name])) for name in ("dumps", "response")
)
_API_POLL_RECHECK_METHODS = tuple(
    (kind, frozenset(fields), tuple((name, _capture_function_recipe(vars(kind)[name])) for name in methods))
    for kind, fields, methods in (
        (CampaignCombatService, ("store", "character_repository", "character_state_service", "source_resolver",
                                 "session_revision_callback"),
         ("get_tracker", "list_available_player_characters", "list_conditions_by_combatant",
                                 "list_resource_counters_by_combatant", "list_resource_notes_by_combatant")),
        (CampaignCombatStore, (), ("get_tracker", "list_combatants", "list_conditions", "list_resource_counters",
                                   "list_resource_notes", "_map_tracker", "_map_combatant", "_map_condition",
                                   "_map_resource_counter", "_map_resource_note")),
        (CampaignDMContentService, ("store",), ("list_condition_definitions", "list_statblocks")),
        (CampaignDMContentStore, (), ("list_condition_definitions", "list_statblocks", "_map_condition_definition",
                                      "_map_statblock")),
        (CharacterRepository, ("campaigns_dir", "state_store", "_character_payload_cache", "_campaign_config_cache"),
         ("list_visible_characters", "list_characters", "_load_character")),
    )
)
_STOCK_CHARACTER_VISIBILITY = vars(CharacterRepository)["is_character_visible"]
_STOCK_CHARACTER_VISIBILITY_RECIPE = _capture_function_recipe(_STOCK_CHARACTER_VISIBILITY.__func__)


def _native_poll_rechecks(extensions):
    combat = extensions["campaign_combat_service"]
    dm_content = extensions["campaign_dm_content_service"]
    if type(combat) is not CampaignCombatService or type(dm_content) is not CampaignDMContentService:
        return False
    characters = extensions["character_repository"]
    if (combat.character_repository is not characters
            or vars(CharacterRepository).get("is_character_visible") is not _STOCK_CHARACTER_VISIBILITY
            or not _function_recipe_matches(_STOCK_CHARACTER_VISIBILITY_RECIPE, _STOCK_CHARACTER_VISIBILITY.__func__)):
        return False
    return all(
        type(receiver) is kind and vars(receiver).keys() == fields
        and "__getattribute__" not in vars(kind) and "__getattr__" not in vars(kind)
        and all(_function_recipe_matches(recipe, vars(kind).get(name)) for name, recipe in methods)
        for receiver, (kind, fields, methods) in zip(
            (combat, combat.store, dm_content, dm_content.store, characters), _API_POLL_RECHECK_METHODS, strict=True,
        )
    )


@dataclass(slots=True)
class _VersionedCombatPoll:
    cache: Any
    version: Any
    viewer: tuple
    connection: Any
    initial_changes: int

    def current(self):
        return (get_db() is self.connection and not self.connection.in_transaction
                and self.connection.total_changes == self.initial_changes
                and self.cache.observe() is self.version)

    def unchanged_token(self, revision, build_view_token):
        if not self.current():
            return None
        receipt = self.cache.api_poll_receipt(self.version, self.viewer)
        if receipt is None or receipt[0] != revision or not should_short_circuit_live_response(
            request.headers, live_revision=revision, live_view_token=receipt[1],
        ):
            return None
        token = build_view_token()
        if token != receipt[1]:
            return None
        if not has_current_request_read_identity():
            abort(403)
        return token if self.current() else None

    def remember(self, payload):
        if self.current():
            self.cache.remember_api_poll(
                self.version, self.viewer, (payload["live_revision"], payload["live_view_token"]),
            )


def _observe_versioned_poll(campaign_slug):
    """Bind a completed response to the same read inputs before skipping its rich work."""
    if not native_play_combat_poll_scope(campaign_slug):
        return None
    connection = get_db()
    extensions = current_app.extensions
    sources_native = extensions.get("_play_combat_poll_sources_native")
    if sources_native is None or not sources_native(connection) or not _native_poll_rechecks(extensions):
        return None
    systems = extensions["systems_service"]
    if (not ordinary_reconstruction_systems_service(systems)
            or systems.repository_store is not extensions["repository_store"]):
        return None
    if not _ordinary_response_providers():
        return None
    serializer = current_app.json
    if (type(serializer) is not DefaultJSONProvider
            or any(name in vars(serializer) or not _function_recipe_matches(recipe, vars(DefaultJSONProvider).get(name))
                   for name, recipe in _API_POLL_JSON_METHODS)):
        return None
    snapshot = before_combat_read(connection, api_poll=True)
    if snapshot is None:
        return None
    cache, version = snapshot
    try:
        if not active(connection):
            return None
    except CommittedSourceConflict:
        return None  # The ordinary payload owns source errors.
    clear_campaign_visibility_cache(campaign_slug)
    if not has_current_request_read_identity() or not can_access_campaign_scope(campaign_slug, "combat"):
        abort(403)
    viewer = (
        campaign_slug, request.endpoint, request.method, request.url_root, sha256(request.query_string).digest(),
        getattr(get_authenticated_user(), "id", None), getattr(get_current_user(), "id", None),
        get_current_auth_source(), current_app.config.get("BASE_URL"), str(current_app.config["CAMPAIGNS_DIR"]),
    )
    return _VersionedCombatPoll(cache, version, viewer, connection, connection.total_changes)


def register_combat_api(
    api: Blueprint,
    *,
    api_campaign_scope_access_required,
    api_login_required,
    json_error,
    load_json_object,
    coerce_bool,
    get_owned_character_slugs,
    get_character_repository,
    list_visible_character_page_records,
    serialize_campaign,
    flask_campaign_href,
    can_reuse_poll_page_reader=None,
) -> None:
    def require_supported_combat_campaign(campaign_slug: str):
        campaign = None
        if request.endpoint == "api.combat_advance_turn" and _ordinary_response_providers():
            campaign = combat_table_campaign_facts(current_app.extensions.get("repository_store"), campaign_slug)
        if campaign is None:
            campaign = get_repository().get_campaign(campaign_slug)
        if campaign is None:
            abort(404)
        if not supports_combat_tracker(campaign.system):
            raise CampaignCombatValidationError(
                f"Combat tracker support for {campaign.system or 'this system'} is not available yet."
            )
        return campaign

    def build_combat_payload(
        campaign_slug: str, *, include_sidebar_choices: bool = True, poll: _VersionedCombatPoll | None = None,
    ) -> dict[str, Any]:
        campaign = get_repository().get_campaign(campaign_slug)
        if campaign is None:
            abort(404)

        can_manage_combat = can_manage_campaign_combat(campaign_slug)
        can_access_dm_content = can_access_campaign_scope(campaign_slug, "dm_content")
        can_access_systems = can_access_campaign_scope(campaign_slug, "systems")
        can_access_characters = can_access_campaign_scope(campaign_slug, "characters")
        can_access_session = can_access_campaign_scope(campaign_slug, "session")
        combat_system_supported = supports_combat_tracker(campaign.system)

        tracker_view: dict[str, Any] = {
            "round_number": 1,
            "current_turn_label": "",
            "has_current_turn": False,
            "combatant_count": 0,
            "combatants": [],
        }
        available_character_choices: list[dict[str, str]] = []
        available_statblock_choices: list[dict[str, str]] = []
        combat_condition_options = list(DND_5E_CONDITION_OPTIONS)
        live_revision = 0
        requested_combatant_id: int | None = None
        selected_combatant: dict[str, Any] | None = None
        selected_player_character: dict[str, Any] | None = None
        selected_player_combat_sections: list[dict[str, Any]] = []
        combat_source_token = ""
        player_character_targets: list[dict[str, Any]] = []
        try:
            requested_combatant_id = int(str(request.args.get("combatant") or "").strip())
        except ValueError:
            requested_combatant_id = None

        if combat_system_supported:
            combat_service = current_app.extensions["campaign_combat_service"]
            dm_content_service = current_app.extensions["campaign_dm_content_service"]
            observation = observe_combat_roster(campaign_slug, combat_service)
            live_revision = observation.tracker.revision
            combat_source_token = observation.source_token
            combatants = observation.combatants
            combatant_ids = [row.id for row in combatants]
            character_records_by_slug = observation.character_records
            tracker_view = present_combat_tracker(
                observation.tracker,
                combatants,
                combat_service.list_conditions_by_combatant(campaign_slug, combatant_ids=combatant_ids),
                combat_service.list_resource_counters_by_combatant(campaign_slug, combatant_ids=combatant_ids),
                combat_service.list_resource_notes_by_combatant(campaign_slug, combatant_ids=combatant_ids),
                character_records_by_slug=character_records_by_slug,
                character_snapshots=observation.character_snapshots,
                owned_character_slugs=get_owned_character_slugs(campaign_slug),
                can_manage_combat=can_manage_combat,
            )
            combatant_cards = [
                dict(combatant)
                for combatant in list(tracker_view.get("combatants") or [])
                if isinstance(combatant, dict)
            ]
            current_combatant = next(
                (combatant for combatant in combatant_cards if combatant.get("is_current_turn")),
                None,
            )
            if requested_combatant_id is not None:
                selected_combatant = next(
                    (
                        combatant
                        for combatant in combatant_cards
                        if int(combatant.get("id") or 0) == requested_combatant_id
                    ),
                    None,
                )
            if selected_combatant is None:
                selected_combatant = current_combatant or (combatant_cards[0] if combatant_cards else None)

            owned_character_slugs = get_owned_character_slugs(campaign_slug)
            player_character_cards = [
                combatant
                for combatant in combatant_cards
                if str(combatant.get("character_slug") or "").strip()
                and (
                    can_manage_combat
                    or str(combatant.get("character_slug") or "").strip() in owned_character_slugs
                )
            ]
            if requested_combatant_id is not None:
                selected_player_character = next(
                    (
                        combatant
                        for combatant in player_character_cards
                        if int(combatant.get("id") or 0) == requested_combatant_id
                    ),
                    None,
                )
            if selected_player_character is None and selected_combatant is not None:
                selected_combatant_slug = str(selected_combatant.get("character_slug") or "").strip()
                selected_player_character = next(
                    (
                        combatant
                        for combatant in player_character_cards
                        if selected_combatant_slug
                        and str(combatant.get("character_slug") or "").strip() == selected_combatant_slug
                    ),
                    None,
                )
            if selected_player_character is None:
                selected_player_character = next(
                    (combatant for combatant in player_character_cards if combatant.get("is_current_turn")),
                    None,
                ) or (player_character_cards[0] if player_character_cards else None)
            player_character_targets = [
                {
                    "combatant_id": combatant.get("id"),
                    "character_slug": combatant.get("character_slug"),
                    "name": combatant.get("name"),
                    "subtitle": combatant.get("subtitle"),
                    "is_selected": (
                        selected_player_character is not None
                        and combatant.get("id") == selected_player_character.get("id")
                    ),
                    "href": flask_campaign_href(campaign_slug, f"combat?combatant={combatant.get('id')}"),
                    "flask_href": url_for(
                        "campaign_combat_view",
                        campaign_slug=campaign_slug,
                        combatant=combatant.get("id"),
                    ),
                }
                for combatant in player_character_cards
            ]

        selected_combatant_id = (
            int(selected_combatant.get("id"))
            if selected_combatant is not None and selected_combatant.get("id") is not None
            else None
        )
        def build_view_token():
            return build_shared_combat_live_view_token(
                campaign_slug,
                "player",
                selected_combatant_id=selected_combatant_id,
                can_manage_combat=can_manage_campaign_combat(campaign_slug),
                owned_character_slugs=get_owned_character_slugs(campaign_slug),
                include_dm_view_part=False,
                combat_source_token=combat_source_token,
                normalize_hash_parts=True,
            )

        selected_player_record = None
        if combat_system_supported and selected_player_character is not None:
            selected_player_slug = str(selected_player_character.get("character_slug") or "").strip()
            selected_player_record = character_records_by_slug.get(selected_player_slug)

        unchanged_token = None
        if poll is not None:
            poll.viewer += (
                can_manage_combat, can_access_dm_content, can_access_systems, can_access_characters, can_access_session,
                selected_player_record.definition.character_slug if selected_player_record is not None else None,
            )
            unchanged_token = poll.unchanged_token(live_revision, build_view_token)
        if combat_system_supported:
            if unchanged_token is None and selected_player_record is not None:
                from .character_page_records import (
                    list_character_source_page_records, list_visible_character_page_records as read_page_records,
                )
                from .character_request_context import selected_character_read_context

                from .character_source_reads import SourceReadConflict

                extensions = current_app.extensions
                systems_service = extensions["systems_service"]
                workspace_serializer = build_combat_character_workspace_sections_payload
                present_selection = (
                    present_combat_character_summary
                    if _function_recipe_matches(_COMBAT_SERIALIZER_RECIPE, workspace_serializer)
                    else present_combat_serializer_context
                )
                dnd_character = (is_dnd_5e_system(campaign.system)
                                 and is_dnd_5e_system(selected_player_record.definition.system))
                checked_advance = (
                    request.endpoint == "api.combat_advance_turn" and request.method == "POST"
                    and (request.view_args or {}).get("campaign_slug") == campaign_slug
                    and can_reuse_poll_page_reader is not None and can_reuse_poll_page_reader()
                    and ordinary_reconstruction_systems_service(systems_service)
                    and systems_service.repository_store is extensions["repository_store"]
                    and _ordinary_response_providers()
                    and combat_table_campaign_facts(extensions["repository_store"], campaign_slug) is not None
                )

                def present_selected(*, checked):
                    page_store = extensions["campaign_page_store"] if checked else None
                    with selected_character_read_context(
                        selected_player_record, campaign=campaign, systems_service=systems_service, page_store=page_store,
                        enabled=checked and dnd_character,
                        retry_on_basis_change=poll is not None,
                    ) as (read_systems, read_pages):
                        campaign_page_records = (
                            list_visible_character_page_records(campaign_slug, campaign) if read_pages is page_store
                            else list_character_source_page_records(
                                read_pages, campaign_slug, campaign, visible_page_reader=read_page_records,
                            )
                        )
                        return present_selection(
                            campaign, selected_player_record,
                            systems_service=read_systems, campaign_page_records=campaign_page_records,
                        )

                try:
                    selected_player_detail = present_selected(checked=poll is not None or checked_advance)
                except (CommittedSourceConflict, SourceReadConflict):
                    if not checked_advance:
                        raise
                    # The write is already complete. Rebuild only its legacy response.
                    selected_player_detail = present_selected(checked=False)
                selected_player_combat_sections = workspace_serializer(selected_player_detail)

            # Manager choices can check portrait paths outside SQLite.
            if can_manage_combat and include_sidebar_choices:
                available_character_choices = [
                    {
                        "slug": record.definition.character_slug,
                        "name": record.definition.name,
                        "subtitle": profile_class_level_text(record.definition.profile).strip(),
                        "initiative_bonus": str(int(record.definition.stats.get("initiative_bonus") or 0)),
                    }
                    for record in combat_service.list_available_player_characters(campaign_slug)
                ]

                if can_access_dm_content:
                    available_statblock_choices = [
                        {
                            "id": str(statblock.id),
                            "title": statblock.title,
                            "subtitle": f"HP {statblock.max_hp} - Speed {statblock.speed_text}",
                            "initiative_bonus": (
                                f"+{statblock.initiative_bonus}"
                                if statblock.initiative_bonus > 0
                                else str(statblock.initiative_bonus)
                            ),
                        }
                        for statblock in dm_content_service.list_statblocks(campaign_slug)
                    ]

            combat_condition_options = sorted(
                {
                    *DND_5E_CONDITION_OPTIONS,
                    *[
                        definition.name
                        for definition in dm_content_service.list_condition_definitions(campaign_slug)
                    ],
                }
            )

        if unchanged_token is not None:
            if poll.current():
                return build_unchanged_live_payload(live_revision=live_revision, live_view_token=unchanged_token)
            # A later source change invalidated the shortcut during the ordinary checks.
            clear_campaign_visibility_cache(campaign_slug)
            if not has_current_request_read_identity() or not can_access_campaign_scope(campaign_slug, "combat"):
                abort(403)
            return build_combat_payload(campaign_slug, include_sidebar_choices=include_sidebar_choices)
        live_view_token = build_view_token()
        return {
            "campaign": serialize_campaign(campaign),
            "combat_system_supported": combat_system_supported,
            "changed": True,
            "live_revision": live_revision,
            "live_view_token": live_view_token,
            "tracker": tracker_view,
            "selected_combatant_id": selected_combatant_id,
            "selected_combatant": selected_combatant,
            "selected_player_character": selected_player_character,
            "selected_player_combat_sections": selected_player_combat_sections,
            "player_character_targets": player_character_targets,
            "available_character_choices": available_character_choices,
            "available_statblock_choices": available_statblock_choices,
            "combat_condition_options": combat_condition_options,
            "poll_settings": {
                "active_interval_ms": 500,
                "idle_interval_ms": 3000,
                "idle_threshold_ms": 30000,
            },
            "links": {
                "flask_combat_url": url_for("campaign_combat_view", campaign_slug=campaign_slug),
                "flask_campaign_url": url_for("campaign_view", campaign_slug=campaign_slug),
                "flask_characters_url": (
                    url_for("character_roster_view", campaign_slug=campaign_slug)
                    if can_access_characters
                    else ""
                ),
                "flask_session_url": (
                    url_for("campaign_session_view", campaign_slug=campaign_slug)
                    if can_access_session
                    else ""
                ),
                "flask_dm_status_url": (
                    url_for("campaign_combat_dm_view", campaign_slug=campaign_slug)
                    if can_manage_combat
                    else ""
                ),
                "flask_dm_controls_url": (
                    url_for("campaign_combat_dm_view", campaign_slug=campaign_slug, view="controls")
                    if can_manage_combat
                    else ""
                ),
                "flask_status_url": (
                    url_for("campaign_combat_dm_view", campaign_slug=campaign_slug)
                    if can_manage_combat
                    else ""
                ),
            },
            "permissions": {
                "can_manage_combat": can_manage_combat,
                "can_access_dm_content": can_access_dm_content,
                "can_access_systems": can_access_systems,
            },
        }


    def read_combat_response(campaign_slug: str, *, include_sidebar_choices: bool = True):
        poll = None
        if can_reuse_poll_page_reader is not None and can_reuse_poll_page_reader():
            poll = _observe_versioned_poll(campaign_slug)
        payload = build_combat_payload(campaign_slug, include_sidebar_choices=include_sidebar_choices, poll=poll)
        metadata = {
            "live_revision": payload["live_revision"],
            "live_view_token": payload["live_view_token"],
        }
        changed = payload["changed"]
        if changed and should_short_circuit_live_response(request.headers, **metadata):
            response = jsonify({"ok": True, **build_unchanged_live_payload(**metadata)})
        else:
            response = jsonify({"ok": True, **payload})
        if changed and poll is not None:
            poll.remember(payload)
        return response

    register_combat_api_read_routes(
        api,
        dependencies=CombatApiReadDependencies(
            combat_scope_access_required=api_campaign_scope_access_required("combat"),
            read_combat_response=read_combat_response,
        ),
    )

    @api.get("/campaigns/<campaign_slug>/combat/systems-monsters/search")
    @api_campaign_scope_access_required("combat")
    @api_login_required
    def combat_search_systems_monsters(campaign_slug: str):
        if not can_manage_campaign_combat(campaign_slug):
            return json_error("You do not have permission to manage combat.", 403, code="forbidden")
        if not can_access_campaign_scope(campaign_slug, "systems"):
            return json_error("You do not have access to campaign systems.", 403, code="forbidden")

        query = request.args.get("q", "").strip()
        if len(query) < 2:
            return jsonify(
                {
                    "ok": True,
                    "results": [],
                    "message": "Type at least 2 letters to search the Systems monster list.",
                }
            )

        campaign = get_repository().get_campaign(campaign_slug)
        if campaign is None:
            abort(404)
        if not supports_combat_tracker(campaign.system):
            return jsonify(
                {
                    "ok": True,
                    "results": [],
                    "message": "Combat tracker support for this campaign system is not available yet.",
                }
            )

        systems_service = current_app.extensions["systems_service"]
        results = []
        for entry in systems_service.search_monster_entries_for_campaign(
            campaign_slug,
            query=query,
            limit=30,
        ):
            seed = systems_service.build_monster_combat_seed(entry)
            results.append(
                {
                    "entry_key": entry.entry_key,
                    "title": entry.title,
                    "source_id": entry.source_id,
                    "subtitle": f"HP {seed.max_hp} - Speed {seed.speed_label or f'{seed.movement_total} ft.'}",
                    "initiative_bonus": (
                        f"+{seed.initiative_bonus}"
                        if seed.initiative_bonus > 0
                        else str(seed.initiative_bonus)
                    ),
                }
            )

        message = (
            "Showing the first 30 matching monsters."
            if len(results) == 30
            else (
                f"Found {len(results)} matching monster{'s' if len(results) != 1 else ''}."
                if results
                else "No Systems monsters matched that search."
            )
        )
        return jsonify({"ok": True, "results": results, "message": message})

    @api.post("/campaigns/<campaign_slug>/combat/player-combatants")
    @api_campaign_scope_access_required("combat")
    @api_login_required
    def combat_add_player(campaign_slug: str):
        if not can_manage_campaign_combat(campaign_slug):
            return json_error("You do not have permission to manage combat.", 403, code="forbidden")

        user = get_current_user()
        if user is None:
            return json_error("Authentication required.", 401, code="auth_required")

        try:
            payload = load_json_object()
            require_supported_combat_campaign(campaign_slug)
            current_app.extensions["campaign_combat_service"].add_player_character(
                campaign_slug,
                character_slug=str(payload.get("character_slug") or "").strip(),
                turn_value=payload.get("turn_value"),
                initiative_priority=payload.get("initiative_priority"),
                created_by_user_id=user.id,
            )
        except (CampaignCombatValidationError, ValueError) as exc:
            return json_error(str(exc), 400, code="validation_error")

        return jsonify({"ok": True, **build_combat_payload(campaign_slug)})

    register_combat_custom_npc_create_api_route(
        api,
        dependencies=CombatCustomNpcCreateApiDependencies(
            combat_scope_access_required=api_campaign_scope_access_required("combat"),
            login_required=api_login_required,
            can_manage_combat=lambda campaign_slug: can_manage_campaign_combat(campaign_slug),
            get_current_user=lambda: get_current_user(),
            load_json_object=load_json_object,
            require_supported_combat_campaign=require_supported_combat_campaign,
            get_combat_service=lambda: current_app.extensions["campaign_combat_service"],
            build_combat_payload=build_combat_payload,
            json_error=json_error,
        ),
    )

    @api.post("/campaigns/<campaign_slug>/combat/statblock-combatants")
    @api_campaign_scope_access_required("combat")
    @api_login_required
    def combat_add_statblock_npc(campaign_slug: str):
        if not can_manage_campaign_combat(campaign_slug):
            return json_error("You do not have permission to manage combat.", 403, code="forbidden")
        if not can_access_campaign_scope(campaign_slug, "dm_content"):
            return json_error("You do not have access to DM Content.", 403, code="forbidden")

        user = get_current_user()
        if user is None:
            return json_error("Authentication required.", 401, code="auth_required")

        try:
            payload = load_json_object()
            require_supported_combat_campaign(campaign_slug)
            statblock_id = int(payload.get("statblock_id"))
        except (CampaignCombatValidationError, TypeError, ValueError) as exc:
            return json_error(str(exc) if str(exc) else "Choose a valid DM Content statblock to add.", 400, code="validation_error")

        dm_content_service = current_app.extensions["campaign_dm_content_service"]
        statblock = dm_content_service.get_statblock(campaign_slug, statblock_id)
        if statblock is None:
            return json_error("Choose a valid DM Content statblock to add.", 400, code="validation_error")

        resource_counter_seeds, resource_note_seeds = build_npc_resource_seeds_from_markdown(
            statblock.body_markdown,
            source_label="DM Content",
        )
        try:
            current_app.extensions["campaign_combat_service"].add_npc_combatant(
                campaign_slug,
                display_name=str(payload.get("display_name") or "").strip() or statblock.title,
                turn_value=payload.get("turn_value") if payload.get("turn_value") not in (None, "") else statblock.initiative_bonus,
                initiative_bonus=statblock.initiative_bonus,
                dexterity_modifier=dm_content_service.get_statblock_dexterity_modifier(statblock),
                initiative_priority=payload.get("initiative_priority"),
                current_hp=statblock.max_hp,
                max_hp=statblock.max_hp,
                temp_hp=0,
                movement_total=statblock.movement_total,
                source_kind="dm_statblock",
                source_ref=str(statblock.id),
                display_name_is_override=bool(str(payload.get("display_name") or "").strip()),
                turn_value_is_override=bool(str(payload.get("turn_value") or "").strip()),
                resource_counter_seeds=resource_counter_seeds,
                resource_note_seeds=resource_note_seeds,
                created_by_user_id=user.id,
            )
        except CampaignCombatValidationError as exc:
            return json_error(str(exc), 400, code="validation_error")

        return jsonify({"ok": True, **build_combat_payload(campaign_slug)})

    @api.post("/campaigns/<campaign_slug>/combat/systems-monsters")
    @api_campaign_scope_access_required("combat")
    @api_login_required
    def combat_add_systems_monster(campaign_slug: str):
        if not can_manage_campaign_combat(campaign_slug):
            return json_error("You do not have permission to manage combat.", 403, code="forbidden")
        if not can_access_campaign_scope(campaign_slug, "systems"):
            return json_error("You do not have access to campaign systems.", 403, code="forbidden")

        user = get_current_user()
        if user is None:
            return json_error("Authentication required.", 401, code="auth_required")

        try:
            payload = load_json_object()
            require_supported_combat_campaign(campaign_slug)
        except (CampaignCombatValidationError, ValueError) as exc:
            return json_error(str(exc), 400, code="validation_error")

        entry_key = str(payload.get("entry_key") or "").strip()
        monster_entry = current_app.extensions["systems_service"].get_entry_for_campaign(campaign_slug, entry_key)
        if monster_entry is None or monster_entry.entry_type != "monster":
            return json_error("Choose a valid Systems monster to add.", 400, code="validation_error")

        monster_seed = current_app.extensions["systems_service"].build_monster_combat_seed(monster_entry)
        resource_counter_seeds, resource_note_seeds = build_npc_resource_seeds_from_systems_entry(
            monster_entry,
            source_label=f"Systems {monster_entry.source_id}",
        )
        try:
            current_app.extensions["campaign_combat_service"].add_npc_combatant(
                campaign_slug,
                display_name=str(payload.get("display_name") or "").strip() or monster_entry.title,
                turn_value=payload.get("turn_value") if payload.get("turn_value") not in (None, "") else monster_seed.initiative_bonus,
                initiative_bonus=monster_seed.initiative_bonus,
                dexterity_modifier=monster_seed.dexterity_modifier,
                initiative_priority=payload.get("initiative_priority"),
                current_hp=monster_seed.max_hp,
                max_hp=monster_seed.max_hp,
                temp_hp=0,
                movement_total=monster_seed.movement_total,
                source_kind="systems_monster",
                source_ref=monster_entry.entry_key,
                display_name_is_override=bool(str(payload.get("display_name") or "").strip()),
                turn_value_is_override=bool(str(payload.get("turn_value") or "").strip()),
                resource_counter_seeds=resource_counter_seeds,
                resource_note_seeds=resource_note_seeds,
                created_by_user_id=user.id,
            )
        except CampaignCombatValidationError as exc:
            return json_error(str(exc), 400, code="validation_error")

        return jsonify({"ok": True, **build_combat_payload(campaign_slug)})

    register_combat_turn_control_api_routes(
        api,
        dependencies=CombatTurnControlApiDependencies(
            combat_scope_access_required=api_campaign_scope_access_required("combat"),
            login_required=api_login_required,
            can_manage_combat=can_manage_campaign_combat,
            get_current_user=lambda: get_current_user(),
            load_json_object=load_json_object,
            require_supported_combat_campaign=require_supported_combat_campaign,
            get_combat_service=lambda: current_app.extensions["campaign_combat_service"],
            build_combat_payload=build_combat_payload,
            json_error=json_error,
        ),
    )

    @api.patch("/campaigns/<campaign_slug>/combat/combatants/<int:combatant_id>/vitals")
    @api_campaign_scope_access_required("combat")
    @api_login_required
    def combat_vitals_update(campaign_slug: str, combatant_id: int):
        user = get_current_user()
        if user is None:
            return json_error("Authentication required.", 401, code="auth_required")

        combat_service = current_app.extensions["campaign_combat_service"]
        combatant = combat_service.get_combatant(campaign_slug, combatant_id)
        if combatant is None:
            abort(404)

        try:
            payload = load_json_object()
            require_supported_combat_campaign(campaign_slug)
            if combatant.is_player_character and combatant.character_slug:
                if not can_manage_campaign_combat(campaign_slug) and combatant.character_slug not in get_owned_character_slugs(campaign_slug):
                    return json_error("You do not have permission to edit this combatant.", 403, code="forbidden")
                combat_service.update_player_character_vitals(
                    campaign_slug,
                    combatant_id,
                    expected_revision=int(payload.get("expected_revision")),
                    current_hp=payload.get("current_hp"),
                    temp_hp=payload.get("temp_hp"),
                    updated_by_user_id=user.id,
                )
            else:
                if not can_manage_campaign_combat(campaign_slug):
                    return json_error("You do not have permission to edit this combatant.", 403, code="forbidden")
                expected_combatant_revision = payload.get("expected_combatant_revision")
                combat_service.update_npc_vitals(
                    campaign_slug,
                    combatant_id,
                    expected_revision=(
                        int(expected_combatant_revision)
                        if expected_combatant_revision is not None and str(expected_combatant_revision).strip()
                        else None
                    ),
                    current_hp=payload.get("current_hp"),
                    max_hp=payload.get("max_hp"),
                    temp_hp=payload.get("temp_hp"),
                    movement_total=payload.get("movement_total"),
                    updated_by_user_id=user.id,
                )
        except CharacterStateConflictError:
            return json_error(
                "This sheet changed in another session. Refresh and try again.",
                409,
                code="state_conflict",
            )
        except CampaignCombatRevisionConflictError:
            return json_error(
                "This combatant changed in another combat view. Refresh and try again.",
                409,
                code="state_conflict",
            )
        except (CampaignCombatValidationError, CharacterStateValidationError, ValueError) as exc:
            return json_error(str(exc), 400, code="validation_error")

        return jsonify({"ok": True, **build_combat_payload(campaign_slug)})

    @api.patch("/campaigns/<campaign_slug>/combat/combatants/<int:combatant_id>/resources")
    @api_campaign_scope_access_required("combat")
    @api_login_required
    def combat_resources_update(campaign_slug: str, combatant_id: int):
        user = get_current_user()
        if user is None:
            return json_error("Authentication required.", 401, code="auth_required")

        combat_service = current_app.extensions["campaign_combat_service"]
        combatant = combat_service.get_combatant(campaign_slug, combatant_id)
        if combatant is None:
            abort(404)
        if combatant.is_player_character and combatant.character_slug:
            if not can_manage_campaign_combat(campaign_slug) and combatant.character_slug not in get_owned_character_slugs(
                campaign_slug
            ):
                return json_error("You do not have permission to edit this combatant.", 403, code="forbidden")
        elif not can_manage_campaign_combat(campaign_slug):
            return json_error("You do not have permission to manage combat.", 403, code="forbidden")

        try:
            payload = load_json_object()
            require_supported_combat_campaign(campaign_slug)
            movement_changed = False
            if "movement_remaining" in payload:
                raw_movement = payload["movement_remaining"]
                normalized_movement = "" if raw_movement is None else str(raw_movement).strip()
                if normalized_movement:
                    try:
                        parsed_movement = int(normalized_movement)
                    except ValueError:
                        pass  # Let update_resources report the invalid value.
                    else:
                        movement_changed = (
                            parsed_movement >= 0
                            and parsed_movement != combatant.movement_remaining
                        )
            if (combatant.is_player_character and combatant.character_slug
                    and movement_changed):
                character_record = get_character_repository().get_visible_character(
                    campaign_slug, combatant.character_slug
                )
                if character_record is None:
                    return json_error("That Character is unavailable.", 404, code="not_found")
                authority = current_app.extensions["character_state_service"].current_authority(
                    character_record
                )
                if (authority is not None
                        and not authority.field_status("stats.speed").is_effective):
                    return json_error(
                        "Movement needs manager repair before it can change.",
                        409, code="source_needs_repair",
                    )
            expected_combatant_revision = payload.get("expected_combatant_revision")
            if "expected_combatant_revision" in payload:
                if (isinstance(expected_combatant_revision, bool)
                        or not str(expected_combatant_revision).strip().isdigit()):
                    raise ValueError("Invalid combatant revision. Refresh and try again.")
                expected_resource_revision = int(expected_combatant_revision)
            else:
                from .committed_publication import active
                expected_resource_revision = (
                    combatant.revision if active() and combatant.is_player_character
                    and combatant.character_slug else None
                )
            resource_updates = {
                field: coerce_bool(payload[field], label=field)
                for field in ("has_action", "has_bonus_action", "has_reaction")
                if field in payload
            }
            if "movement_remaining" in payload:
                resource_updates["movement_remaining"] = payload["movement_remaining"]
            combat_service.update_resources(
                campaign_slug,
                combatant_id,
                expected_revision=expected_resource_revision,
                **resource_updates,
                updated_by_user_id=user.id,
            )
        except CampaignCombatRevisionConflictError:
            return json_error(
                "This combatant changed in another combat view. Refresh and try again.",
                409,
                code="state_conflict",
            )
        except (CampaignCombatValidationError, ValueError) as exc:
            return json_error(str(exc), 400, code="validation_error")

        return jsonify({"ok": True, **build_combat_payload(campaign_slug)})

    register_combat_npc_resources_update_api_route(
        api,
        dependencies=CombatNpcResourcesUpdateApiDependencies(
            combat_scope_access_required=api_campaign_scope_access_required("combat"),
            login_required=api_login_required,
            can_manage_combat=lambda campaign_slug: can_manage_campaign_combat(campaign_slug),
            get_current_user=lambda: get_current_user(),
            load_json_object=load_json_object,
            require_supported_combat_campaign=require_supported_combat_campaign,
            get_combat_service=lambda: current_app.extensions["campaign_combat_service"],
            build_combat_payload=build_combat_payload,
            json_error=json_error,
        ),
    )

    register_combat_condition_api_routes(
        api,
        dependencies=CombatConditionApiDependencies(
            combat_scope_access_required=api_campaign_scope_access_required("combat"),
            login_required=api_login_required,
            can_manage_combat=can_manage_campaign_combat,
            get_current_user=get_current_user,
            load_json_object=load_json_object,
            require_supported_combat_campaign=require_supported_combat_campaign,
            get_combat_service=lambda: current_app.extensions["campaign_combat_service"],
            build_combat_payload=build_combat_payload,
            json_error=json_error,
        ),
    )

    register_combat_combatant_delete_api_route(
        api,
        dependencies=CombatCombatantDeleteApiDependencies(
            combat_scope_access_required=api_campaign_scope_access_required("combat"),
            login_required=api_login_required,
            can_manage_combat=can_manage_campaign_combat,
            require_supported_combat_campaign=require_supported_combat_campaign,
            get_combat_service=lambda: current_app.extensions["campaign_combat_service"],
            build_combat_payload=build_combat_payload,
            json_error=json_error,
        ),
    )
