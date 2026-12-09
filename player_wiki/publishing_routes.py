from __future__ import annotations

from collections import defaultdict
from functools import wraps
from hashlib import sha256
from inspect import getattr_static
from io import BytesIO
from pathlib import Path
from types import MethodType
from typing import Any, Callable, NoReturn

from flask import Blueprint, abort, current_app, flash, g, make_response, redirect, render_template, request, send_file, url_for

from werkzeug.security import safe_join

from ._native_read_policy import _capture_function_recipe, _function_recipe_matches
from .asset_delivery import (
    open_selected_asset, resolve_campaign_asset_file, send_legacy_campaign_asset, verify_selected_asset,
)
from .auth import (
    can_access_campaign_scope,
    can_manage_campaign_content,
    can_manage_campaign_session,
    campaign_scope_access_required,
    get_auth_store,
    get_current_user,
    get_repository_store,
)
from .campaign_content_service import CampaignContentError, get_campaign_page_file, validated_campaign_asset_media_type
from .campaign_wiki_safety import build_dm_player_wiki_page_summary
from .committed_publication import (
    active as committed_publication_active, dm_content_campaign_read_request, dm_content_form_read,
    manager_edit_recovery_request, read_snapshot,
)
from .committed_publication import revision as committed_source_revision
from .input_limits import MAX_INGRESS_FILE_BYTES
from .incident_diagnostics import access_decision
from .manager_content_read import manager_edit_recovery_active
from .managed_wiki_images import (
    MANAGED_WIKI_IMAGE_ROOT,
    committed_wiki_page_image,
    is_canonical_managed_wiki_image_ref,
    is_managed_wiki_asset_target,
    is_visible_managed_wiki_image,
    managed_wiki_image_path,
)
from .models import Campaign, subsection_sort_key
from .player_wiki_reconciliation import PlayerWikiStalePageConflict
from .publishing_mutations import (
    PlayerWikiFormInput,
    PlayerWikiDeleteInput,
    PlayerWikiMutationDependencies,
    RawPlayerWikiImageInput,
    build_dm_player_wiki_session_article_form_data,
    create_player_wiki_page,
    delete_player_wiki_page,
    update_player_wiki_page,
    unpublish_player_wiki_page,
)
from .repository import Repository, render_campaign_page_markdown
from .repository_store import (
    RepositoryStore, committed_asset_campaign, has_reusable_committed_campaign_facts, manager_campaign_read,
    public_wiki_read, reuse_committed_campaign_facts,
)
from .request_lifecycle import WikiPageUnavailable
from .session_article_publisher import find_published_page_for_session_article
from .session_staged_read import native_session_article_connection, read_article_prefill


publishing = Blueprint("publishing", __name__)


def build_section_view_context(
    repository: Any,
    campaign_slug: str,
    section_slug: str,
) -> dict[str, Any] | None:
    campaign = repository.get_campaign(campaign_slug)
    if campaign is None:
        return None

    pages = repository.get_section_pages(campaign_slug, section_slug)
    if not pages:
        return None

    top_level_pages = [page for page in pages if not page.subsection]
    subsection_groups: dict[str, list[Any]] = defaultdict(list)
    for page in pages:
        if page.subsection:
            subsection_groups[page.subsection].append(page)

    ordered_subsection_groups = [
        (subsection_name, subsection_groups[subsection_name])
        for subsection_name in sorted(
            subsection_groups,
            key=lambda subsection_name: subsection_sort_key(pages[0].section, subsection_name),
        )
    ]
    return {
        "campaign": campaign,
        "section_name": pages[0].section,
        "pages": pages,
        "top_level_pages": top_level_pages,
        "subsection_groups": ordered_subsection_groups,
        "subsection_group_keys": {
            name: sha256(name.encode("utf-8")).hexdigest() for name in subsection_groups
        },
        "show_subsections": bool(subsection_groups),
        "active_nav": "wiki",
    }


