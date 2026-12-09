from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any, Callable

from flask import Blueprint, abort, current_app, flash, make_response, redirect, render_template, request, url_for

from .auth import (
    can_edit_shared_systems_entries,
    can_manage_campaign_systems,
    campaign_scope_access_required,
    campaign_systems_entry_access_required,
    campaign_systems_source_access_required,
    get_auth_store,
    get_current_user,
    load_campaign_management_state,
    login_required,
)
from .campaign_visibility import VISIBILITY_LABELS, VISIBILITY_PRIVATE, normalize_visibility_choice
from .committed_publication import read_snapshot
from .repository import normalize_lookup
from .campaign_page_refresh import CampaignRefreshTransactionError
from .input_limits import IngressLimitError, spool_bounded_stream
from .systems_importer import Dnd5eImportBatchError, Dnd5eSystemsImporter, SUPPORTED_ENTRY_TYPES
from .systems_import_upload import (
    Dnd5eUploadSelection, normalize_import_values, run_dnd5e_upload, write_dnd5e_upload_audit,
)
from .systems_store import SystemsReplacementOwnershipError
from .systems_ingest import (
    SystemsIngestError,
    configured_systems_archive_limits,
    extracted_systems_archive,
)
from .system_policy import supports_dnd5e_systems_import
from .systems_access import parse_source_category_page
from .committed_publication import SYSTEMS_DOCUMENT_ENDPOINTS
from .systems_labels import SYSTEMS_ENTRY_TYPE_LABELS, systems_entry_type_choice_labels
from .mechanics_impact import (
    MechanicsImpactCursorError,
    MechanicsImpactQueuePayloadTooLarge,
    MechanicsImpactDenied,
    MechanicsImpactStale,
)
from .mechanics_impact_presenter import (
    MECHANICS_IMPACT_BROWSER_ERROR_MAX_BYTES,
    MECHANICS_IMPACT_BROWSER_SUCCESS_MAX_BYTES,
    MechanicsImpactPresenter,
    error_presentation,
    parse_mechanics_impact_detail_query,
    parse_mechanics_impact_queue_query,
)
from .systems_custom_entry_writes import SystemsCustomEntryConflict, SystemsCustomEntryDenied
from .systems_service import SystemsPolicyValidationError
from .systems_mutations import (
    SystemsSourcePolicyDenied, SystemsSourcePolicyUpdate, parse_source_policy_updates,
    save_campaign_sources, save_campaign_override,
    SharedEditorConflict, SharedEditorDenied, SharedEditorReviewRequired,
    load_shared_core_editor, save_browser_shared_core_entry, save_shared_core_permission,
)


systems = Blueprint("systems", __name__)


@dataclass(frozen=True)
class SystemsRouteDependencies:
    build_index_context: Callable[..., dict[str, object]]
    build_source_context: Callable[..., dict[str, object]]
    build_source_category_context: Callable[..., dict[str, object]]
    build_entry_context: Callable[..., dict[str, object]]
    load_campaign: Callable[[str], Any]
    get_service: Callable[[], Any]
    build_control_context: Callable[[str], dict[str, object]]
    build_dm_content_context: Callable[..., dict[str, object]]
    redirect_to_dm_content: Callable[..., Any]
    custom_entry_dom_id: Callable[[Any], str]


@dataclass(frozen=True)
class SystemsSourcePolicyFormInput:
    return_to_dm_content_systems: bool
    acknowledge_proprietary: bool
    updates: tuple[SystemsSourcePolicyUpdate, ...]
    expected_library_slug: str | None


@dataclass(frozen=True)
class SystemsEntryOverrideFormInput:
    return_to_dm_content_systems: bool
    entry_key: str
    visibility_override: str | None
    is_enabled_override: bool | None


@dataclass(frozen=True)
class SystemsCustomEntryFormInput:
    had_form_fields: bool
    return_to_dm_content_systems: bool
    title: str
    slug_leaf: str
    entry_type: str
    visibility: str
    provenance: str
    search_metadata: str
    body_markdown: str
    spell_profile_json: str
    spell_higher_level_markdown: str | None

    def as_form_data(self) -> dict[str, str]:
        if not self.had_form_fields:
            return {}
        return {
            "return_to": (
                "dm-content-systems" if self.return_to_dm_content_systems else ""
            ),
            "custom_entry_title": self.title,
            "custom_entry_slug": self.slug_leaf,
            "custom_entry_type": self.entry_type,
            "custom_entry_visibility": self.visibility,
            "custom_entry_provenance": self.provenance,
            "custom_entry_search_metadata": self.search_metadata,
            "custom_entry_body_markdown": self.body_markdown,
            "custom_entry_spell_profile": self.spell_profile_json,
            "custom_entry_spell_higher_level_markdown": self.spell_higher_level_markdown,
        }


def _dependencies() -> SystemsRouteDependencies:
    return current_app.extensions["systems_route_dependencies"]


def _format_shared_entry_json_field(value: Any) -> str:
    if not value:
        return "{}"
    return json.dumps(value, indent=2, sort_keys=True)


def _build_shared_entry_form(
    *,
    entry: Any = None,
    form_data: Any = None,
) -> dict[str, object]:
    data = form_data if form_data is not None else {}
    if data:
        return {
            "title": str(data.get("shared_entry_title") or ""),
            "source_page": str(data.get("shared_entry_source_page") or ""),
            "source_path": str(data.get("shared_entry_source_path") or ""),
            "search_text": str(data.get("shared_entry_search_text") or ""),
            "player_safe_default": data.get("shared_entry_player_safe_default") == "1",
            "dm_heavy": data.get("shared_entry_dm_heavy") == "1",
            "metadata_json": str(data.get("shared_entry_metadata_json") or "{}"),
            "body_json": str(data.get("shared_entry_body_json") or "{}"),
            "rendered_html": str(data.get("shared_entry_rendered_html") or ""),
        }
    if entry is not None:
        return {
            "title": entry.title,
            "source_page": entry.source_page,
            "source_path": entry.source_path,
            "search_text": entry.search_text,
            "player_safe_default": bool(entry.player_safe_default),
            "dm_heavy": bool(entry.dm_heavy),
            "metadata_json": _format_shared_entry_json_field(entry.metadata),
            "body_json": _format_shared_entry_json_field(entry.body),
            "rendered_html": entry.rendered_html,
        }
    return {
        "title": "",
        "source_page": "",
        "source_path": "",
        "search_text": "",
        "player_safe_default": False,
        "dm_heavy": False,
        "metadata_json": "{}",
        "body_json": "{}",
        "rendered_html": "",
    }


