from __future__ import annotations

from contextlib import ExitStack
from dataclasses import dataclass, replace
from io import BytesIO
import re
import time
from typing import Any, Callable

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    g,
    jsonify,
    make_response,
    redirect,
    render_template,
    request,
    send_file,
    url_for,
)
from markupsafe import Markup

from ._native_read_policy import _capture_function_recipe, _function_recipe_matches
from .auth import (
    can_access_campaign_scope,
    can_access_campaign_systems_entry,
    can_manage_campaign_content,
    can_manage_campaign_session,
    can_manage_campaign_combat,
    can_post_campaign_session_messages,
    campaign_integrity_unavailable_response,
    campaign_scope_access_required,
    campaign_systems_search_visibilities,
    clear_campaign_visibility_cache,
    get_current_auth_source,
    get_current_user,
    get_current_user_preferences,
    get_auth_store,
    get_repository_store,
    has_current_request_read_identity,
    native_current_read_authority,
)
from .live_presenter import (
    build_unchanged_live_payload,
    normalize_session_subpage,
    parse_live_revision_header,
    parse_live_view_token_header,
    should_short_circuit_live_response,
)
from .campaign_session_service import (
    CampaignSessionValidationError,
    SessionArticleEditConflictError,
    SessionMessageConflictError,
)
from .committed_publication import (
    CommittedSourceConflict,
    _snapshot_connection_supported,
    active,
    read_snapshot,
    session_article_read_request,
)
from .db import get_db
from .repository_store import manager_campaign_read, reuse_committed_campaign_facts
from .session_article_publisher import SessionArticlePublishError
from .session_source_presenter import (
    LEGACY_WIKI_IMAGE_OMISSION_NOTICE,
    build_session_article_source_search_results,
)
from .session_closeout_presenter import present_session_log_closeout_action
from .session_chat_read import is_session_chat_history_request, prepare_retained_player_chat, read_chat_state
from .session_manager_poll import (
    MANAGER_STATE_HEADER,
    _manager_readers as stock_session_poll_readers,
    bind_manager_poll_dependencies,
    read_manager_poll,
)
from .session_presenter import present_session_record, retain_session_article_draft
from .session_models import CampaignSessionRecord, SessionArticleRecord
from .session_projection import present_session_chat_page
from .session_staged_read import native_session_article_connection, read_authorized_article_image
from .play_navigation import play_workspace_views


session = Blueprint("session", __name__)


SESSION_DM_VIEW_KEYS = (
    "tools",
    "staged",
    "revealed",
    "article-store",
    "logs",
)


@dataclass(frozen=True)
class SessionRouteDependencies:
    build_campaign_session_shell_context: Callable[..., dict[str, object]]
    read_session_passive_score_cards: Callable[[str, tuple[str, ...], bool], dict[str, dict[str, object]]]
    build_play_combat_character_context: Callable[..., dict[str, object]]
    build_committed_play_combat_character_context: Callable[..., dict[str, object]]
    build_session_live_metadata: Callable[[str, str], dict[str, object]]
    build_campaign_session_live_state: Callable[..., dict[str, object]]
    build_live_json_response: Callable[..., Any]
    build_session_article_convert_context: Callable[..., dict[str, object]]
    normalize_publish_options: Callable[..., Any]
    publish_session_article: Callable[..., Any]
    get_player_wiki_reconciler: Callable[[], Any]
    normalize_session_article_form_mode: Callable[[str], str]
    create_session_article_from_request: Callable[..., Any]
    update_session_article_from_request: Callable[..., Any]
    load_campaign_context: Callable[[str], Any]
    get_campaign_session_service: Callable[[], Any]
    get_campaign_page_store: Callable[[], Any]
    get_systems_service: Callable[[], Any]
    can_player_access_campaign_scope: Callable[[str, str], bool]
    build_player_session_wiki_search_results: Callable[..., list[dict[str, str]]]
    build_player_session_wiki_lookup_preview_context: Callable[
        [str, str],
        dict[str, object] | None,
    ]
    respond_to_campaign_session_mutation: Callable[..., Any]
    redirect_to_campaign_session_dm: Callable[..., Any]


def _dependencies() -> SessionRouteDependencies:
    return current_app.extensions["session_route_dependencies"]


def _play_allowed_views(campaign):
    allowed = set(play_workspace_views(campaign))
    if ("combat" in allowed and "combatant" in request.args
            and request.args.get("view") in (None, "", "character")
            and can_manage_campaign_combat(campaign.slug)):
        allowed.add("character")
    return allowed


def play_shell_context(context, *, pane, allowed=None):
    """Decorate an already-produced pane, including native validation drafts."""
    campaign = context["campaign"]
    allowed = _play_allowed_views(campaign) if allowed is None else allowed
    if pane not in allowed:
        abort(404)
    return dict(context, play_pane=pane, play_allowed=allowed, active_nav="play",
                play_can_manage_session=can_manage_campaign_session(campaign.slug))


def campaign_play_view(campaign_slug: str):
    """Independent Play shell; only its selected surface is prepared."""
    from flask import g

    from .play_navigation import has_play_linked_character_target

    if has_play_linked_character_target():
        from .play_combat_read import play_committed_linked_character_view

        with play_committed_linked_character_view(campaign_slug) as read_character:
            if read_character is not None:
                response = _render_campaign_play(campaign_slug, read_linked_character=read_character)
                if response is not None:
                    return response
        g.pop("committed_play_linked_attempt", None)
    return _render_campaign_play(campaign_slug)


