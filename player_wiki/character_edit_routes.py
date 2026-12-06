from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from flask import abort, current_app, flash, make_response, redirect, request, url_for

from .auth import campaign_scope_access_required
from .character_editor import (
    CharacterEditValidationError,
    load_native_edit_catalogs,
    native_character_edit_comparison,
    native_character_edit_recovery_fields,
)
from .character_service import CharacterStateValidationError
from .character_store import CharacterStateConflictError, CharacterStateUnavailableError
from .character_structured_edit import (
    EDITOR_ACCESS_CHANGED,
    EDITOR_SAVED,
    prepare_native_edit_context,
    present_structured_edit_response,
    save_structured_character_edit,
)
from .character_reconciliation import CharacterPublicationConflict
from .committed_publication import active
from . import character_external_proficiencies as external_proficiencies
from .character_recorded_advancement import manager_allowed


@dataclass(frozen=True)
class CharacterEditRouteDependencies:
    load_character_context: Callable[..., tuple[object, object]]
    campaign_supports_native_character_tools: Callable[..., bool]
    redirect_unsupported_native_character_tools: Callable[..., object]
    get_systems_service: Callable[..., object]
    list_builder_campaign_page_records: Callable[..., list[object]]
    get_campaign_page_store: Callable[..., object]
    build_character_item_catalog: Callable[..., dict[str, object]]
    render_character_edit_page: Callable[..., object]
    finalize_character_definition_for_write: Callable[..., object]
    has_session_mode_access: Callable[..., bool]
    native_level_up_readiness: Callable[..., dict[str, object]]
    build_linked_feature_authoring_support: Callable[..., dict[str, object]]
    _build_spell_catalog: Callable[..., dict[str, object]]
    _list_campaign_enabled_entries: Callable[..., list[object]]
    build_native_character_edit_context: Callable[..., dict[str, object]]
    get_current_user: Callable[..., object]
    character_publication_coordinator: object
    render_protected_character_conflict: Callable[..., object | None]


