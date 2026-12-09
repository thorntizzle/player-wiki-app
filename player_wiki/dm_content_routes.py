from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from functools import wraps
import re
from typing import Any, Callable

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, url_for

from ._native_read_policy import _capture_function_recipe, _function_recipe_matches
from .auth import (
    can_manage_campaign_content,
    can_manage_campaign_dm_content,
    can_manage_campaign_session,
    can_manage_campaign_systems,
    campaign_scope_access_required,
    get_auth_store,
    get_current_user,
)
from .campaign_dm_content_service import (
    CampaignDMContentService,
    CampaignDMContentValidationError,
    ConditionEditConflictError,
    StatblockEditConflictError,
    build_statblock_parser_feedback,
)
from .campaign_dm_content_store import CampaignDMContentStore
from .campaign_session_service import CampaignSessionValidationError, SessionArticleEditConflictError
from .committed_publication import (
    _snapshot_connection_supported, dm_content_form_read, dm_content_recovery_read_request, read_snapshot,
)
from .db import _InstrumentedConnection, get_db
from .session_models import SESSION_ARTICLE_SOURCE_KIND_SYSTEMS
from .campaign_wiki_safety import (
    build_dm_player_wiki_page_summary, build_dm_player_wiki_removal_safety_index, dm_player_wiki_search_text,
)
from .manager_content_read import (
    manager_edit_recovery_active, manager_wiki_catalog, manager_wiki_page_count, manager_wiki_source_links,
    materialize_manager_wiki_cards,
)
from .campaign_content_service import list_campaign_page_files
from .models import subsection_sort_key
from .publishing_mutations import build_dm_player_wiki_form
from .session_article_publisher import list_section_choices
from .session_presenter import retain_session_article_draft
from .session_source_presenter import LEGACY_WIKI_IMAGE_OMISSION_NOTICE
from .input_limits import IngressLimitError, MAX_MARKDOWN_BYTES, read_bounded_upload
from .system_policy import DND_5E_SYSTEM_CODE, supports_dnd5e_statblock_upload


dm_content = Blueprint("dm_content", __name__)


@dataclass(frozen=True)
class DMContentRouteDependencies:
    load_campaign: Callable[[str], Any]
    get_service: Callable[[], Any]
    build_page_context: Callable[..., dict[str, object]]
    redirect_to_dm_content: Callable[..., Any]


def _dependencies() -> DMContentRouteDependencies:
    return current_app.extensions["dm_content_route_dependencies"]


def _dm_content_edit_required(*, manage_session=False):
    @campaign_scope_access_required("dm_content")
    def authorize(campaign_slug):
        can_manage = can_manage_campaign_session if manage_session else can_manage_campaign_dm_content
        if not can_manage(campaign_slug):
            abort(403)
        return None

    def decorate(view):
        @wraps(view)
        def edit(campaign_slug, **kwargs):
            with dm_content_form_read(campaign_slug):
                refused = authorize(campaign_slug=campaign_slug)
            if refused is not None:
                return refused
            return view(campaign_slug, **kwargs)

        return edit

    return decorate


@_dm_content_edit_required()
def campaign_dm_content_upload_statblock(campaign_slug: str):
    dependencies = _dependencies()
    campaign = dependencies.load_campaign(campaign_slug)
    if not supports_dnd5e_statblock_upload(campaign.system):
        flash(
            f"Statblock upload is only implemented for {DND_5E_SYSTEM_CODE} right now.",
            "error",
        )
        return dependencies.redirect_to_dm_content(
            campaign_slug,
            subpage="statblocks",
            anchor="dm-content-statblocks",
        )

    user = get_current_user()
    if user is None:
        abort(403)

    markdown_file = request.files.get("statblock_file")
    filename = (markdown_file.filename or "").strip() if markdown_file is not None else ""
    subsection = request.form.get("subsection", "")
    try:
        data_blob = (
            read_bounded_upload(
                markdown_file,
                max_bytes=MAX_MARKDOWN_BYTES,
                message="DM Content statblock files must stay under 1 MB.",
            )
            if markdown_file is not None
            else b""
        )
        statblock = dependencies.get_service().create_statblock(
            campaign_slug,
            filename=filename,
            data_blob=data_blob,
            subsection=subsection,
            created_by_user_id=user.id,
        )
    except (IngressLimitError, CampaignDMContentValidationError) as exc:
        with dm_content_form_read(campaign_slug, recovery=True):
            context = dependencies.build_page_context(campaign_slug, dm_content_subpage="statblocks")
            return render_template(
                "dm_content.html",
                **context,
                statblock_upload_error=str(exc),
                statblock_upload_group=subsection,
                statblock_upload_reselect=bool(filename),
            ), 400

    parser_feedback = build_statblock_parser_feedback(statblock)
    flash(f"Statblock saved to DM Content. {parser_feedback['summary']}", "success")
    return dependencies.redirect_to_dm_content(
        campaign_slug,
        subpage="statblocks",
        anchor="dm-content-statblocks",
    )


