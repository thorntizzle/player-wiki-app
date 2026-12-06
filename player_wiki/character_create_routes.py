from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from flask import abort, flash, redirect, request, url_for

from .auth import campaign_scope_access_required
from .character_builder import CharacterBuildError
from .character_path_safety import CharacterPathSafetyError
from .character_reconciliation import CharacterPublicationExistsError
from .character_spell_grants import (
    ACQUISITION_FIELD, TRUSTED_ACQUISITION_KEY, GrantContractError,
    resolve_acquisition_intent,
)
from .character_creation import (
    Dnd5eCreationSources,
    build_dnd5e_creation_candidate,
    prepare_dnd5e_creation,
    publish_dnd5e_creation,
)
from .character_source_repair import SourceRepairError
from .character_store import CharacterStateConflictError
from .system_policy import (
    CHARACTER_ROUTE_LANE_DND5E,
    CHARACTER_ROUTE_LANE_XIANXIA,
)
from .xianxia_character_builder import (
    XIANXIA_GM_GRANTED_GENERIC_TECHNIQUE_INPUT,
)


@dataclass(frozen=True)
class CharacterCreateRouteDependencies:
    load_campaign_context: Callable[..., object]
    campaign_supports_native_character_create: Callable[..., bool]
    redirect_unsupported_native_character_tools: Callable[..., object]
    get_systems_service: Callable[..., object]
    render_xianxia_character_create_page: Callable[..., object]
    list_builder_campaign_page_records: Callable[..., list[object]]
    list_visible_character_page_records: Callable[..., list[object]]
    render_character_builder_page: Callable[..., object]
    finalize_character_definition_for_write: Callable[..., object]
    can_manage_campaign_session: Callable[..., bool]
    native_character_create_lane: Callable[..., str]
    native_character_create_unsupported_message: Callable[..., str]
    build_xianxia_character_create_context: Callable[..., dict[str, object]]
    build_xianxia_character_definition: Callable[..., tuple[object, object]]
    build_xianxia_character_initial_state: Callable[..., dict[str, object]]
    validate_character_slug: Callable[..., None]
    publish_new_character: Callable[..., object]
    build_level_one_builder_context: Callable[..., dict[str, object]]
    build_level_one_character_definition: Callable[..., tuple[object, object]]
    build_initial_state: Callable[..., dict[str, object]]
    get_authenticated_user: Callable[[], object | None]
    get_current_auth_source: Callable[[], str]
    get_auth_store: Callable[[], object]