def _render_campaign_play(campaign_slug: str, *, read_linked_character=None):
    campaign = _dependencies().load_campaign_context(campaign_slug)
    allowed = _play_allowed_views(campaign)
    if not allowed:
        if get_current_user() is None:
            return redirect(url_for("sign_in", next=request.full_path if request.query_string else request.path))
        abort(404)
    pane = request.args.get("view") or next(key for key in ("session", "character", "combat", "npcs") if key in allowed)
    if pane not in allowed:
        abort(404)
    combat_character = pane == "character" and "combatant" in request.args
    if read_linked_character is not None and not combat_character:
        # An implicit selector may still choose the ordinary Session/Combat pane.
        return None
    if pane == "character":
        return _render_play_character(campaign_slug, allowed, combat_character, read_linked_character)
    context = {"campaign": campaign}
    status_code = 200
    if pane == "npcs":
        from .play_npcs import build_play_npc_context

        npc_context = build_play_npc_context(campaign)
        if npc_context is None:
            context["play_npc_detail_unavailable"] = True
            status_code = 404
        else:
            context.update(npc_context)
    elif pane != "combat":
        context = _dependencies().build_campaign_session_shell_context(
            campaign_slug, active_pane=pane,
            panel_scope="session_fragment",
        )
    else:
        from .combat_routes import build_play_combat_reference
        context.update(build_play_combat_reference(campaign_slug))
    document = render_template("play.html", **play_shell_context(context, pane=pane, allowed=allowed))
    if pane != "npcs":
        return document
    response = make_response(document, status_code)
    response.headers["Cache-Control"] = "private, no-store"
    return response


def _render_play_character(campaign_slug, allowed, combat_character, read_linked_character):
    from .character_read_diagnostics import measure_character_read_component
    from .character_routes import _require_session_character_access, admit_character_read

    if not combat_character:
        denied = _require_session_character_access(campaign_slug)
        if denied is not None:
            return denied
        target = request.args.get("character", "").strip()
        if target and not can_manage_campaign_session(campaign_slug):
            actor = get_current_user()
            assignment = get_auth_store().get_character_assignment(campaign_slug, target)
            if actor is None or assignment is None or assignment.user_id != actor.id:
                abort(403)

    dependencies = _dependencies()
    with ExitStack() as render_scope:
        def admit_read():
            render_scope.enter_context(admit_character_read())

        if not combat_character:
            admit_read()
            context = dependencies.build_campaign_session_shell_context(
                campaign_slug, active_pane="character", panel_scope="session_fragment",
            )
        elif read_linked_character is None:
            context = dependencies.build_play_combat_character_context(campaign_slug, admit_read=admit_read)
        else:
            character = dependencies.build_committed_play_combat_character_context(
                campaign_slug, read_character=read_linked_character, admit_read=admit_read,
            )
            context = dependencies.build_campaign_session_shell_context(
                campaign_slug, active_pane="character", character_context=character,
                panel_scope="session_fragment",
            )

        if request.args.get("fragment") == "1":
            with measure_character_read_component("template"):
                return render_template("_play_character_panel.html", **context,
                                       session_character_fragment=True)
        return render_template("play.html", **play_shell_context(context, pane="character", allowed=allowed))


@campaign_scope_access_required("session")
def campaign_session_view(campaign_slug: str):
    if is_session_chat_history_request():
        return render_active_session_chat_history(campaign_slug)

    is_player_fragment = bool(
        request.args.get("fragment") == "1"
        and request.headers.get("X-Requested-With") == "XMLHttpRequest"
    )
    context = _dependencies().build_campaign_session_shell_context(
        campaign_slug,
        active_pane="session",
        panel_scope=("session_fragment" if is_player_fragment else "full_document"),
    )
    if is_player_fragment:
        return render_template("_session_player_panel.html", **context)
    return render_template("session.html", **context)


@read_snapshot
def render_active_session_chat_history(campaign_slug: str):
    # Recheck current access in the read that selects the Session and history
    # page. Stored anchors can never change the message audience.
    if not has_current_request_read_identity():
        abort(404)
    from .repository_store import reuse_committed_campaign_facts

    with reuse_committed_campaign_facts(get_repository_store(), campaign_slug):
        return _render_active_session_chat_history(campaign_slug)


def _render_active_session_chat_history(campaign_slug: str):
    clear_campaign_visibility_cache(campaign_slug)
    if not can_access_campaign_scope(campaign_slug, "session"):
        abort(404)

    dependencies = _dependencies()

    def unavailable():
        return render_template(
            "session_chat_history.html", campaign=dependencies.load_campaign_context(campaign_slug),
            history_unavailable=True, active_nav="session",
        ), 404

    service = dependencies.get_campaign_session_service()
    active_session = service.get_active_session(campaign_slug)
    if active_session is None or request.args.getlist("history") != [str(active_session.id)]:
        return unavailable()
    before_id = None
    if "before" in request.args:
        before_id = request.args.get("before", type=int)
        if len(request.args.getlist("before")) != 1 or before_id is None or not 0 < before_id <= 2**63 - 1:
            return unavailable()
    viewer = get_current_user()
    page = service.read_message_page(
        active_session.id, viewer_user_id=viewer.id if viewer is not None else None,
        can_manage_session=can_manage_campaign_session(campaign_slug), before_message_id=before_id,
    )
    if page is None:
        return unavailable()
    messages, has_older = page
    campaign = dependencies.load_campaign_context(campaign_slug)
    presented = present_session_chat_page(
        campaign, messages, session_service=service,
        image_url_builder=lambda article_id: url_for(
            "campaign_session_article_image", campaign_slug=campaign_slug, article_id=article_id,
        ),
    )
    return render_template(
        "session_chat_history.html", campaign=campaign, session_messages=presented,
        session_feed_reverse=get_current_user_preferences().session_chat_order == "newest_first",
        active_session_id=active_session.id, before_id=before_id,
        oldest_message_id=messages[0].id if has_older else None, active_nav="session",
    )