@_dm_content_edit_required()
def campaign_dm_content_update_statblock(campaign_slug: str, statblock_id: int):
    user = get_current_user()
    if user is None:
        abort(403)

    dependencies = _dependencies()
    body_markdown = request.form.get("body_markdown")
    subsection = request.form.get("subsection")
    edit_token = request.form.get("expected_edit_token", "")
    service = dependencies.get_service()
    try:
        if body_markdown is None and subsection is None:
            raise CampaignDMContentValidationError("Supply a statblock field to update.")
        statblock = service.update_statblock(
            campaign_slug,
            statblock_id,
            body_markdown=body_markdown,
            subsection=subsection,
            expected_edit_token=edit_token,
            updated_by_user_id=user.id,
        )
    except CampaignDMContentValidationError as exc:
        with dm_content_form_read(campaign_slug, recovery=True):
            current = service.get_statblock(campaign_slug, statblock_id)
            def recover(saved):
                return render_template(
                    "dm_statblock_recovery.html",
                    campaign=dependencies.load_campaign(campaign_slug),
                    active_nav="dm_content",
                    current_statblock=saved,
                    draft_subsection=subsection,
                    draft_markdown=body_markdown,
                ), 409

            if (
                isinstance(exc, StatblockEditConflictError)
                or current is None
                or (edit_token and edit_token != current.edit_token)
            ):
                return recover(current)
            context = dependencies.build_page_context(
                campaign_slug,
                dm_content_subpage="statblocks",
                dm_statblock_form_overrides={
                    statblock_id: {
                        "subsection": subsection,
                        "body_markdown": body_markdown,
                        "expected_edit_token": edit_token,
                    }
                },
            )
            if context.get("dm_content_focused_recovery"):
                selected = context["dm_statblock_detail"]
                if selected is None or (edit_token and edit_token != selected.edit_token):
                    return recover(selected)
            flash(str(exc), "error")
            return render_template("dm_content.html", **context), 400

    parser_feedback = build_statblock_parser_feedback(statblock)
    get_auth_store().write_audit_event(
        event_type="campaign_dm_statblock_updated",
        actor_user_id=user.id,
        campaign_slug=campaign_slug,
        metadata={
            "statblock_id": statblock.id,
            "title": statblock.title,
            "subsection": statblock.subsection,
            "source": "dm_content_statblocks",
            "parsed": {
                "armor_class": statblock.armor_class,
                "max_hp": statblock.max_hp,
                "movement_total": statblock.movement_total,
                "initiative_bonus": statblock.initiative_bonus,
            },
        },
    )
    flash(f"Statblock {statblock.title} updated. {parser_feedback['summary']}", "success")
    return dependencies.redirect_to_dm_content(
        campaign_slug,
        subpage="statblocks",
        anchor=f"dm-statblock-{statblock.id}",
    )


@campaign_scope_access_required("dm_content")
def campaign_dm_content_delete_statblock(campaign_slug: str, statblock_id: int):
    if not can_manage_campaign_dm_content(campaign_slug):
        abort(403)

    dependencies = _dependencies()
    cancelled = request.form.get("cancel_confirmation") == "1"
    if cancelled or request.form.getlist("confirm_delete") != ["1"]:
        if not cancelled:
            flash("Open Delete statblock and confirm before continuing.", "error")
        return dependencies.redirect_to_dm_content(
            campaign_slug, subpage="statblocks", anchor=f"dm-statblock-{statblock_id}",
        )
    try:
        deleted_statblock = dependencies.get_service().delete_statblock(campaign_slug, statblock_id)
    except CampaignDMContentValidationError as exc:
        flash(str(exc), "error")
    else:
        flash(f"Deleted {deleted_statblock.title} from DM Content.", "success")

    return dependencies.redirect_to_dm_content(
        campaign_slug,
        subpage="statblocks",
        anchor="dm-content-statblocks",
    )


@campaign_scope_access_required("dm_content")
def campaign_dm_content_add_condition_definition(campaign_slug: str):
    if not can_manage_campaign_dm_content(campaign_slug):
        abort(403)

    user = get_current_user()
    if user is None:
        abort(403)

    dependencies = _dependencies()
    name = request.form.get("name", "")
    description_markdown = request.form.get("description_markdown", "")
    try:
        dependencies.get_service().create_condition_definition(
            campaign_slug,
            name=name,
            description_markdown=description_markdown,
            created_by_user_id=user.id,
        )
    except CampaignDMContentValidationError as exc:
        flash(str(exc), "error")
        return redirect(url_for(
            "campaign_dm_content_subpage_view",
            campaign_slug=campaign_slug,
            dm_content_subpage="conditions",
            new_condition="1",
            _anchor="dm-condition-create",
        ))
    else:
        flash("Custom condition saved to DM Content.", "success")

    return dependencies.redirect_to_dm_content(
        campaign_slug,
        subpage="conditions",
        anchor="dm-content-conditions",
    )


