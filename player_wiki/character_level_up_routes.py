from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from flask import Response, abort, current_app, flash, redirect, request, url_for

from .auth import get_authenticated_user
from .character_ability_inputs import AbilityInputRecoveryRequired
from .character_builder import CharacterBuildError
from .character_builder_constants import LEVEL_UP_CHOICE_INPUT_REGION_IDS, LEVEL_UP_FORM_FIELDS
from .character_spell_grants import GrantContractError
from .character_service import CharacterStateValidationError
from .character_store import CharacterStateConflictError
from .character_advancement import (
    NativeLevelUpSaveOperations, bind_native_level_up_intent,
    prepare_native_level_up_context, save_native_level_up,
)
from .character_reconciliation import CharacterPublicationConflict
from .character_recorded_advancement import is_recorded, manager_allowed, require_single_fields
from .character_source_authority import NativeAdvancementValidationError
from .character_request_context import selected_character_read_context
from .character_source_reads import SourceReadConflict, phase_of
from .committed_publication import CommittedSourceConflict


@dataclass(frozen=True)
class RenderedLevelUpPreview:
    response: Response
    render_ms: float


@dataclass(frozen=True)
class CharacterLevelUpRouteDependencies:
    get_repository: Callable[..., object]
    load_character_context: Callable[..., tuple[object, object]]
    campaign_supports_native_character_advancement: Callable[..., bool]
    redirect_unsupported_native_character_tools: Callable[..., object]
    list_builder_campaign_page_records: Callable[..., list[object]]
    list_visible_character_page_records: Callable[..., list[object]]
    get_systems_service: Callable[..., object]
    get_campaign_page_store: Callable[..., object]
    character_sheet_return_href: Callable[..., str]
    render_character_level_up_page: Callable[..., object]
    attach_live_response_diagnostics: Callable[..., Response]
    parse_expected_revision: Callable[..., int]
    finalize_character_definition_for_write: Callable[..., object]
    login_required: Callable[..., object]
    has_session_mode_access: Callable[..., bool]
    character_advancement_unsupported_message: Callable[..., str]
    native_level_up_readiness: Callable[..., dict[str, object]]
    can_manage_campaign_session: Callable[..., bool]
    build_native_level_up_context: Callable[..., dict[str, object]]
    get_current_user: Callable[..., object]
    build_native_level_up_character_definition: Callable[
        ..., tuple[object, object, int]
    ]
    merge_state_with_definition: Callable[..., dict[str, object]]
    character_publication_coordinator: object
    render_protected_character_conflict: Callable[..., object | None]
    get_auth_store: Callable[[], object]


def _preview_catalog_ready(systems_service, campaign_slug):
    """Keep the ordinary first-read bootstrap outside a source snapshot."""
    from .dnd5e_rules_reference import DND5E_RULES_REFERENCE_SOURCE_ID
    from .systems_service import BUILTIN_LIBRARY_CATALOG, ordinary_reconstruction_systems_service

    # Level Up also uses progression callbacks outside the ordinary sheet
    # provider's contract. Any replacement keeps the existing live builder.
    if not ordinary_reconstruction_systems_service(systems_service):
        return False
    library_slug = systems_service.get_campaign_library_slug(campaign_slug)
    stock = BUILTIN_LIBRARY_CATALOG.get(library_slug)
    if stock is None:
        return bool(library_slug)
    available = {source.source_id for source in systems_service.store.list_sources(library_slug)}
    return (
        all(source["source_id"] in available for source in stock["sources"])
        and systems_service.store.count_entries_for_source(library_slug, DND5E_RULES_REFERENCE_SOURCE_ID) > 0
    )