_SHARED_ENTRY_COMPARISON_LABELS = {
    "title": "Title",
    "source_page": "Source page",
    "source_path": "Source path",
    "player_safe_default": "Player-safe by default",
    "dm_heavy": "DM-heavy",
    "search_text": "Search text",
    "metadata_json": "Metadata JSON",
    "body_json": "Body JSON",
    "rendered_html": "Rendered HTML",
}


def _shared_entry_comparison(entry, form):
    if not any(f"shared_entry_{name}" in form for name in _SHARED_ENTRY_COMPARISON_LABELS):
        return []
    saved = _build_shared_entry_form(entry=entry)
    comparison = []
    for name, label in _SHARED_ENTRY_COMPARISON_LABELS.items():
        field = f"shared_entry_{name}"
        saved_value = saved[name]
        if isinstance(saved_value, bool):
            current = "Yes" if saved_value else "No"
            draft = "Yes" if form.get(field) == "1" else "No"
        elif field in form:
            current = str(saved_value or "")
            draft = form[field]
        else:
            continue
        if current.replace("\r\n", "\n") != draft.replace("\r\n", "\n"):
            comparison.append({"label": label, "saved": current, "draft": draft})
    return comparison


def _parse_shared_entry_json_field(
    raw_value: str,
    *,
    field_label: str,
) -> dict[str, object]:
    cleaned_value = str(raw_value or "").strip()
    if not cleaned_value:
        return {}
    try:
        parsed = json.loads(cleaned_value)
    except json.JSONDecodeError as exc:
        raise SystemsPolicyValidationError(
            f"{field_label} must be valid JSON."
        ) from exc
    if not isinstance(parsed, dict):
        raise SystemsPolicyValidationError(f"{field_label} must be a JSON object.")
    return parsed


@login_required
def campaign_systems_control_panel_update_shared_core_permission(
    campaign_slug: str,
):
    dependencies = _dependencies()
    dependencies.load_campaign(campaign_slug)
    user = get_current_user()
    if user is None or not user.is_admin:
        abort(403)

    return_to_dm_content_systems = request.form.get("return_to") == "dm-content-systems"
    allow_dm_edits = request.form.get("allow_dm_shared_core_entry_edits") == "1"
    try:
        policy = save_shared_core_permission(
            dependencies.get_service(), get_auth_store(), campaign_slug,
            allow_dm_shared_core_entry_edits=allow_dm_edits,
            actor_user_id=user.id,
        )
    except SystemsPolicyValidationError as exc:
        flash(str(exc), "error")
        if return_to_dm_content_systems:
            return render_template(
                "dm_content.html",
                **dependencies.build_dm_content_context(
                    campaign_slug,
                    dm_content_subpage="systems",
                ),
            ), 400
        return render_template(
            "campaign_systems_control_panel.html",
            **dependencies.build_control_context(campaign_slug),
        ), 400

    flash(
        (
            "Campaign DMs can now edit shared/core Systems entries."
            if policy.allow_dm_shared_core_entry_edits
            else "Campaign DMs can no longer edit shared/core Systems entries."
        ),
        "success",
    )
    if return_to_dm_content_systems:
        return dependencies.redirect_to_dm_content(
            campaign_slug,
            subpage="systems",
            anchor="systems-shared-core-permission",
        )
    return redirect(
        url_for(
            "campaign_systems_control_panel_view",
            campaign_slug=campaign_slug,
            _anchor="systems-shared-core-permission",
        )
    )


def _render_shared_entry_editor(
    campaign_slug: str,
    entry: Any,
    source_state: Any,
    *,
    preimage: str,
    review: str,
    warning: Any,
    form_data: Any = None,
    comparison: list[dict[str, str]] | None = None,
    status_code: int = 200,
):
    return render_template(
        "systems_shared_entry_edit.html",
        campaign=_dependencies().load_campaign(campaign_slug),
        entry=entry,
        source_state=source_state,
        entry_type_label=SYSTEMS_ENTRY_TYPE_LABELS.get(
            entry.entry_type,
            entry.entry_type.replace("_", " ").title(),
        ),
        shared_systems_entry_form=_build_shared_entry_form(entry=entry, form_data=form_data),
        shared_systems_entry_mechanics_warning=warning,
        shared_entry_preimage=preimage,
        shared_entry_mechanics_review=review,
        shared_entry_comparison=comparison,
        shared_entry_advanced_open=form_data is not None,
        active_nav="systems",
    ), status_code


def _shared_editor_conflict(campaign_slug: str, entry_slug: str, *, current_editor=None):
    if current_editor is None:
        return render_template(
            "systems_shared_entry_edit.html",
            campaign=_dependencies().load_campaign(campaign_slug),
            reopen_shared_entry_url=url_for(
                "campaign_systems_control_panel_edit_shared_entry",
                campaign_slug=campaign_slug,
                entry_slug=entry_slug,
            ),
            active_nav="systems",
        ), 409
    entry, source, preimage, warning, review = current_editor
    return _render_shared_entry_editor(
        campaign_slug, entry, source, preimage=preimage, review=review, warning=warning,
        comparison=_shared_entry_comparison(entry, request.form), status_code=409,
    )


@login_required
def campaign_systems_control_panel_edit_shared_entry(
    campaign_slug: str,
    entry_slug: str,
):
    dependencies = _dependencies()
    dependencies.load_campaign(campaign_slug)
    user = get_current_user()
    if user is None or not can_edit_shared_systems_entries(campaign_slug):
        abort(403)
    try:
        entry, source, preimage, warning, review = load_shared_core_editor(
            dependencies.get_service(), campaign_slug, entry_slug, actor_user_id=user.id,
        )
    except SharedEditorDenied:
        abort(403)
    except (SharedEditorConflict, SystemsPolicyValidationError):
        abort(404)
    return _render_shared_entry_editor(
        campaign_slug, entry, source, preimage=preimage, review=review, warning=warning,
    )


