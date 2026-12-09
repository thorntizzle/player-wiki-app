from __future__ import annotations

from contextlib import ExitStack
from dataclasses import dataclass
from typing import Any, Callable

from flask import abort, flash, has_request_context, jsonify, make_response, render_template, request, url_for

from ._native_read_policy import _capture_function_recipe, _function_recipe_matches
from .auth import (
    can_access_campaign_scope,
    can_access_own_character,
    can_manage_campaign_combat,
    get_auth_store,
    get_authenticated_user,
    get_current_user,
)
from .campaign_combat_service import CampaignCombatValidationError
from .character_assets import build_character_item_catalog as build_shared_character_item_catalog
from .character_editor import CharacterEditValidationError
from .character_page_records import list_visible_character_page_records as list_visible_character_page_records_for_store
from .character_presenter import (
    ordinary_character_detail_formatter,
    present_combat_character_workspace,
)
from .character_reconciliation import CharacterPublicationConflict, CharacterPublicationCoordinator
from .character_service import CharacterStateValidationError
from .character_store import CharacterStateConflictError
from .character_workspace_sections import build_combat_character_workspace_sections
from .combat_models import COMBAT_SOURCE_KIND_CHARACTER
from .combat_presenter import present_combat_tracker
from .help_presenter import COMBAT_AND_SESSION_COMBAT_SCOPE, COMBAT_AND_SESSION_SESSION_SCOPE
from .live_presenter import build_combat_live_view_token as build_shared_combat_live_view_token
from .play_combat_read import CombatReadObservation
from .repository_store import play_linked_repository_active
from .system_policy import is_dnd_5e_system, supports_combat_tracker


_COMBAT_WORKSPACE_PRESENTER = _capture_function_recipe(present_combat_character_workspace)