def register_character_level_up_route(
    app: Any,
    *,
    dependencies: CharacterLevelUpRouteDependencies,
) -> None:
    def character_level_up_view(campaign_slug: str, character_slug: str):
        if dependencies.get_repository().get_campaign(campaign_slug) is None:
            abort(404)
        if not dependencies.has_session_mode_access(campaign_slug, character_slug):
            abort(403)

        campaign, record = dependencies.load_character_context(
            campaign_slug, character_slug
        )
        if not dependencies.campaign_supports_native_character_advancement(campaign):
            return dependencies.redirect_unsupported_native_character_tools(
                campaign_slug,
                character_slug=character_slug,
                message=dependencies.character_advancement_unsupported_message(
                    campaign.system
                ),
            )
        systems_service = dependencies.get_systems_service()
        if request.method == "GET" and request.args.get("_live_preview") == "1":
            regions = tuple(dict.fromkeys(
                value for part in request.args.get("regions", "").split(",") if (value := part.strip())
            ))
            try:
                with selected_character_read_context(
                    record, campaign=campaign, systems_service=systems_service,
                    page_store=dependencies.get_campaign_page_store(),
                    enabled=True, can_open=lambda: _preview_catalog_ready(systems_service, campaign_slug),
                ) as (read_service, _):
                    result = handle_level_up(campaign_slug, character_slug, campaign, record,
                                             systems_service=read_service, preview_regions=regions)
            except (SourceReadConflict, CommittedSourceConflict):
                abort(409, description="Character sources changed or are unavailable. Refresh the preview.")
            if isinstance(result, RenderedLevelUpPreview):
                return dependencies.attach_live_response_diagnostics(
                    result.response, view_name="builder-level-up", changed=True,
                    state_check_ms=0.0, render_ms=result.render_ms,
                )
            return result
        return handle_level_up(campaign_slug, character_slug, campaign, record, systems_service=systems_service)

    def handle_level_up(campaign_slug, character_slug, campaign, record, *, systems_service, preview_regions=None):
        phase = phase_of(systems_service)
        if phase is None:
            campaign_page_records = dependencies.list_builder_campaign_page_records(campaign_slug, campaign)
            authority_page_records = dependencies.list_visible_character_page_records(campaign_slug, campaign)
        else:
            if not dependencies.has_session_mode_access(campaign_slug, character_slug):
                abort(403)
            campaign_page_records = dependencies.list_builder_campaign_page_records(
                campaign_slug, campaign, page_store=phase.page_store(),
            )
            needs_authority_pages = not preview_regions or not LEVEL_UP_CHOICE_INPUT_REGION_IDS.isdisjoint(preview_regions)
            authority_page_records = phase.character_pages() if needs_authority_pages else []
        readiness = dependencies.native_level_up_readiness(
            systems_service,
            campaign_slug,
            record.definition,
            campaign_page_records=campaign_page_records,
        )
        if readiness.get("status") == "repairable":
            flash(
                str(
                    readiness.get("message")
                    or "This imported character needs progression repair first."
                ),
                "error",
            )
            if not dependencies.can_manage_campaign_session(campaign_slug):
                return redirect(
                    dependencies.character_sheet_return_href(
                        campaign_slug, character_slug
                    )
                )
            return redirect(
                url_for(
                    "character_progression_repair_view",
                    campaign_slug=campaign_slug,
                    character_slug=character_slug,
                )
            )
        if readiness.get("status") != "ready":
            flash(
                str(
                    readiness.get("message")
                    or "This character is not eligible for the current native level-up flow."
                ),
                "error",
            )
            return redirect(
                dependencies.character_sheet_return_href(
                    campaign_slug, character_slug
                )
            )

        form_source = request.form if request.method == "POST" else request.args
        try:
            require_single_fields(form_source)
            recorded_request = is_recorded(form_source)
        except ValueError as exc:
            abort(400, description=str(exc))
        if recorded_request and not manager_allowed(campaign_slug):
            abort(403)
        form_values = dict(form_source)
        try:
            acquisition_context = bind_native_level_up_intent(
                campaign_slug, record, form_values, form_source,
                actor_id=getattr(get_authenticated_user(), "id", None),
                allow_issue=request.method != "POST" and "_live_preview" not in request.args,
            )
        except GrantContractError as exc:
            abort(400, description=str(exc))
        try:
            level_up_context = prepare_native_level_up_context(
                campaign_slug, character_slug, record, form_values,
                systems_service=systems_service,
                campaign_page_records=campaign_page_records,
                authority_page_records=authority_page_records,
                build_context=dependencies.build_native_level_up_context,
                preview_readiness=readiness if request.method in {"GET", "HEAD"} else None,
                preview_regions=preview_regions or None,
            )
        except AbilityInputRecoveryRequired as exc:
            abort(400, description=str(exc))
        except (CharacterBuildError, GrantContractError) as exc:
            flash(str(exc), "error")
            return redirect(
                url_for(
                    "character_read_view",
                    campaign_slug=campaign_slug,
                    character_slug=character_slug,
                )
            )

        if request.method != "POST":
            return dependencies.render_character_level_up_page(
                campaign_slug, character_slug, level_up_context, requested_regions=preview_regions,
            )

        user = dependencies.get_current_user()
        if user is None:
            abort(403)

        try:
            expected_revision = dependencies.parse_expected_revision()

            def load_reserved_campaign():
                if not dependencies.has_session_mode_access(campaign_slug, character_slug):
                    raise CharacterStateConflictError("Character access changed before publication.")
                fresh_campaign, _ = dependencies.load_character_context(campaign_slug, character_slug)
                return fresh_campaign

            definition, resource_witness_confirmed = save_native_level_up(
                campaign_slug, character_slug, record, level_up_context, form_values,
                expected_revision=expected_revision,
                actor_id=user.id,
                recorded_request=recorded_request,
                acquisition_context=acquisition_context,
                authority_page_records=authority_page_records,
                operations=NativeLevelUpSaveOperations(
                    build_definition=dependencies.build_native_level_up_character_definition,
                    finalize_definition=lambda candidate: dependencies.finalize_character_definition_for_write(
                        campaign_slug, candidate, campaign=campaign,
                    ),
                    merge_state=dependencies.merge_state_with_definition,
                    get_systems_service=dependencies.get_systems_service,
                    list_visible_pages=dependencies.list_visible_character_page_records,
                    load_reserved_campaign=load_reserved_campaign,
                    load_committed_character=lambda: dependencies.load_character_context(campaign_slug, character_slug),
                    get_auth_store=dependencies.get_auth_store,
                    publisher=dependencies.character_publication_coordinator,
                ),
            )
        except NativeAdvancementValidationError as exc:
            flash(str(exc), "error")
            return dependencies.render_character_level_up_page(
                campaign_slug, character_slug, level_up_context, status_code=400,
            )
        except CharacterPublicationConflict:
            draft_names = (
                *LEVEL_UP_FORM_FIELDS,
                *(
                    field["name"]
                    for group in ("recorded_slot_fields", "restored_resource_fields")
                    for field in level_up_context.get(group, ())
                ),
                *(
                    field["name"]
                    for section in level_up_context.get("choice_sections", ())
                    for field in section.get("fields", ())
                ),
            )
            return dependencies.render_protected_character_conflict(
                campaign_slug, character_slug,
                protected_conflict=True,
                recovery_draft_names=draft_names,
                refresh_href=url_for("character_level_up_view", campaign_slug=campaign_slug, character_slug=character_slug),
                recovery_message="The level-up update needs reconciliation. Its saved outcome is uncertain. Keep a copy of your choices and inspect the current Character before submitting again.",
                status_code=409,
                mutation_outcome="publication-conflict",
            )
        except CharacterStateConflictError:
            flash(
                "This sheet changed in another session. Refresh the page and try again.",
                "error",
            )
            return dependencies.render_character_level_up_page(
                campaign_slug,
                character_slug,
                level_up_context,
                status_code=409,
            )
        except (
            CharacterBuildError,
            CharacterStateValidationError,
            ValueError,
        ) as exc:
            flash(str(exc), "error")
            return dependencies.render_character_level_up_page(
                campaign_slug,
                character_slug,
                level_up_context,
                status_code=400,
            )

        flash(
            (f"Recorded {definition.name}'s completed level {int(level_up_context.get('next_level') or 0)} advancement."
             if recorded_request else f"{definition.name} advanced to level {int(level_up_context.get('next_level') or 0)}."),
            "success",
        )
        if not resource_witness_confirmed:
            flash("The new resource totals need manager review before use.", "warning")
        return redirect(
            dependencies.character_sheet_return_href(campaign_slug, character_slug)
        )

    app.add_url_rule(
        "/campaigns/<campaign_slug>/characters/<character_slug>/level-up",
        endpoint="character_level_up_view",
        view_func=dependencies.login_required(character_level_up_view),
        methods=("GET", "POST"),
    )