@login_required
def campaign_systems_control_panel_update_shared_entry(
    campaign_slug: str,
    entry_slug: str,
):
    dependencies = _dependencies()
    dependencies.load_campaign(campaign_slug)
    user = get_current_user()
    if user is None or not can_edit_shared_systems_entries(campaign_slug):
        abort(403)
    service = dependencies.get_service()
    preimage = request.form.get("shared_entry_preimage", "")
    review = request.form.get("shared_entry_mechanics_review", "")
    try:
        values = {
            "title": request.form.get("shared_entry_title", ""),
            "source_page": request.form.get("shared_entry_source_page", ""),
            "source_path": request.form.get("shared_entry_source_path", ""),
            "search_text": request.form.get("shared_entry_search_text", ""),
            "player_safe_default": request.form.get("shared_entry_player_safe_default") == "1",
            "dm_heavy": request.form.get("shared_entry_dm_heavy") == "1",
            "metadata": _parse_shared_entry_json_field(
                request.form.get("shared_entry_metadata_json", ""), field_label="Metadata JSON",
            ),
            "body": _parse_shared_entry_json_field(
                request.form.get("shared_entry_body_json", ""), field_label="Body JSON",
            ),
            "rendered_html": request.form.get("shared_entry_rendered_html", ""),
        }
        updated_entry = save_browser_shared_core_entry(
            service, get_auth_store(), campaign_slug, entry_slug, actor_user_id=user.id,
            preimage=preimage, review=review,
            acknowledged=request.form.get("shared_entry_mechanics_impact_acknowledged") == "1",
            values=values,
        )
    except SharedEditorDenied:
        abort(403)
    except (SharedEditorConflict, SharedEditorReviewRequired, SystemsPolicyValidationError) as exc:
        try:
            current_editor = load_shared_core_editor(
                service, campaign_slug, entry_slug, actor_user_id=user.id,
            )
        except SharedEditorDenied:
            abort(403)
        except (SharedEditorConflict, SystemsPolicyValidationError):
            return _shared_editor_conflict(campaign_slug, entry_slug)
        entry, source, current_preimage, warning, _ = current_editor
        if isinstance(exc, SharedEditorConflict) or current_preimage != preimage:
            return _shared_editor_conflict(campaign_slug, entry_slug, current_editor=current_editor)
        if isinstance(exc, SharedEditorReviewRequired):
            review, warning = exc.proof, exc.warning
        flash(str(exc), "error")
        return _render_shared_entry_editor(
            campaign_slug, entry, source, preimage=preimage, review=review, warning=warning,
            form_data=request.form, status_code=400,
        )

    flash(f"Saved shared/core Systems entry {updated_entry.title}.", "success")
    return redirect(
        url_for(
            "campaign_systems_entry_detail",
            campaign_slug=campaign_slug,
            entry_slug=updated_entry.slug,
            _anchor="systems-entry-management",
        )
    )


def _parse_source_policy_form() -> SystemsSourcePolicyFormInput:
    data = request.form
    acknowledge = data.getlist("acknowledge_proprietary")
    expected_library = data.getlist("source_policy_library")
    if acknowledge not in ([], ["yes"]) or len(expected_library) > 1:
        raise SystemsPolicyValidationError("Submit one valid source-policy declaration.")

    rows = {}
    for field in data:
        if not field.startswith("source_"):
            continue
        source_id, _, suffix = field.removeprefix("source_").rpartition("_")
        if suffix not in {"enabled", "visibility"}:
            continue
        values = data.getlist(field)
        if len(values) != 1 or suffix == "enabled" and values != ["1"]:
            raise SystemsPolicyValidationError("Submit each source policy field once with a valid value.")
        update = rows.setdefault(source_id, {"source_id": source_id, "is_enabled": False})
        if suffix == "visibility":
            update["default_visibility"] = values[0]
        else:
            update["is_enabled"] = True

    updates = parse_source_policy_updates(list(rows.values()), bool(acknowledge))
    library_slug = expected_library[0] if expected_library else None
    if updates and not library_slug:
        raise SystemsPolicyValidationError("Open the source controls again before saving.")

    return SystemsSourcePolicyFormInput(
        return_to_dm_content_systems=data.get("return_to") == "dm-content-systems",
        acknowledge_proprietary=bool(acknowledge),
        updates=updates,
        expected_library_slug=library_slug,
    )


def _parse_entry_override_form() -> SystemsEntryOverrideFormInput:
    raw_enabled_override = normalize_lookup(request.form.get("is_enabled_override", ""))
    enabled_override = None
    if raw_enabled_override == "enabled":
        enabled_override = True
    elif raw_enabled_override == "disabled":
        enabled_override = False
    return SystemsEntryOverrideFormInput(
        return_to_dm_content_systems=request.form.get("return_to") == "dm-content-systems",
        entry_key=request.form.get("entry_key", ""),
        visibility_override=request.form.get("visibility_override", "").strip() or None,
        is_enabled_override=enabled_override,
    )


def _parse_custom_entry_form() -> SystemsCustomEntryFormInput:
    return SystemsCustomEntryFormInput(
        had_form_fields=bool(request.form),
        return_to_dm_content_systems=request.form.get("return_to") == "dm-content-systems",
        title=request.form.get("custom_entry_title", ""),
        slug_leaf=request.form.get("custom_entry_slug", ""),
        entry_type=request.form.get("custom_entry_type", ""),
        visibility=request.form.get("custom_entry_visibility", ""),
        provenance=request.form.get("custom_entry_provenance", ""),
        search_metadata=request.form.get("custom_entry_search_metadata", ""),
        body_markdown=request.form.get("custom_entry_body_markdown", ""),
        spell_profile_json=request.form.get("custom_entry_spell_profile", ""),
        spell_higher_level_markdown=request.form.get("custom_entry_spell_higher_level_markdown"),
    )


def _render_custom_entry_management(
    campaign_slug: str,
    *,
    return_to_dm_content_systems: bool,
    edit_entry: Any = None,
    form_data: Any = None,
    status_code: int = 200,
    expected_editor_basis: str | None = None,
    edit_error: Exception | None = None,
):
    dependencies = _dependencies()
    def render():
        if edit_entry is not None:
            user = get_current_user()
            authority = load_campaign_management_state(campaign_slug, user.id, scope="systems") if user else None
            if authority is None or authority[0].is_admin != user.is_admin:
                abort(403)
        if return_to_dm_content_systems and _can_return_to_dm_content_systems(campaign_slug):
            template = "dm_content.html"
            context = dependencies.build_dm_content_context(
                campaign_slug,
                dm_content_subpage="systems",
                custom_systems_edit_entry=edit_entry,
                custom_systems_entry_form_data=form_data,
            )
        else:
            template = "campaign_systems_control_panel.html"
            context = dependencies.build_control_context(
                campaign_slug,
                custom_systems_edit_entry=edit_entry,
                custom_systems_entry_form_data=form_data,
            )
        if edit_error is not None:
            basis = context.get("custom_systems_entry_basis")
            if not basis:
                abort(403)
            if isinstance(edit_error, SystemsCustomEntryConflict) or basis != expected_editor_basis:
                saved = context["custom_systems_entry_saved_form"]
                draft = context["custom_systems_entry_form"]
                context["custom_systems_entry_form"] = saved
                context["custom_systems_entry_comparison"] = _compare_custom_entry_draft(saved, draft)
                response = make_response(render_template(template, **context), 409)
                response.headers["Cache-Control"] = "private, no-store"
                return response
            flash(str(edit_error), "error")
        return render_template(template, **context), status_code

    return read_snapshot(render)() if edit_entry is not None else render()