@_dm_content_edit_required()
def campaign_dm_content_update_condition_definition(campaign_slug: str, condition_definition_id: int):
    user = get_current_user()
    if user is None:
        abort(403)

    dependencies = _dependencies()
    name = request.form.get("name", "")
    description_markdown = request.form.get("description_markdown", "")
    tokens = request.form.getlist("expected_edit_token")
    edit_token = tokens[0] if len(tokens) == 1 else ""
    try:
        if re.fullmatch(r"[0-9a-f]{64}", edit_token) is None:
            raise ConditionEditConflictError("This draft needs a saved Condition version before it can be applied.")
        condition_definition = dependencies.get_service().update_condition_definition(
            campaign_slug,
            condition_definition_id,
            name=name,
            description_markdown=description_markdown,
            expected_edit_token=edit_token,
            updated_by_user_id=user.id,
        )
    except CampaignDMContentValidationError as exc:
        with dm_content_form_read(campaign_slug, recovery=True):
            context = dependencies.build_page_context(campaign_slug, dm_content_subpage="conditions")
            draft = {"name": name, "description_markdown": description_markdown}
            if not isinstance(exc, ConditionEditConflictError):
                current = next((condition for condition in context["custom_condition_definitions"]
                                if condition.id == condition_definition_id), None)
                if current is not None and current.edit_token == edit_token:
                    flash(str(exc), "error")
                    context["dm_condition_form_overrides"] = {
                        condition_definition_id: {**draft, "expected_edit_token": edit_token},
                    }
                    return render_template("dm_content.html", **context), 400
                exc = ConditionEditConflictError(
                    "That custom Condition is no longer available." if current is None
                    else "The saved Condition changed after you opened this editor."
                )
            context["dm_condition_conflict"] = {
                **draft, "id": condition_definition_id, "message": str(exc),
            }
            return render_template("dm_content.html", **context), 409

    get_auth_store().write_audit_event(
        event_type="campaign_dm_condition_updated",
        actor_user_id=user.id,
        campaign_slug=campaign_slug,
        metadata={
            "condition_definition_id": condition_definition.id,
            "name": condition_definition.name,
            "source": "dm_content_conditions",
        },
    )
    flash(f"Custom condition {condition_definition.name} updated.", "success")
    return dependencies.redirect_to_dm_content(
        campaign_slug,
        subpage="conditions",
        anchor=f"dm-condition-{condition_definition.id}",
    )


@campaign_scope_access_required("dm_content")
def campaign_dm_content_delete_condition_definition(campaign_slug: str, condition_definition_id: int):
    if not can_manage_campaign_dm_content(campaign_slug):
        abort(403)

    dependencies = _dependencies()
    cancelled = request.form.get("cancel_confirmation") == "1"
    if cancelled or request.form.getlist("confirm_delete") != ["1"]:
        if not cancelled:
            flash("Open Delete condition and confirm before continuing.", "error")
        return dependencies.redirect_to_dm_content(
            campaign_slug, subpage="conditions", anchor=f"dm-condition-{condition_definition_id}",
        )
    try:
        deleted_definition = dependencies.get_service().delete_condition_definition(
            campaign_slug,
            condition_definition_id,
        )
    except CampaignDMContentValidationError as exc:
        flash(str(exc), "error")
    else:
        flash(f"Deleted custom condition {deleted_definition.name}.", "success")

    return dependencies.redirect_to_dm_content(
        campaign_slug,
        subpage="conditions",
        anchor="dm-content-conditions",
    )


@dm_content.record_once
def _register_legacy_endpoints(state: Any) -> None:
    registrations = (
        (
            "/campaigns/<campaign_slug>/dm-content/statblocks",
            "campaign_dm_content_upload_statblock",
            campaign_dm_content_upload_statblock,
        ),
        (
            "/campaigns/<campaign_slug>/dm-content/statblocks/<int:statblock_id>",
            "campaign_dm_content_update_statblock",
            campaign_dm_content_update_statblock,
        ),
        (
            "/campaigns/<campaign_slug>/dm-content/statblocks/<int:statblock_id>/delete",
            "campaign_dm_content_delete_statblock",
            campaign_dm_content_delete_statblock,
        ),
        (
            "/campaigns/<campaign_slug>/dm-content/conditions",
            "campaign_dm_content_add_condition_definition",
            campaign_dm_content_add_condition_definition,
        ),
        (
            "/campaigns/<campaign_slug>/dm-content/conditions/<int:condition_definition_id>",
            "campaign_dm_content_update_condition_definition",
            campaign_dm_content_update_condition_definition,
        ),
        (
            "/campaigns/<campaign_slug>/dm-content/conditions/<int:condition_definition_id>/delete",
            "campaign_dm_content_delete_condition_definition",
            campaign_dm_content_delete_condition_definition,
        ),
    )
    for rule, endpoint, view_func in registrations:
        state.app.add_url_rule(rule, endpoint=endpoint, view_func=view_func, methods=("POST",))