@dataclass(frozen=True, slots=True)
class CombatCharacterReads:
    normalize_combat_dm_view: Callable[..., Any]
    get_owned_character_slugs: Callable[..., Any]
    get_systems_service: Callable[..., Any]
    get_campaign_page_store: Callable[..., Any]
    build_character_equipment_state_context: Callable[..., Any]
    get_campaign_session_service: Callable[..., Any]
    can_access_session_character_surface: Callable[..., Any]
    build_campaign_combat_page_context: Callable[..., Any]
    build_selected_combatant_state_token: Callable[..., Any]
    build_campaign_combat_status_context: Callable[..., Any]
    load_campaign_context: Callable[..., Any]
    get_campaign_combat_service: Callable[..., Any]
    get_character_repository: Callable[..., Any]

    def list_accessible_combat_character_rows(
        self,
        combatants: list[object],
        tracker_view: dict[str, object],
        character_records_by_slug: dict[str, object],
        *,
        campaign_slug: str,
        can_manage_combat: bool,
        owned_character_slugs: set[str] | frozenset[str] | None = None,
    ) -> list[dict[str, object]]:
        if can_manage_combat:
            return []
        owned_character_slugs = owned_character_slugs if owned_character_slugs is not None else self.get_owned_character_slugs(
            campaign_slug
        )
        presented_combatants_by_id = {
            int(combatant["id"]): combatant
            for combatant in list(tracker_view.get("combatants") or [])
            if combatant.get("id") is not None
        }
        rows = []
        for combatant in combatants:
            if not combatant.is_player_character or not combatant.character_slug:
                continue
            if combatant.character_slug not in owned_character_slugs:
                continue
            record = character_records_by_slug.get(combatant.character_slug)
            presented_combatant = presented_combatants_by_id.get(combatant.id)
            if record is None or presented_combatant is None:
                continue
            rows.append(
                {
                    "combatant_record": combatant,
                    "combatant": presented_combatant,
                    "record": record,
                }
            )
        return rows

    def resolve_combat_character_target(
        self,
        tracker_view: dict[str, object],
        allowed_target_rows: list[dict[str, object]],
        *,
        explicit_combatant_id_raw: str = "",
        explicit_character_slug: str = "",
        strict_explicit: bool = False,
    ) -> dict[str, object] | None:
        selected_target = None
        normalized_combatant_id = explicit_combatant_id_raw.strip()
        normalized_character_slug = explicit_character_slug.strip()

        if normalized_combatant_id:
            try:
                explicit_combatant_id = int(normalized_combatant_id)
            except ValueError:
                if strict_explicit:
                    abort(403)
                explicit_combatant_id = None
            if explicit_combatant_id is not None:
                selected_target = next(
                    (
                        row
                        for row in allowed_target_rows
                        if row["combatant_record"].id == explicit_combatant_id
                    ),
                    None,
                )
                if selected_target is None and strict_explicit:
                    abort(403)
        elif normalized_character_slug:
            selected_target = next(
                (
                    row
                    for row in allowed_target_rows
                    if row["record"].definition.character_slug == normalized_character_slug
                ),
                None,
            )
            if selected_target is None and strict_explicit:
                abort(403)

        if selected_target is None:
            current_turn_id = next(
                (
                    int(combatant["id"])
                    for combatant in list(tracker_view.get("combatants") or [])
                    if combatant.get("is_current_turn")
                ),
                None,
            )
            if current_turn_id is not None:
                selected_target = next(
                    (
                        row
                        for row in allowed_target_rows
                        if row["combatant_record"].id == current_turn_id
                    ),
                    None,
                )
            if selected_target is None and allowed_target_rows:
                selected_target = allowed_target_rows[0]

        return selected_target

    def build_combat_character_detail_context(self, campaign_slug: str, campaign, record, *,
                                              allow_prepared=False) -> dict[str, object]:
        from .character_request_context import selected_character_read_context
        from .committed_publication import active
        from .systems_service import ordinary_combat_detail_service

        systems = self.get_systems_service()
        page_store = self.get_campaign_page_store()
        stock_presenter = (ordinary_character_detail_formatter()
                           and _function_recipe_matches(_COMBAT_WORKSPACE_PRESENTER, present_combat_character_workspace))
        if allow_prepared:
            from flask import current_app
            from .character_page_records import (
                list_character_source_page_records, native_character_page_source_reader,
            )
            from .character_request_context import _stock_provider
            from .db import get_db
            from .prepared_character_reader import stock_full_equipment_builder
            from .prepared_combat_character import read_workspace

            app = current_app._get_current_object()
            if (stock_presenter
                    and ordinary_combat_detail_service(systems)
                    and _stock_provider(systems, page_store=page_store)
                    and native_character_page_source_reader(page_store,
                        source_reader=list_character_source_page_records,
                        visible_reader=list_visible_character_page_records_for_store)
                    and self.build_character_equipment_state_context
                        is app.extensions.get("prepared_character_equipment_manager_builder")):
                builder = stock_full_equipment_builder(app)
                if builder is not None:
                    workspace = read_workspace(get_db(), campaign, record)
                    if workspace is not None and stock_full_equipment_builder(app) is builder:
                        return self._combat_character_workspace_context(
                            campaign_slug, campaign, record, *workspace)
        scoped_workspace = (stock_presenter and is_dnd_5e_system(campaign.system)
                            and is_dnd_5e_system(record.definition.system))
        selected_read = (
            has_request_context() and request.method in {"GET", "HEAD"}
            and request.endpoint in {"campaign_combat_live_state", "campaign_combat_character_view",
                                     "campaign_combat_character_live_state"}
            and (request.view_args or {}).get("campaign_slug") == campaign_slug
            and scoped_workspace
            and ordinary_combat_detail_service(systems)
        )
        with ExitStack() as stack:
            read_systems, read_pages = stack.enter_context(selected_character_read_context(
                record, campaign=campaign, systems_service=systems, page_store=page_store,
                enabled=selected_read, retry_on_basis_change=True,
            ))
            if read_pages is page_store:
                read_pages = stack.enter_context(systems.combat_detail_read(campaign_slug, page_store))
                read_systems = read_pages.systems_service
            campaign_page_records = list_visible_character_page_records_for_store(
                read_pages, campaign_slug, campaign, include_body=True,
                excluded_sections={"Sessions"},
            )

            item_page_store = read_pages
            if active():
                class _VisibleCombatPageStore:
                    def list_page_records(self, requested_campaign_slug, *, include_body=False):
                        del include_body
                        return campaign_page_records if requested_campaign_slug == campaign_slug else []

                item_page_store = _VisibleCombatPageStore()
            item_catalog = build_shared_character_item_catalog(
                read_systems, item_page_store, campaign_slug,
            )
            character_detail = present_combat_character_workspace(campaign, record,
                systems_service=read_systems, campaign_page_records=campaign_page_records)
            equipment_state_manager = self.build_character_equipment_state_context(
                campaign_slug,
                campaign,
                record,
                item_catalog=item_catalog,
                campaign_page_records=campaign_page_records,
                systems_service=read_systems,
            )
        return self._combat_character_workspace_context(
            campaign_slug, campaign, record, character_detail, equipment_state_manager)

    def _combat_character_workspace_context(self, campaign_slug, campaign, record,
                                            character_detail, equipment_state_manager):
        workspace_sections, workspace_default_section = build_combat_character_workspace_sections(
            character_detail,
            equipment_state_manager,
        )
        overview_stats = [
            stat
            for stat in list(character_detail.get("overview_stats") or [])
            if stat.get("label") not in {"Current HP", "Temp HP"}
        ]
        selected_character_slug = record.definition.character_slug
        combat_session_relationship_available = False
        combat_session_character_url = ""
        combat_session_page_url = ""
        if (
            self.get_campaign_session_service().get_active_session(campaign_slug) is not None
            and self.can_access_session_character_surface(campaign_slug, selected_character_slug)
        ):
            combat_session_relationship_available = True
            combat_session_character_url = url_for("campaign_play_view", view="character",
                campaign_slug=campaign.slug,
                character=selected_character_slug,
            )
            combat_session_page_url = url_for(
                "campaign_session_view",
                campaign_slug=campaign.slug,
            )
        return {
            "selected_combat_character": character_detail,
            "selected_combat_overview_stats": overview_stats,
            "combat_equipment_state_manager": equipment_state_manager,
            "combat_workspace_sections": workspace_sections,
            "combat_workspace_default_section": workspace_default_section,
            "combat_session_relationship_available": combat_session_relationship_available,
            "combat_session_character_url": combat_session_character_url,
            "combat_session_page_url": combat_session_page_url,
            "combat_and_session_combat_scope": COMBAT_AND_SESSION_COMBAT_SCOPE,
            "combat_and_session_session_scope": COMBAT_AND_SESSION_SESSION_SCOPE,
            "can_view_full_character_sheet": bool(selected_character_slug)
            and (
                can_access_campaign_scope(campaign_slug, "characters")
                or can_access_own_character(campaign_slug, selected_character_slug)
            ),
            "full_character_sheet_url": (
                url_for(
                    "character_read_view",
                    campaign_slug=campaign.slug,
                    character_slug=selected_character_slug,
                )
                if selected_character_slug
                else ""
            ),
        }

    def build_campaign_combat_character_context(
        self,
        campaign_slug: str,
        *,
        combat_observation: CombatReadObservation | None = None,
    ) -> dict[str, object]:
        context = self.build_campaign_combat_page_context(
            campaign_slug,
            combat_subpage="character",
            combat_observation=combat_observation,
        )
        campaign = context["campaign"]
        tracker_view = dict(context["combat_tracker"] or {})
        combatants = list(context["_combatant_records"] or [])
        character_records_by_slug = dict(context["_combat_character_records_by_slug"] or {})
        can_manage_combat = bool(context["can_manage_combat"])
        owned_character_slugs = self.get_owned_character_slugs(campaign_slug)
        allowed_target_rows = self.list_accessible_combat_character_rows(
            combatants,
            tracker_view,
            character_records_by_slug,
            campaign_slug=campaign_slug,
            can_manage_combat=can_manage_combat,
            owned_character_slugs=owned_character_slugs,
        )
        selected_target = self.resolve_combat_character_target(
            tracker_view,
            allowed_target_rows,
            explicit_combatant_id_raw=request.args.get("combatant", ""),
            explicit_character_slug=request.args.get("character", ""),
            strict_explicit=True,
        )

        selected_combatant = selected_target["combatant"] if selected_target is not None else None
        selected_record = selected_target["record"] if selected_target is not None else None
        selected_combatant_id = (
            selected_target["combatant_record"].id if selected_target is not None else None
        )

        character_detail_context = {}
        if selected_record is not None:
            character_detail_context = self.build_combat_character_detail_context(
                campaign_slug,
                campaign,
                selected_record,
            )

        accessible_targets = []
        for row in allowed_target_rows:
            record = row["record"]
            combatant = row["combatant"]
            accessible_targets.append(
                {
                    "combatant_id": row["combatant_record"].id,
                    "character_slug": record.definition.character_slug,
                    "name": combatant["name"],
                    "subtitle": combatant["subtitle"],
                    "href": url_for(
                        "campaign_play_view",
                        campaign_slug=campaign.slug,
                        view="character",
                        combatant=row["combatant_record"].id,
                    ),
                    "is_active": selected_combatant_id == row["combatant_record"].id,
                }
            )

        context.update(
            {
                "selected_combatant": selected_combatant,
                "selected_combatant_id": selected_combatant_id,
                "combat_character_targets": accessible_targets,
                "can_edit_combat_character_state": selected_target is not None,
                "can_edit_combat_equipment_state": selected_target is not None,
                "combat_character_state_token": self.build_selected_combatant_state_token(
                    tracker_view,
                    selected_combatant,
                ),
            }
        )
        context.update(character_detail_context)
        return context

    def _play_combat_character_id(self) -> int:
        if (request.args.get("page", "") not in {"", "overview"}
                or request.args.get("confirm_rest") or request.args.get("manage")):
            abort(403)
        try:
            combatant_id = int(request.args.get("combatant", "").strip())
        except ValueError:
            abort(403)
        if combatant_id <= 0:
            abort(403)
        return combatant_id

    def _require_play_combat_character_target(self, campaign_slug, campaign, combatant_id, *,
                                              service, manager, owned_slugs):
        if not supports_combat_tracker(campaign.system):
            abort(404 if manager else 403)
        # Treat any positive unmatched ID as absent, including values outside
        # SQLite's signed integer range.
        combatant = (service.get_combatant(campaign_slug, combatant_id)
                     if combatant_id <= 2**63 - 1 else None)
        if combatant is None:
            abort(404 if manager else 403)
        slug = combatant.character_slug if combatant.is_player_character else ""
        requested_slug = request.args.get("character", "").strip()
        if (not slug or (requested_slug and requested_slug != slug)
                or (not manager and slug not in owned_slugs)
                or (manager and combatant.source_kind not in {"", COMBAT_SOURCE_KIND_CHARACTER})):
            abort(403)
        return combatant

    def build_play_combat_character_context(self, campaign_slug: str, *, admit_read):
        if get_current_user() is None or not can_access_campaign_scope(campaign_slug, "combat"):
            abort(403)
        combatant_id = self._play_combat_character_id()
        manager = can_manage_campaign_combat(campaign_slug)
        self._require_play_combat_character_target(
            campaign_slug, self.load_campaign_context(campaign_slug), combatant_id,
            service=self.get_campaign_combat_service(), manager=manager,
            owned_slugs=set() if manager else self.get_owned_character_slugs(campaign_slug),
        )
        admit_read()
        # The native context still validates the selected record it actually
        # loads. The lightweight target check above grants no mutation rights.
        if manager:
            context = self.build_campaign_combat_status_context(
                campaign_slug, selected_combatant_id=combatant_id,
                strict_selected_combatant=True,
            )
            context["combat_character_state_token"] = context["combat_status_state_token"]
        else:
            context = self.build_campaign_combat_character_context(campaign_slug)
        selected = context.get("selected_combatant") or {}
        character = context.get("selected_combat_character") or {}
        native_target = context.get("_selected_combatant_record")
        slug = str(selected.get("character_slug") or "")
        if (context.get("selected_combatant_id") != combatant_id or not slug
                or native_target is None or native_target.id != combatant_id
                or not native_target.is_player_character or native_target.character_slug != slug
                or not character or not context.get("can_edit_combat_character_state")
                or (request.args.get("character", "").strip()
                    and request.args["character"].strip() != slug)):
            abort(403)
        from .play_navigation import PlayCombatCharacterCapability
        capability = PlayCombatCharacterCapability(slug, combatant_id, get_current_user().id)
        context.update(
            play_combat_character=capability,
            combat_subpage="character", combat_return_view="character",
            play_character_fragment_url=url_for("campaign_play_view", campaign_slug=campaign_slug,
                view="character", character=slug, combatant=combatant_id, fragment="1"),
            # This capability exposes only the existing Combat projection. It
            # does not borrow Session chooser, Notes, drafts, chat or tools.
            play_character_canonical_url=url_for("campaign_play_view", campaign_slug=campaign_slug,
                view="character", character=slug, combatant=combatant_id),
        )
        return context

    def build_committed_play_combat_character_context(self, campaign_slug: str, *, read_character, admit_read):
        from .auth import get_current_memberships
        from .campaign_combat_service import (
            apply_player_combat_snapshot, parse_combat_movement_total, project_player_combatant,
        )
        from .character_combat_facts import LinkedCombatDisplay
        from .character_source_reads import SourceReadConflict
        from .play_navigation import PlayCombatCharacterCapability

        if not play_linked_repository_active():
            raise SourceReadConflict("Linked Character requires the Play campaign observation.")
        combatant_id = self._play_combat_character_id()
        actor = get_current_user()
        authenticated = get_authenticated_user()
        auth_store = get_auth_store()
        if (actor is None or authenticated is None
                or auth_store.get_user_by_id(authenticated.id) != authenticated
                or (actor != authenticated and auth_store.get_user_by_id(actor.id) != actor)
                or auth_store.list_memberships_for_user(actor.id) != get_current_memberships()
                or not can_access_campaign_scope(campaign_slug, "combat")):
            abort(403)
        campaign = self.load_campaign_context(campaign_slug)
        manager = can_manage_campaign_combat(campaign_slug)
        owned_slugs = set() if manager else self.get_owned_character_slugs(campaign_slug)
        service = self.get_campaign_combat_service()
        combatant = self._require_play_combat_character_target(
            campaign_slug, campaign, combatant_id, service=service, manager=manager, owned_slugs=owned_slugs,
        )
        slug = combatant.character_slug
        tracker = service.store.get_tracker(campaign_slug)
        if tracker is None:
            raise SourceReadConflict("The linked encounter tracker is unavailable.")

        admit_read()
        # Broken source/state proof is a conflict, not a historic HP fallback.
        record, observation = read_character(campaign_slug, slug, linked=True)
        if record is None:
            abort(403)
        historical = False
        prepared_display = observation if isinstance(observation, LinkedCombatDisplay) else None
        if prepared_display is not None:
            order, quick = prepared_display.order, prepared_display.quick
            combatant = apply_player_combat_snapshot(combatant, {
                "display_name": order.name, "initiative_bonus": quick.initiative_bonus,
                "dexterity_modifier": order.dexterity_modifier, "current_hp": quick.current_hp,
                "max_hp": quick.max_hp, "temp_hp": quick.temp_hp,
                "movement_total": parse_combat_movement_total(quick.speed),
            })
        else:
            try:
                combatant = project_player_combatant(combatant, record, source_authority=observation)
            except CampaignCombatValidationError:
                historical = True

        tracker_view = present_combat_tracker(
            tracker, [combatant],
            service.list_conditions_by_combatant(campaign_slug, combatant_ids=[combatant_id]),
            character_records_by_slug={slug: record}, owned_character_slugs=owned_slugs,
            can_manage_combat=manager,
            linked_character_observation=(observation, historical) if prepared_display is None else None,
            linked_character_display=prepared_display,
        )
        if tracker.current_combatant_id not in {None, combatant_id}:
            current_turn = service.get_combatant(campaign_slug, tracker.current_combatant_id)
            if current_turn is not None:
                tracker_view.update(current_turn_label=current_turn.display_name, has_current_turn=True)
        selected = tracker_view["combatants"][0]
        context = self.build_combat_character_detail_context(
            campaign_slug, campaign, record, allow_prepared=True)
        route_values = dict(campaign_slug=campaign_slug, view="character",
                            character=slug, combatant=combatant_id)
        context.update(
            campaign=campaign,
            play_combat_character=PlayCombatCharacterCapability(slug, combatant_id, actor.id),
            combat_subpage="character", combat_return_view="character",
            combat_tracker=tracker_view, selected_combatant=selected,
            selected_combatant_id=combatant_id,
            can_edit_combat_character_state=True, can_edit_combat_equipment_state=True,
            combat_character_state_token=self.build_selected_combatant_state_token(tracker_view, selected),
            combat_live_view_token=build_shared_combat_live_view_token(
                campaign_slug, "status" if manager else "character",
                selected_combatant_id=combatant_id, can_manage_combat=manager,
                owned_character_slugs=owned_slugs, normalize_combat_dm_view=self.normalize_combat_dm_view,
            ),
            play_character_fragment_url=url_for("campaign_play_view", **route_values, fragment="1"),
            play_character_canonical_url=url_for("campaign_play_view", **route_values),
        )
        return context

    def require_explicit_combat_character_target_access(self, campaign_slug: str) -> None:
        explicit_combatant_id_raw = request.args.get("combatant", "").strip()
        explicit_character_slug = request.args.get("character", "").strip()
        if not explicit_combatant_id_raw and not explicit_character_slug:
            return
        if can_manage_campaign_combat(campaign_slug):
            return

        owned_character_slugs = self.get_owned_character_slugs(campaign_slug)
        combat_service = self.get_campaign_combat_service()
        if explicit_combatant_id_raw:
            try:
                explicit_combatant_id = int(explicit_combatant_id_raw)
            except ValueError:
                abort(403)
            combatant = combat_service.get_combatant(campaign_slug, explicit_combatant_id)
            character_slug = (
                combatant.character_slug
                if combatant is not None and combatant.is_player_character
                else None
            )
        else:
            character_slug = explicit_character_slug
            combatant = next(
                (
                    candidate
                    for candidate in combat_service.list_combatants(
                        campaign_slug,
                    )
                    if candidate.is_player_character and candidate.character_slug == character_slug
                ),
                None,
            )

        if (
            combatant is None
            or not character_slug
            or character_slug not in owned_character_slugs
            or self.get_character_repository().get_visible_character(campaign_slug, character_slug) is None
        ):
            abort(403)

    def build_campaign_combat_character_live_state(
        self,
        campaign_slug: str,
        *,
        live_revision: int | None = None,
        live_view_token: str | None = None,
        combat_observation: CombatReadObservation | None = None,
    ) -> dict[str, object]:
        context = self.build_campaign_combat_character_context(
            campaign_slug,
            combat_observation=combat_observation,
        )
        if live_revision is None:
            live_revision = int(context["combat_live_revision"] or 0)
        if live_view_token is None:
            live_view_token = str(context["combat_live_view_token"] or "")
        return {
            "changed": True,
            "live_revision": live_revision,
            "live_view_token": live_view_token,
            "combat_state_token": context["combat_character_state_token"],
            "snapshot_html": render_template("_combat_character_snapshot.html", **context),
        }


