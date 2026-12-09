"""Opt-in, bounded Session chat readings on one native read snapshot."""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import time

from flask import abort, current_app, g, request, url_for

from . import auth, session_presenter
from ._native_read_policy import _capture_function_recipe, _function_recipe_matches
from .auth_store import AuthStore
from .campaign_session_service import CampaignSessionService
from .campaign_session_store import CampaignSessionStore
from .committed_publication import CommittedSourceConflict, active, read_snapshot
from .live_presenter import build_session_live_view_token
from .repository_store import committed_session_chat_campaign, reuse_committed_campaign_facts, session_chat_campaign_basis
from .rich_text import safe_rich_html
from .session_models import SESSION_CHAT_PAGE_SIZE
from .session_staged_read import native_session_article_connection

CURSOR_HEADER = "X-Session-Chat-Cursor"
CURSOR = re.compile(r"[0-9a-f]{64}")
_CHAT_PAGE_READER = _capture_function_recipe(CampaignSessionService.read_message_page)
_CHAT_ROWS = tuple((name, _capture_function_recipe(vars(CampaignSessionStore)[name]))
                   for name in ("read_message_page", "read_chat_poll_rows", "chat_poll_presentation", "_map_message"))
_CHAT_VISIBILITY_RECIPE = _capture_function_recipe(CampaignSessionStore._message_visibility)
_CHAT_AUTH_READERS = tuple((name, _capture_function_recipe(vars(AuthStore)[name]))
                           for name in ("get_user_preferences", "_map_user_preferences",
                                        "get_user_with_preferences_row", "map_joined_user_preferences",
                                        "get_user_display_name_for_history"))
_CHAT_AUTH_INPUTS = tuple((name, _capture_function_recipe(vars(auth)[name]))
                          for name in ("get_current_user_preferences", "can_manage_campaign_session",
                                       "can_post_campaign_session_messages"))
_CHAT_PRESENTERS = tuple((name, _capture_function_recipe(vars(session_presenter)[name]))
                         for name in ("present_session_messages", "present_session_record", "format_session_timestamp",
                                      "render_presented_session_article_body", "render_session_article_html",
                                      "build_alias_index"))
_CHAT_FILTERS = (
    ("safe_rich_html", _capture_function_recipe(safe_rich_html)),
    ("session_chat_entry_key", _capture_function_recipe(session_presenter.session_chat_entry_key)),
)


def is_session_chat_history_request() -> bool:
    return request.endpoint == "campaign_session_view" and "history" in request.args


def chat_poll_enabled(campaign_slug: str) -> bool:
    campaigns = current_app.config.get("SESSION_CHAT_POLL_CAMPAIGNS", ())
    return type(campaigns) in (tuple, frozenset) and campaign_slug in campaigns


def _native_chat_readers(dependencies, service, auth_store):
    provider = current_app.extensions.get("_native_session_chat_campaign")
    if (provider is None or not provider(dependencies) or current_app.url_default_functions
            or native_session_article_connection(service) is None or not auth.native_current_read_authority()):
        return False
    declarations = vars(CampaignSessionStore)
    visibility = declarations.get("_message_visibility")
    return ("read_message_page" not in vars(service)
            and _function_recipe_matches(_CHAT_PAGE_READER, vars(CampaignSessionService).get("read_message_page"))
            and type(visibility) is staticmethod and "_message_visibility" not in vars(service.store)
            and _function_recipe_matches(_CHAT_VISIBILITY_RECIPE, visibility.__func__)
            and all(name not in vars(service.store) and _function_recipe_matches(recipe, declarations.get(name))
                    for name, recipe in _CHAT_ROWS)
            and all(name not in vars(auth_store) and _function_recipe_matches(recipe, vars(AuthStore).get(name))
                    for name, recipe in _CHAT_AUTH_READERS)
            and all(_function_recipe_matches(recipe, vars(auth).get(name)) for name, recipe in _CHAT_AUTH_INPUTS)
            and all(_function_recipe_matches(recipe, vars(session_presenter).get(name))
                    for name, recipe in _CHAT_PRESENTERS)
            and all(_function_recipe_matches(recipe, current_app.jinja_env.filters.get(name))
                    for name, recipe in _CHAT_FILTERS))