def register_dm_content_routes(
    app: Any,
    *,
    load_campaign: Callable[[str], Any],
    get_service: Callable[[], Any],
    build_page_context: Callable[..., dict[str, object]],
    redirect_to_dm_content: Callable[..., Any],
) -> None:
    app.extensions["dm_content_route_dependencies"] = DMContentRouteDependencies(
        load_campaign=load_campaign,
        get_service=get_service,
        build_page_context=build_page_context,
        redirect_to_dm_content=redirect_to_dm_content,
    )
    app.register_blueprint(dm_content)

DM_CONTENT_SUBPAGE_LABELS = {
    "statblocks": "Statblocks",
    "player-wiki": "Player Wiki",
    "systems": "Systems",
    "staged-articles": "Staged Articles",
    "conditions": "Conditions",
}
_PLAYER_WIKI_PAGE_SIZE = 30

def normalize_dm_content_subpage(value: str, *, allow_default: bool = False) -> str:
    normalized = (value or "").strip().lower().replace("_", "-")
    if not normalized:
        return "statblocks" if allow_default else ""

    aliases = {
        "player-wiki": "player-wiki",
        "playerwiki": "player-wiki",
        "wiki": "player-wiki",
        "wiki-pages": "player-wiki",
        "player-wiki-pages": "player-wiki",
        "pages": "player-wiki",
        "system": "systems",
        "systems": "systems",
        "systems-management": "systems",
        "systems-settings": "systems",
        "source-management": "systems",
        "statblock": "statblocks",
        "statblocks": "statblocks",
        "staged-article": "staged-articles",
        "staged-articles": "staged-articles",
        "stagedarticles": "staged-articles",
        "condition": "conditions",
        "conditions": "conditions",
    }
    return aliases.get(normalized, "")

_DM_CONTENT_SUBPAGE_NORMALIZER = _capture_function_recipe(normalize_dm_content_subpage)


def stock_dm_content_subpage(value: str) -> str:
    if not _function_recipe_matches(_DM_CONTENT_SUBPAGE_NORMALIZER, normalize_dm_content_subpage):
        return ""
    return normalize_dm_content_subpage(value)


def build_dm_statblock_subsection_groups(statblocks) -> tuple[list[object], list[dict[str, object]]]:
    top_level_statblocks = []
    subsection_map = defaultdict(list)
    for statblock in statblocks:
        normalized_subsection = str(getattr(statblock, "subsection", "") or "").strip()
        if normalized_subsection:
            subsection_map[normalized_subsection].append(statblock)
            continue
        top_level_statblocks.append(statblock)

    top_level_statblocks.sort(key=lambda statblock: (statblock.title.lower(), statblock.id))
    subsection_groups = []
    for subsection_name in sorted(
        subsection_map,
        key=lambda subsection_name: subsection_sort_key("Statblocks", subsection_name),
    ):
        subsection_groups.append(
            {
                "name": subsection_name,
                "statblocks": sorted(
                    subsection_map[subsection_name],
                    key=lambda statblock: (statblock.title.lower(), statblock.id),
                ),
            }
        )
    return top_level_statblocks, subsection_groups


_DM_CONTENT_READERS = tuple(
    (kind, {name: _capture_function_recipe(vars(kind)[name]) for name in names})
    for kind, names in (
        (CampaignDMContentService, (
            "list_statblocks", "list_statblock_library", "get_statblock", "count_statblocks",
            "list_condition_definitions", "get_condition_definition", "count_condition_definitions",
        )),
        (CampaignDMContentStore, (
            "list_statblocks", "list_statblock_library", "get_statblock", "count_statblocks", "_map_statblock",
            "list_condition_definitions", "get_condition_definition", "count_condition_definitions", "_map_condition_definition",
        )),
    )
)


def _uses_native_dm_content_readers(service, methods, store_mapper):
    return (type(service) is CampaignDMContentService and "store" not in vars(CampaignDMContentService) and all(
        type(receiver) is kind
        and not {"__getattr__", "__getattribute__"} & vars(kind).keys()
        and all(name not in vars(receiver) and _function_recipe_matches(recipes[name], vars(kind).get(name))
                for name in (methods if kind is CampaignDMContentService else (*methods, store_mapper)))
        for receiver, (kind, recipes) in zip((service, vars(service).get("store")), _DM_CONTENT_READERS)
    ))


def _can_focus_dm_content_recovery(service, methods, mapper):
    if not _uses_native_dm_content_readers(service, methods, mapper):
        return False
    connection = get_db()
    return (type(connection) is _InstrumentedConnection and not connection.in_transaction
            and _snapshot_connection_supported(connection))


@read_snapshot
def _read_native_statblock_library(service, campaign_slug, selected_id, *, connection):
    entries = service.list_statblock_library(campaign_slug)
    selected = (
        service.get_statblock(campaign_slug, selected_id)
        if selected_id is not None and any(entry.id == selected_id for entry in entries)
        else None
    )
    return entries, selected