@campaign_scope_access_required("session")
def campaign_session_dm_view(campaign_slug: str):
    if not can_manage_campaign_session(campaign_slug):
        abort(403)

    requested_dm_view = str(request.args.get("dm_view") or "").strip()
    if requested_dm_view not in SESSION_DM_VIEW_KEYS:
        return _dependencies().redirect_to_campaign_session_dm(
            campaign_slug,
            dm_view="tools",
            article_mode=request.args.get("article_mode"),
        )

    is_xhr = request.headers.get("X-Requested-With") == "XMLHttpRequest"
    if is_xhr and requested_dm_view == "tools" and "passive_score_character" in request.args:
        character_slugs = tuple(request.args.getlist("passive_score_character"))
        batch = request.args.get("passive_score_batch") == "1"
        if (len(character_slugs) > (4 if batch else 1) or not all(character_slugs)
                or len(set(character_slugs)) != len(character_slugs)):
            abort(404)
        cards = _dependencies().read_session_passive_score_cards(campaign_slug, character_slugs, batch)
        if not cards:
            abort(404)
        if batch:
            html = render_template("_session_passive_score_batch.html", cards=cards)
        else:
            html = render_template("_session_passive_score_card.html", character=cards[character_slugs[0]])
        response = make_response(html)
        response.headers["Cache-Control"] = "private, no-store"
        return response
    context = _dependencies().build_campaign_session_shell_context(
        campaign_slug,
        active_pane="dm",
        dm_view=requested_dm_view,
        panel_scope=(f"dm:{requested_dm_view}" if is_xhr else "full_document"),
    )
    if is_xhr:
        if request.args.get("shell_fragment") == "1":
            return render_template("_session_dm_panel.html", **context)
        if requested_dm_view == "tools":
            return render_template("_session_dm_tools.html", **context)
        if requested_dm_view == "staged":
            return render_template("_session_staged_articles_card.html", **context)
        if requested_dm_view == "revealed":
            return render_template("_session_revealed_articles_card.html", **context)
        if requested_dm_view == "article-store":
            return render_template("_session_article_store_card.html", **context)
        if requested_dm_view == "logs":
            return render_template("_session_logs_card.html", **context)
    return render_template("session_dm.html", **context)


@dataclass(frozen=True)
class _SessionPollMetadata:
    revision: int
    view_token: str
    elapsed_ms: float
    player_chat: dict[str, object] | None = None


def campaign_session_live_state(campaign_slug: str):
    if (request.method == "GET" and request.args.get("view", "session") == "session"
            and get_current_auth_source() == "browser_session" and native_current_read_authority()
            and stock_session_poll_readers(_dependencies()) is not None):
        connection = get_db()
        if not connection.in_transaction and _snapshot_connection_supported(connection):
            try:
                observed = _read_player_poll_metadata(campaign_slug, connection=connection)
            except CommittedSourceConflict:
                return campaign_integrity_unavailable_response()
            if isinstance(observed, _SessionPollMetadata):
                return _present_session_poll(campaign_slug, "session", observed, negotiated=False)
            if observed is not None:
                return observed
    return _read_session_live_state(campaign_slug=campaign_slug)


@read_snapshot
def _read_player_poll_metadata(campaign_slug, *, connection):
    if not active(connection):
        return None
    with reuse_committed_campaign_facts(get_repository_store(), campaign_slug) as admitted:
        if admitted:
            clear_campaign_visibility_cache(campaign_slug)
            observed = _read_session_live_state(campaign_slug=campaign_slug, metadata_only=True)
            if isinstance(observed, _SessionPollMetadata):
                return _retain_player_poll_composer(campaign_slug, observed)
            return observed
    return None


def _retain_player_poll_composer(campaign_slug, observed):
    mounted = request.headers.get("X-Session-Mounted-Composer", "")
    revision = parse_live_revision_header(request.headers)
    if (not re.fullmatch(r"[1-9][0-9]{0,18}", mounted) or revision is None or revision >= observed.revision
            or not observed.view_token or parse_live_view_token_header(request.headers) != observed.view_token):
        return observed
    started = time.perf_counter()
    chat = prepare_retained_player_chat(
        campaign_slug, dependencies=_dependencies(), mounted_session=mounted, view_token=observed.view_token,
    )
    return replace(observed, player_chat=chat, elapsed_ms=observed.elapsed_ms + (time.perf_counter() - started) * 1000)


@campaign_scope_access_required("session")
def _read_session_live_state(campaign_slug: str, *, metadata_only=False):
    dependencies = _dependencies()
    session_subpage = normalize_session_subpage(request.args.get("view", "session"))
    if session_subpage == "dm" and not can_manage_campaign_session(campaign_slug):
        abort(403)
    negotiated = session_subpage == "dm" and MANAGER_STATE_HEADER in request.headers
    if negotiated:
        observed = read_manager_poll(campaign_slug, dependencies)
        if observed is not None:
            payload, state_check_ms, render_ms = observed
            return dependencies.build_live_json_response(
                payload, view_name="session-dm" if payload["changed"] else "session",
                changed=payload["changed"], live_revision=payload["live_revision"],
                state_check_ms=state_check_ms, render_ms=render_ms,
            )
    state_check_started_at = time.perf_counter()
    if metadata_only and not has_current_request_read_identity():
        abort(403)
    live_metadata = dependencies.build_session_live_metadata(campaign_slug, session_subpage)
    observed = _SessionPollMetadata(
        int(live_metadata["live_revision"] or 0), str(live_metadata["live_view_token"] or ""),
        (time.perf_counter() - state_check_started_at) * 1000,
    )
    if metadata_only:
        return observed
    return _present_session_poll(campaign_slug, session_subpage, observed, negotiated=negotiated)


def _present_session_poll(campaign_slug, session_subpage, observed, *, negotiated):
    dependencies = _dependencies()
    if not negotiated and should_short_circuit_live_response(
        request.headers,
        live_revision=observed.revision,
        live_view_token=observed.view_token,
    ):
        return dependencies.build_live_json_response(
            build_unchanged_live_payload(
                live_revision=observed.revision,
                live_view_token=observed.view_token,
            ),
            view_name="session",
            changed=False,
            live_revision=observed.revision,
            state_check_ms=observed.elapsed_ms,
            render_ms=0.0,
        )

    render_started_at = time.perf_counter()
    projection_options = {"prepared_player_chat": observed.player_chat} if observed.player_chat is not None else {}
    payload = dependencies.build_campaign_session_live_state(
        campaign_slug,
        session_subpage=session_subpage,
        live_revision=observed.revision,
        live_view_token=observed.view_token,
        **projection_options,
    )
    if negotiated:
        payload["manager_projection_token"] = ""
    render_ms = (time.perf_counter() - render_started_at) * 1000
    return dependencies.build_live_json_response(
        payload,
        view_name=f"session-{session_subpage}",
        changed=True,
        live_revision=observed.revision,
        state_check_ms=observed.elapsed_ms,
        render_ms=render_ms,
    )