@dataclass(frozen=True, slots=True)
class CombatCharacterCommands:
    get_campaign_combat_service: Callable[..., Any]
    get_owned_character_slugs: Callable[..., Any]
    get_character_repository: Callable[..., Any]
    parse_expected_revision: Callable[..., Any]
    get_campaign_session_service: Callable[..., Any]
    is_async_request: Callable[..., Any]
    respond_to_campaign_combat_mutation: Callable[..., Any]
    redirect_to_campaign_combat_character: Callable[..., Any]
    character_publication_coordinator: CharacterPublicationCoordinator
    render_protected_character_conflict: Callable[..., Any]

    def run_combat_character_mutation(
        self,
        campaign_slug: str,
        combatant_id: int,
        *,
        anchor: str,
        success_message: str,
        action,
        invalidate_session_live: bool = False,
    ):
        combatant = self.get_campaign_combat_service().get_combatant(campaign_slug, combatant_id)
        if combatant is None:
            abort(404)
        if not combatant.is_player_character or not combatant.character_slug:
            abort(404)
        if (
            combatant.character_slug not in self.get_owned_character_slugs(campaign_slug)
            and not can_manage_campaign_combat(campaign_slug)
        ):
            abort(403)

        record = self.get_character_repository().get_visible_character(campaign_slug, combatant.character_slug)
        if record is None:
            abort(404)

        user = get_current_user()
        if user is None:
            abort(403)

        mutation_succeeded = False
        mutation_outcome = None
        try:
            expected_revision = self.parse_expected_revision()
            action(record, expected_revision, user.id)
        except CharacterStateConflictError:
            mutation_outcome = "character-revision-conflict"
            flash("This sheet changed in another session. Refresh the page and try again.", "error")
        except (CharacterStateValidationError, ValueError) as exc:
            flash(str(exc), "error")
        else:
            mutation_succeeded = True
            self.get_campaign_combat_service().mark_character_state_changed(
                campaign_slug,
                updated_by_user_id=user.id,
            )
            if invalidate_session_live:
                self.get_campaign_session_service().bump_live_state_revision(
                    campaign_slug,
                    updated_by_user_id=user.id,
                )
            flash(success_message, "success")

        combat_return_view_raw = str(request.values.get("combat_view") or "").strip().lower()
        if self.is_async_request() or combat_return_view_raw in {"character", "combat", "dm", "status"}:
            return self.respond_to_campaign_combat_mutation(
                campaign_slug,
                mutation_succeeded=mutation_succeeded,
                mutation_outcome=mutation_outcome,
                anchor=anchor,
                fallback_combatant_id=combatant_id,
            )

        return self.redirect_to_campaign_combat_character(
            campaign_slug,
            combatant_id=combatant_id,
            anchor=anchor,
        )

    def run_combat_character_equipment_mutation(
        self,
        campaign_slug: str,
        combatant_id: int,
        *,
        success_message: str,
        action,
        equipment_item_id: str | None = None,
        equipment_values: dict[str, object] | None = None,
    ):
        anchor = "combat-character-equipment"
        combatant = self.get_campaign_combat_service().get_combatant(campaign_slug, combatant_id)
        if combatant is None:
            abort(404)
        if not combatant.is_player_character or not combatant.character_slug:
            abort(404)
        if (
            combatant.character_slug not in self.get_owned_character_slugs(campaign_slug)
            and not can_manage_campaign_combat(campaign_slug)
        ):
            abort(403)

        record = self.get_character_repository().get_visible_character(campaign_slug, combatant.character_slug)
        if record is None:
            abort(404)

        user = get_current_user()
        if user is None:
            abort(403)

        def conflict_refresh_href():
            # Navigation intent only, after native actor/target authorization.
            # The route owns combatant_id; a submitted target never selects it.
            if (request.method == "POST"
                    and request.endpoint == "campaign_combat_character_equipment_state"
                    and request.form.get("return_view") == "play-character-combat"):
                return url_for("campaign_play_view", campaign_slug=campaign_slug,
                               view="character", combatant=combatant_id)
            return url_for("campaign_combat_character_view", campaign_slug=campaign_slug,
                           combatant=combatant_id)

        mutation_outcome = None
        try:
            expected_revision = self.parse_expected_revision()
            self.character_publication_coordinator.update_equipment_activation(
                record,
                action,
                expected_revision=expected_revision,
                updated_by_user_id=user.id,
                item_id=equipment_item_id,
                values=equipment_values,
            )
            flash(success_message, "success")
            return self.respond_to_campaign_combat_mutation(
                campaign_slug,
                mutation_succeeded=True,
                mutation_outcome=None,
                anchor=anchor,
            )
        except CharacterPublicationConflict:
            message = (
                "The equipment update needs reconciliation. Its saved outcome is uncertain. "
                "Inspect the current Character before submitting again."
            )
            if self.is_async_request():
                response = make_response(jsonify({
                    "ok": False,
                    "error": {"code": "publication_conflict", "message": message},
                }), 409)
                response.headers["Cache-Control"] = "private, no-store"
                response.headers["X-Live-Mutation-Outcome"] = "publication-conflict"
                return response
            return self.render_protected_character_conflict(
                campaign_slug, combatant.character_slug,
                protected_conflict=True,
                recovery_draft_names=("is_equipped", "is_attuned", "weapon_wield_mode"),
                refresh_href=conflict_refresh_href(),
                recovery_message=message,
                status_code=409,
                mutation_outcome="publication-conflict",
            )
        except CharacterStateConflictError:
            mutation_outcome = "character-revision-conflict"
            flash("This sheet changed in another session. Refresh the page and try again.", "error")
            if not self.is_async_request():
                return self.render_protected_character_conflict(
                    campaign_slug, combatant.character_slug,
                    show_unprotected=True,
                    recovery_draft_names=("is_equipped", "is_attuned", "weapon_wield_mode"),
                    refresh_href=conflict_refresh_href(),
                    status_code=409,
                )
        except (CharacterEditValidationError, CharacterStateValidationError, ValueError) as exc:
            flash(str(exc), "error")

        return self.respond_to_campaign_combat_mutation(
            campaign_slug,
            mutation_succeeded=False,
            mutation_outcome=mutation_outcome,
            anchor=anchor,
        )