def _compare_custom_entry_draft(saved, draft):
    fields = (
        ("title", "Title", {}),
        ("entry_type", "Entry type", SYSTEMS_ENTRY_TYPE_LABELS),
        ("visibility", "Visibility", VISIBILITY_LABELS),
        ("body_markdown", "Rules text (Markdown)", {}),
        ("provenance", "Source or attribution", {}),
        ("search_metadata", "Other search terms", {}),
        ("spell_profile_json", "Spell profile (JSON)", {}),
        ("spell_higher_level_markdown", "At Higher Levels", {}),
    )
    return [
        {"label": label, "saved": choices.get(saved[key], saved[key]), "draft": choices.get(draft[key], draft[key])}
        for key, label, choices in fields
        if saved[key].replace("\r\n", "\n") != draft[key].replace("\r\n", "\n")
    ]


def _redirect_after_custom_entry(
    campaign_slug: str,
    *,
    return_to_dm_content_systems: bool,
    anchor: str = "systems-custom-entries",
):
    if return_to_dm_content_systems and _can_return_to_dm_content_systems(campaign_slug):
        return _dependencies().redirect_to_dm_content(
            campaign_slug,
            subpage="systems",
            anchor=anchor,
        )
    return redirect(
        url_for(
            "campaign_systems_control_panel_view",
            campaign_slug=campaign_slug,
            _anchor=anchor,
        )
    )


def _can_return_to_dm_content_systems(campaign_slug: str) -> bool:
    user = get_current_user()
    return user is not None and load_campaign_management_state(campaign_slug, user.id, scope="dm_content") is not None


def _mechanics_presenter() -> MechanicsImpactPresenter:
    presenter = current_app.extensions.get("mechanics_impact_presenter")
    if not isinstance(presenter, MechanicsImpactPresenter):
        raise RuntimeError("Mechanics-impact presenter is unavailable.")
    return presenter


def _mechanics_browser_admission(campaign_slug: str):
    campaign = _dependencies().load_campaign(campaign_slug)
    if get_current_user() is None:
        return campaign, None, redirect(
            url_for(
                "sign_in",
                next=request.full_path if request.query_string else request.path,
            )
        )
    try:
        context = _mechanics_presenter().access_context(campaign_slug)
    except MechanicsImpactDenied:
        abort(403)
    return campaign, context, None


def _render_mechanics_browser_response(
    template_name: str,
    *,
    campaign: Any,
    presentation: dict[str, object],
    status_code: int = 200,
    retry_oversize: bool = False,
):
    response = make_response(
        render_template(
            template_name,
            campaign=campaign,
            review=presentation,
            active_nav="systems",
        ),
        status_code,
    )
    ceiling = (
        MECHANICS_IMPACT_BROWSER_ERROR_MAX_BYTES
        if status_code >= 400 or presentation.get("state") in {"error", "stale"}
        else MECHANICS_IMPACT_BROWSER_SUCCESS_MAX_BYTES
    )
    if len(response.get_data()) <= ceiling:
        return response
    if retry_oversize:
        return None

    fallback = make_response(
        render_template(
            template_name,
            campaign=campaign,
            review=error_presentation(),
            active_nav="systems",
        ),
        500,
    )
    if len(fallback.get_data()) > MECHANICS_IMPACT_BROWSER_ERROR_MAX_BYTES:
        raise RuntimeError("Mechanics-impact error response exceeds its byte ceiling.")
    return fallback


def render_changed_mechanics_review(campaign_slug: str):
    campaign, _context, redirect_response = _mechanics_browser_admission(campaign_slug)
    if redirect_response is not None:
        return redirect_response
    template = ("systems_mechanics_impact_queue.html" if request.endpoint == "campaign_systems_mechanics_impact_queue"
                else "systems_mechanics_impact_detail.html")
    return _render_mechanics_browser_response(
        template, campaign=campaign, presentation=error_presentation(stale=True), status_code=409,
    )


def campaign_systems_mechanics_impact_queue(campaign_slug: str):
    campaign, context, redirect_response = _mechanics_browser_admission(campaign_slug)
    if redirect_response is not None:
        return redirect_response
    assert context is not None
    presenter = _mechanics_presenter()
    try:
        query = parse_mechanics_impact_queue_query(
            request.path,
            bytes(request.query_string),
        )
        # Each smaller window is rendered from the same incoming boundary.
        # Advance only past rows in the window that actually fits the page.
        for page_limit in (16, 8, 4, 2, 1):
            try:
                page = presenter.kernel.list_queue_for_context(
                    context,
                    continuation=query.continuation,
                    page_limit=page_limit,
                )
            except MechanicsImpactQueuePayloadTooLarge:
                if page_limit == 1:
                    raise
                continue
            presentation = presenter.present_queue(
                context, page, incoming_continuation=query.continuation,
            )
            response = _render_mechanics_browser_response(
                "systems_mechanics_impact_queue.html",
                campaign=campaign,
                presentation=presentation,
                retry_oversize=page_limit > 1,
            )
            if response is not None:
                return response
    except MechanicsImpactStale as exc:
        current_app.logger.info("Mechanics-impact queue state is stale: %s", exc)
        return _render_mechanics_browser_response(
            "systems_mechanics_impact_queue.html",
            campaign=campaign,
            presentation=error_presentation(stale=True),
            status_code=409,
        )
    except MechanicsImpactCursorError:
        return _render_mechanics_browser_response(
            "systems_mechanics_impact_queue.html",
            campaign=campaign,
            presentation=error_presentation(),
            status_code=400,
        )
    except MechanicsImpactDenied:
        abort(403)
    except Exception:
        current_app.logger.exception("Mechanics-impact queue presentation failed.")
        return _render_mechanics_browser_response(
            "systems_mechanics_impact_queue.html",
            campaign=campaign,
            presentation=error_presentation(),
            status_code=500,
        )


def campaign_systems_mechanics_impact_detail(campaign_slug: str):
    campaign, context, redirect_response = _mechanics_browser_admission(campaign_slug)
    if redirect_response is not None:
        return redirect_response
    assert context is not None
    presenter = _mechanics_presenter()
    try:
        query = parse_mechanics_impact_detail_query(
            request.path,
            bytes(request.query_string),
        )
        resolved = presenter.load_review(context, query)
        presentation = presenter.present_review(
            context,
            resolved,
            query,
            can_edit_shared=context.can_edit_shared_systems,
            can_manage_dm_content=context.can_manage_dm_content,
            custom_source_id=_dependencies().get_service().get_campaign_custom_source_id(
                campaign_slug
            ),
        )
    except MechanicsImpactStale as exc:
        current_app.logger.info("Mechanics-impact detail state is stale: %s", exc)
        return _render_mechanics_browser_response(
            "systems_mechanics_impact_detail.html",
            campaign=campaign,
            presentation=error_presentation(stale=True),
            status_code=409,
        )
    except MechanicsImpactCursorError:
        return _render_mechanics_browser_response(
            "systems_mechanics_impact_detail.html",
            campaign=campaign,
            presentation=error_presentation(),
            status_code=400,
        )
    except MechanicsImpactDenied:
        abort(404)
    except Exception:
        current_app.logger.exception("Mechanics-impact detail presentation failed.")
        return _render_mechanics_browser_response(
            "systems_mechanics_impact_detail.html",
            campaign=campaign,
            presentation=error_presentation(),
            status_code=500,
        )
    return _render_mechanics_browser_response(
        "systems_mechanics_impact_detail.html",
        campaign=campaign,
        presentation=presentation,
    )