def build_page_view_context(
    repository: Any,
    campaign_slug: str,
    page_slug: str,
    *,
    build_asset_url: Callable[[Any, str], str],
) -> dict[str, Any] | None:
    campaign = repository.get_campaign(campaign_slug)
    if campaign is None:
        return None

    page = repository.get_page(campaign_slug, page_slug)
    if page is None:
        return None

    backlinks = repository.get_backlinks(campaign_slug, page_slug)
    body_html = repository.get_page_body_html(campaign_slug, page_slug)
    if body_html is None:
        return None

    page_image_url = None
    committed_image, media_type = committed_wiki_page_image(campaign, page)
    if media_type is not None or (
        not committed_image and page.image_path and resolve_campaign_asset_file(campaign, page.image_path) is not None
    ):
        page_image_url = build_asset_url(campaign, page.image_path)

    return {
        "campaign": campaign,
        "page": page,
        "body_html": body_html,
        "page_image_url": page_image_url,
        "backlinks": backlinks,
        "active_nav": "wiki",
    }


def _get_repository() -> Any:
    return current_app.extensions["repository_store"].get()


_NATIVE_ASSET_REPOSITORY = _get_repository
_NATIVE_REPOSITORY_GET = RepositoryStore.get
_NATIVE_REPOSITORY_REFRESH = RepositoryStore.refresh_from_database
_NATIVE_REPOSITORY_CAMPAIGN = Repository.get_campaign


def _native_bound_method(method, owner, implementation) -> bool:
    return type(method) is MethodType and method.__self__ is owner and method.__func__ is implementation


def _native_method_declaration(owner, name: str, implementation) -> bool:
    return name not in vars(owner) and getattr_static(type(owner), name, None) is implementation


def _native_asset_repository(store) -> bool:
    # Provider discovery must not call a configured descriptor.
    return (
        _get_repository is _NATIVE_ASSET_REPOSITORY
        and type(store) is RepositoryStore
        and _native_method_declaration(store, "get", _NATIVE_REPOSITORY_GET)
        and _native_method_declaration(store, "refresh_from_database", _NATIVE_REPOSITORY_REFRESH)
        and getattr_static(Repository, "get_campaign", None) is _NATIVE_REPOSITORY_CAMPAIGN
    )


def _load_campaign(campaign_slug: str) -> Any:
    campaign = _get_repository().get_campaign(campaign_slug)
    if campaign is None:
        abort(404)
    return campaign


def _get_page_record(campaign: Any, page_ref: str, *, allow_missing: bool = False) -> Any:
    try:
        record = get_campaign_page_file(
            campaign,
            page_ref,
            page_store=current_app.extensions["campaign_page_store"],
        )
    except (CampaignContentError, ValueError):
        abort(404)
    if record is None and not allow_missing:
        abort(404)
    return record


@read_snapshot
def _get_edit_page_record(campaign: Any, page_ref: str, *, allow_missing: bool = False) -> Any:
    """Read the form data and its committed generation in one SQLite snapshot."""
    record = _get_page_record(campaign, page_ref, allow_missing=allow_missing)
    if record is not None:
        record.committed_revision = committed_source_revision(campaign.slug, "page", record.page_ref)
    return record


def _mutation_dependencies() -> PlayerWikiMutationDependencies:
    return PlayerWikiMutationDependencies(
        page_store=current_app.extensions["campaign_page_store"],
        session_service=current_app.extensions["campaign_session_service"],
        character_repository=current_app.extensions["character_repository"],
        refresh_repository=current_app.extensions["repository_store"].refresh,
        write_audit_event=get_auth_store().write_audit_event,
        reconciler=current_app.extensions["player_wiki_reconciler"],
    )


def _build_dm_content_context(campaign_slug: str, **kwargs: Any) -> dict[str, object]:
    return current_app.extensions["publishing_dm_content_context_builder"](campaign_slug, **kwargs)


