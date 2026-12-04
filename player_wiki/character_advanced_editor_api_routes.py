from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from flask import Blueprint, current_app, jsonify

from .character_editor import CharacterEditValidationError, require_replacement_editor_values
from .character_structured_edit import (
    EDITOR_ACCESS_CHANGED,
    EDITOR_SAVED,
    present_structured_edit_response,
    save_structured_character_edit,
)
from .character_personal_api_routes import PERSONAL_TEXT_FIELDS, personal_edit_values
from .character_service import CharacterStateValidationError
from .character_session_mutations import read_character_json_revision
from .character_store import CharacterStateConflictError
from .character_reconciliation import CharacterPublicationConflict
from . import character_external_proficiencies as external_proficiencies
from . import character_reference_notes as reference_notes


@dataclass(frozen=True)
class CharacterAdvancedEditorApiDependencies:
    api_campaign_scope_access_required: Callable[..., Callable[[Callable[..., Any]], Callable[..., Any]]]
    api_login_required: Callable[[Callable[..., Any]], Callable[..., Any]]
    load_character_advanced_editor_target: Callable[[str, str], tuple[Any, Any, Any | None]]
    character_advanced_editor_is_supported: Callable[[Any, Any], bool]
    build_character_advanced_editor_parts: Callable[..., tuple[Any, ...]]
    serialize_character_advanced_editor_response: Callable[..., Any]
    json_error: Callable[..., Any]
    load_json_object: Callable[[], dict[str, Any]]
    normalize_character_editor_values: Callable[[dict[str, Any]], dict[str, str]]
    load_character_record: Callable[[str, str], Any]
    finalize_character_definition_for_write: Callable[[str, Any], Any]
    get_current_user: Callable[[], Any | None]
    character_publication_coordinator: object