def campaign_session_chat_state(campaign_slug: str):
    return read_chat_state(campaign_slug=campaign_slug, dependencies=_dependencies())


@campaign_scope_access_required("session")
def campaign_session_search_article_sources(campaign_slug: str):
    if not can_manage_campaign_session(campaign_slug):
        abort(403)

    query = request.args.get("q", "").strip()
    if len(query) < 2:
        return jsonify(
            {
                "results": [],
                "message": "Type at least 2 letters to search published wiki pages and Systems entries.",
            }
        )

    dependencies = _dependencies()
    campaign = dependencies.load_campaign_context(campaign_slug)
    results = build_session_article_source_search_results(
        campaign=campaign,
        campaign_slug=campaign_slug,
        query=query,
        page_store=dependencies.get_campaign_page_store(),
        systems_service=dependencies.get_systems_service(),
        can_access_systems=can_access_campaign_scope(campaign_slug, "systems"),
        can_access_systems_entry=lambda entry_slug: can_access_campaign_systems_entry(
            campaign_slug,
            entry_slug,
        ),
        systems_search_visibilities=campaign_systems_search_visibilities(campaign_slug),
        limit=30,
    )
    message = (
        "Showing the first 30 matching articles."
        if len(results) == 30
        else (
            f"Found {len(results)} matching article{'s' if len(results) != 1 else ''}."
            if results
            else "No published wiki or Systems articles matched that search."
        )
    )
    return jsonify({"results": results, "message": message})


@campaign_scope_access_required("session")
def campaign_session_wiki_lookup_search(campaign_slug: str):
    dependencies = _dependencies()
    if not dependencies.can_player_access_campaign_scope(campaign_slug, "wiki"):
        return jsonify(
            {
                "results": [],
                "message": "No player-visible wiki articles are available right now.",
            }
        )

    query = request.args.get("q", "").strip()
    if len(query) < 2:
        return jsonify(
            {
                "results": [],
                "message": "Type at least 2 letters to search player-visible wiki articles.",
            }
        )

    results = dependencies.build_player_session_wiki_search_results(
        campaign_slug,
        query,
        limit=30,
    )
    message = (
        "Showing the first 30 matching wiki articles."
        if len(results) == 30
        else (
            f"Found {len(results)} matching article{'s' if len(results) != 1 else ''}."
            if results
            else "No player-visible wiki articles matched that search."
        )
    )
    return jsonify({"results": results, "message": message})


@campaign_scope_access_required("session")
def campaign_session_wiki_lookup_preview(campaign_slug: str):
    page_ref = request.args.get("page_ref", "").strip()
    if not page_ref:
        return jsonify(
            {
                "preview_html": render_template(
                    "_session_wiki_lookup_preview.html",
                    lookup_page=None,
                )
            }
        )

    preview_context = _dependencies().build_player_session_wiki_lookup_preview_context(
        campaign_slug,
        page_ref,
    )
    if preview_context is None:
        return (
            jsonify(
                {
                    "preview_html": render_template(
                        "_session_wiki_lookup_preview.html",
                        lookup_page=None,
                        lookup_unavailable_message="That article is not currently visible to players.",
                    )
                }
            ),
            404,
        )

    return jsonify(
        {
            "preview_html": render_template(
                "_session_wiki_lookup_preview.html",
                **preview_context,
            )
        }
    )


@campaign_scope_access_required("session")
def campaign_session_convert_article_view(campaign_slug: str, article_id: int):
    if not can_manage_campaign_session(campaign_slug):
        abort(403)

    context = _dependencies().build_session_article_convert_context(campaign_slug, article_id)
    return render_template("session_article_convert.html", **context)


@campaign_scope_access_required("session")
def campaign_session_convert_article_submit(campaign_slug: str, article_id: int):
    if not can_manage_campaign_session(campaign_slug):
        abort(403)

    user = get_current_user()
    if user is None:
        abort(403)

    dependencies = _dependencies()
    campaign = dependencies.load_campaign_context(campaign_slug)
    session_service = dependencies.get_campaign_session_service()
    article = session_service.get_article(campaign_slug, article_id)
    if article is None:
        abort(404)
    article_image = session_service.get_article_image(campaign_slug, article_id)

    form_data = {
        "title": request.form.get("title", ""),
        "slug_leaf": request.form.get("slug_leaf", ""),
        "summary": request.form.get("summary", ""),
        "section": request.form.get("section", ""),
        "page_type": request.form.get("page_type", ""),
        "subsection": request.form.get("subsection", ""),
        "reveal_after_session": request.form.get("reveal_after_session", ""),
    }

    try:
        options = dependencies.normalize_publish_options(**form_data)
        result = dependencies.publish_session_article(
            campaign,
            article,
            article_image=article_image,
            options=options,
            page_store=dependencies.get_campaign_page_store(),
            reconciler=dependencies.get_player_wiki_reconciler(),
        )
    except SessionArticlePublishError as exc:
        flash(str(exc), "error")
        context = dependencies.build_session_article_convert_context(
            campaign_slug,
            article_id,
            form_data=form_data,
        )
        return render_template("session_article_convert.html", **context), 400

    session_service.bump_live_state_revision(campaign_slug, updated_by_user_id=user.id)
    if options.reveal_after_session <= campaign.current_session:
        flash("Session article converted into published wiki content.", "success")
        return redirect(
            url_for(
                "page_view",
                campaign_slug=campaign_slug,
                page_slug=result.route_slug,
            )
        )

    flash(
        f"Handout scheduled for session {options.reveal_after_session}.",
        "success",
    )
    return redirect(
        url_for(
            "campaign_session_convert_article_view",
            campaign_slug=campaign_slug,
            article_id=article_id,
        )
    )