def _render_wiki_edit_recovery(campaign_slug, *, form_data, error, existing_record=None, stale_page_ref=None,
                               saved_campaign=None):
    if manager_edit_recovery_request(campaign_slug):
        if not can_access_campaign_scope(campaign_slug, "dm_content"):
            abort(404)
        if not can_manage_campaign_content(campaign_slug):
            abort(403)
        if (request.endpoint == "campaign_dm_content_create_player_wiki_page"
                and form_data.source_session_article_id.strip() and not can_manage_campaign_session(campaign_slug)):
            abort(403)
    if stale_page_ref is not None:
        current_campaign = _load_campaign(campaign_slug) if manager_edit_recovery_active(campaign_slug) else saved_campaign
        existing_record = _get_edit_page_record(current_campaign, stale_page_ref, allow_missing=True)
    else:
        flash(error, "error")
    context = _build_dm_content_context(
        campaign_slug, dm_content_subpage="player-wiki",
        player_wiki_edit_record=existing_record, player_wiki_form_data=form_data.as_mapping(),
    )
    if stale_page_ref is None:
        return render_template("dm_content.html", **context), 400
    context["player_wiki_edit_conflict"] = error
    response = make_response(render_template("dm_content.html", **context), 409)
    response.headers["Cache-Control"] = "private, no-store"
    return response


def _recover_wiki_edit(campaign_slug, **kwargs):
    recover = current_app.extensions.get("_publishing_edit_recovery_reader", _render_wiki_edit_recovery)
    return recover(campaign_slug, **kwargs)


def _wiki_edit_required(view):
    @campaign_scope_access_required("dm_content")
    def authorize(campaign_slug):
        if not can_manage_campaign_content(campaign_slug):
            abort(403)

    @wraps(view)
    def edit(campaign_slug, **kwargs):
        with dm_content_form_read(campaign_slug):
            refused = authorize(campaign_slug=campaign_slug)
        if refused is not None:
            return refused
        return view(campaign_slug, **kwargs)

    return edit


def _parse_player_wiki_form() -> PlayerWikiFormInput:
    generations = request.form.getlist("expected_generation")
    return PlayerWikiFormInput(
        title=str(request.form.get("title") or ""),
        slug_leaf=str(request.form.get("slug_leaf") or ""),
        section=str(request.form.get("section") or ""),
        page_type=str(request.form.get("page_type") or ""),
        subsection=str(request.form.get("subsection") or ""),
        summary=str(request.form.get("summary") or ""),
        aliases=str(request.form.get("aliases") or ""),
        display_order=str(request.form.get("display_order") or ""),
        reveal_after_session=str(request.form.get("reveal_after_session") or ""),
        source_ref=str(request.form.get("source_ref") or ""),
        image=str(request.form.get("image") or ""),
        image_alt=str(request.form.get("image_alt") or ""),
        image_caption=str(request.form.get("image_caption") or ""),
        body_markdown=str(request.form.get("body_markdown") or ""),
        published=str(request.form.get("published") or ""),
        source_session_article_id=str(request.form.get("source_session_article_id") or ""),
        expected_generation=generations[0] if len(generations) == 1 else "",
    )


def _capture_player_wiki_image() -> RawPlayerWikiImageInput | None:
    upload = request.files.get("image_file")
    if upload is None:
        return None
    stream = getattr(upload, "stream", upload)
    data_blob = stream.read(MAX_INGRESS_FILE_BYTES + 1)
    declared_length = getattr(upload, "content_length", None)
    try:
        normalized_declared_length = int(declared_length) if declared_length is not None else None
    except (TypeError, ValueError):
        normalized_declared_length = None
    return RawPlayerWikiImageInput(
        filename=str(getattr(upload, "filename", "") or ""),
        data_blob=data_blob,
        declared_length=normalized_declared_length,
    )


def _parse_player_wiki_delete_form() -> PlayerWikiDeleteInput:
    return PlayerWikiDeleteInput(
        confirm_delete=str(request.form.get("confirm_delete") or ""),
    )


def _player_wiki_result_args() -> dict[str, str | int | None]:
    page = request.args.get("page", type=int)
    return {"q": request.args.get("q", "").strip() or None, "page": max(1, page) if page is not None else None}


def _redirect_to_player_wiki(campaign_slug: str, *, anchor: str | None = None, **result_args):
    return redirect(
        url_for(
            "campaign_dm_content_subpage_view",
            campaign_slug=campaign_slug,
            dm_content_subpage="player-wiki",
            _anchor=anchor,
            **result_args,
        )
    )


