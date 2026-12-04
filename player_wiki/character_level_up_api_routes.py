from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from flask import Blueprint, current_app, request

from .auth import get_authenticated_user
from .character_builder import CharacterBuildError
from .character_spell_grants import GrantContractError
from .character_service import CharacterStateValidationError
from .character_session_mutations import read_character_json_revision
from .character_store import CharacterStateConflictError
from .character_advancement import NativeLevelUpSaveOperations, bind_native_level_up_intent, save_native_level_up
from .character_reconciliation import CharacterPublicationConflict
from .character_recorded_advancement import is_recorded, manager_allowed, require_single_fields
from .character_source_authority import NativeAdvancementValidationError


@dataclass(frozen=True)
class CharacterLevelUpApiDependencies:
    api_login_required: Callable[[Callable[..., Any]], Callable[..., Any]]
    load_character_level_up_target: Callable[[str, str], tuple[Any, Any, Any | None]]
    character_level_up_readiness: Callable[[str, Any, Any], dict[str, Any]]
    character_level_up_read_inputs: Callable[[str, Any, Any], tuple[dict[str, Any], list[Any]]]
    character_level_up_is_supported: Callable[[dict[str, Any]], bool]
    serialize_character_level_up_response: Callable[..., Any]
    normalize_character_level_up_values: Callable[[dict[str, Any]], dict[str, str]]
    build_character_level_up_context_parts: Callable[..., dict[str, Any]]
    list_visible_character_page_records: Callable[..., list[Any]]
    json_error: Callable[..., Any]
    load_json_object: Callable[[], dict[str, Any]]
    load_character_record: Callable[[str, str], Any]
    finalize_character_definition_for_write: Callable[[str, Any], Any]
    get_current_user: Callable[[], Any | None]
    build_native_level_up_character_definition: Callable[..., tuple[Any, Any, int]]
    merge_state_with_definition: Callable[..., dict[str, Any]]
    character_publication_coordinator: object
    get_auth_store: Callable[[], object]


