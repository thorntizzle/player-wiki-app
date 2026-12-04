from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from flask import Blueprint, jsonify, request

from .character_builder import CharacterBuildError
from .character_progression_repair import (
    ProgressionRepairAuthorityChanged,
    ProgressionRepairDisplayError,
    REPAIR_ACCESS_CHANGED,
    REPAIR_SAVED,
    present_progression_repair_response,
    save_progression_repair,
)
from .character_service import CharacterStateValidationError
from .character_session_mutations import read_character_json_revision
from .character_store import CharacterStateConflictError
from .character_reconciliation import CharacterPublicationConflict


@dataclass(frozen=True)
class CharacterProgressionRepairApiDependencies:
    api_campaign_scope_access_required: Callable[[str], Callable[[Callable[..., Any]], Callable[..., Any]]]
    api_login_required: Callable[[Callable[..., Any]], Callable[..., Any]]
    load_character_progression_repair_target: Callable[[str, str], tuple[Any, Any, Any | None]]
    character_progression_repair_readiness: Callable[[str, Any, Any], dict[str, Any]]
    character_progression_repair_is_supported: Callable[[dict[str, Any]], bool]
    build_character_progression_repair_display: Callable[..., tuple[dict[str, Any], dict[str, Any] | None]]
    serialize_character_progression_repair_response: Callable[..., Any]
    normalize_character_progression_repair_values: Callable[[dict[str, Any]], dict[str, str]]
    build_character_progression_repair_context_parts: Callable[..., dict[str, Any]]
    json_error: Callable[..., Any]
    load_json_object: Callable[[], dict[str, Any]]
    load_character_record: Callable[[str, str], Any]
    finalize_character_definition_for_write: Callable[[str, Any], Any]
    get_current_user: Callable[[], Any | None]
    character_publication_coordinator: object


def register_character_progression_repair_api_routes(
    api: Blueprint,
    *,
    dependencies: CharacterProgressionRepairApiDependencies,
) -> None:
    def character_progression_repair_read(campaign_slug: str, character_slug: str):
        campaign, record, access_error = dependencies.load_character_progression_repair_target(
            campaign_slug, character_slug
        )
        if access_error is not None:
            return access_error
        form_values = dependencies.normalize_character_progression_repair_values(
            dict(request.args)
        )
        try:
            readiness, repair_context = dependencies.build_character_progression_repair_display(
                campaign_slug,
                campaign,
                record,
                form_values=form_values or None,
            )
        except ProgressionRepairDisplayError as exc:
            readiness = {"status": "unsupported", "message": str(exc)}
            return dependencies.serialize_character_progression_repair_response(
                campaign_slug, campaign, record, readiness=readiness, navigation_readiness=exc.readiness,
            )
        return dependencies.serialize_character_progression_repair_response(
            campaign_slug,
            campaign,
            record,
            readiness=readiness,
            repair_context=repair_context,
        )

    def character_progression_repair_submit(campaign_slug: str, character_slug: str):
        campaign, record, access_error = dependencies.load_character_progression_repair_target(
            campaign_slug, character_slug
        )
        if access_error is not None:
            return access_error
        readiness = dependencies.character_progression_repair_readiness(
            campaign_slug, campaign, record
        )
        if not dependencies.character_progression_repair_is_supported(readiness):
            return dependencies.json_error(
                str(
                    readiness.get("message")
                    or "This character is not ready for progression repair."
                ),
                400,
                code="unsupported_campaign_system",
            )
        user = dependencies.get_current_user()
        if user is None:
            return dependencies.json_error(
                "Authentication required.", 401, code="auth_required"
            )

        def changed_access():
            return dependencies.json_error(REPAIR_ACCESS_CHANGED, 409, code="state_conflict")

        def present(permitted, redacted=changed_access):
            return present_progression_repair_response(
                campaign_slug, user.id, dependencies.character_publication_coordinator,
                permitted=permitted, redacted=redacted,
            )

        try:
            payload = dependencies.load_json_object()
            expected_revision = read_character_json_revision(payload.get("expected_revision"))
            form_values = dependencies.normalize_character_progression_repair_values(
                payload
            )
            repair_context = dependencies.build_character_progression_repair_context_parts(
                campaign_slug,
                campaign,
                record,
                form_values=form_values,
            )
            definition, _ = save_progression_repair(
                campaign_slug, campaign, record, repair_context, form_values,
                expected_revision=expected_revision, actor_id=user.id,
                finalize_definition=lambda candidate: dependencies.finalize_character_definition_for_write(
                    campaign_slug, candidate,
                ),
                publisher=dependencies.character_publication_coordinator,
            )
        except ProgressionRepairAuthorityChanged:
            return changed_access()
        except CharacterPublicationConflict:
            return dependencies.json_error(
                "The progression repair needs reconciliation. Its saved outcome is uncertain. Inspect the current Character before submitting again.",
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
            return present(lambda: dependencies.json_error(str(exc), 400, code="validation_error"))

        def saved_response():
            refreshed_record = dependencies.load_character_record(
                campaign_slug, character_slug
            )
            refreshed_readiness, refreshed_context = dependencies.build_character_progression_repair_display(
                campaign_slug, campaign, refreshed_record
            )
            if dependencies.character_progression_repair_is_supported(
                refreshed_readiness
            ):
                repair_message = (
                    "Progression repair saved, but this character still needs a few more "
                    "linked details before native level-up."
                )
            elif str(refreshed_readiness.get("status") or "").strip() == "ready":
                repair_message = f"{definition.name} is ready for native level-up."
            else:
                repair_message = str(
                    refreshed_readiness.get("message")
                    or "This character cannot use the current native progression flow."
                )
            return dependencies.serialize_character_progression_repair_response(
                campaign_slug,
                campaign,
                refreshed_record,
                readiness=refreshed_readiness,
                repair_context=refreshed_context,
                message=repair_message,
            )

        return present(saved_response, lambda: jsonify(ok=True, message=REPAIR_SAVED))

    character_progression_repair_read_view = (
        dependencies.api_campaign_scope_access_required("characters")(
            dependencies.api_login_required(character_progression_repair_read)
        )
    )
    character_progression_repair_submit_view = (
        dependencies.api_campaign_scope_access_required("characters")(
            dependencies.api_login_required(character_progression_repair_submit)
        )
    )
    api.add_url_rule(
        "/campaigns/<campaign_slug>/characters/<character_slug>/progression-repair",
        endpoint="character_progression_repair_read",
        view_func=character_progression_repair_read_view,
        methods=("GET",),
    )
    api.add_url_rule(
        "/campaigns/<campaign_slug>/characters/<character_slug>/progression-repair",
        endpoint="character_progression_repair_submit",
        view_func=character_progression_repair_submit_view,
        methods=("POST",),
    )