def _render_systems_index(campaign_slug: str):
    context = _dependencies().build_index_context(
        campaign_slug,
        query=request.args.get("q", "").strip(),
        reference_query=request.args.get("reference_q", "").strip(),
    )
    return render_template("systems_index.html", **context)


@campaign_scope_access_required("systems")
def campaign_systems_index(campaign_slug: str):
    return _render_systems_index(campaign_slug)


@campaign_scope_access_required("systems")
def campaign_systems_search(campaign_slug: str):
    return _render_systems_index(campaign_slug)


@campaign_systems_source_access_required
def campaign_systems_source_detail(campaign_slug: str, source_id: str):
    reference_query = request.args.get("reference_q", "").strip()
    context = _dependencies().build_source_context(
        campaign_slug,
        source_id,
        reference_query=reference_query,
    )
    return render_template("systems_source_detail.html", **context)


@campaign_systems_source_access_required
def campaign_systems_source_type_detail(campaign_slug: str, source_id: str, entry_type: str):
    query = request.args.get("q", "").strip()
    try:
        page = parse_source_category_page(request.args.get("page"))
    except ValueError as exc:
        abort(400, description=str(exc))
    context = _dependencies().build_source_category_context(
        campaign_slug,
        source_id,
        entry_type,
        query=query,
        page=page,
    )
    return render_template("systems_source_type_detail.html", **context)


@campaign_systems_entry_access_required
def campaign_systems_entry_detail(campaign_slug: str, entry_slug: str):
    context = _dependencies().build_entry_context(campaign_slug, entry_slug)
    browse_query = request.args.get("browse_q", "").strip() or None
    try:
        browse_page = parse_source_category_page(request.args.get("browse_page"))
    except ValueError:
        browse_query, browse_page = None, 1
    return render_template(
        "systems_entry_detail.html",
        **context,
        browse_query=browse_query,
        browse_page=browse_page if browse_page > 1 else None,
    )


@login_required
def campaign_systems_control_panel_update_sources(campaign_slug: str):
    dependencies = _dependencies()
    dependencies.load_campaign(campaign_slug)
    if not can_manage_campaign_systems(campaign_slug):
        abort(403)

    user = get_current_user()
    if user is None:
        abort(403)

    systems_service = dependencies.get_service()
    try:
        form = _parse_source_policy_form()
    except SystemsPolicyValidationError as exc:
        abort(400, description=str(exc))

    try:
        changed_sources = save_campaign_sources(
            systems_service, get_auth_store(), campaign_slug,
            audit_source="campaign_systems_control_panel", updates=form.updates,
            actor_user_id=user.id, acknowledge_proprietary=form.acknowledge_proprietary,
            expected_library_slug=form.expected_library_slug,
        )
    except SystemsSourcePolicyDenied:
        abort(403)
    except SystemsPolicyValidationError as exc:
        flash(str(exc), "error")
        if form.return_to_dm_content_systems:
            return render_template(
                "dm_content.html",
                **dependencies.build_dm_content_context(
                    campaign_slug,
                    dm_content_subpage="systems",
                    systems_source_enablement_validation_active=True,
                ),
            ), 400
        return render_template(
            "campaign_systems_control_panel.html",
            **dependencies.build_control_context(
                campaign_slug,
                systems_source_enablement_validation_active=True,
            ),
        ), 400

    if changed_sources:
        flash(
            f"Updated systems sources: {', '.join(source.source_id for source in changed_sources)}.",
            "success",
        )
    else:
        flash("Systems source settings already matched those values.", "success")

    if form.return_to_dm_content_systems:
        return dependencies.redirect_to_dm_content(
            campaign_slug,
            subpage="systems",
            anchor="systems-source-enablement",
        )
    return redirect(url_for("campaign_systems_control_panel_view", campaign_slug=campaign_slug))


@login_required
def campaign_systems_control_panel_update_override(campaign_slug: str):
    dependencies = _dependencies()
    dependencies.load_campaign(campaign_slug)
    if not can_manage_campaign_systems(campaign_slug):
        abort(403)

    user = get_current_user()
    if user is None:
        abort(403)

    form = _parse_entry_override_form()
    try:
        override = save_campaign_override(
            dependencies.get_service(), get_auth_store(), campaign_slug,
            audit_source="campaign_systems_control_panel",
            entry_key=form.entry_key,
            visibility_override=form.visibility_override,
            is_enabled_override=form.is_enabled_override,
            actor_user_id=user.id,
            can_set_private=bool(user.is_admin),
        )
    except SystemsPolicyValidationError as exc:
        flash(str(exc), "error")
        if form.return_to_dm_content_systems:
            return render_template(
                "dm_content.html",
                **dependencies.build_dm_content_context(
                    campaign_slug,
                    dm_content_subpage="systems",
                    systems_entry_override_validation_active=True,
                ),
            ), 400
        return render_template(
            "campaign_systems_control_panel.html",
            **dependencies.build_control_context(
                campaign_slug,
                systems_entry_override_validation_active=True,
            ),
        ), 400

    flash("Saved systems entry override.", "success")
    if form.return_to_dm_content_systems:
        return dependencies.redirect_to_dm_content(
            campaign_slug,
            subpage="systems",
            anchor="systems-entry-overrides",
        )
    return redirect(url_for("campaign_systems_control_panel_view", campaign_slug=campaign_slug))