def _read_dm_statblock_library(service, campaign_slug, selected_id):
    if _uses_native_dm_content_readers(
        service, ("list_statblocks", "list_statblock_library", "get_statblock"), "_map_statblock",
    ):
        connection = get_db()
        if type(connection) is _InstrumentedConnection and _snapshot_connection_supported(connection):
            return _read_native_statblock_library(service, campaign_slug, selected_id, connection=connection)
    entries = service.list_statblocks(campaign_slug)
    return entries, next((entry for entry in entries if entry.id == selected_id), None)


def _requested_statblock_detail(can_manage_dm_content):
    if "edit_statblock" in request.args:
        if not can_manage_dm_content:
            abort(403)
        argument = "edit_statblock"
    elif "view_statblock" in request.args:
        argument = "view_statblock"
    else:
        return None, None
    statblock_id = request.args.get(argument, type=int)
    if statblock_id is None:
        abort(404)
    return statblock_id, argument


def build_dm_content_page_context(
    campaign_slug: str,
    *,
    load_campaign_context: Callable[..., Any],
    get_campaign_dm_content_service: Callable[..., Any],
    build_campaign_systems_control_context: Callable[..., Any],
    get_systems_service: Callable[..., Any],
    get_campaign_page_store: Callable[..., Any],
    get_campaign_session_service: Callable[..., Any],
    get_character_repository: Callable[..., Any],
    build_campaign_session_page_context: Callable[..., Any],
    normalize_session_article_form_mode: Callable[..., Any],
    read_staged_article_document: Callable[..., Any] | None = None,
    dm_content_subpage: str = "statblocks",
    dm_statblock_form_overrides=None,
    dm_condition_form_overrides=None,
    player_wiki_edit_record=None,
    player_wiki_form_data=None,
    custom_systems_edit_entry=None,
    custom_systems_entry_form_data=None,
    systems_import_form_data=None,
    systems_source_enablement_validation_active: bool = False,
    systems_entry_override_validation_active: bool = False,
) -> dict[str, object]:
    campaign = load_campaign_context(campaign_slug)
    dm_content_service = get_campaign_dm_content_service()
    can_manage_dm_content = can_manage_campaign_dm_content(campaign_slug)
    can_manage_content = can_manage_campaign_content(campaign_slug)
    can_manage_session = can_manage_campaign_session(campaign_slug)
    can_manage_systems = can_manage_campaign_systems(campaign_slug)
    normalized_subpage = normalize_dm_content_subpage(dm_content_subpage, allow_default=True)
    recovery = dm_content_recovery_read_request(campaign_slug)
    focused_recovery = False
    statblocks = []
    statblock_detail = None
    statblock_edit_id = None
    statblock_preview_id = None
    if normalized_subpage == "statblocks":
        selection, mode = None, None
        if request.endpoint == "campaign_dm_content_subpage_view" and request.method in {"GET", "HEAD"}:
            selection, mode = _requested_statblock_detail(can_manage_dm_content)
        elif dm_statblock_form_overrides:
            selection = next(iter(dm_statblock_form_overrides))
        if recovery and _can_focus_dm_content_recovery(
            dm_content_service, ("list_statblocks", "list_statblock_library", "get_statblock", "count_statblocks"),
            "_map_statblock",
        ):
            focused_recovery = True
            statblock_detail = dm_content_service.get_statblock(campaign_slug, selection) if selection is not None else None
            statblocks = [statblock_detail] if statblock_detail is not None else []
            statblock_count = dm_content_service.count_statblocks(campaign_slug)
        else:
            statblocks, statblock_detail = _read_dm_statblock_library(dm_content_service, campaign_slug, selection)
            statblock_count = len(statblocks)
        if mode is not None and statblock_detail is None:
            abort(404)
        if mode == "view_statblock":
            statblock_preview_id = selection
        else:
            statblock_edit_id = selection
    else:
        statblock_count = dm_content_service.count_statblocks(campaign_slug)
    top_level_statblocks, statblock_subsection_groups = build_dm_statblock_subsection_groups(statblocks)
    custom_conditions = []
    if normalized_subpage == "conditions" and recovery and _can_focus_dm_content_recovery(
        dm_content_service, ("list_condition_definitions", "get_condition_definition", "count_condition_definitions"),
        "_map_condition_definition",
    ):
        focused_recovery = True
        condition_id = request.view_args["condition_definition_id"]
        condition = (dm_content_service.get_condition_definition(campaign_slug, condition_id)
                     if 0 <= condition_id <= (1 << 63) - 1 else None)
        custom_conditions = [condition] if condition is not None else []
        condition_count = dm_content_service.count_condition_definitions(campaign_slug)
    elif normalized_subpage == "conditions":
        custom_conditions = dm_content_service.list_condition_definitions(campaign_slug)
        condition_count = len(custom_conditions)
    else:
        condition_count = dm_content_service.count_condition_definitions(campaign_slug)
    systems_management_context: dict[str, object] = {}
    systems_management_count = 0
    if can_manage_systems:
        if normalized_subpage == "systems":
            systems_management_context = build_campaign_systems_control_context(
                campaign_slug,
                return_to="dm-content-systems",
                active_nav="dm_content",
                custom_systems_edit_entry=custom_systems_edit_entry,
                custom_systems_entry_form_data=custom_systems_entry_form_data,
                systems_import_form_data=systems_import_form_data,
                systems_source_enablement_validation_active=(
                    systems_source_enablement_validation_active
                ),
                systems_entry_override_validation_active=(
                    systems_entry_override_validation_active
                ),
            )
            systems_management_count = int(systems_management_context.get("systems_management_count") or 0)
        else:
            systems_management_count = get_systems_service().count_management_sources(campaign_slug)
    player_wiki_pages = []
    player_wiki_pagination = {"page": 1, "total_pages": 1, "match_count": 0}
    player_wiki_form = None
    player_wiki_editor_open = False
    player_wiki_advanced_open = False
    player_wiki_image_reselection_required = False
    player_wiki_page_count = len(campaign.pages) if can_manage_content else 0
    player_wiki_query = request.args.get("q", "").strip()
    from .committed_publication import dm_content_campaign_read_request

    wiki_recovery = (normalized_subpage == "player-wiki" and player_wiki_form_data is not None
                     and manager_edit_recovery_active(campaign_slug))
    if wiki_recovery and can_manage_content:
        player_wiki_page_count = manager_wiki_page_count(campaign)
    player_wiki_catalog = not wiki_recovery and not (
        player_wiki_form_data is not None
        and request.endpoint == "campaign_dm_content_new_player_wiki_page_from_session_article"
        and dm_content_campaign_read_request(campaign_slug)
    )
    if not player_wiki_catalog:
        player_wiki_pagination["page"] = max(1, request.args.get("page", 1, type=int))
    if can_manage_content and normalized_subpage == "player-wiki" and player_wiki_catalog:
        page_store = get_campaign_page_store()
        catalog = manager_wiki_catalog(campaign, page_store)
        player_wiki_records = catalog if catalog is not None else list_campaign_page_files(campaign, page_store=page_store)
        player_wiki_page_count = len(player_wiki_records)
        query = player_wiki_query.lower()
        matching_records = sorted(
            (record for record in player_wiki_records if not query or query in dm_player_wiki_search_text(record)),
            key=lambda record: (str(record.page.title).casefold(), str(record.page_ref).casefold()),
        )
        matching_records.sort(key=lambda record: str(record.updated_at), reverse=True)
        match_count = len(matching_records)
        total_pages = max(1, (match_count + _PLAYER_WIKI_PAGE_SIZE - 1) // _PLAYER_WIKI_PAGE_SIZE)
        requested_page = request.args.get("page", type=int)
        if requested_page is None and player_wiki_edit_record is not None:
            requested_page = next(
                (index // _PLAYER_WIKI_PAGE_SIZE + 1 for index, record in enumerate(matching_records)
                 if record.page_ref == player_wiki_edit_record.page_ref),
                1,
            )
        page_number = min(total_pages, max(1, requested_page or 1))
        start = (page_number - 1) * _PLAYER_WIKI_PAGE_SIZE
        selected_records = matching_records[start:start + _PLAYER_WIKI_PAGE_SIZE]
        player_wiki_pagination = {"page": page_number, "total_pages": total_pages, "match_count": match_count}
        if selected_records:
            source_links = None
            if catalog is not None:
                selected_records = materialize_manager_wiki_cards(campaign, page_store, selected_records)
                source_links = manager_wiki_source_links(campaign)
            player_wiki_removal_safety = build_dm_player_wiki_removal_safety_index(
                campaign_slug,
                campaign,
                selected_records if source_links is not None else player_wiki_records,
                session_articles=get_campaign_session_service().list_article_provenance(campaign_slug),
                character_records=get_character_repository().list_character_page_reference_records(campaign_slug),
                target_page_refs={record.page_ref for record in selected_records},
                **({"source_links": source_links} if source_links is not None else {}),
            )
            for record in selected_records:
                page_summary = build_dm_player_wiki_page_summary(
                    campaign, record, removal_safety=player_wiki_removal_safety.get(record.page_ref),
                )
                page_summary["updated_at"] = record.updated_at
                player_wiki_pages.append(page_summary)
    if can_manage_content and normalized_subpage == "player-wiki":
        player_wiki_form = build_dm_player_wiki_form(
            campaign,
            record=player_wiki_edit_record,
            form_data=player_wiki_form_data,
        )
        player_wiki_editor_open = (
            player_wiki_edit_record is not None or player_wiki_form_data is not None
        )
        player_wiki_advanced_open = player_wiki_form_data is not None
        image_file = request.files.get("image_file")
        player_wiki_image_reselection_required = bool(
            player_wiki_form_data is not None
            and image_file is not None
            and str(image_file.filename or "").strip()
        )
    staged_article_count = 0
    staged_articles = []
    staged_selected_article_id = None
    session_article_form_mode = normalize_session_article_form_mode(
        request.args.get("article_mode", "manual")
    )
    active_session = None
    chat_is_open = False
    if can_manage_session:
        if normalized_subpage == "staged-articles":
            session_context = read_staged_article_document(campaign_slug) if read_staged_article_document is not None else None
            if session_context is None:
                session_context = build_campaign_session_page_context(
                    campaign_slug, session_subpage="dm", panel_scope="dm:staged",
                    include_character_navigation=False,
                )
            staged_articles = list(session_context["staged_articles"] or [])
            staged_selected_article_id = session_context.get("staged_selected_article_id")
            focused_recovery = "staged_recovery_count" in session_context
            staged_article_count = session_context.get("staged_recovery_count", len(staged_articles))
            session_article_form_mode = str(session_context["session_article_form_mode"] or "manual")
            active_session = session_context["active_session"]
            chat_is_open = bool(session_context["chat_is_open"])
        else:
            staged_article_count = get_campaign_session_service().count_staged_articles(campaign_slug)

    dm_content_subpages = []
    for subpage_key, label in DM_CONTENT_SUBPAGE_LABELS.items():
        if subpage_key == "player-wiki" and not can_manage_content:
            continue
        if subpage_key == "systems" and not can_manage_systems:
            continue
        if subpage_key == "staged-articles" and not can_manage_session:
            continue
        count = 0
        if subpage_key == "player-wiki":
            count = player_wiki_page_count
        elif subpage_key == "systems":
            count = systems_management_count
        elif subpage_key == "statblocks":
            count = statblock_count
        elif subpage_key == "staged-articles":
            count = staged_article_count
        else:
            count = condition_count
        dm_content_subpages.append(
            {
                "key": subpage_key,
                "label": label,
                "count": count,
                "is_active": subpage_key == normalized_subpage,
                "href": url_for(
                    "campaign_dm_content_subpage_view",
                    campaign_slug=campaign.slug,
                    dm_content_subpage=subpage_key,
                ),
            }
        )

    return {
        "campaign": campaign,
        "dm_content_system_supported": supports_dnd5e_statblock_upload(campaign.system),
        "dm_statblocks": statblocks,
        "dm_statblock_top_level": top_level_statblocks,
        "dm_statblock_subsection_groups": statblock_subsection_groups,
        "dm_statblock_show_subsections": bool(statblock_subsection_groups),
        "dm_statblock_detail": statblock_detail,
        "dm_statblock_edit_id": statblock_edit_id,
        "dm_statblock_preview_id": statblock_preview_id,
        "dm_statblock_query": request.args.get("statblock_q", ""),
        "dm_statblock_form_overrides": dm_statblock_form_overrides or {},
        "custom_condition_definitions": custom_conditions,
        "dm_condition_form_overrides": dm_condition_form_overrides or {},
        "can_manage_dm_content": can_manage_dm_content,
        "can_manage_content": can_manage_content,
        "can_manage_session": can_manage_session,
        "can_manage_systems": can_manage_systems,
        "dm_content_subpage": normalized_subpage,
        "dm_content_subpage_label": DM_CONTENT_SUBPAGE_LABELS[normalized_subpage],
        "dm_content_focused_recovery": focused_recovery,
        "dm_content_subpages": dm_content_subpages,
        "player_wiki_pages": player_wiki_pages,
        "player_wiki_page_count": player_wiki_page_count,
        "player_wiki_catalog": player_wiki_catalog,
        "player_wiki_pagination": player_wiki_pagination,
        "player_wiki_query": player_wiki_query,
        "player_wiki_section_choices": list_section_choices(),
        "player_wiki_form": player_wiki_form
        if player_wiki_form is not None
        else build_dm_player_wiki_form(campaign),
        "player_wiki_edit_record": player_wiki_edit_record,
        "player_wiki_editor_open": player_wiki_editor_open,
        "player_wiki_advanced_open": player_wiki_advanced_open,
        "player_wiki_image_reselection_required": (
            player_wiki_image_reselection_required
        ),
        "staged_articles": staged_articles,
        "staged_selected_article_id": staged_selected_article_id,
        "staged_article_count": staged_article_count,
        "session_article_form_mode": session_article_form_mode,
        "active_session": active_session,
        "chat_is_open": chat_is_open,
        "active_nav": "dm_content",
        **systems_management_context,
    }


def register_dm_content_page_routes(
    app,
    *,
    build_campaign_dm_content_page_context: Callable[..., Any],
    create_session_article_from_request: Callable[..., Any],
    update_session_article_from_request: Callable[..., Any],
    get_campaign_session_service: Callable[..., Any],
    redirect_to_campaign_dm_content: Callable[..., Any],
    normalize_session_article_form_mode: Callable[..., Any],
    read_campaign: Callable = lambda view: view,
) -> None:
    @app.get("/campaigns/<campaign_slug>/dm-content")
    @campaign_scope_access_required("dm_content")
    def campaign_dm_content_view(campaign_slug: str):
        context = build_campaign_dm_content_page_context(campaign_slug, dm_content_subpage="statblocks")
        return render_template("dm_content.html", **context)

    @app.get("/campaigns/<campaign_slug>/dm-content/<dm_content_subpage>")
    @read_campaign
    @campaign_scope_access_required("dm_content")
    def campaign_dm_content_subpage_view(campaign_slug: str, dm_content_subpage: str):
        normalized_subpage = normalize_dm_content_subpage(dm_content_subpage)
        if not normalized_subpage:
            abort(404)
        if normalized_subpage == "systems" and not can_manage_campaign_systems(campaign_slug):
            abort(403)
        context = build_campaign_dm_content_page_context(
            campaign_slug,
            dm_content_subpage=normalized_subpage,
        )
        if normalized_subpage == "statblocks" and "dm_statblock_detail" not in context:
            selection, mode = _requested_statblock_detail(context["can_manage_dm_content"])
            if mode is not None:
                detail = next((item for item in context["dm_statblocks"] if item.id == selection), None)
                if detail is None:
                    abort(404)
                context["dm_statblock_detail"] = detail
                context["dm_statblock_edit_id" if mode == "edit_statblock" else "dm_statblock_preview_id"] = selection
        return render_template("dm_content.html", **context)

    @app.post("/campaigns/<campaign_slug>/dm-content/staged-articles")
    @campaign_scope_access_required("dm_content")
    def campaign_dm_content_create_staged_article(campaign_slug: str):
        if not can_manage_campaign_session(campaign_slug):
            abort(403)

        user = get_current_user()
        if user is None:
            abort(403)

        article_mode = normalize_session_article_form_mode(request.form.get("article_mode", "manual"))
        source_kind = ""
        try:
            _, article_mode, source_kind, legacy_image_omitted = (
                create_session_article_from_request(
                    campaign_slug,
                    created_by_user_id=user.id,
                )
            )
        except CampaignSessionValidationError as exc:
            flash(str(exc), "error")
        else:
            if article_mode == "wiki":
                if source_kind == SESSION_ARTICLE_SOURCE_KIND_SYSTEMS:
                    flash("Systems entry added to staged articles.", "success")
                else:
                    message = "Published wiki page added to staged articles."
                    if legacy_image_omitted:
                        message += f" {LEGACY_WIKI_IMAGE_OMISSION_NOTICE}"
                    flash(message, "success")
            else:
                flash("Staged article added to the session reveal queue.", "success")

        return redirect_to_campaign_dm_content(
            campaign_slug,
            article_mode=article_mode,
            subpage="staged-articles",
            anchor="dm-content-staged-article-store",
        )

    @app.post("/campaigns/<campaign_slug>/dm-content/staged-articles/<int:article_id>")
    @_dm_content_edit_required(manage_session=True)
    def campaign_dm_content_update_staged_article(campaign_slug: str, article_id: int):
        user = get_current_user()
        if user is None:
            abort(403)

        try:
            update_session_article_from_request(
                campaign_slug,
                article_id,
                updated_by_user_id=user.id,
            )
        except CampaignSessionValidationError as exc:
            with dm_content_form_read(campaign_slug, recovery=True):
                flash(str(exc), "error")
                context = build_campaign_dm_content_page_context(campaign_slug, dm_content_subpage="staged-articles")
                if context.get("dm_content_focused_recovery") and context["staged_articles"]:
                    context["dm_content_staged_saved_article"] = context["staged_articles"][0].copy()
                retain_session_article_draft(context, article_id, request.form, str(exc))
                status = 409 if isinstance(exc, SessionArticleEditConflictError) else 400
                return render_template("dm_content.html", **context), status
        else:
            flash("Staged article updated.", "success")

        return redirect_to_campaign_dm_content(
            campaign_slug,
            subpage="staged-articles",
            anchor="dm-content-staged-articles-queue",
        )

    @app.post("/campaigns/<campaign_slug>/dm-content/staged-articles/<int:article_id>/delete")
    @campaign_scope_access_required("dm_content")
    def campaign_dm_content_delete_staged_article(campaign_slug: str, article_id: int):
        if not can_manage_campaign_session(campaign_slug):
            abort(403)

        user = get_current_user()
        if user is None:
            abort(403)

        try:
            get_campaign_session_service().delete_article(
                campaign_slug,
                article_id,
                expected_article_id=request.form.get("article_id", ""),
                expected_status="staged" if request.form.get("expected_status") == "staged" else "",
                base_token=request.form.get("base_token", ""),
                updated_by_user_id=user.id,
            )
        except CampaignSessionValidationError as exc:
            flash(str(exc), "error")
        else:
            flash("Staged article deleted from the session reveal queue.", "success")

        return redirect_to_campaign_dm_content(
            campaign_slug,
            subpage="staged-articles",
            anchor="dm-content-staged-articles-queue",
        )