def campaign_asset(campaign_slug: str, asset_path: str):
    if _native_asset_repository(get_repository_store()) and committed_publication_active():
        response = _read_committed_campaign_asset(campaign_slug, asset_path)
        if response is not None:
            return response
    return _serve_campaign_asset(campaign_slug, asset_path)


@read_snapshot
def _read_committed_campaign_asset(campaign_slug: str, asset_path: str):
    # The configured root and the access checks must see the same committed campaign.
    store = get_repository_store()
    with reuse_committed_campaign_facts(store, campaign_slug) as admitted:
        if admitted:
            campaign = _committed_asset_campaign(store, campaign_slug)
            if campaign is not None:
                return _serve_campaign_asset(campaign_slug, asset_path, campaign=campaign)
            return _serve_campaign_asset(campaign_slug, asset_path)
    return None


def _committed_asset_campaign(store, campaign_slug):
    if (_legacy_campaign_asset is not _NATIVE_LEGACY_CAMPAIGN_ASSET
            or not all(_function_recipe_matches(recipe, globals().get(name))
                       for name, recipe in _ASSET_CONTEXT_PROVIDERS)):
        return None
    return committed_asset_campaign(store, campaign_slug)


def _serve_campaign_asset(campaign_slug: str, asset_path: str, *, campaign: Campaign | None = None):
    selected = campaign
    if campaign is None:
        repository = _get_repository()
        get_campaign = repository.get_campaign
        campaign = get_campaign(campaign_slug)
        if type(repository) is Repository and _native_bound_method(get_campaign, repository, _NATIVE_REPOSITORY_CAMPAIGN):
            selected = campaign
    if asset_path.strip().replace("\\", "/").strip("/").split("/", 1)[0].casefold() == "wiki-managed":
        g.managed_wiki_asset_request = True
    if campaign is None:
        abort(404)

    if is_managed_wiki_asset_target(campaign.assets_dir, asset_path):
        g.managed_wiki_asset_request = True
        is_content_manager = can_manage_campaign_content(campaign_slug)
        if not is_content_manager and not can_access_campaign_scope(campaign_slug, "wiki"):
            access_decision("deny", "hidden", scope="wiki")
            abort(404)
        access_decision("allow", scope="content" if is_content_manager else "wiki")
        from .committed_publication import active, image_payload
        if active():
            payload = image_payload(campaign_slug, asset_path, manager=is_content_manager)
            if payload is None:
                if not is_content_manager:
                    abort(404)
                try:
                    draft = managed_wiki_image_path(campaign.assets_dir, asset_path)
                except CampaignContentError:
                    abort(404)
                return _send_managed_campaign_asset(campaign, asset_path, draft)
            data, media = payload
            response = send_file(BytesIO(data), mimetype=media, download_name=Path(asset_path).name, conditional=False)
            response.headers["Cache-Control"] = "private, no-store"
            return response
        try:
            asset_file = managed_wiki_image_path(campaign.assets_dir, asset_path)
        except CampaignContentError:
            abort(404)
        if (not is_content_manager
            and not is_visible_managed_wiki_image(campaign_slug, campaign.current_session, asset_path)
        ):
            abort(404)
        return _send_managed_campaign_asset(campaign, asset_path, asset_file)

    return _legacy_campaign_asset(campaign_slug=campaign_slug, asset_path=asset_path, campaign=selected)