@login_required
def campaign_systems_control_panel_create_custom_entry(campaign_slug: str):
    dependencies = _dependencies()
    dependencies.load_campaign(campaign_slug)
    if not can_manage_campaign_systems(campaign_slug):
        abort(403)

    user = get_current_user()
    if user is None:
        abort(403)

    form = _parse_custom_entry_form()
    try:
        from .systems_spell_authoring import parse_spell_profile_form
        profile = parse_spell_profile_form(form.spell_profile_json)
        entry = dependencies.get_service().create_custom_campaign_entry(
            campaign_slug,
            title=form.title,
            entry_type=form.entry_type,
            slug_leaf=form.slug_leaf,
            provenance=form.provenance,
            visibility=form.visibility,
            search_metadata=form.search_metadata,
            body_markdown=form.body_markdown,
            spell_profile=profile, spell_higher_level_markdown=form.spell_higher_level_markdown,
            actor_user_id=user.id,
            can_set_private=bool(user.is_admin),
            audit_source="campaign_systems_control_panel",
        )
    except SystemsCustomEntryDenied:
        abort(403)
    except SystemsPolicyValidationError as exc:
        flash(str(exc), "error")
        return _render_custom_entry_management(
            campaign_slug,
            return_to_dm_content_systems=form.return_to_dm_content_systems,
            form_data=form.as_form_data(),
            status_code=400,
        )

    flash(f"Custom Systems entry {entry.title} saved.", "success")
    return _redirect_after_custom_entry(
        campaign_slug,
        return_to_dm_content_systems=form.return_to_dm_content_systems,
        anchor=f"systems-custom-entry-{dependencies.custom_entry_dom_id(entry)}",
    )


@login_required
def campaign_systems_control_panel_edit_custom_entry(campaign_slug: str, entry_slug: str):
    dependencies = _dependencies()
    dependencies.load_campaign(campaign_slug)
    if not can_manage_campaign_systems(campaign_slug):
        abort(403)

    entry = dependencies.get_service().get_custom_campaign_entry_by_slug(
        campaign_slug,
        entry_slug,
    )
    if entry is None:
        abort(404)
    return _render_custom_entry_management(
        campaign_slug,
        return_to_dm_content_systems=request.args.get("return_to") == "dm-content-systems",
        edit_entry=entry,
    )


@login_required
def campaign_systems_control_panel_update_custom_entry(
    campaign_slug: str,
    entry_slug: str,
):
    dependencies = _dependencies()
    dependencies.load_campaign(campaign_slug)
    if not can_manage_campaign_systems(campaign_slug):
        abort(403)

    user = get_current_user()
    if user is None:
        abort(403)

    systems_service = dependencies.get_service()
    edit_entry = systems_service.get_custom_campaign_entry_by_slug(campaign_slug, entry_slug)
    if edit_entry is None:
        abort(404)

    form = _parse_custom_entry_form()
    proofs = request.form.getlist("custom_entry_basis")
    basis = proofs[0] if len(proofs) == 1 else ""
    try:
        if any(len(request.form.getlist(name)) != 1 for name in request.form):
            raise SystemsPolicyValidationError("Submit one value for each field.")
        if form.entry_type not in systems_entry_type_choice_labels(edit_entry.library_slug):
            raise SystemsPolicyValidationError("Choose an available entry type before saving.")
        visibility = normalize_visibility_choice(form.visibility)
        if visibility not in VISIBILITY_LABELS or visibility == VISIBILITY_PRIVATE and not user.is_admin:
            raise SystemsPolicyValidationError("Choose an available visibility before saving.")
        from .systems_spell_authoring import parse_spell_profile_form
        profile = parse_spell_profile_form(form.spell_profile_json)
        entry = systems_service.update_custom_campaign_entry(
            campaign_slug,
            entry_slug,
            title=form.title,
            entry_type=form.entry_type,
            provenance=form.provenance,
            visibility=visibility,
            search_metadata=form.search_metadata,
            body_markdown=form.body_markdown,
            spell_profile=profile, spell_higher_level_markdown=form.spell_higher_level_markdown,
            actor_user_id=user.id,
            can_set_private=bool(user.is_admin),
            audit_source="campaign_systems_control_panel",
            expected_editor_basis=basis,
        )
    except SystemsCustomEntryDenied:
        abort(403)
    except (SystemsCustomEntryConflict, SystemsPolicyValidationError) as exc:
        return _render_custom_entry_management(
            campaign_slug,
            return_to_dm_content_systems=form.return_to_dm_content_systems,
            edit_entry=edit_entry,
            form_data=form.as_form_data(),
            status_code=400,
            expected_editor_basis=basis,
            edit_error=exc,
        )

    flash(f"Custom Systems entry {entry.title} updated.", "success")
    return _redirect_after_custom_entry(
        campaign_slug,
        return_to_dm_content_systems=form.return_to_dm_content_systems,
        anchor=f"systems-custom-entry-{dependencies.custom_entry_dom_id(entry)}",
    )


@login_required
def campaign_systems_control_panel_archive_custom_entry(
    campaign_slug: str,
    entry_slug: str,
):
    dependencies = _dependencies()
    dependencies.load_campaign(campaign_slug)
    if not can_manage_campaign_systems(campaign_slug):
        abort(403)

    user = get_current_user()
    if user is None:
        abort(403)

    return_to_dm_content_systems = request.form.get("return_to") == "dm-content-systems"
    try:
        entry = dependencies.get_service().archive_custom_campaign_entry(
            campaign_slug,
            entry_slug,
            actor_user_id=user.id,
        )
    except SystemsPolicyValidationError as exc:
        flash(str(exc), "error")
        return _redirect_after_custom_entry(
            campaign_slug,
            return_to_dm_content_systems=return_to_dm_content_systems,
        )

    get_auth_store().write_audit_event(
        event_type="campaign_systems_custom_entry_archived",
        actor_user_id=user.id,
        campaign_slug=campaign_slug,
        metadata={
            "entry_key": entry.entry_key,
            "entry_slug": entry.slug,
            "source": "campaign_systems_control_panel",
        },
    )
    flash(f"Archived custom Systems entry {entry.title}.", "success")
    return _redirect_after_custom_entry(
        campaign_slug,
        return_to_dm_content_systems=return_to_dm_content_systems,
        anchor=f"systems-custom-entry-{dependencies.custom_entry_dom_id(entry)}",
    )


@login_required
def campaign_systems_control_panel_restore_custom_entry(
    campaign_slug: str,
    entry_slug: str,
):
    dependencies = _dependencies()
    dependencies.load_campaign(campaign_slug)
    if not can_manage_campaign_systems(campaign_slug):
        abort(403)

    user = get_current_user()
    if user is None:
        abort(403)

    return_to_dm_content_systems = request.form.get("return_to") == "dm-content-systems"
    try:
        entry = dependencies.get_service().restore_custom_campaign_entry(
            campaign_slug,
            entry_slug,
            actor_user_id=user.id,
        )
    except SystemsPolicyValidationError as exc:
        flash(str(exc), "error")
        return _redirect_after_custom_entry(
            campaign_slug,
            return_to_dm_content_systems=return_to_dm_content_systems,
        )

    get_auth_store().write_audit_event(
        event_type="campaign_systems_custom_entry_restored",
        actor_user_id=user.id,
        campaign_slug=campaign_slug,
        metadata={
            "entry_key": entry.entry_key,
            "entry_slug": entry.slug,
            "source": "campaign_systems_control_panel",
        },
    )
    flash(f"Restored custom Systems entry {entry.title}.", "success")
    return _redirect_after_custom_entry(
        campaign_slug,
        return_to_dm_content_systems=return_to_dm_content_systems,
        anchor=f"systems-custom-entry-{dependencies.custom_entry_dom_id(entry)}",
    )


