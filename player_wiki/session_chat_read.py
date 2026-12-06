"""Opt-in, bounded Session chat readings on one native read snapshot."""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import time

from flask import abort, current_app, request, session

from . import auth
from .committed_publication import CommittedSourceConflict, active, read_snapshot
from .repository_store import reuse_committed_campaign_facts
from .session_models import SESSION_CHAT_PAGE_SIZE
from .session_presenter import present_session_messages, present_session_record

CURSOR_HEADER = "X-Session-Chat-Cursor"
CURSOR = re.compile(r"[0-9a-f]{64}")


def is_session_chat_history_request() -> bool:
    return request.endpoint == "campaign_session_view" and "history" in request.args


def chat_poll_enabled(campaign_slug: str) -> bool:
    campaigns = current_app.config.get("SESSION_CHAT_POLL_CAMPAIGNS", ())
    return type(campaigns) in (tuple, frozenset) and campaign_slug in campaigns


def _observe_viewer(campaign_slug):
    """Check the native request identity against the same DB read as the feed."""
    user = auth.get_current_user()
    source = auth.get_current_auth_source()
    role = auth.get_campaign_role(campaign_slug)
    if source == "anonymous" and user is None:
        return 0, role
    if source != "browser_session" or user is None or auth.get_view_as_user() is not None:
        return None

    store = auth.get_auth_store()
    raw_token = session.get(auth.AUTH_SESSION_KEY)
    request_session = auth.get_current_session_record()
    live_session = store.get_active_session(raw_token) if isinstance(raw_token, str) and raw_token else None
    current_user = store.get_user_by_id(user.id)
    if (live_session is None or request_session is None or live_session.id != request_session.id
            or live_session.user_id != user.id or current_user is None
            or not current_user.is_active or current_user.is_admin != user.is_admin):
        abort(403)
    membership = store.get_membership(user.id, campaign_slug, statuses=("active",))
    current_role = "admin" if current_user.is_admin else (membership.role if membership else None)
    if current_role != role:
        abort(403)
    return user.id, role


@read_snapshot
def read_chat_state(campaign_slug, *, dependencies):
    try:
        with reuse_committed_campaign_facts(auth.get_repository_store(), campaign_slug):
            return _read_authorized_chat_state(campaign_slug=campaign_slug, dependencies=dependencies)
    except CommittedSourceConflict:
        return auth.campaign_integrity_unavailable_response()


@auth.campaign_scope_access_required("session")
def _read_authorized_chat_state(campaign_slug, *, dependencies):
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

    viewer = _observe_viewer(campaign_slug)
    if viewer is None:
        return reconcile()
    user_id, role = viewer
    manager = role in ("admin", "dm") and auth.can_manage_campaign_session(campaign_slug)
    if request.headers.get("X-Session-Chat-View") != ("manager" if manager else "ordinary"):
        return reconcile()
    can_post = auth.can_post_campaign_session_messages(campaign_slug)
    if request.headers.get("X-Session-Chat-Can-Post") != ("1" if can_post else "0"):
        return reconcile()

    service = dependencies.get_campaign_session_service()
    active_session = service.get_active_session(campaign_slug)
    if (active_session is None or request.headers.get("X-Session-Chat-Session") != str(active_session.id)):
        return reconcile()

    rows = service.store.read_chat_poll_rows(
        active_session.id, viewer_user_id=user_id,
        include_private_messages=manager, limit=SESSION_CHAT_PAGE_SIZE + 1,
    )
    if (len(rows) > SESSION_CHAT_PAGE_SIZE
            or any(r["message_type"] != "chat" or r["article_id"] is not None
                   or r["campaign_slug"] != campaign_slug or len(r["body_text"]) > 4000 for r in rows)):
        # Rich reveals, pagination and unsupported historical shapes remain on
        # the native projection. A hidden message cannot choose this branch.
        return reconcile()

    preferences = auth.get_current_user_preferences()
    secret = current_app.secret_key
    if not secret:
        return reconcile()
    key = secret.encode() if isinstance(secret, str) else secret
    snapshot = [
        "session-chat-v1", campaign_slug, active_session.id, active_session.started_at.isoformat(),
        user_id, role, manager, can_post, preferences.session_chat_order,
        [tuple(row) for row in rows],
    ]
    encoded = json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")).encode()
    cursor = hmac.new(key, encoded, hashlib.sha256).hexdigest()
    supplied = request.headers.get(CURSOR_HEADER, "")
    if CURSOR.fullmatch(supplied) and hmac.compare_digest(supplied, cursor):
        return respond({"cursor": cursor})

    render_started = time.perf_counter()
    messages, recipient_names = service.store.chat_poll_presentation(rows)
    presented = present_session_messages(
        None, messages, [], {}, image_url_builder=None, recipient_names=recipient_names,
    )
    env = current_app.jinja_env
    chat = env.get_template("_session_chat_card.html").render(
        session_messages=presented, current_user_preferences=preferences, chat_is_open=True,
        can_post_messages=can_post,
    )
    status = env.get_template("_session_status_card.html").render(
        active_session=present_session_record(active_session, message_count=len(messages)),
        session_subpage="session",
    )
    return respond(
        {"cursor": cursor, "chat_html": chat, "status_html": status}, changed=True,
        render_ms=(time.perf_counter() - render_started) * 1000,
    )
