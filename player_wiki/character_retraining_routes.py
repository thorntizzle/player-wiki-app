from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from flask import abort, current_app, flash, redirect, request, url_for

from .auth import campaign_scope_access_required
from .character_editor import CharacterEditValidationError, load_native_edit_catalogs
from .character_retraining import RetrainingSaveOperations, save_native_retraining
from .character_service import CharacterStateValidationError
from .character_store import CharacterStateConflictError, CharacterStateUnavailableError
from .character_reconciliation import CharacterPublicationConflict


@dataclass(frozen=True)
class CharacterRetrainingRouteDependencies:
    load_character_context: Callable[..., tuple[object, object]]
    campaign_supports_native_character_tools: Callable[..., bool]
    redirect_unsupported_native_character_tools: Callable[..., object]
    get_systems_service: Callable[..., object]
    list_builder_campaign_page_records: Callable[..., list[object]]
    get_campaign_page_store: Callable[..., object]
    build_character_item_catalog: Callable[..., dict[str, object]]
    render_character_retraining_page: Callable[..., object]
    parse_expected_revision: Callable[..., int]
    finalize_character_definition_for_write: Callable[..., object]
    has_session_mode_access: Callable[..., bool]
    character_advancement_unsupported_message: Callable[..., str]
    native_level_up_readiness: Callable[..., dict[str, object]]
    build_linked_feature_authoring_support: Callable[..., dict[str, object]]
    _build_spell_catalog: Callable[..., dict[str, object]]
    _list_campaign_enabled_entries: Callable[..., list[object]]
    build_native_character_retraining_context: Callable[..., dict[str, object]]
    get_current_user: Callable[..., object]
    apply_native_character_retraining: Callable[
        ..., tuple[object, object, dict[str, int]]
    ]
    merge_state_with_definition: Callable[..., dict[str, object]]
    character_publication_coordinator: object
    render_protected_character_conflict: Callable[..., object | None]