def _visible_chat_links(campaign_slug, dependencies, repository, basis):
    """Use the full source proof for reuse and only visible aliases in the cursor."""
    key = (repository, repository.page_store, repository.campaigns_dir, basis)
    cached = current_app.extensions.get("_session_chat_visible_links")
    if cached is not None and cached[0] == key:
        return cached[1], None
    campaign = dependencies.load_campaign_context(campaign_slug)
    index = session_presenter.build_alias_index(campaign)
    choices = [sorted(index.canonical_routes), sorted(index.unique_targets.items())]
    digest = hashlib.sha256(json.dumps(choices, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
    current_app.extensions["_session_chat_visible_links"] = key, digest
    return digest, campaign


def _revealed_chat_articles(service, campaign_slug, session_id, article_ids):
    if not article_ids:
        return [], {}
    article_ids = sorted(article_ids)
    articles = service.list_articles(campaign_slug, article_ids=article_ids)
    if ({article.id for article in articles} != set(article_ids)
            or any(article.status != "revealed" or article.revealed_in_session_id != session_id
                   or len(article.body_markdown) > 40_000 for article in articles)):
        return None
    return articles, service.list_article_image_labels(article_ids)


def prepare_retained_player_chat(campaign_slug, *, dependencies, mounted_session, view_token):
    """Prepare the current chat window inside the already authorized poll snapshot."""
    user = auth.get_current_user()
    if user is None or auth.get_campaign_role(campaign_slug) != "player":
        return None
    service = dependencies.get_campaign_session_service()
    auth_store = auth.get_auth_store()
    repository = auth.get_repository_store()
    if (session_chat_campaign_basis(repository, campaign_slug) is None
            or not _native_chat_readers(dependencies, service, auth_store)):
        return None
    preferences = auth.get_current_user_preferences()
    if auth_store.get_user_preferences(user.id).session_chat_order != preferences.session_chat_order:
        return None
    if not auth.can_post_campaign_session_messages(campaign_slug) or view_token != build_session_live_view_token(
        campaign_slug, "session", session_chat_order=preferences.session_chat_order,
        can_manage_session=False, can_post_session_messages=True,
    ):
        return None
    active_session = service.get_active_session(campaign_slug)
    if active_session is None or str(active_session.id) != mounted_session:
        return None
    messages, has_older = service.read_message_page(
        active_session.id, viewer_user_id=user.id, can_manage_session=False,
    )
    article_ids = set()
    for message in messages:
        if message.campaign_slug != campaign_slug:
            return None
        if message.message_type == "article_reveal" and type(message.article_id) is int and message.article_id > 0:
            article_ids.add(message.article_id)
        elif message.message_type != "chat" or message.article_id is not None:
            return None
    rich_articles = _revealed_chat_articles(service, campaign_slug, active_session.id, article_ids)
    if rich_articles is None:
        return None
    articles, image_labels = rich_articles
    campaign = committed_session_chat_campaign(repository, campaign_slug) if articles else None
    if articles and campaign is None:
        return None
    return {
        "campaign_slug": campaign_slug,
        "active_session_id": active_session.id,
        "active_session": session_presenter.present_session_record(active_session, message_count=len(messages)),
        "session_messages": session_presenter.present_session_messages(
            campaign, messages, articles, image_labels,
            image_url_builder=lambda article_id: url_for(
                "campaign_session_article_image", campaign_slug=campaign_slug, article_id=article_id,
            ),
        ),
        "current_user_preferences": preferences,
        "session_chat_has_older": has_older,
        "chat_is_open": True,
        "can_post_messages": True,
        "session_subpage": "session",
    }


@read_snapshot
def read_chat_state(campaign_slug, *, dependencies):
    previous_visibility = g.pop("campaign_visibility_cache", None)
    try:
        repository = auth.get_repository_store()
        with reuse_committed_campaign_facts(repository, campaign_slug):
            return _read_authorized_chat_state(campaign_slug=campaign_slug, dependencies=dependencies, repository=repository)
    except CommittedSourceConflict:
        return auth.campaign_integrity_unavailable_response()
    finally:
        g.pop("campaign_visibility_cache", None)
        if previous_visibility is not None:
            g.campaign_visibility_cache = previous_visibility


@auth.campaign_scope_access_required("session")
def _read_authorized_chat_state(campaign_slug, *, dependencies, repository):
    if not chat_poll_enabled(campaign_slug):
        abort(404)

    started = time.perf_counter()

    def respond(payload, *, changed=False, render_ms=0.0):
        response = dependencies.build_live_json_response(
            {"kind": "session-chat-v1", "changed": changed, **payload},
            view_name="session-chat", changed=changed, live_revision=None,
            state_check_ms=(time.perf_counter() - started) * 1000 - render_ms,
            render_ms=render_ms,
        )
        response.headers["Cache-Control"] = "private, no-store"
        return response

    def reconcile():
        return respond({"reconcile": True})

    try:
        if not active():
            return reconcile()
    except CommittedSourceConflict:
        return auth.campaign_integrity_unavailable_response()

    service = dependencies.get_campaign_session_service()
    auth_store = auth.get_auth_store()
    basis = session_chat_campaign_basis(repository, campaign_slug)
    if basis is None or not _native_chat_readers(dependencies, service, auth_store):
        return reconcile()
    if auth.get_current_auth_source() not in {"browser_session", "anonymous"}:
        return reconcile()
    if not auth.has_current_request_read_identity():
        abort(403)
    user = auth.get_current_user()
    user_id = user.id if user else 0
    role = auth.get_campaign_role(campaign_slug)
    manager = role in ("admin", "dm") and auth.can_manage_campaign_session(campaign_slug)
    if request.headers.get("X-Session-Chat-View") != ("manager" if manager else "ordinary"):
        return reconcile()
    can_post = auth.can_post_campaign_session_messages(campaign_slug)
    if request.headers.get("X-Session-Chat-Can-Post") != ("1" if can_post else "0"):
        return reconcile()

    active_session = service.get_active_session(campaign_slug)
    if (active_session is None or request.headers.get("X-Session-Chat-Session") != str(active_session.id)):
        return reconcile()

    latest = service.store.read_chat_poll_rows(
        active_session.id, viewer_user_id=user_id,
        include_private_messages=manager, limit=SESSION_CHAT_PAGE_SIZE + 1,
    )
    has_older = len(latest) > SESSION_CHAT_PAGE_SIZE
    rows = list(reversed(latest[:SESSION_CHAT_PAGE_SIZE]))
    article_ids = set()
    for row in rows:
        if (any(type(value) not in {str, int, type(None)} for value in row)
                or row["campaign_slug"] != campaign_slug or type(row["body_text"]) is not str
                or len(row["body_text"]) > 4000 or type(row["created_at"]) is not str or not row["created_at"]):
            return reconcile()
        kind, article_id = row["message_type"], row["article_id"]
        if kind == "article_reveal" and type(article_id) is int and article_id > 0:
            article_ids.add(article_id)
        elif kind != "chat" or article_id is not None:
            return reconcile()

    rich_articles = _revealed_chat_articles(service, campaign_slug, active_session.id, article_ids)
    if rich_articles is None:
        return reconcile()
    articles, labels = rich_articles
    preferences = auth.get_current_user_preferences()
    if user_id and auth_store.get_user_preferences(user_id).session_chat_order != preferences.session_chat_order:
        return reconcile()
    secret = current_app.secret_key
    if not secret:
        return reconcile()
    link_digest, campaign = _visible_chat_links(campaign_slug, dependencies, repository, basis) if articles else (None, None)
    key = secret.encode() if isinstance(secret, str) else secret
    snapshot = [
        "session-chat-window-v2", current_app.config["APP_BUILD_ID"], request.script_root,
        campaign_slug, active_session.id, active_session.started_at.isoformat(),
        user_id, role, manager, can_post, preferences.session_chat_order,
        has_older, [tuple(row) for row in rows], link_digest,
        [(article.id, article.title, article.body_markdown, article.source_page_ref,
          (labels[article.id].alt_text, labels[article.id].caption) if article.id in labels else None)
         for article in articles],
    ]
    encoded = json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")).encode()
    cursor = hmac.new(key, encoded, hashlib.sha256).hexdigest()
    supplied = request.headers.get(CURSOR_HEADER, "")
    if CURSOR.fullmatch(supplied) and hmac.compare_digest(supplied, cursor):
        return respond({"cursor": cursor})

    render_started = time.perf_counter()
    messages, recipient_names = service.store.chat_poll_presentation(rows)
    if articles and campaign is None:
        campaign = dependencies.load_campaign_context(campaign_slug)
    presented = session_presenter.present_session_messages(
        campaign, messages, articles, labels, recipient_names=recipient_names,
        image_url_builder=lambda article_id: url_for("campaign_session_article_image", campaign_slug=campaign_slug,
                                                     article_id=article_id),
    )
    env = current_app.jinja_env
    chat = env.get_template("_session_chat_card.html").render(
        session_messages=presented, current_user_preferences=preferences, chat_is_open=True,
        can_post_messages=can_post, session_chat_has_older=has_older,
        active_session_id=active_session.id, campaign_slug=campaign_slug,
    )
    status = env.get_template("_session_status_card.html").render(
        active_session=session_presenter.present_session_record(active_session, message_count=len(messages)),
        session_subpage="session", session_chat_has_older=has_older,
    )
    return respond(
        {"cursor": cursor, "chat_html": chat, "status_html": status}, changed=True,
        render_ms=(time.perf_counter() - render_started) * 1000,
    )
