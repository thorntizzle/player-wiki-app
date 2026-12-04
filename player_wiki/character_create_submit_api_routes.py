from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from flask import Blueprint, current_app, jsonify, url_for

from .character_builder import CharacterBuildError
from .character_service import CharacterStateValidationError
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
from .character_store import CharacterStateConflictError
from .system_policy import (
    CHARACTER_ROUTE_LANE_DND5E,
    CHARACTER_ROUTE_LANE_XIANXIA,
)


@dataclass(frozen=True)
class CharacterCreateSubmitApiDependencies:
    ensure_character_authoring_access: Callable[[str], tuple[Any, Any | None]]
    load_json_object: Callable[[], dict[str, Any]]
    json_error: Callable[..., Any]
    normalize_character_authoring_values: Callable[[dict[str, Any]], dict[str, Any]]
    list_builder_campaign_page_records: Callable[[str, Any], list[Any]]
    list_visible_character_page_records: Callable[[str, Any], list[Any]]
    write_new_character_record: Callable[..., Any]
    serialize_character_record: Callable[[str, Any], dict[str, Any]]
    serialize_character_authoring_links: Callable[[str, Any], dict[str, str]]
    flask_campaign_href: Callable[[str, str], str]
    finalize_character_definition_for_write: Callable[[str, Any], Any]
    native_character_create_lane: Callable[[str], str]
    build_xianxia_character_create_context: Callable[..., dict[str, Any]]
    build_xianxia_character_definition: Callable[..., tuple[Any, Any]]
    build_xianxia_character_initial_state: Callable[..., dict[str, Any]]
    build_level_one_builder_context: Callable[..., dict[str, Any]]
    build_level_one_character_definition: Callable[..., tuple[Any, Any]]
    build_initial_state: Callable[[Any], dict[str, Any]]
    native_character_create_unsupported_message: Callable[[str], str]
    get_authenticated_user: Callable[[], Any | None]
    get_current_auth_source: Callable[[], str]
    get_auth_store: Callable[[], Any]