@campaign_scope_access_required("wiki")
def _legacy_campaign_asset(campaign_slug: str, asset_path: str, campaign: Campaign | None):
    store = get_repository_store()
    if (
        campaign is None
        or not _native_asset_repository(store)
        or not has_reusable_committed_campaign_facts(store, campaign_slug)
    ):
        campaign = _get_repository().get_campaign(campaign_slug)
    if campaign is None:
        abort(404)

    try:
        assets_root = Path(campaign.assets_dir).resolve()
        asset_file = resolve_campaign_asset_file(campaign, asset_path, _assets_root=assets_root)
        if asset_file is None:
            abort(404)
        selected = asset_file.relative_to(assets_root)
        if not selected.parts:
            abort(404)
        if selected.parts[0].casefold() == MANAGED_WIKI_IMAGE_ROOT:
            g.managed_wiki_asset_request = True
            access_decision("deny", "hidden", scope="wiki")
            abort(404)
        # Match the filename supplied by the existing directory sender to Flask's cache hook.
        cache_filename = safe_join(str(asset_file.parent), asset_file.name)
        if cache_filename is None:
            abort(404)
        return send_legacy_campaign_asset(asset_file, cache_filename=cache_filename)
    except (OSError, RuntimeError, ValueError):
        abort(404)


def _send_managed_campaign_asset(campaign: Any, asset_ref: str, selected_path: Path):
    """Read the selected original path with a final ancestry and inode check."""
    try:
        path = managed_wiki_image_path(campaign.assets_dir, asset_ref)
        if path != selected_path:
            abort(404)
        stream, selected = open_selected_asset(path)
        with stream:
            if selected.st_size > MAX_INGRESS_FILE_BYTES:
                abort(404)
            data = stream.read(MAX_INGRESS_FILE_BYTES + 1)
            managed_wiki_image_path(campaign.assets_dir, asset_ref)
            verify_selected_asset(path, stream, selected)
            managed_wiki_image_path(campaign.assets_dir, asset_ref)
            if len(data) != selected.st_size:
                abort(404)
    except (CampaignContentError, OSError, RuntimeError):
        abort(404)
    media_type = validated_campaign_asset_media_type(path, data_blob=data)
    if media_type is None:
        g.restrict_campaign_asset_csp = True
    response = send_file(
        BytesIO(data), mimetype=media_type or "application/octet-stream",
        as_attachment=media_type is None, download_name=path.name, conditional=False,
    )
    response.headers["Cache-Control"] = "private, no-store"
    return response


_NATIVE_LEGACY_CAMPAIGN_ASSET = _legacy_campaign_asset
_ASSET_CONTEXT_PROVIDERS = tuple(
    (name, _capture_function_recipe(globals()[name]))
    for name in ("_get_repository", "get_repository_store", "_serve_campaign_asset", "_send_managed_campaign_asset",
                 "resolve_campaign_asset_file", "is_managed_wiki_asset_target")
)


def _abort_unavailable_wiki(campaign_slug: str) -> NoReturn:
    # Called after Wiki admission. The campaign home has its own scope check.
    if can_access_campaign_scope(campaign_slug, "campaign"):
        raise WikiPageUnavailable(url_for("campaign_view", campaign_slug=campaign_slug))
    abort(404)


@public_wiki_read(lambda: _get_repository is _NATIVE_ASSET_REPOSITORY)
@campaign_scope_access_required("wiki")
def section_view(campaign_slug: str, section_slug: str):
    context = build_section_view_context(_get_repository(), campaign_slug, section_slug)
    if context is None:
        _abort_unavailable_wiki(campaign_slug)
    return render_template("section.html", **context)


@public_wiki_read(lambda: _get_repository is _NATIVE_ASSET_REPOSITORY)
@campaign_scope_access_required("wiki")
def page_view(campaign_slug: str, page_slug: str):
    repository = _get_repository()
    redirect_slug = repository.get_page_redirect(campaign_slug, page_slug)
    if redirect_slug is not None:
        return redirect(
            url_for(
                "page_view",
                campaign_slug=campaign_slug,
                page_slug=redirect_slug,
            ),
            code=308,
        )

    context = build_page_view_context(
        repository,
        campaign_slug,
        page_slug,
        build_asset_url=lambda campaign, asset_path: url_for(
            "campaign_asset",
            campaign_slug=campaign.slug,
            asset_path=asset_path,
        ),
    )
    if context is None:
        _abort_unavailable_wiki(campaign_slug)
    return render_template("page.html", **context)