def register_character_edit_route(
    app: Any,
    *,
    dependencies: CharacterEditRouteDependencies,
) -> None:
    def character_edit_view(campaign_slug: str, character_slug: str):
        if not dependencies.has_session_mode_access(campaign_slug, character_slug):
            abort(403)

        campaign, record = dependencies.load_character_context(
            campaign_slug, character_slug
        )
        if not dependencies.campaign_supports_native_character_tools(campaign):
            return dependencies.redirect_unsupported_native_character_tools(
                campaign_slug,
                character_slug=character_slug,
            )
        def editor_inputs(campaign, record):
            readiness = dependencies.native_level_up_readiness(
                dependencies.get_systems_service(), campaign_slug, record.definition,
                campaign_page_records=dependencies.list_builder_campaign_page_records(campaign_slug, campaign),
            )
            pages, features, spells, items = load_native_edit_catalogs(
                campaign_slug, campaign, page_store=dependencies.get_campaign_page_store(),
                get_systems_service=lambda: current_app.extensions["systems_service"],
                list_enabled_entries=dependencies._list_campaign_enabled_entries,
                build_spell_catalog=dependencies._build_spell_catalog,
                build_item_catalog=dependencies.build_character_item_catalog,
            )
            return {
                "campaign_page_records": pages,
                "optionalfeature_catalog": features,
                "spell_catalog": spells,
                "item_catalog": items,
                "linked_feature_authoring": dependencies.build_linked_feature_authoring_support(
                    record.definition, readiness=readiness,
                ),
                "systems_service": dependencies.get_systems_service(),
            }

        def editor_context(record, inputs, form_values=None):
            context = prepare_native_edit_context(
                record, build_context=dependencies.build_native_character_edit_context,
                form_values=form_values, **inputs,
            )
            context["external_proficiency_allowed"] = (active()
                and record.definition.source.get("source_type") == "native_character_builder"
                and manager_allowed(campaign_slug))
            context["definition_generation"] = record.committed_revision
            return context

        inputs = editor_inputs(campaign, record)
        campaign_page_records = inputs["campaign_page_records"]
        form_values = dict(request.form)
        edit_context = editor_context(record, inputs, form_values if request.method == "POST" else None)
        if external_proficiencies.ACTION in request.form:
            edit_context["external_proficiency_values"] = dict(request.form)

        def protected_recovery(*, status_code: int, message: str, force: bool = False, publication_conflict: bool = False):
            draft_names, incomplete = ((), False)
            if external_proficiencies.ACTION not in request.form:
                draft_names, incomplete = native_character_edit_recovery_fields(edit_context, form_values)
            return dependencies.render_protected_character_conflict(
                campaign_slug, character_slug,
                protected_conflict=force,
                recovery_draft_names=draft_names,
                recovery_draft_incomplete=incomplete,
                refresh_href=url_for("character_edit_view", campaign_slug=campaign_slug, character_slug=character_slug),
                recovery_message=message,
                status_code=status_code,
                mutation_outcome="publication-conflict" if publication_conflict else "character-revision-conflict",
            )

        if request.method != "POST":
            return dependencies.render_character_edit_page(
                campaign_slug,
                character_slug,
                edit_context,
                campaign_page_records=campaign_page_records,
            )

        if external_proficiencies.ACTION in request.form:
            try:
                edit = external_proficiencies.prepare(record, request.form,
                    systems_service=inputs["systems_service"], item_catalog=inputs["item_catalog"],
                    campaign_page_records=campaign_page_records)
                if request.form[external_proficiencies.ACTION] == external_proficiencies.PREVIEW:
                    edit_context["external_proficiency_preview"] = edit.preview
                    return dependencies.render_character_edit_page(campaign_slug, character_slug, edit_context,
                        campaign_page_records=campaign_page_records)
                external_proficiencies.publish(record, edit, dependencies.character_publication_coordinator)
                flash("Acquired proficiency recorded; play state and prior choices preserved.", "success")
                return redirect(url_for("character_edit_view", campaign_slug=campaign_slug, character_slug=character_slug))
            except PermissionError:
                abort(403)
            except CharacterPublicationConflict:
                return protected_recovery(status_code=409, force=True, publication_conflict=True,
                    message="The acquisition outcome is uncertain. Inspect the current Character before trying again.")
            except CharacterStateConflictError as exc:
                flash(str(exc), "error")
                return dependencies.render_character_edit_page(campaign_slug, character_slug, edit_context,
                    campaign_page_records=campaign_page_records, status_code=409)
            except (ValueError, TypeError) as exc:
                flash(str(exc), "error")
                return dependencies.render_character_edit_page(campaign_slug, character_slug, edit_context,
                    campaign_page_records=campaign_page_records, status_code=400)

        user = dependencies.get_current_user()
        if user is None:
            abort(403)

        def present(permitted, *, saved=False):
            def redacted():
                if saved:
                    return EDITOR_SAVED, 200
                abort(409, description=EDITOR_ACCESS_CHANGED)

            return present_structured_edit_response(
                campaign_slug, character_slug, user.id, permitted=permitted, redacted=redacted,
            )

        try:
            if active() and request.form.getlist("expected_generation") != [str(record.committed_revision)]:
                raise CharacterStateConflictError("Character definition changed before the edit.")
            if request.form.getlist("expected_revision") != [str(record.state_record.revision)]:
                raise CharacterStateConflictError("Character state changed before the edit.")
            save_structured_character_edit(
                campaign_slug, record, form_values,
                publisher=dependencies.character_publication_coordinator,
                expected_revision=record.state_record.revision, actor_id=user.id,
                notes_intent=lambda: {
                    "physical_description_markdown": str(form_values.get("physical_description_markdown") or ""),
                    "background_markdown": str(form_values.get("background_markdown") or ""),
                },
                finalize_definition=lambda candidate: dependencies.finalize_character_definition_for_write(
                    campaign_slug, candidate, campaign=campaign,
                ),
                **inputs,
            )
        except CharacterPublicationConflict:
            return present(lambda: protected_recovery(
                status_code=409,
                message="The Character update needs reconciliation. Its saved outcome is uncertain. Keep a copy of your draft and inspect the current Character before submitting again.",
                force=True,
                publication_conflict=True,
            ))
        except CharacterStateConflictError as exc:
            def recover():
                protected_response = protected_recovery(
                    status_code=409,
                    message="This Character is temporarily unavailable. Keep a copy of your draft, then refresh the editor and review the current sheet before trying again.",
                    force=isinstance(exc, CharacterStateUnavailableError),
                )
                if protected_response is not None:
                    return protected_response
                current_campaign, current_record = dependencies.load_character_context(campaign_slug, character_slug)
                current_inputs = editor_inputs(current_campaign, current_record)
                current_context = editor_context(current_record, current_inputs)
                comparisons, incomplete = native_character_edit_comparison(current_context, edit_context, form_values)
                current_context["conflict_comparisons"] = comparisons
                current_context["conflict_draft_incomplete"] = incomplete or any(
                    len(request.form.getlist(name)) > 1 for name in form_values
                )
                response = make_response(dependencies.render_character_edit_page(
                    campaign_slug,
                    character_slug,
                    current_context,
                    campaign_page_records=current_inputs["campaign_page_records"],
                    status_code=409,
                ))
                response.headers["Cache-Control"] = "private, no-store"
                return response

            return present(recover)
        except (
            CharacterEditValidationError,
            CharacterStateValidationError,
            ValueError,
        ) as exc:
            def recover():
                protected_response = protected_recovery(
                    status_code=400,
                    message=f"Review this input: {exc}. This Character is temporarily unavailable. Keep a copy of your draft, then refresh the editor before trying again.",
                )
                if protected_response is not None:
                    return protected_response
                flash(str(exc), "error")
                return dependencies.render_character_edit_page(
                    campaign_slug,
                    character_slug,
                    edit_context,
                    campaign_page_records=campaign_page_records,
                    status_code=400,
                )

            return present(recover)

        def saved_response():
            flash(EDITOR_SAVED, "success")
            return redirect(
                url_for(
                    "character_edit_view",
                    campaign_slug=campaign_slug,
                    character_slug=character_slug,
                )
            )

        return present(saved_response, saved=True)

    app.add_url_rule(
        "/campaigns/<campaign_slug>/characters/<character_slug>/edit",
        endpoint="character_edit_view",
        view_func=campaign_scope_access_required("characters", own_character=True)(
            character_edit_view
        ),
        methods=("GET", "POST"),
    )