def register_character_create_submit_api_route(
    api: Blueprint,
    *,
    dependencies: CharacterCreateSubmitApiDependencies,
) -> None:
    def character_create_submit(campaign_slug: str):
        campaign, access_error = dependencies.ensure_character_authoring_access(
            campaign_slug
        )
        if access_error is not None:
            return access_error

        try:
            payload = dependencies.load_json_object()
        except ValueError as exc:
            return dependencies.json_error(str(exc), 400, code="invalid_json")
        lane = dependencies.native_character_create_lane(
            getattr(campaign, "system", "")
        )
        actor_id = None
        acquisition_context = None
        acquisition_token = None
        if lane == CHARACTER_ROUTE_LANE_DND5E:
            if dependencies.get_current_auth_source() == "view_as":
                return dependencies.json_error("View As cannot create a Character.", 403, code="forbidden")
            actor_id = getattr(dependencies.get_authenticated_user(), "id", None)
            if type(actor_id) is not int or actor_id < 1:
                return dependencies.json_error("Authentication required.", 403, code="forbidden")
            raw_values = payload.get("values") if isinstance(payload.get("values"), dict) else payload
            try:
                from .committed_publication import active
                if active():
                    acquisition_token, acquisition_context = resolve_acquisition_intent(
                        raw_values, campaign_slug=campaign_slug, actor_id=actor_id,
                        mode="create",
                    )
            except GrantContractError as exc:
                return dependencies.json_error(str(exc), 400, code="acquisition_validation_failed")
        values = dependencies.normalize_character_authoring_values(payload)
        values.pop(ACQUISITION_FIELD, None)
        values.pop(TRUSTED_ACQUISITION_KEY, None)
        if acquisition_context is not None:
            values[ACQUISITION_FIELD] = acquisition_token
            values[TRUSTED_ACQUISITION_KEY] = acquisition_context

        def reload_authorized_campaign():
            current_campaign, access_error = dependencies.ensure_character_authoring_access(campaign_slug)
            return current_campaign if access_error is None else None

        witnessed = None
        try:
            if lane == CHARACTER_ROUTE_LANE_XIANXIA:
                create_context = dependencies.build_xianxia_character_create_context(
                    values,
                    systems_service=current_app.extensions["systems_service"],
                    campaign_slug=campaign_slug,
                )
                definition, import_metadata = (
                    dependencies.build_xianxia_character_definition(
                        campaign_slug,
                        create_context,
                        values,
                    )
                )
                initial_state = dependencies.build_xianxia_character_initial_state(
                    definition, values
                )
                record = dependencies.write_new_character_record(
                    campaign_slug, definition, import_metadata, initial_state,
                )
            elif lane == CHARACTER_ROUTE_LANE_DND5E:
                campaign_page_records = dependencies.list_builder_campaign_page_records(
                    campaign_slug, campaign
                )
                builder_context = dependencies.build_level_one_builder_context(
                    current_app.extensions["systems_service"],
                    campaign_slug,
                    values,
                    campaign_page_records=campaign_page_records,
                )
                definition, import_metadata = build_dnd5e_creation_candidate(
                    campaign_slug, builder_context, values,
                    build_definition=dependencies.build_level_one_character_definition,
                    finalize_definition=lambda candidate: dependencies.finalize_character_definition_for_write(
                        campaign_slug, candidate, mode="historical",
                    ),
                )
                sources = Dnd5eCreationSources(
                    campaign_slug, lambda: current_app.extensions["systems_service"],
                    dependencies.list_visible_character_page_records, reload_authorized_campaign,
                )
                prepared = prepare_dnd5e_creation(
                    definition, import_metadata, dependencies.build_initial_state(definition),
                    load_source_context=lambda: sources.load(campaign),
                    acquisition_context=acquisition_context,
                )
                record, witnessed = publish_dnd5e_creation(
                    prepared,
                    publish=lambda *args, **kwargs: dependencies.write_new_character_record(
                        campaign_slug, *args, **kwargs,
                    ),
                    sources=sources, actor_id=actor_id, get_auth_store=dependencies.get_auth_store,
                )
            else:
                return dependencies.json_error(
                    dependencies.native_character_create_unsupported_message(
                        getattr(campaign, "system", "")
                    ),
                    400,
                    code="unsupported_campaign_system",
                )
        except CharacterBuildError as exc:
            return dependencies.json_error(str(exc), 400, code="validation_error")
        except FileExistsError as exc:
            return dependencies.json_error(str(exc), 409, code="character_exists")
        except CharacterStateConflictError as exc:
            return dependencies.json_error(str(exc), 409, code="state_conflict")
        except (CharacterStateValidationError, TypeError, ValueError) as exc:
            return dependencies.json_error(str(exc), 400, code="validation_error")

        return jsonify(
            {
                "ok": True,
                "message": (
                    f"{record.definition.name} created."
                    if witnessed is not False else
                    f"{record.definition.name} was created. Its baseline needs manager review before automated totals or resources are used; inspect this Character rather than submitting create again."
                ),
                "baseline_verification": (
                    "verified" if witnessed else "needs_repair"
                ) if witnessed is not None else None,
                "character": dependencies.serialize_character_record(
                    campaign_slug, record
                ),
                "links": {
                    **dependencies.serialize_character_authoring_links(
                        campaign_slug, campaign
                    ),
                    "character_url": dependencies.flask_campaign_href(
                        campaign_slug,
                        f"characters/{record.definition.character_slug}",
                    ),
                    "flask_character_url": url_for(
                        "character_read_view",
                        campaign_slug=campaign_slug,
                        character_slug=record.definition.character_slug,
                    ),
                },
            }
        )

    api.add_url_rule(
        "/campaigns/<campaign_slug>/characters/create",
        endpoint="character_create_submit",
        view_func=character_create_submit,
        methods=("POST",),
    )