@campaign_scope_access_required("session")
def campaign_session_reveal_article(campaign_slug: str, article_id: int):
    if not can_manage_campaign_session(campaign_slug):
        abort(403)

    user = get_current_user()
    if user is None:
        abort(403)

    dependencies = _dependencies()
    mutation_succeeded = False
    try:
        result = dependencies.get_campaign_session_service().reveal_article(
            campaign_slug,
            article_id,
            revealed_by_user_id=user.id,
            author_display_name=user.display_name,
        )
    except CampaignSessionValidationError as exc:
        flash(str(exc), "error")
    else:
        flash("Session article revealed on the player Session page and saved to the chat history.", "success")
        mutation_succeeded = True
        if (type(result) is tuple and len(result) == 2 and type(result[0]) is SessionArticleRecord
                and result[0].id == article_id and result[0].campaign_slug == campaign_slug
                and request.headers.get("X-Session-Action-Receipt") == "staged"):
            g.session_manager_action_receipt = (result[0].revealed_in_session_id, article_id)

    return dependencies.respond_to_campaign_session_mutation(
        campaign_slug,
        mutation_succeeded=mutation_succeeded,
        anchor="session-revealed-articles",
        dm_view="revealed",
        redirect_to_dm=True,
    )


@campaign_scope_access_required("session")
def campaign_session_delete_article(campaign_slug: str, article_id: int):
    if not can_manage_campaign_session(campaign_slug):
        abort(403)

    user = get_current_user()
    if user is None:
        abort(403)

    dependencies = _dependencies()
    try:
        deleted_article = dependencies.get_campaign_session_service().delete_article(
            campaign_slug,
            article_id,
            expected_article_id=request.form.get("article_id", ""),
            expected_status=request.form.get("expected_status", ""),
            base_token=request.form.get("base_token", ""),
            updated_by_user_id=user.id,
        )
    except CampaignSessionValidationError as exc:
        flash(str(exc), "error")
        return dependencies.respond_to_campaign_session_mutation(
            campaign_slug,
            mutation_succeeded=False,
            anchor="session-article-store",
            dm_view="article-store",
            redirect_to_dm=True,
        )

    if deleted_article.is_revealed:
        flash("Session article deleted. Related reveal entries were removed from chat and logs.", "success")
        return dependencies.respond_to_campaign_session_mutation(
            campaign_slug,
            mutation_succeeded=True,
            anchor="session-revealed-articles",
            dm_view="revealed",
            redirect_to_dm=True,
        )

    flash("Session article deleted.", "success")
    return dependencies.respond_to_campaign_session_mutation(
        campaign_slug,
        mutation_succeeded=True,
        anchor="session-staged-articles",
        dm_view="staged",
        redirect_to_dm=True,
    )


@campaign_scope_access_required("session")
def campaign_session_clear_revealed_articles(campaign_slug: str):
    if not can_manage_campaign_session(campaign_slug):
        abort(403)

    user = get_current_user()
    if user is None:
        abort(403)

    dependencies = _dependencies()
    try:
        deleted_articles = dependencies.get_campaign_session_service().delete_revealed_articles(
            campaign_slug,
            updated_by_user_id=user.id,
        )
    except CampaignSessionValidationError as exc:
        flash(str(exc), "error")
        return dependencies.respond_to_campaign_session_mutation(
            campaign_slug,
            mutation_succeeded=False,
            anchor="session-revealed-articles",
            dm_view="revealed",
            redirect_to_dm=True,
        )

    deletion_count = len(deleted_articles)
    if deletion_count:
        article_label = "article" if deletion_count == 1 else "articles"
        flash(f"Cleared {deletion_count} revealed session {article_label}.", "success")
    else:
        flash("There are no revealed session articles to clear.", "success")
    return dependencies.respond_to_campaign_session_mutation(
        campaign_slug,
        mutation_succeeded=True,
        anchor="session-revealed-articles",
        dm_view="revealed",
        redirect_to_dm=True,
    )


def render_campaign_session_log_detail(
    campaign_slug: str,
    session_id: int,
    *,
    status_code: int = 200,
    deletion_error: str = "",
):
    if not can_manage_campaign_session(campaign_slug):
        abort(403)

    dependencies = _dependencies()
    campaign = dependencies.load_campaign_context(campaign_slug)
    session_record = dependencies.get_campaign_session_service().get_session_log(
        campaign_slug,
        session_id,
    )
    if session_record is None or session_record.is_active:
        abort(404)

    session_service = dependencies.get_campaign_session_service()
    messages = session_service.list_messages(
        session_record.id,
        viewer_user_id=int(get_current_user().id) if get_current_user() else None,
        can_manage_session=True,
    )

    read_only = get_current_auth_source() == "view_as"
    can_manage_closeouts = can_manage_campaign_content(campaign_slug)
    session_closeout_action: dict[str, object] = {}
    if can_manage_closeouts:
        closeout_service = current_app.extensions["campaign_session_closeout_service"]
        closeout = closeout_service.get_closeout(campaign_slug, session_id)
        session_closeout_action = present_session_log_closeout_action(
            closeout,
            read_only=read_only,
            href_builder=lambda resolved_session_id: url_for(
                "campaign_session_closeout_view",
                campaign_slug=campaign_slug,
                session_id=resolved_session_id,
            ),
            session_id=session_id,
        )

    return (
        render_template(
            "session_log.html",
            campaign=campaign,
            session_log=present_session_record(session_record, message_count=len(messages)),
            session_messages=present_session_chat_page(
                campaign, messages, session_service=session_service,
                image_url_builder=lambda article_id: url_for(
                    "campaign_session_article_image",
                    campaign_slug=campaign.slug,
                    article_id=article_id,
                ),
            ),
            session_closeout_action=session_closeout_action,
            can_manage_closeouts=can_manage_closeouts,
            closeout_read_only=read_only,
            deletion_error=deletion_error,
            active_nav="session",
        ),
        status_code,
    )