@campaign_scope_access_required("dm_content")
def campaign_dm_content_edit_player_wiki_page(campaign_slug: str, page_ref: str):
    if not can_manage_campaign_content(campaign_slug):
        abort(403)
    campaign = _load_campaign(campaign_slug)
    record = _get_edit_page_record(campaign, page_ref)
    context = _build_dm_content_context(
        campaign_slug,
        dm_content_subpage="player-wiki",
        player_wiki_edit_record=record,
    )
    return render_template("dm_content.html", **context)


@manager_campaign_read
@read_snapshot
@campaign_scope_access_required("dm_content")
def campaign_dm_content_preview_player_wiki_page(campaign_slug: str, page_ref: str):
    if not can_manage_campaign_content(campaign_slug):
        abort(403)
    campaign = _load_campaign(campaign_slug)
    record = _get_page_record(campaign, page_ref)
    page = record.page
    if campaign.is_page_visible(page) or page.is_deprecated_wiki_overview:
        abort(404)

    image_url = None
    if page.image_path:
        if is_managed_wiki_asset_target(campaign.assets_dir, page.image_path):
            has_image = is_canonical_managed_wiki_image_ref(page.image_path)
        else:
            has_image = resolve_campaign_asset_file(campaign, page.image_path) is not None
        if has_image:
            image_url = url_for("campaign_asset", campaign_slug=campaign.slug, asset_path=page.image_path)

    result_args = _player_wiki_result_args()
    return render_template(
        "wiki_page_preview.html",
        campaign=campaign,
        page=page,
        page_image_url=image_url,
        body_html=render_campaign_page_markdown(campaign, record.body_markdown),
        page_ref=record.page_ref,
        player_wiki_query=result_args["q"] or "",
        player_wiki_result_page=result_args["page"],
        active_nav="dm_content",
    )


_ARTICLE_PREFILL_FORM = _capture_function_recipe(build_dm_player_wiki_session_article_form_data)


@campaign_scope_access_required("dm_content")
def campaign_dm_content_new_player_wiki_page_from_session_article(campaign_slug: str, article_id: int):
    if not can_manage_campaign_content(campaign_slug) or not can_manage_campaign_session(campaign_slug):
        abort(403)
    campaign = _load_campaign(campaign_slug)
    session_service = current_app.extensions["campaign_session_service"]
    connection = (
        native_session_article_connection(session_service)
        if dm_content_campaign_read_request(campaign_slug)
        and _function_recipe_matches(_ARTICLE_PREFILL_FORM, build_dm_player_wiki_session_article_form_data)
        else None
    )
    if connection is None:
        article = session_service.get_article(campaign_slug, article_id)
    else:
        article, article_image = read_article_prefill(session_service, campaign_slug, article_id, connection=connection)
    if article is None:
        abort(404)
    existing_page = find_published_page_for_session_article(campaign, article_id)
    if existing_page is not None:
        flash("This session article already has a wiki page. Edit the published page here.", "info")
        return redirect(
            url_for(
                "campaign_dm_content_edit_player_wiki_page",
                campaign_slug=campaign_slug,
                page_ref=existing_page.route_slug,
                _anchor="dm-content-player-wiki-editor",
                **_player_wiki_result_args(),
            )
        )
    if connection is None:
        article_image = session_service.get_article_image(campaign_slug, article_id)
    context = _build_dm_content_context(
        campaign_slug,
        dm_content_subpage="player-wiki",
        player_wiki_form_data=build_dm_player_wiki_session_article_form_data(
            campaign,
            article,
            article_image=article_image,
        ),
    )
    context["player_wiki_session_prefill"] = True
    return render_template("dm_content.html", **context)


@_wiki_edit_required
def campaign_dm_content_create_player_wiki_page(campaign_slug: str):
    user = get_current_user()
    if user is None:
        abort(403)
    with dm_content_form_read(campaign_slug):
        campaign = _load_campaign(campaign_slug)
        form_data = _parse_player_wiki_form()
        if form_data.source_session_article_id.strip() and not can_manage_campaign_session(campaign_slug):
            abort(403)
    image_upload = _capture_player_wiki_image()
    try:
        result = create_player_wiki_page(
            campaign,
            user.id,
            form_data,
            image_upload,
            _mutation_dependencies(),
        )
    except (CampaignContentError, ValueError) as exc:
        return _recover_wiki_edit(campaign_slug, form_data=form_data, error=str(exc))
    flash(f"Created wiki page {result.record.page.title}.", "success")
    return redirect(
        url_for(
            "campaign_dm_content_edit_player_wiki_page",
            campaign_slug=campaign_slug,
            page_ref=result.record.page_ref,
            _anchor="dm-content-player-wiki-editor",
            **_player_wiki_result_args(),
        )
    )