@login_required
def campaign_systems_control_panel_import_dnd5e(campaign_slug: str):
    dependencies = _dependencies()

    def ownership_refused():
        response = make_response("Systems source import requires a connection without an active transaction.", 400)
        response.mimetype = "text/plain"
        response.headers["Cache-Control"] = "private, no-store"
        return response

    try:
        campaign = dependencies.load_campaign(campaign_slug)
        if not can_manage_campaign_systems(campaign_slug):
            abort(403)

        user = get_current_user()
        if user is None or not user.is_admin:
            abort(403)
    except CampaignRefreshTransactionError:
        # Legacy repository preparation already refuses caller-owned work. Do
        # not render a Systems context while handling that ownership refusal.
        return ownership_refused()

    systems_service = dependencies.get_service()
    try:
        systems_service.store.assert_import_ownership()
    except SystemsReplacementOwnershipError:
        return ownership_refused()

    return_to_dm_content_systems = request.form.get("return_to") == "dm-content-systems"
    action = request.form.get("import_action", "update")

    def render_replacement_review(*, preview=None, error=None, status_code: int = 200):
        anchor = "systems-shared-imports"
        if return_to_dm_content_systems:
            back = dependencies.redirect_to_dm_content(campaign_slug, subpage="systems", anchor=anchor).location
        else:
            back = url_for("campaign_systems_control_panel_view", campaign_slug=campaign_slug, _anchor=anchor)
        response = make_response(render_template(
            "campaign_systems_control_panel.html",
            campaign=campaign, systems_replacement_review=True,
            replacement_preview=preview, replacement_error=error, replacement_back=back,
            import_version=request.form.get("import_version", "").strip(),
            return_to_dm_content_systems=return_to_dm_content_systems,
        ), status_code)
        response.headers["Cache-Control"] = "private, no-store"
        return response

    def render_import_error(message: str, *, status_code: int = 400):
        if action != "update":
            return render_replacement_review(error=message, status_code=status_code)
        flash(message, "error")
        if return_to_dm_content_systems:
            template = "dm_content.html"
            context = dependencies.build_dm_content_context(
                campaign_slug, dm_content_subpage="systems", systems_import_form_data=request.form,
            )
        else:
            template = "campaign_systems_control_panel.html"
            context = dependencies.build_control_context(campaign_slug, systems_import_form_data=request.form)
        return render_template(template, **context), status_code

    if action not in {"update", "preview", "replace"}:
        return render_import_error("Choose a Systems import action.")
    confirmation = request.form.get("replacement_confirmation") if action == "replace" else None
    if action == "replace" and not confirmation:
        return render_import_error("Preview the Systems replacement before confirming.")
    library_slug = systems_service.get_campaign_library_slug(campaign_slug)
    if not supports_dnd5e_systems_import(library_slug):
        return render_import_error(
            "Browser source import is currently only available for DND-5E Systems libraries."
        )

    source_ids = normalize_import_values(request.form.getlist("source_ids"), case=str.upper, deduplicate=True)
    if not source_ids:
        return render_import_error("Choose at least one DND-5E source to import.")

    source_states = (
        systems_service.list_campaign_source_states(campaign_slug)
        if action == "update" else systems_service.list_existing_campaign_source_states(campaign_slug)
    )
    supported_browser_sources = {
        state.source.source_id
        for state in source_states
        if state.source.source_id != "RULES"
        and state.source.license_class != "custom_campaign"
    }
    unsupported_source_ids = sorted(set(source_ids) - supported_browser_sources)
    if unsupported_source_ids:
        return render_import_error(
            "Unsupported source IDs: " + ", ".join(unsupported_source_ids) + "."
        )

    selected_entry_types = normalize_import_values(
        request.form.getlist("entry_types"), case=str.lower, deduplicate=True,
    )
    invalid_entry_types = sorted(set(selected_entry_types) - set(SUPPORTED_ENTRY_TYPES))
    if invalid_entry_types:
        return render_import_error(
            "Unsupported entry types: " + ", ".join(invalid_entry_types) + "."
        )

    upload = request.files.get("systems_import_archive")
    archive_filename = (
        str(getattr(upload, "filename", "") or "")
        .replace("\\", "/")
        .rsplit("/", 1)[-1]
        .strip()
    )
    if upload is None or not archive_filename:
        return render_import_error("Choose a ZIP archive to import.")
    if not archive_filename.lower().endswith(".zip"):
        return render_import_error(
            "Systems source imports must be uploaded as a .zip archive."
        )

    selection = Dnd5eUploadSelection(
        source_ids, selected_entry_types or None, archive_filename,
        request.form.get("import_version", "").strip(), f"browser-upload:{archive_filename}",
        preview_replacement=action == "preview", replacement_confirmation=confirmation,
    )
    archive_limits = configured_systems_archive_limits(
        current_app.config.get("SYSTEMS_ARCHIVE_LIMITS")
    )
    try:
        results = run_dnd5e_upload(
            selection,
            spool_bounded_stream(
                upload.stream,
                max_bytes=archive_limits.max_raw_bytes,
                declared_length=upload.content_length,
                message="Systems source ZIP archives must stay at or under 64 MiB.",
            ),
            archive_limits=archive_limits,
            extract_archive=extracted_systems_archive,
            build_importer=lambda data_root: Dnd5eSystemsImporter(
                store=systems_service.store, systems_service=systems_service, data_root=data_root,
            ),
            actor_user_id=user.id,
            require_nonempty=True,
        )
    except SystemsReplacementOwnershipError:
        # The generic ValueError renderer below can seed Systems content, so a
        # late ownership refusal must return directly without that renderer.
        return ownership_refused()
    except Dnd5eImportBatchError as exc:
        return render_import_error(str(exc), status_code=exc.status_code)
    except FileNotFoundError:
        return render_import_error(
            "Import archive does not contain the selected source data."
        )
    except (IngressLimitError, SystemsIngestError, ValueError) as exc:
        return render_import_error(str(exc))

    if selection.preview_replacement:
        return render_replacement_review(preview=results)

    try:
        write_dnd5e_upload_audit(
            get_auth_store(), selection, results,
            actor_user_id=user.id, campaign_slug=campaign_slug, library_slug=library_slug,
            source_ids=source_ids, audit_source="campaign_systems_control_panel",
        )
    except Exception:
        completed = ", ".join(f"{result.source_id} (run {result.import_run_id})" for result in results)
        response = make_response(
            f"The sources committed. {completed}. The summary audit could not be confirmed. Inspect Import-Run History.",
            503,
        )
        response.mimetype = "text/plain"
        response.headers["Cache-Control"] = "private, no-store"
        return response
    result_summary = ", ".join(
        f"{result.source_id} ({result.imported_count} entries)"
        for result in results
    )
    flash(f"Imported DND-5E Systems sources: {result_summary}.", "success")
    if return_to_dm_content_systems:
        return dependencies.redirect_to_dm_content(
            campaign_slug,
            subpage="systems",
            anchor="systems-import-history",
        )
    return redirect(
        url_for(
            "campaign_systems_control_panel_view",
            campaign_slug=campaign_slug,
            _anchor="systems-import-history",
        )
    )