def register_character_retraining_route(
    app: Any,
    *,
    dependencies: CharacterRetrainingRouteDependencies,
) -> None:
    def character_retraining_view(campaign_slug: str, character_slug: str):
        if not dependencies.has_session_mode_access(campaign_slug, character_slug):
            abort(403)

        campaign, record = dependencies.load_character_context(
            campaign_slug, character_slug
        )
        if not dependencies.campaign_supports_native_character_tools(campaign):
            return dependencies.redirect_unsupported_native_character_tools(
                campaign_slug,
                character_slug=character_slug,
                message=dependencies.character_advancement_unsupported_message(
                    campaign.system
                ),
            )
        level_up_readiness = dependencies.native_level_up_readiness(
            dependencies.get_systems_service(),
            campaign_slug,
            record.definition,
            campaign_page_records=dependencies.list_builder_campaign_page_records(
                campaign_slug, campaign
            ),
        )
        linked_feature_authoring = (
            dependencies.build_linked_feature_authoring_support(
                record.definition,
                readiness=level_up_readiness,
            )
        )
        if not bool(linked_feature_authoring.get("supported")):
            flash(
                str(
                    linked_feature_authoring.get("message")
                    or "This character cannot use retraining yet."
                ),
                "error",
            )
            return redirect(
                url_for(
                    "character_read_view",
                    campaign_slug=campaign_slug,
                    character_slug=character_slug,
                )
            )
        campaign_page_records, optionalfeature_catalog, spell_catalog, item_catalog = load_native_edit_catalogs(
            campaign_slug, campaign, page_store=dependencies.get_campaign_page_store(),
            get_systems_service=lambda: current_app.extensions["systems_service"],
            list_enabled_entries=dependencies._list_campaign_enabled_entries,
            build_spell_catalog=dependencies._build_spell_catalog,
            build_item_catalog=dependencies.build_character_item_catalog,
        )
        form_values = dict(
            request.form if request.method == "POST" else request.args
        )
        retraining_context = (
            dependencies.build_native_character_retraining_context(
                record.definition,
                campaign_page_records=campaign_page_records,
                form_values=form_values if request.method == "POST" else None,
                optionalfeature_catalog=optionalfeature_catalog,
                spell_catalog=spell_catalog,
                item_catalog=item_catalog,
            )
        )
        retraining_context["state_revision"] = record.state_record.revision
        draft_names = tuple(
            field["name"]
            for row in retraining_context.get("feature_rows", ())
            for field in row.get("choice_fields", ())
        )

        def protected_recovery(*, status_code: int, message: str, force: bool = False, publication_conflict: bool = False):
            return dependencies.render_protected_character_conflict(
                campaign_slug, character_slug,
                protected_conflict=force,
                recovery_draft_names=draft_names,
                refresh_href=url_for("character_retraining_view", campaign_slug=campaign_slug, character_slug=character_slug),
                recovery_message=message,
                status_code=status_code,
                mutation_outcome="publication-conflict" if publication_conflict else "character-revision-conflict",
            )
        if not list(retraining_context.get("feature_rows") or []):
            flash(
                "This character does not currently have any supported structured retraining options.",
                "error",
            )
            return redirect(
                url_for(
                    "character_read_view",
                    campaign_slug=campaign_slug,
                    character_slug=character_slug,
                )
            )

        if request.method != "POST":
            return dependencies.render_character_retraining_page(
                campaign_slug,
                character_slug,
                retraining_context,
                campaign_page_records=campaign_page_records,
            )

        user = dependencies.get_current_user()
        if user is None:
            abort(403)

        try:
            expected_revision = dependencies.parse_expected_revision()
            def load_saved_context():
                return dependencies.build_native_character_retraining_context(
                    record.definition, campaign_page_records=campaign_page_records,
                    optionalfeature_catalog=optionalfeature_catalog, spell_catalog=spell_catalog,
                    item_catalog=item_catalog,
                )

            save_native_retraining(
                campaign_slug, character_slug, record, form_values, retraining_context,
                campaign_page_records, optionalfeature_catalog, spell_catalog, item_catalog,
                expected_revision=expected_revision, actor_id=user.id,
                load_saved_context=load_saved_context,
                operations=RetrainingSaveOperations(
                    apply_retraining=dependencies.apply_native_character_retraining,
                    finalize_definition=lambda definition: dependencies.finalize_character_definition_for_write(
                        campaign_slug, definition, campaign=campaign,
                    ),
                    merge_state=dependencies.merge_state_with_definition,
                    get_systems_service=lambda: current_app.extensions["systems_service"],
                    publisher=dependencies.character_publication_coordinator,
                ),
            )
        except CharacterPublicationConflict:
            return protected_recovery(
                status_code=409,
                message="The retraining update needs reconciliation. Its saved outcome is uncertain. Keep a copy of your choices and inspect the current Character before submitting again.",
                force=True,
                publication_conflict=True,
            )
        except CharacterStateConflictError as exc:
            protected_response = protected_recovery(
                status_code=409,
                message="This Character is temporarily unavailable. Keep a copy of your choices, then refresh retraining and review the current sheet before trying again.",
                force=isinstance(exc, CharacterStateUnavailableError),
            )
            if protected_response is not None:
                return protected_response
            flash(
                "This sheet changed in another session. Refresh the page and try again.",
                "error",
            )
            return dependencies.render_character_retraining_page(
                campaign_slug,
                character_slug,
                retraining_context,
                campaign_page_records=campaign_page_records,
                status_code=409,
            )
        except (
            CharacterEditValidationError,
            CharacterStateValidationError,
            ValueError,
        ) as exc:
            protected_response = protected_recovery(
                status_code=400,
                message=f"Review this input: {exc}. This Character is temporarily unavailable. Keep a copy of your choices, then refresh retraining before trying again.",
            )
            if protected_response is not None:
                return protected_response
            flash(str(exc), "error")
            return dependencies.render_character_retraining_page(
                campaign_slug,
                character_slug,
                retraining_context,
                campaign_page_records=campaign_page_records,
                status_code=400,
            )

        flash("Retraining saved.", "success")
        return redirect(
            url_for(
                "character_read_view",
                campaign_slug=campaign_slug,
                character_slug=character_slug,
                page="features",
            )
        )

    app.add_url_rule(
        "/campaigns/<campaign_slug>/characters/<character_slug>/retraining",
        endpoint="character_retraining_view",
        view_func=campaign_scope_access_required("characters", own_character=True)(
            character_retraining_view
        ),
        methods=("GET", "POST"),
    )