def register_character_level_up_api_routes(
    api: Blueprint,
    *,
    dependencies: CharacterLevelUpApiDependencies,
) -> None:
    def character_level_up_read(campaign_slug: str, character_slug: str):
        campaign, record, access_error = dependencies.load_character_level_up_target(
            campaign_slug, character_slug
        )
        if access_error is not None:
            return access_error
        readiness, campaign_page_records = dependencies.character_level_up_read_inputs(
            campaign_slug, campaign, record
        )
        if not dependencies.character_level_up_is_supported(readiness):
            return dependencies.serialize_character_level_up_response(
                campaign_slug, campaign, record, readiness=readiness
            )
        try:
            require_single_fields(request.args)
            if is_recorded(request.args) and not manager_allowed(campaign_slug):
                return dependencies.json_error("Only a current campaign manager can record a completed advancement.", 403, code="forbidden")
            form_values = dependencies.normalize_character_level_up_values(dict(request.args))
            bind_native_level_up_intent(
                campaign_slug, record, form_values, request.args,
                actor_id=getattr(get_authenticated_user(), "id", None),
                allow_issue="_live_preview" not in request.args,
            )
            level_up_context = dependencies.build_character_level_up_context_parts(
                campaign_slug,
                campaign,
                record,
                form_values=form_values,
                campaign_page_records=campaign_page_records,
                preview_readiness=readiness,
            )
        except GrantContractError as exc:
            return dependencies.json_error(str(exc), 400, code="acquisition_validation_failed")
        except (CharacterBuildError, ValueError) as exc:
            return dependencies.serialize_character_level_up_response(
                campaign_slug, campaign, record, readiness=readiness, preview_error=str(exc),
            )
        return dependencies.serialize_character_level_up_response(
            campaign_slug,
            campaign,
            record,
            readiness=readiness,
            level_up_context=level_up_context,
        )

    def character_level_up_submit(campaign_slug: str, character_slug: str):
        campaign, record, access_error = dependencies.load_character_level_up_target(
            campaign_slug, character_slug
        )
        if access_error is not None:
            return access_error
        readiness = dependencies.character_level_up_readiness(
            campaign_slug, campaign, record
        )
        if not dependencies.character_level_up_is_supported(readiness):
            return dependencies.json_error(
                str(
                    readiness.get("message")
                    or "This character is not ready for level-up."
                ),
                400,
                code="unsupported_campaign_system",
            )
        user = dependencies.get_current_user()
        if user is None:
            return dependencies.json_error(
                "Authentication required.", 401, code="auth_required"
            )

        try:
            payload = dependencies.load_json_object()
            expected_revision = read_character_json_revision(payload.get("expected_revision"))
            raw_values = payload.get("values") if isinstance(payload.get("values"), dict) else payload
            require_single_fields(raw_values)
            recorded_request = is_recorded(raw_values)
            if recorded_request and not manager_allowed(campaign_slug):
                return dependencies.json_error("Only a current campaign manager can record a completed advancement.", 403, code="forbidden")
            form_values = dependencies.normalize_character_level_up_values(payload)
            acquisition_context = bind_native_level_up_intent(
                campaign_slug, record, form_values, raw_values,
                actor_id=getattr(get_authenticated_user(), "id", None),
            )
            level_up_context = dependencies.build_character_level_up_context_parts(
                campaign_slug,
                campaign,
                record,
                form_values=form_values,
            )
            authority_page_records = dependencies.list_visible_character_page_records(
                campaign_slug, campaign
            )
            target_level = int(level_up_context.get("next_level") or 0)

            def load_current_character(message):
                fresh_campaign, fresh_record, access_error = dependencies.load_character_level_up_target(
                    campaign_slug, character_slug,
                )
                if access_error is not None or fresh_record is None:
                    raise CharacterStateConflictError(message)
                return fresh_campaign, fresh_record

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
                        campaign_slug, candidate,
                    ),
                    merge_state=dependencies.merge_state_with_definition,
                    get_systems_service=lambda: current_app.extensions["systems_service"],
                    list_visible_pages=dependencies.list_visible_character_page_records,
                    load_reserved_campaign=lambda: load_current_character(
                        "Character access changed before publication.",
                    )[0],
                    load_committed_character=lambda: load_current_character(
                        "Character access changed before source audit.",
                    ),
                    get_auth_store=dependencies.get_auth_store,
                    publisher=dependencies.character_publication_coordinator,
                ),
            )
        except GrantContractError as exc:
            return dependencies.json_error(str(exc), 400, code="acquisition_validation_failed")
        except NativeAdvancementValidationError as exc:
            return dependencies.json_error(str(exc), 400, code="advancement_validation_failed")
        except CharacterPublicationConflict:
            return dependencies.json_error(
                "The level-up update needs reconciliation. Its saved outcome is uncertain. Inspect the current Character before submitting again.",
                409,
                code="publication_conflict",
            )
        except CharacterStateConflictError:
            return dependencies.json_error(
                "This sheet changed in another session. Refresh and try again.",
                409,
                code="state_conflict",
            )
        except (
            CharacterBuildError,
            CharacterStateValidationError,
            TypeError,
            ValueError,
        ) as exc:
            return dependencies.json_error(
                str(exc), 400, code="validation_error"
            )

        refreshed_record = dependencies.load_character_record(
            campaign_slug, character_slug
        )
        refreshed_readiness = dependencies.character_level_up_readiness(
            campaign_slug, campaign, refreshed_record
        )
        refreshed_context = None
        next_context_unavailable = False
        if dependencies.character_level_up_is_supported(refreshed_readiness):
            try:
                next_values = {}
                bind_native_level_up_intent(
                    campaign_slug, refreshed_record, next_values, {},
                    actor_id=getattr(get_authenticated_user(), "id", None), allow_issue=True,
                )
                refreshed_context = dependencies.build_character_level_up_context_parts(
                    campaign_slug, campaign, refreshed_record,
                    form_values=next_values,
                )
            except (CharacterBuildError, ValueError):
                # Publication succeeded. A failed next preview cannot imply a retry.
                next_context_unavailable = True
        return dependencies.serialize_character_level_up_response(
            campaign_slug,
            campaign,
            refreshed_record,
            readiness=refreshed_readiness,
            level_up_context=refreshed_context,
            message=((f"Recorded {definition.name}'s completed level {target_level} advancement."
                     if recorded_request and resource_witness_confirmed else
                     f"{definition.name} advanced to level {target_level}."
                     if resource_witness_confirmed else
                     f"{definition.name}'s advancement was saved. New resource totals need manager review before use.")
                     + (" Reload level-up choices before another advancement." if next_context_unavailable else "")),
        )

    api.add_url_rule(
        "/campaigns/<campaign_slug>/characters/<character_slug>/level-up",
        endpoint="character_level_up_read",
        view_func=dependencies.api_login_required(character_level_up_read),
        methods=("GET",),
    )
    api.add_url_rule(
        "/campaigns/<campaign_slug>/characters/<character_slug>/level-up",
        endpoint="character_level_up_submit",
        view_func=dependencies.api_login_required(character_level_up_submit),
        methods=("POST",),
    )