@manager_campaign_read
@campaign_scope_access_required("session")
def campaign_session_log_view(campaign_slug: str, session_id: int):
    return render_campaign_session_log_detail(campaign_slug, session_id)


_ARTICLE_IMAGE_ACCESS = tuple((name, _capture_function_recipe(globals()[name])) for name in (
    "has_current_request_read_identity", "can_access_campaign_scope", "can_manage_campaign_session",
    "native_current_read_authority",
))


def _current_session_image_manager(campaign_slug):
    if not has_current_request_read_identity() or not can_access_campaign_scope(campaign_slug, "session"):
        return None
    return can_manage_campaign_session(campaign_slug)


@campaign_scope_access_required("session")
def campaign_session_article_image(campaign_slug: str, article_id: int):
    dependencies = _dependencies()
    dependencies.load_campaign_context(campaign_slug)
    session_service = dependencies.get_campaign_session_service()
    if not 0 < article_id <= (1 << 63) - 1:
        abort(404)
    connection = (
        native_session_article_connection(session_service)
        if session_article_read_request(campaign_slug)
        and all(_function_recipe_matches(recipe, globals().get(name)) for name, recipe in _ARTICLE_IMAGE_ACCESS)
        and native_current_read_authority()
        else None
    )
    if connection is not None:
        image = read_authorized_article_image(
            session_service, campaign_slug, article_id, _current_session_image_manager, connection=connection,
        )
    else:
        article = session_service.get_article(campaign_slug, article_id)
        image = session_service.get_article_image(campaign_slug, article_id)
        if article is None or image is None:
            abort(404)
        if not can_manage_campaign_session(campaign_slug):
            active_session = session_service.get_active_session(campaign_slug)
            if (active_session is None or not article.is_revealed
                    or article.revealed_in_session_id != active_session.id):
                abort(404)
    if image is None:
        abort(404)

    return send_file(
        BytesIO(image.data_blob),
        mimetype=image.media_type,
        download_name=image.filename,
    )


@campaign_scope_access_required("session")
def campaign_session_create_article(campaign_slug: str):
    if not can_manage_campaign_session(campaign_slug):
        abort(403)

    user = get_current_user()
    if user is None:
        abort(403)

    dependencies = _dependencies()
    article_mode = dependencies.normalize_session_article_form_mode(
        request.form.get("article_mode", "manual")
    )
    mutation_succeeded = False
    try:
        article, article_mode, _, legacy_image_omitted = (
            dependencies.create_session_article_from_request(
                campaign_slug,
                created_by_user_id=user.id,
            )
        )
    except CampaignSessionValidationError as exc:
        flash(str(exc), "error")
    else:
        staged_url = url_for("campaign_session_dm_view", campaign_slug=campaign_slug, dm_view="staged")
        flash(
            Markup('{} staged. <a href="{}" data-session-staged-handoff '
                   'data-session-dm-switch="1" data-session-dm-switch-target="staged">View staged handouts</a>').format(
                article.title, staged_url,
            ),
            "success",
        )
        if legacy_image_omitted:
            flash(LEGACY_WIKI_IMAGE_OMISSION_NOTICE, "warning")
        mutation_succeeded = True

    return dependencies.respond_to_campaign_session_mutation(
        campaign_slug,
        mutation_succeeded=mutation_succeeded,
        anchor="session-article-store",
        article_mode=article_mode,
        dm_view="article-store",
        redirect_to_dm=True,
    )


@campaign_scope_access_required("session")
def campaign_session_update_article(campaign_slug: str, article_id: int):
    if not can_manage_campaign_session(campaign_slug):
        abort(403)

    user = get_current_user()
    if user is None:
        abort(403)

    dependencies = _dependencies()
    mutation_succeeded = False
    try:
        dependencies.update_session_article_from_request(
            campaign_slug,
            article_id,
            updated_by_user_id=user.id,
        )
    except CampaignSessionValidationError as exc:
        flash(str(exc), "error")
        status = 409 if isinstance(exc, SessionArticleEditConflictError) else 400
        if request.headers.get("X-Requested-With") == "XMLHttpRequest":
            return dependencies.respond_to_campaign_session_mutation(
                campaign_slug, mutation_succeeded=False, dm_view="staged", redirect_to_dm=True, anchor="session-staged-articles",
            ), status
        context = dependencies.build_campaign_session_shell_context(
            campaign_slug, active_pane="dm", dm_view="staged",
        )
        retain_session_article_draft(context, article_id, request.form, str(exc))
        return render_template("session.html", **context), status
    else:
        flash("Session article updated.", "success")
        mutation_succeeded = True

    return dependencies.respond_to_campaign_session_mutation(
        campaign_slug,
        mutation_succeeded=mutation_succeeded,
        anchor="session-staged-articles",
        dm_view="staged",
        redirect_to_dm=True,
    )


