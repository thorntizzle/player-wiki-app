from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from flask import abort, current_app, flash, request

from .admin_character_assignments import (
    AccountAssignmentDenied,
    AccountAssignmentValidationError,
    ControlsAssignmentTargetUnavailable,
    change_controls_character_assignment,
    require_visible_controls_assignment_target,
)
from .auth import campaign_scope_access_required


@dataclass(frozen=True)
class CharacterControlsAssignmentRouteDependencies:
    load_character_campaign_context: Callable[..., object]
    get_character_repository: Callable[..., object]
    get_current_user: Callable[..., object | None]
    get_auth_store: Callable[..., object]
    redirect_to_character_controls: Callable[..., object]


def _dependencies() -> CharacterControlsAssignmentRouteDependencies:
    return current_app.extensions["character_controls_assignment_route_dependencies"]


def _submit_assignment(campaign_slug: str, character_slug: str, *, remove: bool):
    dependencies = _dependencies()
    campaign = dependencies.load_character_campaign_context(campaign_slug, character_slug)
    characters = dependencies.get_character_repository()
    try:
        require_visible_controls_assignment_target(characters, campaign, character_slug)
        actor = dependencies.get_current_user()
        if actor is None or not actor.is_admin:
            abort(403)

        target_user_id = None
        if not remove:
            try:
                target_user_id = int(request.form.get("user_id", "").strip())
            except ValueError as exc:
                raise AccountAssignmentValidationError("Choose a valid player to assign.") from exc

        _, message = change_controls_character_assignment(
            dependencies.get_auth_store(), characters, campaign_slug, character_slug,
            target_user_id=target_user_id, source="character_controls",
        )
    except ControlsAssignmentTargetUnavailable:
        abort(404)
    except AccountAssignmentDenied:
        abort(403)
    except AccountAssignmentValidationError as exc:
        flash(str(exc), "error")
    else:
        flash(message, "success")
    return dependencies.redirect_to_character_controls(campaign_slug, character_slug)


def character_controls_assignment(campaign_slug: str, character_slug: str):
    return _submit_assignment(campaign_slug, character_slug, remove=False)


def character_controls_assignment_remove(campaign_slug: str, character_slug: str):
    return _submit_assignment(campaign_slug, character_slug, remove=True)


def register_character_controls_assignment_routes(
    app: Any,
    *,
    load_character_campaign_context: Callable[..., object],
    get_character_repository: Callable[..., object],
    get_current_user: Callable[..., object | None],
    get_auth_store: Callable[..., object],
    redirect_to_character_controls: Callable[..., object],
) -> None:
    app.extensions[
        "character_controls_assignment_route_dependencies"
    ] = CharacterControlsAssignmentRouteDependencies(
        load_character_campaign_context=load_character_campaign_context,
        get_character_repository=get_character_repository,
        get_current_user=get_current_user,
        get_auth_store=get_auth_store,
        redirect_to_character_controls=redirect_to_character_controls,
    )
    app.add_url_rule(
        "/campaigns/<campaign_slug>/characters/<character_slug>/controls/assignment",
        endpoint="character_controls_assignment",
        view_func=campaign_scope_access_required("characters")(
            character_controls_assignment
        ),
        methods=("POST",),
    )
    app.add_url_rule(
        "/campaigns/<campaign_slug>/characters/<character_slug>/controls/assignment/remove",
        endpoint="character_controls_assignment_remove",
        view_func=campaign_scope_access_required("characters")(
            character_controls_assignment_remove
        ),
        methods=("POST",),
    )
