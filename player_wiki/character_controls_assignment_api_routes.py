from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from flask import Blueprint, abort

from .admin_character_assignments import (
    AccountAssignmentDenied,
    AccountAssignmentValidationError,
    ControlsAssignmentTargetUnavailable,
    change_controls_character_assignment,
    require_visible_controls_assignment_target,
)


@dataclass(frozen=True)
class CharacterControlsAssignmentApiDependencies:
    api_login_required: Callable[[Callable[..., Any]], Callable[..., Any]]
    load_campaign: Callable[[str], Any]
    get_character_repository: Callable[[], Any]
    get_current_user: Callable[[], Any | None]
    json_error: Callable[..., Any]
    load_json_object: Callable[[], dict[str, Any]]
    get_auth_store: Callable[[], Any]
    serialize_character_controls_response: Callable[..., Any]


def register_character_controls_assignment_api_routes(
    api: Blueprint,
    *,
    dependencies: CharacterControlsAssignmentApiDependencies,
) -> None:
    def submit_assignment(campaign_slug: str, character_slug: str, *, remove: bool):
        campaign = dependencies.load_campaign(campaign_slug)
        characters = dependencies.get_character_repository()
        try:
            require_visible_controls_assignment_target(characters, campaign, character_slug)
            actor = dependencies.get_current_user()
            if actor is None:
                return dependencies.json_error(
                    "Authentication required.", 401, code="auth_required"
                )
            if not actor.is_admin:
                raise AccountAssignmentDenied()

            target_user_id = None
            if not remove:
                try:
                    payload = dependencies.load_json_object()
                    target_user_id = int(payload.get("user_id"))
                except (TypeError, ValueError) as exc:
                    raise AccountAssignmentValidationError("Choose a valid player to assign.") from exc

            record, message = change_controls_character_assignment(
                dependencies.get_auth_store(), characters, campaign_slug, character_slug,
                target_user_id=target_user_id, source="character_controls_api",
            )
        except ControlsAssignmentTargetUnavailable:
            abort(404)
        except AccountAssignmentDenied:
            return dependencies.json_error(
                "You do not have permission to assign character owners.",
                403, code="forbidden",
            )
        except AccountAssignmentValidationError as exc:
            return dependencies.json_error(str(exc), 400, code="validation_error")

        return dependencies.serialize_character_controls_response(
            campaign_slug, campaign, record, message=message,
        )

    def character_controls_assignment_update(campaign_slug: str, character_slug: str):
        return submit_assignment(campaign_slug, character_slug, remove=False)

    def character_controls_assignment_delete(campaign_slug: str, character_slug: str):
        return submit_assignment(campaign_slug, character_slug, remove=True)

    api.add_url_rule(
        "/campaigns/<campaign_slug>/characters/<character_slug>/controls/assignment",
        endpoint="character_controls_assignment_update",
        view_func=dependencies.api_login_required(character_controls_assignment_update),
        methods=("POST",),
    )
    api.add_url_rule(
        "/campaigns/<campaign_slug>/characters/<character_slug>/controls/assignment",
        endpoint="character_controls_assignment_delete",
        view_func=dependencies.api_login_required(character_controls_assignment_delete),
        methods=("DELETE",),
    )