def register_character_advanced_editor_api_routes(
    api: Blueprint,
    *,
    dependencies: CharacterAdvancedEditorApiDependencies,
) -> None:
    def character_advanced_editor_read(campaign_slug: str, character_slug: str):
        campaign, record, access_error = dependencies.load_character_advanced_editor_target(
            campaign_slug, character_slug
        )
        if access_error is not None:
            return access_error
        if not dependencies.character_advanced_editor_is_supported(campaign, record):
            return dependencies.serialize_character_advanced_editor_response(
                campaign_slug, campaign, record
            )

        edit_context, *_ = dependencies.build_character_advanced_editor_parts(
            campaign_slug,
            campaign,
            record,
        )
        return dependencies.serialize_character_advanced_editor_response(
            campaign_slug,
            campaign,
            record,
            edit_context=edit_context,
        )

    def character_advanced_editor_update(campaign_slug: str, character_slug: str):
        campaign, record, access_error = dependencies.load_character_advanced_editor_target(
            campaign_slug, character_slug
        )
        if access_error is not None:
            return access_error
        if not dependencies.character_advanced_editor_is_supported(campaign, record):
            return dependencies.json_error(
                "Advanced Editor is currently available only for DND-5E native character tools.",
                400,
                code="unsupported_campaign_system",
            )

        user = dependencies.get_current_user()
        if user is None:
            return dependencies.json_error(
                "Authentication required.", 401, code="auth_required"
            )

        structured = False

        def present(permitted, *, saved=False):
            def redacted():
                if saved:
                    return jsonify(ok=True, message=EDITOR_SAVED)
                return dependencies.json_error(EDITOR_ACCESS_CHANGED, 409, code="state_conflict")

            return present_structured_edit_response(
                campaign_slug, character_slug, user.id, permitted=permitted, redacted=redacted,
            )

        try:
            payload = dependencies.load_json_object()
            nested = payload.get("values")
            if isinstance(nested, dict) and reference_notes.ACTION in nested:
                raise ValueError("Use one flat reference-notes request, separately from ordinary editor values.")
            if reference_notes.ACTION in payload:
                _context, pages, *_ = dependencies.build_character_advanced_editor_parts(
                    campaign_slug, campaign, record)
                edit = reference_notes.prepare(record, payload,
                    systems_service=current_app.extensions["systems_service"], campaign_page_records=pages)
                if payload[reference_notes.ACTION] == reference_notes.PREVIEW:
                    return jsonify({"ok": True, "reference_notes_preview": edit.preview,
                                    "message": "Review the reference-note changes before saving."})
                reference_notes.publish(record, edit, dependencies.character_publication_coordinator)
                refreshed = dependencies.load_character_record(campaign_slug, character_slug)
                return dependencies.serialize_character_advanced_editor_response(campaign_slug, campaign, refreshed,
                    message="No reference-note changes needed." if edit.preview["no_changes"] else "Reference notes updated.")
            if isinstance(nested, dict) and external_proficiencies.ACTION in nested:
                raise ValueError("Use one flat acquisition request, separately from ordinary editor values.")
            if external_proficiencies.ACTION in payload:
                _context, pages, _optional, _spells, items, _linked = dependencies.build_character_advanced_editor_parts(
                    campaign_slug, campaign, record)
                edit = external_proficiencies.prepare(record, payload,
                    systems_service=current_app.extensions["systems_service"], item_catalog=items,
                    campaign_page_records=pages)
                if payload[external_proficiencies.ACTION] == external_proficiencies.PREVIEW:
                    return jsonify({"ok": True, "external_proficiency_preview": edit.preview,
                                    "message": "Review this acquired proficiency before saving."})
                external_proficiencies.publish(record, edit, dependencies.character_publication_coordinator)
                refreshed = dependencies.load_character_record(campaign_slug, character_slug)
                return dependencies.serialize_character_advanced_editor_response(campaign_slug, campaign, refreshed,
                    message="Acquired proficiency recorded; play state and prior choices preserved.")
            expected_revision = read_character_json_revision(payload.get("expected_revision"))
            if expected_revision != record.state_record.revision:
                raise CharacterStateConflictError("Character state changed before the edit.")
            form_values = dependencies.normalize_character_editor_values(payload)
            if set(form_values).issubset(PERSONAL_TEXT_FIELDS):
                current_app.extensions["character_state_service"].update_personal_details(
                    record, expected_revision=expected_revision, updated_by_user_id=user.id,
                    **personal_edit_values(nested),
                )
            else:
                structured = True
                (
                    edit_context,
                    campaign_page_records,
                    optionalfeature_catalog,
                    spell_catalog,
                    item_catalog,
                    linked_feature_authoring,
                ) = dependencies.build_character_advanced_editor_parts(
                    campaign_slug,
                    campaign,
                    record,
                )
                require_replacement_editor_values(edit_context, form_values)
                save_structured_character_edit(
                    campaign_slug, record, form_values,
                    publisher=dependencies.character_publication_coordinator,
                    expected_revision=expected_revision, actor_id=user.id,
                    notes_intent=lambda: personal_edit_values(nested),
                    campaign_page_records=campaign_page_records,
                    optionalfeature_catalog=optionalfeature_catalog,
                    spell_catalog=spell_catalog,
                    item_catalog=item_catalog,
                    linked_feature_authoring=linked_feature_authoring,
                    systems_service=current_app.extensions["systems_service"],
                    finalize_definition=lambda candidate: dependencies.finalize_character_definition_for_write(
                        campaign_slug, candidate,
                    ),
                )
        except PermissionError as exc:
            error_message = str(exc)

            def forbidden_edit():
                return dependencies.json_error(error_message, 403, code="forbidden")

            return present(forbidden_edit) if structured else forbidden_edit()
        except CharacterPublicationConflict:
            return dependencies.json_error(
                "The Character update needs reconciliation. Its saved outcome is uncertain. Inspect the current Character before submitting again.",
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
            CharacterEditValidationError,
            CharacterStateValidationError,
            TypeError,
            ValueError,
        ) as exc:
            def invalid_edit():
                return dependencies.json_error(error_message, 400, code="validation_error")

            error_message = str(exc)
            return present(invalid_edit) if structured else invalid_edit()

        def readback():
            refreshed_record = dependencies.load_character_record(
                campaign_slug, character_slug
            )
            edit_context, *_ = dependencies.build_character_advanced_editor_parts(
                campaign_slug,
                campaign,
                refreshed_record,
            )
            return dependencies.serialize_character_advanced_editor_response(
                campaign_slug,
                campaign,
                refreshed_record,
                edit_context=edit_context,
                message="Character details updated.",
            )

        return present(readback, saved=True) if structured else readback()

    character_advanced_editor_read_view = (
        dependencies.api_campaign_scope_access_required("characters", own_character=True)(
            dependencies.api_login_required(character_advanced_editor_read)
        )
    )
    character_advanced_editor_update_view = (
        dependencies.api_campaign_scope_access_required("characters", own_character=True)(
            dependencies.api_login_required(character_advanced_editor_update)
        )
    )
    api.add_url_rule(
        "/campaigns/<campaign_slug>/characters/<character_slug>/advanced-editor",
        endpoint="character_advanced_editor_read",
        view_func=character_advanced_editor_read_view,
        methods=("GET",),
    )
    api.add_url_rule(
        "/campaigns/<campaign_slug>/characters/<character_slug>/advanced-editor",
        endpoint="character_advanced_editor_update",
        view_func=character_advanced_editor_update_view,
        methods=("PUT",),
    )