@_wiki_edit_required
def campaign_dm_content_update_player_wiki_page(campaign_slug: str, page_ref: str):
    user = get_current_user()
    if user is None:
        abort(403)
    with dm_content_form_read(campaign_slug):
        campaign = _load_campaign(campaign_slug)
        form_data = _parse_player_wiki_form()
        existing_record = _get_edit_page_record(campaign, page_ref, allow_missing=True)
    image_upload = _capture_player_wiki_image()
    try:
        result = update_player_wiki_page(
            campaign,
            user.id,
            existing_record,
            form_data,
            image_upload,
            _mutation_dependencies(),
        )
    except PlayerWikiStalePageConflict as exc:
        return _recover_wiki_edit(campaign_slug, form_data=form_data, error=str(exc),
                                  stale_page_ref=page_ref, saved_campaign=campaign)
    except (CampaignContentError, ValueError) as exc:
        return _recover_wiki_edit(campaign_slug, form_data=form_data, error=str(exc), existing_record=existing_record)
    flash(f"Updated wiki page {result.record.page.title}.", "success")
    return redirect(
        url_for(
            "campaign_dm_content_edit_player_wiki_page",
            campaign_slug=campaign_slug,
            page_ref=result.record.page_ref,
            _anchor="dm-content-player-wiki-editor",
            **_player_wiki_result_args(),
        )
    )


@campaign_scope_access_required("dm_content")
def campaign_dm_content_unpublish_player_wiki_page(campaign_slug: str, page_ref: str):
    if not can_manage_campaign_content(campaign_slug):
        abort(403)
    user = get_current_user()
    if user is None:
        abort(403)
    campaign = _load_campaign(campaign_slug)
    existing_record = _get_page_record(campaign, page_ref)
    record = unpublish_player_wiki_page(
        campaign,
        user.id,
        existing_record,
        _mutation_dependencies(),
    )
    summary = build_dm_player_wiki_page_summary(campaign, record)
    result_args = _player_wiki_result_args()
    query = result_args["q"]
    if query and query.lower() not in summary["search_text"]:
        result_args["q"] = None
    flash("Page archived.", "success")
    # Archiving updates the order and can move the card off the return page.
    anchor = f"wiki-page-{summary['dom_id']}" if result_args["page"] in (None, 1) else "dm-content-player-wiki-results"
    return _redirect_to_player_wiki(campaign_slug, anchor=anchor, **result_args)


@campaign_scope_access_required("dm_content")
def campaign_dm_content_delete_player_wiki_page(campaign_slug: str, page_ref: str):
    if not can_manage_campaign_content(campaign_slug):
        abort(403)
    user = get_current_user()
    if user is None:
        abort(403)
    campaign = _load_campaign(campaign_slug)
    existing_record = _get_page_record(campaign, page_ref)
    result = delete_player_wiki_page(
        campaign,
        campaign_slug,
        user.id,
        existing_record,
        form_data=_parse_player_wiki_delete_form(),
        dependencies=_mutation_dependencies(),
    )
    if result.status == "confirmation-required":
        flash("Confirm hard delete before removing a wiki page file.", "error")
        return redirect(
            url_for(
                "campaign_dm_content_edit_player_wiki_page",
                campaign_slug=campaign_slug,
                page_ref=page_ref,
                _anchor="dm-content-player-wiki-editor",
                **_player_wiki_result_args(),
            )
        )
    if result.status == "blocked":
        flash(
            "Hard delete blocked. Unpublish/archive the page or remove: " + " ".join(result.blockers),
            "error",
        )
        return _redirect_to_player_wiki(
            campaign_slug,
            anchor=f"wiki-page-{build_dm_player_wiki_page_summary(campaign, existing_record)['dom_id']}",
            **_player_wiki_result_args(),
        )
    if result.status == "error":
        flash(result.error, "error")
        return _redirect_to_player_wiki(campaign_slug, **_player_wiki_result_args())
    if result.status == "not-found":
        abort(404)
    flash(f"Deleted wiki page {result.record.page.title}.", "success")
    return _redirect_to_player_wiki(campaign_slug, anchor="dm-content-player-wiki-results", **_player_wiki_result_args())