@campaign_scope_access_required("session")
def campaign_session_post_message(campaign_slug: str):
    if not can_post_campaign_session_messages(campaign_slug):
        abort(403)

    user = get_current_user()
    if user is None:
        abort(403)

    dependencies = _dependencies()
    mutation_succeeded = False
    draft = request.form.get("body", "")
    recipient_scope = request.form.get("recipient_scope", "global").strip().lower()
    recipient_user_id = request.form.get("recipient_user_id") or None
    expected_values = request.form.getlist("expected_session_id")
    expected_session_id = (
        int(expected_values[0])
        if len(expected_values) == 1 and re.fullmatch(r"[1-9][0-9]{0,18}", expected_values[0])
        else None
    )
    try:
        if expected_session_id is None:
            raise SessionMessageConflictError(
                "This draft has no valid Session identity. Copy your message, then reopen Session before posting again."
            )
        dependencies.get_campaign_session_service().post_message(
            campaign_slug,
            body_text=draft,
            author_display_name=user.display_name,
            author_user_id=user.id,
            recipient_scope=recipient_scope,
            recipient_user_id=recipient_user_id,
            expected_session_id=expected_session_id,
        )
    except SessionMessageConflictError as exc:
        if request.headers.get("X-Requested-With") == "XMLHttpRequest":
            flash(str(exc), "error")
            return dependencies.respond_to_campaign_session_mutation(
                campaign_slug, mutation_succeeded=False, anchor="session-chat-compose",
            ), 409
        context = dependencies.build_campaign_session_shell_context(
            campaign_slug, active_pane="session", panel_scope="session_fragment",
        )
        audience = {
            "global": "Everyone who can view Session",
            "dm_only": "DMs and app admins",
            "player": "Specific player",
        }.get(recipient_scope, "Review audience")
        if recipient_scope == "player":
            for choice in context.get("session_message_recipient_player_choices", ()):
                if str(choice["user_id"]) == recipient_user_id:
                    audience = f'{choice["label"]} · DMs and app admins can also read this message'
                    break
        if expected_session_id is None:
            reason = "unverified"
        else:
            reason = "replaced" if context["active_session_id"] else "ended"
        context.update(active_nav="play", body=draft, audience=audience, reason=reason)
        response = make_response(render_template("session_message_recovery.html", **context), 409)
        response.headers["Cache-Control"] = "private, no-store"
        return response
    except CampaignSessionValidationError as exc:
        flash(str(exc), "error")
    else:
        flash("Message posted.", "success")
        mutation_succeeded = True

    return dependencies.respond_to_campaign_session_mutation(
        campaign_slug,
        mutation_succeeded=mutation_succeeded,
        anchor="session-chat-compose",
    )


@campaign_scope_access_required("session")
def campaign_session_start(campaign_slug: str):
    if not can_manage_campaign_session(campaign_slug):
        abort(403)

    user = get_current_user()
    if user is None:
        abort(403)

    dependencies = _dependencies()
    mutation_succeeded = False
    try:
        result = dependencies.get_campaign_session_service().begin_session(
            campaign_slug,
            started_by_user_id=user.id,
        )
    except CampaignSessionValidationError as exc:
        flash(str(exc), "error")
    else:
        flash("Session started. Players can now use the Session page chat.", "success")
        mutation_succeeded = True
        if (type(result) is CampaignSessionRecord and result.campaign_slug == campaign_slug
                and request.headers.get("X-Session-Action-Receipt") == "tools"):
            g.session_manager_action_receipt = (result.id, None)

    return dependencies.respond_to_campaign_session_mutation(
        campaign_slug,
        mutation_succeeded=mutation_succeeded,
        anchor="session-controls",
        dm_view="tools",
        redirect_to_dm=True,
    )


@campaign_scope_access_required("session")
def campaign_session_close(campaign_slug: str):
    if not can_manage_campaign_session(campaign_slug):
        abort(403)

    user = get_current_user()
    if user is None:
        abort(403)

    dependencies = _dependencies()
    try:
        expected_values = request.form.getlist("expected_session_id")
        expected_value = expected_values[0] if len(expected_values) == 1 else ""
        if (
            not expected_value
            or len(expected_value) > 19
            or not expected_value.isascii()
            or not expected_value.isdigit()
            or expected_value.startswith("0")
        ):
            raise CampaignSessionValidationError(
                "The session confirmation is missing or invalid. Refresh Session and confirm again."
            )
        closed_session = dependencies.get_campaign_session_service().close_session(
            campaign_slug,
            ended_by_user_id=user.id,
            expected_session_id=int(expected_value),
        )
    except CampaignSessionValidationError as exc:
        flash(str(exc), "error")
        return dependencies.redirect_to_campaign_session_dm(
            campaign_slug,
            anchor="session-controls",
            dm_view="tools",
        )

    flash("Session closed. The chat contents are now stored as a chat log.", "success")
    return redirect(
        url_for(
            "campaign_session_log_view",
            campaign_slug=campaign_slug,
            session_id=closed_session.id,
        )
    )


@campaign_scope_access_required("session")
def campaign_session_log_delete(campaign_slug: str, session_id: int):
    if not can_manage_campaign_session(campaign_slug):
        abort(403)

    user = get_current_user()
    if user is None:
        abort(403)

    dependencies = _dependencies()
    try:
        dependencies.get_campaign_session_service().delete_session_log(
            campaign_slug,
            session_id,
            updated_by_user_id=user.id,
        )
    except CampaignSessionValidationError as exc:
        flash(str(exc), "error")
    else:
        flash("Chat log deleted.", "success")

    return dependencies.redirect_to_campaign_session_dm(
        campaign_slug,
        anchor="session-chat-logs",
        dm_view="logs",
    )


