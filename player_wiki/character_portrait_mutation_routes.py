from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from flask import abort, current_app, flash, request, url_for

from .auth import campaign_scope_access_required
from .character_service import CharacterStateValidationError
from .character_store import CharacterStateConflictError, CharacterStateUnavailableError
from .character_assets import character_portrait_profile, validate_character_portrait_text
from .character_portrait import CharacterPortraitUpload, save_character_portrait
from .character_reconciliation import CharacterPublicationConflict, CharacterPublicationCoordinator


@dataclass(frozen=True)
class CharacterPortraitMutationRouteDependencies:
    build_item_catalog: Callable[[str], dict[str, Any]]
    coordinator: CharacterPublicationCoordinator
    load_character_context: Callable[..., tuple[object, object]]
    parse_expected_revision: Callable[..., int]
    validate_character_portrait_upload: Callable[..., tuple[str, bytes]]
    redirect_to_character_mode: Callable[..., object]
    has_session_mode_access: Callable[..., bool]
    get_current_user: Callable[..., object | None]
    render_protected_character_conflict: Callable[..., object | None]


def _dependencies() -> CharacterPortraitMutationRouteDependencies:
    return current_app.extensions["character_portrait_mutation_route_dependencies"]


def register_character_portrait_mutation_routes(
    app: Any,
    *,
    build_item_catalog: Callable[[str], dict[str, Any]],
    coordinator: CharacterPublicationCoordinator,
    load_character_context: Callable[..., tuple[object, object]],
    parse_expected_revision: Callable[..., int],
    validate_character_portrait_upload: Callable[..., tuple[str, bytes]],
    redirect_to_character_mode: Callable[..., object],
    has_session_mode_access: Callable[..., bool],
    get_current_user: Callable[..., object | None],
    render_protected_character_conflict: Callable[..., object | None],
) -> None:
    app.extensions[
        "character_portrait_mutation_route_dependencies"
    ] = CharacterPortraitMutationRouteDependencies(
        build_item_catalog=build_item_catalog,
        coordinator=coordinator,
        load_character_context=load_character_context,
        parse_expected_revision=parse_expected_revision,
        validate_character_portrait_upload=validate_character_portrait_upload,
        redirect_to_character_mode=redirect_to_character_mode,
        has_session_mode_access=has_session_mode_access,
        get_current_user=get_current_user,
        render_protected_character_conflict=render_protected_character_conflict,
    )

    def protected_recovery(
        dependencies: CharacterPortraitMutationRouteDependencies,
        campaign_slug: str,
        character_slug: str,
        *,
        status_code: int,
        message: str,
        force: bool = False,
        upload: bool = False,
        publication_conflict: bool = False,
    ):
        return dependencies.render_protected_character_conflict(
            campaign_slug, character_slug,
            protected_conflict=force,
            recovery_draft_names=("portrait_alt", "portrait_caption") if upload else (),
            refresh_href=url_for("character_read_view", campaign_slug=campaign_slug, character_slug=character_slug, page="portrait", _anchor="character-portrait-manager"),
            recovery_message=message,
            status_code=status_code,
            reselect_portrait=upload,
            mutation_outcome="publication-conflict" if publication_conflict else "character-revision-conflict",
        )

    def character_personal_portrait(campaign_slug: str, character_slug: str):
        dependencies = _dependencies()
        campaign, record = dependencies.load_character_context(
            campaign_slug, character_slug
        )
        if not dependencies.has_session_mode_access(campaign_slug, character_slug):
            abort(403)

        user = dependencies.get_current_user()
        if user is None:
            abort(403)

        portrait_upload = request.files.get("portrait_file")
        try:
            expected_revision = dependencies.parse_expected_revision()
            filename, data_blob = dependencies.validate_character_portrait_upload(
                portrait_upload
            )
            alt_text, caption = validate_character_portrait_text(
                request.form.get("portrait_alt", ""),
                request.form.get("portrait_caption", ""),
            )

            save_character_portrait(
                campaign,
                record,
                upload=CharacterPortraitUpload(filename, data_blob, alt_text, caption),
                expected_revision=expected_revision,
                actor_id=user.id,
                build_item_catalog=dependencies.build_item_catalog,
                coordinator=dependencies.coordinator,
            )
        except CharacterPublicationConflict:
            return protected_recovery(
                dependencies, campaign_slug, character_slug, status_code=409,
                message="The portrait update needs reconciliation. Its saved outcome is uncertain. Keep a copy of the text below and have the Character reviewed before submitting again.",
                force=True, upload=True, publication_conflict=True,
            )
        except CharacterStateConflictError as exc:
            protected_response = protected_recovery(
                dependencies, campaign_slug, character_slug, status_code=409,
                message="This Character is temporarily unavailable. Keep a copy of the portrait text, then refresh and review the current portrait before trying again.",
                force=isinstance(exc, CharacterStateUnavailableError), upload=True,
            )
            if protected_response is not None:
                return protected_response
            flash(
                "This sheet changed in another session. Refresh the page and try again.",
                "error",
            )
        except (CharacterStateValidationError, ValueError) as exc:
            protected_response = protected_recovery(
                dependencies, campaign_slug, character_slug, status_code=400,
                message=f"Review this input: {exc}. This Character is temporarily unavailable. Keep a copy of the portrait text, then refresh before trying again.",
                upload=True,
            )
            if protected_response is not None:
                return protected_response
            flash(str(exc), "error")
        else:
            flash("Portrait saved.", "success")

        return dependencies.redirect_to_character_mode(
            campaign_slug, character_slug, anchor="character-portrait-manager"
        )

    def character_personal_portrait_remove(
        campaign_slug: str, character_slug: str
    ):
        dependencies = _dependencies()
        campaign, record = dependencies.load_character_context(
            campaign_slug, character_slug
        )
        if not dependencies.has_session_mode_access(campaign_slug, character_slug):
            abort(403)

        user = dependencies.get_current_user()
        if user is None:
            abort(403)

        if not character_portrait_profile(record.definition)["asset_ref"]:
            protected_response = protected_recovery(
                dependencies, campaign_slug, character_slug, status_code=409,
                message="This Character is temporarily unavailable. Refresh and review the current portrait before trying again.",
            )
            if protected_response is not None:
                return protected_response
            flash("That character does not currently have a portrait.", "error")
            return dependencies.redirect_to_character_mode(
                campaign_slug, character_slug, anchor="character-portrait-manager"
            )

        try:
            expected_revision = dependencies.parse_expected_revision()
            save_character_portrait(
                campaign,
                record,
                upload=None,
                expected_revision=expected_revision,
                actor_id=user.id,
                build_item_catalog=dependencies.build_item_catalog,
                coordinator=dependencies.coordinator,
            )
        except CharacterPublicationConflict:
            return protected_recovery(
                dependencies, campaign_slug, character_slug, status_code=409,
                message="The portrait removal needs reconciliation. Its saved outcome is uncertain. Have the Character reviewed before submitting again.",
                force=True, publication_conflict=True,
            )
        except CharacterStateConflictError as exc:
            protected_response = protected_recovery(
                dependencies, campaign_slug, character_slug, status_code=409,
                message="This Character is temporarily unavailable. Refresh and review the current portrait before trying again.",
                force=isinstance(exc, CharacterStateUnavailableError),
            )
            if protected_response is not None:
                return protected_response
            flash(
                "This sheet changed in another session. Refresh the page and try again.",
                "error",
            )
        except (CharacterStateValidationError, ValueError) as exc:
            protected_response = protected_recovery(
                dependencies, campaign_slug, character_slug, status_code=400,
                message=f"Review this input: {exc}. This Character is temporarily unavailable. Refresh the portrait page before trying again.",
            )
            if protected_response is not None:
                return protected_response
            flash(str(exc), "error")
        else:
            flash("Portrait removed.", "success")

        return dependencies.redirect_to_character_mode(
            campaign_slug, character_slug, anchor="character-portrait-manager"
        )

    app.add_url_rule(
        "/campaigns/<campaign_slug>/characters/<character_slug>/personal/portrait",
        endpoint="character_personal_portrait",
        view_func=campaign_scope_access_required("characters", own_character=True)(
            character_personal_portrait
        ),
        methods=("POST",),
    )
    app.add_url_rule(
        "/campaigns/<campaign_slug>/characters/<character_slug>/personal/portrait/remove",
        endpoint="character_personal_portrait_remove",
        view_func=campaign_scope_access_required("characters", own_character=True)(
            character_personal_portrait_remove
        ),
        methods=("POST",),
    )