@systems.record_once
def _register_legacy_endpoints(state: Any) -> None:
    """Register supported bare endpoint IDs without Blueprint aliases."""

    registrations = (
        (
            "/campaigns/<campaign_slug>/systems",
            "campaign_systems_index",
            campaign_systems_index,
            ("GET",),
        ),
        (
            "/campaigns/<campaign_slug>/systems/search",
            "campaign_systems_search",
            campaign_systems_search,
            ("GET",),
        ),
        (
            "/campaigns/<campaign_slug>/systems/sources/<source_id>",
            "campaign_systems_source_detail",
            campaign_systems_source_detail,
            ("GET",),
        ),
        (
            "/campaigns/<campaign_slug>/systems/sources/<source_id>/types/<entry_type>",
            "campaign_systems_source_type_detail",
            campaign_systems_source_type_detail,
            ("GET",),
        ),
        (
            "/campaigns/<campaign_slug>/systems/entries/<entry_slug>",
            "campaign_systems_entry_detail",
            campaign_systems_entry_detail,
            ("GET",),
        ),
        (
            "/campaigns/<campaign_slug>/systems/mechanics-impact",
            "campaign_systems_mechanics_impact_queue",
            campaign_systems_mechanics_impact_queue,
            ("GET",),
        ),
        (
            "/campaigns/<campaign_slug>/systems/mechanics-impact/review",
            "campaign_systems_mechanics_impact_detail",
            campaign_systems_mechanics_impact_detail,
            ("GET",),
        ),
        (
            "/campaigns/<campaign_slug>/systems/control-panel/sources",
            "campaign_systems_control_panel_update_sources",
            campaign_systems_control_panel_update_sources,
            ("POST",),
        ),
        (
            "/campaigns/<campaign_slug>/systems/control-panel/overrides",
            "campaign_systems_control_panel_update_override",
            campaign_systems_control_panel_update_override,
            ("POST",),
        ),
        (
            "/campaigns/<campaign_slug>/systems/control-panel/shared-core-permission",
            "campaign_systems_control_panel_update_shared_core_permission",
            campaign_systems_control_panel_update_shared_core_permission,
            ("POST",),
        ),
        (
            "/campaigns/<campaign_slug>/systems/control-panel/imports/dnd5e",
            "campaign_systems_control_panel_import_dnd5e",
            campaign_systems_control_panel_import_dnd5e,
            ("POST",),
        ),
        (
            "/campaigns/<campaign_slug>/systems/control-panel/shared-entries/<entry_slug>/edit",
            "campaign_systems_control_panel_edit_shared_entry",
            campaign_systems_control_panel_edit_shared_entry,
            ("GET",),
        ),
        (
            "/campaigns/<campaign_slug>/systems/control-panel/shared-entries/<entry_slug>",
            "campaign_systems_control_panel_update_shared_entry",
            campaign_systems_control_panel_update_shared_entry,
            ("POST",),
        ),
        (
            "/campaigns/<campaign_slug>/systems/control-panel/custom-entries",
            "campaign_systems_control_panel_create_custom_entry",
            campaign_systems_control_panel_create_custom_entry,
            ("POST",),
        ),
        (
            "/campaigns/<campaign_slug>/systems/control-panel/custom-entries/<entry_slug>/edit",
            "campaign_systems_control_panel_edit_custom_entry",
            campaign_systems_control_panel_edit_custom_entry,
            ("GET",),
        ),
        (
            "/campaigns/<campaign_slug>/systems/control-panel/custom-entries/<entry_slug>",
            "campaign_systems_control_panel_update_custom_entry",
            campaign_systems_control_panel_update_custom_entry,
            ("POST",),
        ),
        (
            "/campaigns/<campaign_slug>/systems/control-panel/custom-entries/<entry_slug>/archive",
            "campaign_systems_control_panel_archive_custom_entry",
            campaign_systems_control_panel_archive_custom_entry,
            ("POST",),
        ),
        (
            "/campaigns/<campaign_slug>/systems/control-panel/custom-entries/<entry_slug>/restore",
            "campaign_systems_control_panel_restore_custom_entry",
            campaign_systems_control_panel_restore_custom_entry,
            ("POST",),
        ),
    )
    for rule, endpoint, view_func, methods in registrations:
        read_campaign = state.app.extensions.get("_systems_document_reader")
        if read_campaign is not None and endpoint in SYSTEMS_DOCUMENT_ENDPOINTS:
            view_func = read_campaign(view_func)
        state.app.add_url_rule(rule, endpoint=endpoint, view_func=view_func, methods=methods)


def register_systems_routes(
    app: Any,
    *,
    build_index_context: Callable[..., dict[str, object]],
    build_source_context: Callable[..., dict[str, object]],
    build_source_category_context: Callable[..., dict[str, object]],
    build_entry_context: Callable[..., dict[str, object]],
    load_campaign: Callable[[str], Any],
    get_service: Callable[[], Any],
    build_control_context: Callable[[str], dict[str, object]],
    build_dm_content_context: Callable[..., dict[str, object]],
    redirect_to_dm_content: Callable[..., Any],
    custom_entry_dom_id: Callable[[Any], str],
    read_campaign: Callable[[Callable[..., Any]], Callable[..., Any]] | None = None,
) -> None:
    app.extensions["systems_route_dependencies"] = SystemsRouteDependencies(
        build_index_context=build_index_context,
        build_source_context=build_source_context,
        build_source_category_context=build_source_category_context,
        build_entry_context=build_entry_context,
        load_campaign=load_campaign,
        get_service=get_service,
        build_control_context=build_control_context,
        build_dm_content_context=build_dm_content_context,
        redirect_to_dm_content=redirect_to_dm_content,
        custom_entry_dom_id=custom_entry_dom_id,
    )
    if read_campaign is not None:
        app.extensions["_systems_document_reader"] = read_campaign
    app.register_blueprint(systems)
