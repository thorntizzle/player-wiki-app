from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from flask import abort, flash, redirect, request, url_for

from .auth import campaign_scope_access_required
from .character_builder import CharacterBuildError
from .character_progression_repair import (
    ProgressionRepairAuthorityChanged,
    REPAIR_ACCESS_CHANGED,
    REPAIR_SAVED,
    present_progression_repair_response,
    prepare_progression_repair_context,
    prepare_progression_repair_display,
    save_progression_repair,
)
from .character_service import CharacterStateValidationError
from .character_review_presenter import present_level_up_sources
from .character_store import CharacterStateConflictError
from .character_reconciliation import CharacterPublicationConflict


@dataclass(frozen=True)
class CharacterProgressionRepairRouteDependencies:
    load_character_context: Callable[..., tuple[object, object]]
    campaign_supports_native_character_advancement: Callable[..., bool]
    redirect_unsupported_native_character_tools: Callable[..., object]
    list_builder_campaign_page_records: Callable[..., list[object]]
    get_systems_service: Callable[..., object]
    render_character_progression_repair_page: Callable[..., object]
    render_protected_character_conflict: Callable[..., object | None]
    parse_expected_revision: Callable[..., int]
    finalize_character_definition_for_write: Callable[..., object]
    can_manage_campaign_session: Callable[..., bool]
    character_advancement_unsupported_message: Callable[..., str]
    native_level_up_readiness: Callable[..., dict[str, object]]
    build_imported_progression_repair_context: Callable[..., dict[str, object]]
    get_current_user: Callable[..., object]
    character_publication_coordinator: object


def register_character_progression_repair_route(
    app: Any,
    *,
    dependencies: CharacterProgressionRepairRouteDependencies,
) -> None:
    def character_progression_repair_view(
        campaign_slug: str, character_slug: str
    ):
        if not dependencies.can_manage_campaign_session(campaign_slug):
            abort(403)

        campaign, record = dependencies.load_character_context(
            campaign_slug, character_slug
        )
        if not dependencies.campaign_supports_native_character_advancement(campaign):
            return dependencies.redirect_unsupported_native_character_tools(
                campaign_slug,
                character_slug=character_slug,
                message=dependencies.character_advancement_unsupported_message(
                    campaign.system
                ),
            )
        campaign_page_records = dependencies.list_builder_campaign_page_records(
            campaign_slug, campaign
        )
        systems_service = dependencies.get_systems_service()
        if request.method == "POST":
            readiness = dependencies.native_level_up_readiness(
                systems_service, campaign_slug, record.definition,
                campaign_page_records=campaign_page_records,
            )
        else:
            readiness, repair_context = prepare_progression_repair_display(
                campaign_slug, record, systems_service=systems_service, form_values=None,
                campaign_page_records=campaign_page_records,
                read_readiness=dependencies.native_level_up_readiness,
                build_context=dependencies.build_imported_progression_repair_context,
            )
        readiness_status = str(readiness.get("status") or "").strip()
        if readiness_status == "ready":
            flash("This character is ready for level-up.", "success")
            return redirect(
                url_for(
                    "character_level_up_view",
                    campaign_slug=campaign_slug,
                    character_slug=character_slug,
                )
            )
        if readiness_status != "repairable":
            flash(
                str(
                    readiness.get("message")
                    or "This character cannot use the current native progression flow."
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

        def render_setup(context, *, status_code=200):
            return dependencies.render_character_progression_repair_page(
                campaign_slug, character_slug,
                {**context, "source_fields": present_level_up_sources(record.definition.profile, context)},
                status_code=status_code,
            )

        if request.method != "POST":
            return render_setup(repair_context)

        form_values = dict(request.form)
        repair_context = prepare_progression_repair_context(
            campaign_slug, record, systems_service=systems_service,
            form_values=form_values, campaign_page_records=campaign_page_records,
            build_context=dependencies.build_imported_progression_repair_context,
        )

        user = dependencies.get_current_user()
        if user is None:
            abort(403)

        def present(permitted, *, saved=False):
            def redacted():
                if saved:
                    return REPAIR_SAVED, 200
                abort(409, description=REPAIR_ACCESS_CHANGED)

            return present_progression_repair_response(
                campaign_slug, user.id, dependencies.character_publication_coordinator,
                permitted=permitted, redacted=redacted,
            )

        def show_repair_error(message, status_code):
            def render():
                flash(message, "error")
                return render_setup(repair_context, status_code=status_code)

            return present(render)

        try:
            expected_revision = dependencies.parse_expected_revision()
            definition, post_repair_readiness = save_progression_repair(
                campaign_slug, campaign, record, repair_context, form_values,
                expected_revision=expected_revision, actor_id=user.id,
                finalize_definition=lambda candidate: dependencies.finalize_character_definition_for_write(
                    campaign_slug, candidate, campaign=campaign,
                ),
                publisher=dependencies.character_publication_coordinator,
                candidate_readiness=lambda candidate: dependencies.native_level_up_readiness(
                    dependencies.get_systems_service(), campaign_slug, candidate,
                    campaign_page_records=campaign_page_records,
                ),
            )
        except ProgressionRepairAuthorityChanged:
            abort(409, description=REPAIR_ACCESS_CHANGED)
        except CharacterPublicationConflict:
            return present(lambda: dependencies.render_protected_character_conflict(
                campaign_slug, character_slug,
                protected_conflict=True,
                mutation_outcome="publication-conflict",
                recovery_message=(
                    "The progression repair needs reconciliation. Its saved outcome is uncertain. "
                    "Inspect the current Character before submitting again."
                ),
            ))
        except CharacterStateConflictError:
            return show_repair_error("This sheet changed in another session. Refresh the page and try again.", 409)
        except (CharacterBuildError, CharacterStateValidationError, ValueError) as exc:
            return show_repair_error(str(exc).replace("saving progression repair", "saving level-up setup"), 400)

        def saved_response():
            if post_repair_readiness.get("status") == "ready":
                flash(f"{definition.name} is ready for level-up.", "success")
                return redirect(
                    url_for(
                        "character_level_up_view",
                        campaign_slug=campaign_slug,
                        character_slug=character_slug,
                    )
                )
            if post_repair_readiness.get("status") == "repairable":
                flash(
                    "Level-up setup saved. Review the remaining choices before leveling up.",
                    "error",
                )
                return redirect(
                    url_for(
                        "character_progression_repair_view",
                        campaign_slug=campaign_slug,
                        character_slug=character_slug,
                    )
                )
            flash(
                str(
                    post_repair_readiness.get("message")
                    or "This character cannot use the current native progression flow."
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

        return present(saved_response, saved=True)

    app.add_url_rule(
        "/campaigns/<campaign_slug>/characters/<character_slug>/progression-repair",
        endpoint="character_progression_repair_view",
        view_func=campaign_scope_access_required("characters")(
            character_progression_repair_view
        ),
        methods=("GET", "POST"),
    )