@publishing.record_once
def _register_legacy_endpoints(state: Any) -> None:
    """Register supported legacy endpoint IDs without duplicate Blueprint aliases."""

    registrations = (
        (
            "/campaigns/<campaign_slug>/assets/<path:asset_path>",
            "campaign_asset",
            campaign_asset,
        ),
        (
            "/campaigns/<campaign_slug>/sections/<section_slug>",
            "section_view",
            section_view,
        ),
        (
            "/campaigns/<campaign_slug>/pages/<path:page_slug>",
            "page_view",
            page_view,
            ("GET",),
        ),
        (
            "/campaigns/<campaign_slug>/dm-content/player-wiki/pages/<path:page_ref>/edit",
            "campaign_dm_content_edit_player_wiki_page",
            campaign_dm_content_edit_player_wiki_page,
            ("GET",),
        ),
        (
            "/campaigns/<campaign_slug>/dm-content/player-wiki/pages/<path:page_ref>/preview",
            "campaign_dm_content_preview_player_wiki_page",
            campaign_dm_content_preview_player_wiki_page,
            ("GET",),
        ),
        (
            "/campaigns/<campaign_slug>/dm-content/player-wiki/session-articles/<int:article_id>/new",
            "campaign_dm_content_new_player_wiki_page_from_session_article",
            campaign_dm_content_new_player_wiki_page_from_session_article,
            ("GET",),
        ),
        (
            "/campaigns/<campaign_slug>/dm-content/player-wiki/pages",
            "campaign_dm_content_create_player_wiki_page",
            campaign_dm_content_create_player_wiki_page,
            ("POST",),
        ),
        (
            "/campaigns/<campaign_slug>/dm-content/player-wiki/pages/<path:page_ref>",
            "campaign_dm_content_update_player_wiki_page",
            campaign_dm_content_update_player_wiki_page,
            ("POST",),
        ),
        (
            "/campaigns/<campaign_slug>/dm-content/player-wiki/pages/<path:page_ref>/unpublish",
            "campaign_dm_content_unpublish_player_wiki_page",
            campaign_dm_content_unpublish_player_wiki_page,
            ("POST",),
        ),
        (
            "/campaigns/<campaign_slug>/dm-content/player-wiki/pages/<path:page_ref>/delete",
            "campaign_dm_content_delete_player_wiki_page",
            campaign_dm_content_delete_player_wiki_page,
            ("POST",),
        ),
    )
    for registration in registrations:
        rule, endpoint, view_func, *explicit_methods = registration
        methods = explicit_methods[0] if explicit_methods else ("GET",)
        if endpoint == "campaign_dm_content_edit_player_wiki_page":
            read_edit = state.app.extensions.get("_publishing_edit_document_reader")
            if read_edit is not None:
                view_func = read_edit(view_func)
        state.app.add_url_rule(rule, endpoint=endpoint, view_func=view_func, methods=methods)


def register_publishing_routes(
    app: Any, *, dm_content_context_builder: Callable[..., dict[str, object]],
    read_edit: Callable | None = None,
    read_recovery: Callable | None = None,
) -> None:
    app.extensions["publishing_dm_content_context_builder"] = dm_content_context_builder
    if read_edit is not None:
        app.extensions["_publishing_edit_document_reader"] = read_edit
    if read_recovery is not None:
        app.extensions["_publishing_edit_recovery_reader"] = read_recovery(_render_wiki_edit_recovery)
    app.register_blueprint(publishing)
