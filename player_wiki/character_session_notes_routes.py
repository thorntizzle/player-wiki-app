from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from flask import abort, flash, g, jsonify, request, url_for
from contextlib import contextmanager

from .auth import campaign_scope_access_required
from .character_service import CharacterStateValidationError
from .character_store import CharacterStateConflictError, CharacterStateUnavailableError
from .system_policy import is_dnd_5e_system


@dataclass(frozen=True)
class CharacterSessionNotesRouteDependencies:
    load_character_context: Callable[..., object]
    campaign_supports_character_session_routes: Callable[..., object]
    has_session_mode_access: Callable[..., object]
    get_current_user: Callable[..., object]
    ensure_active_session_for_session_character_mutation: Callable[..., object]
    parse_expected_revision: Callable[..., object]
    get_character_state_service: Callable[..., object]
    is_session_character_return_requested: Callable[..., object]
    render_session_character_page: Callable[..., object]
    render_character_page: Callable[..., object]
    redirect_to_character_mode: Callable[..., object]


@contextmanager
def _prepared_notes_admission(campaign_slug, character_slug, campaign, record, user):
    from .prepared_character_runtime import participating_write_request
    if not participating_write_request(campaign_slug, character_slug):
        yield
        return
    from .character_session_admission import (
        LoadedCharacterSessionContext, issue_session_admission, validate_session_admission)
    previous = getattr(g, "character_session_admission", None)
    admission = issue_session_admission(
        LoadedCharacterSessionContext(campaign_slug, character_slug, campaign, record),
        request_identity=request._get_current_object(), user_id=user.id,
        previous_admission=previous)
    g.character_session_admission = admission
    try:
        validate_session_admission(admission, campaign_slug, character_slug,
            request_identity=request._get_current_object(), user_id=user.id,
            issuance_state=g, consume=True)
        yield
    finally:
        # Preserve the consumed marker, but never lend stale write context to
        # native conflict/draft rendering or redirect response construction.
        if previous is None:
            g.pop("character_session_admission", None)
        else:
            g.character_session_admission = previous


def register_character_session_notes_route(
    app: Any,
    *,
    dependencies: CharacterSessionNotesRouteDependencies,
) -> None:
    def character_session_notes(campaign_slug: str, character_slug: str):
        campaign, record = dependencies.load_character_context(campaign_slug, character_slug)
        if not dependencies.campaign_supports_character_session_routes(campaign):
            abort(404)
        if not dependencies.has_session_mode_access(campaign_slug, character_slug):
            abort(403)

        user = dependencies.get_current_user()
        if user is None:
            abort(403)

        notes_markdown = request.form.get("player_notes_markdown", "")
        return_to_session_mode = request.form.get("mode", "").strip().lower() == "session"
        dnd_note_review = (
            is_dnd_5e_system(campaign.system)
            and is_dnd_5e_system(record.definition.system)
            and request.values.get("page", "").strip().lower() == "notes"
        )
        inactive_session_redirect = dependencies.ensure_active_session_for_session_character_mutation(
            campaign_slug,
            character_slug,
            anchor="session-notes",
        )
        if inactive_session_redirect is not None:
            if not dnd_note_review:
                return inactive_session_redirect
            return dependencies.render_session_character_page(
                campaign_slug, character_slug, notes_draft=notes_markdown,
                status_code=409, protected_conflict=True,
            )
        try:
            expected_revision = dependencies.parse_expected_revision()
            g.pop("character_notes_committed_result", None)
            with _prepared_notes_admission(campaign_slug, character_slug, campaign, record, user):
                saved = dependencies.get_character_state_service().update_player_notes(
                    record,
                    expected_revision=expected_revision,
                    notes_markdown=notes_markdown,
                    updated_by_user_id=user.id,
                )
        except CharacterStateConflictError as exc:
            recovery = {"protected_conflict": True} if isinstance(exc, CharacterStateUnavailableError) else {}
            if not recovery and dnd_note_review:
                g.character_note_conflict = True
            else:
                flash("This sheet changed in another session. Refresh the page and try again.", "error")
            if dependencies.is_session_character_return_requested(campaign_slug, character_slug):
                return dependencies.render_session_character_page(
                    campaign_slug,
                    character_slug,
                    notes_draft=notes_markdown,
                    status_code=409,
                    **recovery,
                )
            return dependencies.render_character_page(
                campaign_slug,
                character_slug,
                notes_draft=notes_markdown,
                force_session_mode=return_to_session_mode,
                status_code=409,
                **recovery,
            )
        except (CharacterStateValidationError, ValueError) as exc:
            flash(str(exc), "error")
            if dependencies.is_session_character_return_requested(campaign_slug, character_slug):
                return dependencies.render_session_character_page(
                    campaign_slug,
                    character_slug,
                    notes_draft=notes_markdown,
                    status_code=400,
                )
            return dependencies.render_character_page(
                campaign_slug,
                character_slug,
                notes_draft=notes_markdown,
                force_session_mode=return_to_session_mode,
                status_code=400,
            )

        committed = g.pop("character_notes_committed_result", None)
        if (request.headers.get("X-Character-Save-Ack") == "notes-v1"
                and request.form.get("mode") == "read"
                and request.form.get("page") == "notes"
                and request.values.get("mode", "").strip().lower() == "read"
                and request.values.get("page", "").strip().lower() == "notes"
                and request.values.get("return_view", "").strip().lower() != "session-character"
                and type(committed) is tuple and len(committed) == 2
                and committed[0] == expected_revision and committed[1] is saved):
            response = jsonify(kind="character-notes-save-v1", campaign_slug=campaign_slug,
                character_slug=character_slug, previous_revision=expected_revision,
                revision=saved.revision, refresh_url=url_for("character_read_view",
                    campaign_slug=campaign_slug, character_slug=character_slug,
                    page="notes", _anchor="session-notes"))
            response.headers["X-Character-Save-Ack"] = "notes-v1"
            response.headers["Cache-Control"] = "private, no-store"
            return response
        flash("Note saved.", "success")
        return dependencies.redirect_to_character_mode(
            campaign_slug, character_slug, anchor="session-notes")

    scope_required = campaign_scope_access_required("characters", own_character=True)
    app.add_url_rule(
        "/campaigns/<campaign_slug>/characters/<character_slug>/session/notes",
        endpoint="character_session_notes",
        view_func=scope_required(character_session_notes),
        methods=("POST",),
    )