def register_character_create_route(
    app: Any,
    *,
    dependencies: CharacterCreateRouteDependencies,
) -> None:
    def character_create_view(campaign_slug: str):
        if not dependencies.can_manage_campaign_session(campaign_slug):
            abort(403)

        campaign = dependencies.load_campaign_context(campaign_slug)
        create_lane = dependencies.native_character_create_lane(
            getattr(campaign, "system", "")
        )
        if (
            not dependencies.campaign_supports_native_character_create(campaign)
            or not create_lane
        ):
            return dependencies.redirect_unsupported_native_character_tools(
                campaign_slug,
                message=dependencies.native_character_create_unsupported_message(
                    campaign.system
                ),
            )
        if create_lane == CHARACTER_ROUTE_LANE_XIANXIA:
            form_source = request.form if request.method == "POST" else request.args
            form_values = dict(form_source)
            if hasattr(form_source, "getlist"):
                grant_values = form_source.getlist(
                    XIANXIA_GM_GRANTED_GENERIC_TECHNIQUE_INPUT
                )
                if grant_values:
                    form_values[XIANXIA_GM_GRANTED_GENERIC_TECHNIQUE_INPUT] = (
                        grant_values
                    )
            create_context = dependencies.build_xianxia_character_create_context(
                form_values,
                systems_service=dependencies.get_systems_service(),
                campaign_slug=campaign_slug,
            )
            if request.method != "POST":
                return dependencies.render_xianxia_character_create_page(
                    campaign_slug, create_context
                )

            try:
                definition, import_metadata = (
                    dependencies.build_xianxia_character_definition(
                        campaign_slug,
                        create_context,
                        form_values,
                    )
                )
                initial_state = dependencies.build_xianxia_character_initial_state(
                    definition, form_values
                )
                dependencies.validate_character_slug(definition.character_slug)
            except (CharacterBuildError, CharacterPathSafetyError) as exc:
                flash(str(exc), "error")
                return dependencies.render_xianxia_character_create_page(
                    campaign_slug, create_context, status_code=400
                )

            try:
                dependencies.publish_new_character(
                    definition,
                    import_metadata,
                    initial_state,
                    operation_kind="native_create",
                )
            except CharacterPathSafetyError as exc:
                flash(str(exc), "error")
                return dependencies.render_xianxia_character_create_page(
                    campaign_slug, create_context, status_code=400
                )
            except FileExistsError:
                flash(
                    f"A character with slug '{definition.character_slug}' already exists in this campaign.",
                    "error",
                )
                return dependencies.render_xianxia_character_create_page(
                    campaign_slug, create_context, status_code=409
                )
            flash(f"{definition.name} created.", "success")
            return redirect(
                url_for(
                    "character_read_view",
                    campaign_slug=campaign_slug,
                    character_slug=definition.character_slug,
                )
            )
        if create_lane != CHARACTER_ROUTE_LANE_DND5E:
            return dependencies.redirect_unsupported_native_character_tools(
                campaign_slug,
                message=dependencies.native_character_create_unsupported_message(
                    campaign.system
                ),
            )
        campaign_page_records = dependencies.list_builder_campaign_page_records(
            campaign_slug, campaign
        )
        form_source = request.form if request.method == "POST" else request.args
        form_values = dict(form_source)
        if request.method == "POST" and dependencies.get_current_auth_source() == "view_as":
            abort(403)
        actor_id = getattr(dependencies.get_authenticated_user(), "id", None)
        if type(actor_id) is not int or actor_id < 1:
            abort(403)
        from .committed_publication import active
        acquisition_context = None
        form_values.pop(ACQUISITION_FIELD, None)
        form_values.pop(TRUSTED_ACQUISITION_KEY, None)
        try:
            if active():
                acquisition_token, acquisition_context = resolve_acquisition_intent(
                    form_source, campaign_slug=campaign_slug, actor_id=actor_id,
                    mode="create",
                    allow_issue=request.method != "POST" and "_live_preview" not in request.args,
                )
                form_values[ACQUISITION_FIELD] = acquisition_token
                form_values[TRUSTED_ACQUISITION_KEY] = acquisition_context
            builder_context = dependencies.build_level_one_builder_context(
                dependencies.get_systems_service(),
                campaign_slug,
                form_values,
                campaign_page_records=campaign_page_records,
            )
        except (GrantContractError, CharacterBuildError) as exc:
            abort(400, description=str(exc))
        if request.method != "POST":
            return dependencies.render_character_builder_page(
                campaign_slug, builder_context
            )

        try:
            definition, import_metadata = build_dnd5e_creation_candidate(
                campaign_slug, builder_context, form_values,
                build_definition=dependencies.build_level_one_character_definition,
                finalize_definition=lambda candidate: dependencies.finalize_character_definition_for_write(
                    campaign_slug, candidate, campaign=campaign, mode="historical",
                ),
            )
            dependencies.validate_character_slug(definition.character_slug)
        except (CharacterBuildError, CharacterPathSafetyError, GrantContractError) as exc:
            flash(str(exc), "error")
            return dependencies.render_character_builder_page(
                campaign_slug, builder_context, status_code=400
            )

        def reload_authorized_campaign():
            if dependencies.can_manage_campaign_session(campaign_slug):
                return dependencies.load_campaign_context(campaign_slug)
            return None

        sources = Dnd5eCreationSources(
            campaign_slug, dependencies.get_systems_service,
            dependencies.list_visible_character_page_records, reload_authorized_campaign,
        )
        initial_state = dependencies.build_initial_state(definition)
        try:
            prepared = prepare_dnd5e_creation(
                definition, import_metadata, initial_state,
                load_source_context=lambda: sources.load(campaign),
                acquisition_context=acquisition_context,
            )
        except SourceRepairError:
            flash("Character source proof changed. Reload the builder and try again.", "error")
            return dependencies.render_character_builder_page(
                campaign_slug, builder_context, status_code=409,
            )
        definition = prepared.definition
        try:
            _, witnessed = publish_dnd5e_creation(
                prepared,
                publish=lambda *args, **kwargs: dependencies.publish_new_character(
                    *args, operation_kind="native_create", **kwargs,
                ),
                sources=sources, actor_id=actor_id, get_auth_store=dependencies.get_auth_store,
            )
        except CharacterPathSafetyError as exc:
            flash(str(exc), "error")
            return dependencies.render_character_builder_page(
                campaign_slug, builder_context, status_code=400
            )
        except CharacterPublicationExistsError:
            return dependencies.render_character_builder_page(
                campaign_slug,
                {**builder_context, "duplicate_character_slug": definition.character_slug},
                status_code=409,
            )
        except FileExistsError:
            flash("Character creation could not be confirmed. Check the roster before trying again.", "error")
            return dependencies.render_character_builder_page(
                campaign_slug, builder_context, status_code=409
            )
        except CharacterStateConflictError as exc:
            flash(str(exc), "error")
            return dependencies.render_character_builder_page(
                campaign_slug, builder_context, status_code=409,
            )
        except ValueError as exc:
            from .committed_publication import active
            if not active():
                raise
            flash(str(exc), "error")
            return dependencies.render_character_builder_page(
                campaign_slug, builder_context, status_code=409
            )
        if witnessed:
            flash(f"{definition.name} created.", "success")
        else:
            flash(
                f"{definition.name} was created. Its baseline needs manager review before automated totals or resources are used; inspect this Character rather than submitting create again.",
                "warning",
            )
        return redirect(
            url_for(
                "character_read_view",
                campaign_slug=campaign_slug,
                character_slug=definition.character_slug,
            )
        )

    app.add_url_rule(
        "/campaigns/<campaign_slug>/characters/new",
        endpoint="character_create_view",
        view_func=campaign_scope_access_required("characters")(
            character_create_view
        ),
        methods=("GET", "POST"),
    )