@session.record_once
def _register_legacy_endpoints(state: Any) -> None:
    get_registrations = (
        ("/campaigns/<campaign_slug>/play", "campaign_play_view", campaign_play_view),
        (
            "/campaigns/<campaign_slug>/session",
            "campaign_session_view",
            campaign_session_view,
        ),
        (
            "/campaigns/<campaign_slug>/session/dm",
            "campaign_session_dm_view",
            campaign_session_dm_view,
        ),
        (
            "/campaigns/<campaign_slug>/session/live-state",
            "campaign_session_live_state",
            campaign_session_live_state,
        ),
        (
            "/campaigns/<campaign_slug>/session/chat-state",
            "campaign_session_chat_state",
            campaign_session_chat_state,
        ),
        (
            "/campaigns/<campaign_slug>/session/article-sources/search",
            "campaign_session_search_article_sources",
            campaign_session_search_article_sources,
        ),
        (
            "/campaigns/<campaign_slug>/session/wiki-lookup/search",
            "campaign_session_wiki_lookup_search",
            campaign_session_wiki_lookup_search,
        ),
        (
            "/campaigns/<campaign_slug>/session/wiki-lookup/preview",
            "campaign_session_wiki_lookup_preview",
            campaign_session_wiki_lookup_preview,
        ),
        (
            "/campaigns/<campaign_slug>/session/articles/<int:article_id>/convert",
            "campaign_session_convert_article_view",
            campaign_session_convert_article_view,
        ),
        (
            "/campaigns/<campaign_slug>/session/logs/<int:session_id>",
            "campaign_session_log_view",
            campaign_session_log_view,
        ),
        (
            "/campaigns/<campaign_slug>/session-article-images/<int:article_id>",
            "campaign_session_article_image",
            campaign_session_article_image,
        ),
    )
    for rule, endpoint, view_func in get_registrations:
        state.app.add_url_rule(
            rule,
            endpoint=endpoint,
            view_func=view_func,
            methods=("GET",),
        )
    post_registrations = (
        (
            "/campaigns/<campaign_slug>/session/articles",
            "campaign_session_create_article",
            campaign_session_create_article,
        ),
        (
            "/campaigns/<campaign_slug>/session/articles/<int:article_id>",
            "campaign_session_update_article",
            campaign_session_update_article,
        ),
        (
            "/campaigns/<campaign_slug>/session/articles/<int:article_id>/convert",
            "campaign_session_convert_article_submit",
            campaign_session_convert_article_submit,
        ),
        (
            "/campaigns/<campaign_slug>/session/articles/<int:article_id>/reveal",
            "campaign_session_reveal_article",
            campaign_session_reveal_article,
        ),
        (
            "/campaigns/<campaign_slug>/session/articles/<int:article_id>/delete",
            "campaign_session_delete_article",
            campaign_session_delete_article,
        ),
        (
            "/campaigns/<campaign_slug>/session/articles/clear-revealed",
            "campaign_session_clear_revealed_articles",
            campaign_session_clear_revealed_articles,
        ),
        (
            "/campaigns/<campaign_slug>/session/messages",
            "campaign_session_post_message",
            campaign_session_post_message,
        ),
        (
            "/campaigns/<campaign_slug>/session/start",
            "campaign_session_start",
            campaign_session_start,
        ),
        (
            "/campaigns/<campaign_slug>/session/close",
            "campaign_session_close",
            campaign_session_close,
        ),
        (
            "/campaigns/<campaign_slug>/session/logs/<int:session_id>/delete",
            "campaign_session_log_delete",
            campaign_session_log_delete,
        ),
    )
    for rule, endpoint, view_func in post_registrations:
        state.app.add_url_rule(
            rule,
            endpoint=endpoint,
            view_func=view_func,
            methods=("POST",),
        )


def register_session_routes(
    app: Any,
    *,
    build_campaign_session_shell_context: Callable[..., dict[str, object]],
    read_session_passive_score_cards: Callable[[str, tuple[str, ...], bool], dict[str, dict[str, object]]],
    build_play_combat_character_context: Callable[..., dict[str, object]],
    build_committed_play_combat_character_context: Callable[..., dict[str, object]],
    build_session_live_metadata: Callable[[str, str], dict[str, object]],
    build_campaign_session_live_state: Callable[..., dict[str, object]],
    build_live_json_response: Callable[..., Any],
    build_session_article_convert_context: Callable[..., dict[str, object]],
    normalize_publish_options: Callable[..., Any],
    publish_session_article: Callable[..., Any],
    get_player_wiki_reconciler: Callable[[], Any],
    normalize_session_article_form_mode: Callable[[str], str],
    create_session_article_from_request: Callable[..., Any],
    update_session_article_from_request: Callable[..., Any],
    load_campaign_context: Callable[[str], Any],
    get_campaign_session_service: Callable[[], Any],
    get_campaign_page_store: Callable[[], Any],
    get_systems_service: Callable[[], Any],
    can_player_access_campaign_scope: Callable[[str, str], bool],
    build_player_session_wiki_search_results: Callable[..., list[dict[str, str]]],
    build_player_session_wiki_lookup_preview_context: Callable[
        [str, str],
        dict[str, object] | None,
    ],
    respond_to_campaign_session_mutation: Callable[..., Any],
    redirect_to_campaign_session_dm: Callable[..., Any],
) -> None:
    app.extensions["session_route_dependencies"] = SessionRouteDependencies(
        build_campaign_session_shell_context=build_campaign_session_shell_context,
        read_session_passive_score_cards=read_session_passive_score_cards,
        build_play_combat_character_context=build_play_combat_character_context,
        build_committed_play_combat_character_context=build_committed_play_combat_character_context,
        build_session_live_metadata=build_session_live_metadata,
        build_campaign_session_live_state=build_campaign_session_live_state,
        build_live_json_response=build_live_json_response,
        build_session_article_convert_context=build_session_article_convert_context,
        normalize_publish_options=normalize_publish_options,
        publish_session_article=publish_session_article,
        get_player_wiki_reconciler=get_player_wiki_reconciler,
        normalize_session_article_form_mode=normalize_session_article_form_mode,
        create_session_article_from_request=create_session_article_from_request,
        update_session_article_from_request=update_session_article_from_request,
        load_campaign_context=load_campaign_context,
        get_campaign_session_service=get_campaign_session_service,
        get_campaign_page_store=get_campaign_page_store,
        get_systems_service=get_systems_service,
        can_player_access_campaign_scope=can_player_access_campaign_scope,
        build_player_session_wiki_search_results=build_player_session_wiki_search_results,
        build_player_session_wiki_lookup_preview_context=build_player_session_wiki_lookup_preview_context,
        respond_to_campaign_session_mutation=respond_to_campaign_session_mutation,
        redirect_to_campaign_session_dm=redirect_to_campaign_session_dm,
    )
    bind_manager_poll_dependencies(app, app.extensions["session_route_dependencies"])
    app.register_blueprint(session)
