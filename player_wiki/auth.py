from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from functools import partial, wraps
from urllib.parse import urljoin, urlsplit

from flask import Flask, abort, current_app, g, jsonify, make_response, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash
from .incident_diagnostics import access_decision

from ._native_read_policy import _capture_function_recipe, _function_recipe_matches
from .auth_store import (
    ApiTokenRecord,
    AuthStore,
    CampaignMembership,
    DEFAULT_FRONTEND_MODE,
    DEFAULT_SESSION_CHAT_ORDER,
    SESSION_CHAT_ORDER_CHOICES,
    SESSION_CHAT_ORDER_LABELS,
    UserAccount,
    UserPreferences,
    is_valid_session_chat_order,
    normalize_session_chat_order,
    utcnow,
)
from .auth_account_settings_view_routes import (
    AuthAccountSettingsViewRouteDependencies,
    register_auth_account_settings_view_route,
)
from .auth_account_session_chat_order_routes import (
    AuthAccountSessionChatOrderRouteDependencies,
    register_auth_account_session_chat_order_route,
)
from .auth_account_theme_routes import (
    AuthAccountThemeRouteDependencies,
    register_auth_account_theme_route,
)
from .auth_invite_setup_routes import (
    AuthInviteSetupRouteDependencies,
    register_auth_invite_setup_route,
)
from .auth_password_reset_routes import (
    AuthPasswordResetRouteDependencies,
    register_auth_password_reset_route,
)
from .auth_sign_in_routes import AuthSignInRouteDependencies, register_auth_sign_in_routes
from .auth_sign_out_routes import AuthSignOutRouteDependencies, register_auth_sign_out_route
from .campaign_visibility import (
    CAMPAIGN_VISIBILITY_SCOPES,
    DEFAULT_CAMPAIGN_VISIBILITY_BY_SCOPE,
    VISIBILITY_DM,
    VISIBILITY_LABELS,
    VISIBILITY_ORDER,
    VISIBILITY_PLAYERS,
    VISIBILITY_PRIVATE,
    VISIBILITY_PUBLIC,
    build_default_campaign_visibility_by_scope,
    is_valid_visibility_scope,
    most_private_visibility,
)
from .csrf import enforce_csrf
from .models import Campaign
from .login_throttle import LoginThrottle, account_digest, canonical_client_key
from .repository import Repository
from .repository_store import CampaignAccessFacts, RepositoryStore
from .committed_publication import CommittedSourceConflict
from .runtime_health import HEALTH_PROBE_ENDPOINTS
from .themes import ThemePreset, get_theme_preset, is_valid_theme_key, list_theme_presets, normalize_theme_key

AUTH_SESSION_KEY = "auth_session_token"
VIEW_AS_SESSION_KEY = "view_as_user_id"
VIEW_AS_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
SIGN_IN_FAILURE_MESSAGE = "Sign-in failed. Check your email and password."
SIGN_IN_THROTTLED_MESSAGE = "Sign-in is temporarily unavailable. Please try again later."
MIN_PASSWORD_LENGTH = 8
_DUMMY_PASSWORD = "campaign-player-wiki-login-dummy"
_DUMMY_PASSWORD_HASH = generate_password_hash(_DUMMY_PASSWORD)


@dataclass(slots=True)
class CampaignAccessEntry:
    campaign: Campaign
    role: str


def _coerce_view_as_user_id(value: object) -> int | None:
    try:
        user_id = int(value)
    except (TypeError, ValueError):
        return None
    return user_id if user_id > 0 else None


def _path_supports_view_as(path: str) -> bool:
    return (
        path == "/api/v1/campaigns"
        or path.startswith("/api/v1/campaigns/")
        or path.startswith("/campaigns/")
    )


def load_authenticated_user(
    user: UserAccount,
    *,
    auth_source: str,
    memberships: list[CampaignMembership],
    preferences_row,
    session_record=None,
    api_token_record: ApiTokenRecord | None = None,
) -> None:
    preferences = get_auth_store().map_joined_user_preferences(preferences_row, user_id=user.id)
    g.authenticated_user = user
    g.authenticated_memberships = memberships
    g.current_user = user
    g.current_memberships = memberships
    g.view_as_user = None
    g.view_as_memberships = []
    g.current_session_record = session_record
    g.current_api_token_record = api_token_record
    g.current_auth_source = auth_source
    g.current_user_preferences = preferences
    g.current_theme = get_theme_preset(preferences.theme_key)


def apply_view_as_identity_if_requested(store: AuthStore):
    requested_user_id = _coerce_view_as_user_id(session.get(VIEW_AS_SESSION_KEY))
    if requested_user_id is None:
        session.pop(VIEW_AS_SESSION_KEY, None)
        return None

    actor = get_authenticated_user()
    if actor is None or not actor.is_admin:
        session.pop(VIEW_AS_SESSION_KEY, None)
        return None

    target = store.get_user_by_id(requested_user_id)
    if target is None or not target.is_active:
        session.pop(VIEW_AS_SESSION_KEY, None)
        return None

    if not _path_supports_view_as(request.path):
        return None

    if request.method not in VIEW_AS_SAFE_METHODS:
        if request.path.startswith("/api/"):
            return jsonify(
                {
                    "ok": False,
                    "error": {
                        "code": "view_as_read_only",
                        "message": "View As mode is read-only for campaign API writes. Exit View As before making changes.",
                        "details": {},
                    },
                }
            ), 403
        abort(403)

    memberships = store.list_memberships_for_user(target.id, statuses=("active",))
    g.view_as_user = target
    g.view_as_memberships = memberships
    g.current_user = target
    g.current_memberships = memberships
    g.current_auth_source = "view_as"
    return None


def extract_api_bearer_token() -> str | None:
    raw_header = request.headers.get("Authorization", "").strip()
    if not raw_header:
        return None
    scheme, _, credentials = raw_header.partition(" ")
    if scheme.lower() != "bearer":
        return None
    token = credentials.strip()
    return token or None


def load_request_identity() -> None:
    if request.endpoint in HEALTH_PROBE_ENDPOINTS or request.path.startswith("/static/"):
        return

    g.current_user = None
    g.authenticated_user = None
    g.current_memberships = []
    g.authenticated_memberships = []
    g.view_as_user = None
    g.view_as_memberships = []
    g.current_session_record = None
    g.current_api_token_record = None
    g.current_auth_source = "anonymous"
    g.campaign_visibility_cache = {}
    g.current_user_preferences = UserPreferences(
        user_id=0,
        theme_key=get_theme_preset(None).key,
        session_chat_order=DEFAULT_SESSION_CHAT_ORDER,
        frontend_mode=DEFAULT_FRONTEND_MODE,
        updated_at=utcnow(),
    )
    g.current_theme = get_theme_preset(None)

    store = get_auth_store()
    raw_api_token = extract_api_bearer_token()
    api_token_to_revoke: ApiTokenRecord | None = None
    if raw_api_token is not None:
        api_token_record = store.get_active_api_token(raw_api_token)
        if api_token_record is not None:
            user, preferences_row = store.get_user_with_preferences_row(api_token_record.user_id)
            if user is None or not user.is_active:
                api_token_to_revoke = api_token_record
            else:
                memberships = store.list_memberships_for_user(user.id, statuses=("active",))
                load_authenticated_user(
                    user,
                    auth_source="api_token",
                    memberships=memberships,
                    preferences_row=preferences_row,
                    api_token_record=api_token_record,
                )

                touch_after_seconds = current_app.config["SESSION_TOUCH_INTERVAL_SECONDS"]
                if (utcnow() - api_token_record.last_used_at).total_seconds() >= touch_after_seconds:
                    store.touch_api_token(api_token_record.id)
                return

    raw_token = session.get(AUTH_SESSION_KEY)
    if not raw_token:
        if api_token_to_revoke is not None:
            store.revoke_api_token(api_token_to_revoke.id)
        return

    session_record = store.get_active_session(raw_token)
    if session_record is None:
        session.pop(AUTH_SESSION_KEY, None)
        return

    user, preferences_row = store.get_user_with_preferences_row(session_record.user_id)
    if user is None or not user.is_active:
        store.revoke_session(session_record.id)
        session.pop(AUTH_SESSION_KEY, None)
        return

    memberships = store.list_memberships_for_user(user.id, statuses=("active",))
    load_authenticated_user(
        user,
        auth_source="browser_session",
        memberships=memberships,
        preferences_row=preferences_row,
        session_record=session_record,
    )

    view_as_response = apply_view_as_identity_if_requested(store)
    if view_as_response is not None:
        return view_as_response

    csrf_response = enforce_csrf()
    if csrf_response is not None:
        return csrf_response

    touch_after_seconds = current_app.config["SESSION_TOUCH_INTERVAL_SECONDS"]
    if (utcnow() - session_record.last_seen_at).total_seconds() >= touch_after_seconds:
        store.touch_session(session_record.id)

    if api_token_to_revoke is not None:
        store.revoke_api_token(api_token_to_revoke.id)

def register_auth(app: Flask) -> None:
    def render_account_settings_page(*, status_code: int = 200):
        if request.method == "POST":
            pending_theme = request.form.get("theme_key", "")
            pending_chat_order = request.form.get("session_chat_order", "")
        else:
            pending_theme = request.args.get("pending_theme", "")
            pending_chat_order = request.args.get("pending_chat_order", "")
        saved_theme = get_current_theme().key
        saved_chat_order = get_current_user_preferences().session_chat_order
        rendered = render_template(
            "account_settings.html",
            theme_presets=list_theme_presets(),
            selected_theme_key=saved_theme,
            selected_theme_form_value=(
                normalize_theme_key(pending_theme) if is_valid_theme_key(pending_theme) else saved_theme
            ),
            session_chat_order_choices=SESSION_CHAT_ORDER_CHOICES,
            selected_session_chat_order=saved_chat_order,
            selected_session_chat_order_form_value=(
                normalize_session_chat_order(pending_chat_order)
                if is_valid_session_chat_order(pending_chat_order) else saved_chat_order
            ),
        )
        if status_code == 200:
            return rendered
        return rendered, status_code

    def redirect_account_settings_page(*, pending_theme: str = "", pending_chat_order: str = ""):
        drafts = {}
        if is_valid_theme_key(pending_theme):
            normalized_theme = normalize_theme_key(pending_theme)
            if normalized_theme != get_current_theme().key:
                drafts["pending_theme"] = normalized_theme
        if is_valid_session_chat_order(pending_chat_order):
            normalized_order = normalize_session_chat_order(pending_chat_order)
            if normalized_order != get_current_user_preferences().session_chat_order:
                drafts["pending_chat_order"] = normalized_order
        return redirect(url_for("account_settings_view", **drafts))

    @app.context_processor
    def inject_auth_context() -> dict[str, object]:
        return {
            "current_user": get_current_user(),
            "current_user_preferences": get_current_user_preferences(),
            "current_theme": get_current_theme(),
            "minimum_password_length": MIN_PASSWORD_LENGTH,
            "has_campaign_access": can_access_campaign,
            "campaign_role_for_current_user": get_campaign_role,
            "can_manage_campaign_session": can_manage_campaign_session,
            "can_manage_campaign_combat": can_manage_campaign_combat,
            "can_manage_campaign_dm_content": can_manage_campaign_dm_content,
            "can_manage_campaign_systems": can_manage_campaign_systems,
            "can_edit_shared_systems_entries": can_edit_shared_systems_entries,
            "can_manage_campaign_content": can_manage_campaign_content,
            "can_post_campaign_session_messages": can_post_campaign_session_messages,
            "can_access_campaign_scope": can_access_campaign_scope,
            "campaign_visibility_for_scope": get_campaign_scope_visibility,
            "effective_campaign_visibility_for_scope": get_effective_campaign_visibility,
            "campaign_visibility_label": lambda value: VISIBILITY_LABELS.get(value, value.title()),
            "can_manage_campaign_visibility": can_manage_campaign_visibility,
        }

    register_auth_sign_in_routes(
        app,
        dependencies=AuthSignInRouteDependencies(
            get_current_user=lambda: get_current_user(),
            get_auth_store=lambda: get_auth_store(),
            get_login_throttle=lambda: get_login_throttle(),
            account_digest=lambda email: account_digest(email),
            canonical_client_key=lambda raw: canonical_client_key(raw),
            render_throttled_sign_in=lambda **kwargs: _render_throttled_sign_in(**kwargs),
            check_sign_in_password=lambda user, password: _check_sign_in_password(user, password),
            sign_in_failure_message=lambda: SIGN_IN_FAILURE_MESSAGE,
            begin_browser_session=lambda raw_token: begin_browser_session(raw_token),
            resolve_next_url=lambda next_url: resolve_next_url(next_url),
        ),
    )

    register_auth_sign_out_route(
        app,
        dependencies=AuthSignOutRouteDependencies(
            login_required=login_required,
            get_current_session_record=lambda: get_current_session_record(),
            get_auth_store=lambda: get_auth_store(),
        ),
    )

    register_auth_account_settings_view_route(
        app,
        dependencies=AuthAccountSettingsViewRouteDependencies(
            login_required=login_required,
            render_account_settings_page=render_account_settings_page,
        ),
    )

    require_account_preference_login = partial(
        login_required, sign_in_next_endpoint="account_settings_view"
    )
    register_auth_account_theme_route(
        app,
        dependencies=AuthAccountThemeRouteDependencies(
            login_required=require_account_preference_login,
            get_current_user=lambda: get_current_user(),
            is_valid_theme_key=lambda value: is_valid_theme_key(value),
            render_account_settings_page=render_account_settings_page,
            redirect_account_settings_page=redirect_account_settings_page,
            get_theme_preset=lambda value: get_theme_preset(value),
            normalize_theme_key=lambda value: normalize_theme_key(value),
            get_auth_store=lambda: get_auth_store(),
        ),
    )

    register_auth_account_session_chat_order_route(
        app,
        dependencies=AuthAccountSessionChatOrderRouteDependencies(
            login_required=require_account_preference_login,
            get_current_user=lambda: get_current_user(),
            is_valid_session_chat_order=lambda value: is_valid_session_chat_order(value),
            render_account_settings_page=render_account_settings_page,
            redirect_account_settings_page=redirect_account_settings_page,
            normalize_session_chat_order=lambda value: normalize_session_chat_order(value),
            get_auth_store=lambda: get_auth_store(),
            session_chat_order_labels=lambda: SESSION_CHAT_ORDER_LABELS,
        ),
    )

    register_auth_invite_setup_route(
        app,
        dependencies=AuthInviteSetupRouteDependencies(
            get_auth_store=lambda: get_auth_store(),
            password_field_errors=lambda password, confirmation: password_field_errors(
                password, confirmation
            ),
            generate_password_hash=lambda password: generate_password_hash(password),
            timedelta=lambda **kwargs: timedelta(**kwargs),
            begin_browser_session=lambda raw_token: begin_browser_session(raw_token),
        ),
    )

    register_auth_password_reset_route(
        app,
        dependencies=AuthPasswordResetRouteDependencies(
            get_auth_store=lambda: get_auth_store(),
            password_field_errors=lambda password, confirmation: password_field_errors(
                password, confirmation
            ),
            generate_password_hash=lambda password: generate_password_hash(password),
            timedelta=lambda **kwargs: timedelta(**kwargs),
            begin_browser_session=lambda raw_token: begin_browser_session(raw_token),
        ),
    )

    @app.get("/campaigns")
    def campaign_picker() -> str:
        user = get_current_user()
        catalog = get_campaign_catalog()
        if user is None:
            entries = get_public_campaign_entries(catalog)
        else:
            entries = get_accessible_campaign_entries(catalog)
        return render_template(
            "campaign_picker.html",
            campaign_entries=entries,
        )


def get_auth_store() -> AuthStore:
    return current_app.extensions["auth_store"]


def get_login_throttle() -> LoginThrottle:
    return current_app.extensions["login_throttle"]


def _check_sign_in_password(user: UserAccount | None, password: str) -> bool:
    password_hash = user.password_hash if user is not None and user.password_hash else _DUMMY_PASSWORD_HASH
    hash_parts = password_hash.split("$", 2)
    if len(hash_parts) != 3 or not all(hash_parts):
        return check_password_hash(_DUMMY_PASSWORD_HASH, password) and False
    try:
        return check_password_hash(password_hash, password)
    except (TypeError, ValueError):
        # Malformed legacy hashes fail generically. The dummy check supplies
        # the same expensive work factor without interpreting attacker input.
        return check_password_hash(_DUMMY_PASSWORD_HASH, password) and False


def _render_throttled_sign_in(
    *,
    email: str,
    next_url: str,
    retry_after: int | None,
):
    response = current_app.make_response(
        (render_template(
            "sign_in.html",
            email=email,
            next_url=next_url,
            sign_in_error=SIGN_IN_THROTTLED_MESSAGE,
        ), 429)
    )
    response.headers["Retry-After"] = str(max(1, int(retry_after or 1)))
    return response


def get_repository_store() -> RepositoryStore:
    return current_app.extensions["repository_store"]


def get_repository() -> Repository:
    return get_repository_store().get()


_native_catalog_repository = get_repository


def get_campaign_catalog(repository_provider: Callable[[], Repository] | None = None) -> Repository:
    provider = get_repository if repository_provider is None else repository_provider
    if provider is not _native_catalog_repository:
        return provider()
    store = get_repository_store()
    return store.get_campaign_catalog() if type(store) is RepositoryStore else provider()


def get_campaign_access_facts(campaign_slug: str) -> CampaignAccessFacts | None:
    from .prepared_character_runtime import campaign_facts
    prepared, facts = campaign_facts(campaign_slug)
    if prepared:
        return facts
    return get_repository_store().get_campaign_access_facts(campaign_slug)


def campaign_integrity_unavailable_response():
    """A campaign-independent response when trusted activation proof fails."""
    response = make_response("", 503)
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Retry-After"] = "5"
    return response


def get_systems_service():
    return current_app.extensions["systems_service"]


def get_current_user() -> UserAccount | None:
    user = getattr(g, "current_user", None)
    return user if isinstance(user, UserAccount) else None


def get_authenticated_user() -> UserAccount | None:
    user = getattr(g, "authenticated_user", None)
    return user if isinstance(user, UserAccount) else None


def get_view_as_user() -> UserAccount | None:
    user = getattr(g, "view_as_user", None)
    return user if isinstance(user, UserAccount) else None


def get_requested_view_as_user() -> UserAccount | None:
    actor = get_authenticated_user()
    if actor is None or not actor.is_admin:
        return None

    requested_user_id = _coerce_view_as_user_id(session.get(VIEW_AS_SESSION_KEY))
    if requested_user_id is None:
        return None

    target = get_auth_store().get_user_by_id(requested_user_id)
    return target if target is not None and target.is_active else None


def set_requested_view_as_user_id(user_id: int) -> None:
    session[VIEW_AS_SESSION_KEY] = int(user_id)


def clear_requested_view_as_user_id() -> None:
    session.pop(VIEW_AS_SESSION_KEY, None)


def get_current_memberships() -> list[CampaignMembership]:
    memberships = getattr(g, "current_memberships", [])
    return memberships if isinstance(memberships, list) else []


def get_current_session_record():
    return getattr(g, "current_session_record", None)


def get_current_auth_source() -> str:
    value = getattr(g, "current_auth_source", "anonymous")
    return value if isinstance(value, str) else "anonymous"


def get_current_theme() -> ThemePreset:
    theme = getattr(g, "current_theme", None)
    return theme if isinstance(theme, ThemePreset) else get_theme_preset(None)


def get_current_user_preferences() -> UserPreferences:
    preferences = getattr(g, "current_user_preferences", None)
    if isinstance(preferences, UserPreferences):
        return preferences
    return UserPreferences(
        user_id=0,
        theme_key=get_theme_preset(None).key,
        session_chat_order=DEFAULT_SESSION_CHAT_ORDER,
        frontend_mode=DEFAULT_FRONTEND_MODE,
        updated_at=utcnow(),
    )


def get_campaign_visibility_settings(campaign_slug: str) -> dict[str, str]:
    cache = getattr(g, "campaign_visibility_cache", None)
    if not isinstance(cache, dict):
        cache = {}
        g.campaign_visibility_cache = cache

    if campaign_slug in cache:
        return dict(cache[campaign_slug])

    settings = get_campaign_default_visibility_settings(campaign_slug)
    for setting in get_auth_store().list_campaign_visibility_settings(campaign_slug):
        if setting.scope in CAMPAIGN_VISIBILITY_SCOPES:
            settings[setting.scope] = setting.visibility

    cache[campaign_slug] = dict(settings)
    return settings


def get_campaign_default_visibility_settings(campaign_slug: str) -> dict[str, str]:
    campaign = get_campaign_access_facts(campaign_slug)
    system_code = campaign.system if campaign is not None else ""
    return build_default_campaign_visibility_by_scope(system_code)


def get_campaign_default_scope_visibility(campaign_slug: str, scope: str) -> str:
    normalized_scope = scope.strip().lower()
    if not is_valid_visibility_scope(normalized_scope):
        return VISIBILITY_PRIVATE
    return get_campaign_default_visibility_settings(campaign_slug).get(
        normalized_scope,
        DEFAULT_CAMPAIGN_VISIBILITY_BY_SCOPE[normalized_scope],
    )


def clear_campaign_visibility_cache(campaign_slug: str | None = None) -> None:
    cache = getattr(g, "campaign_visibility_cache", None)
    if not isinstance(cache, dict):
        return
    if campaign_slug is None:
        cache.clear()
        return
    cache.pop(campaign_slug, None)


def get_campaign_scope_visibility(campaign_slug: str, scope: str) -> str:
    normalized_scope = scope.strip().lower()
    if not is_valid_visibility_scope(normalized_scope):
        return VISIBILITY_PRIVATE
    settings = get_campaign_visibility_settings(campaign_slug)
    if normalized_scope in settings:
        return settings[normalized_scope]
    return get_campaign_default_scope_visibility(campaign_slug, normalized_scope)


def get_effective_campaign_visibility(campaign_slug: str, scope: str) -> str:
    normalized_scope = scope.strip().lower()
    if not is_valid_visibility_scope(normalized_scope):
        return VISIBILITY_PRIVATE

    campaign_visibility = get_campaign_scope_visibility(campaign_slug, "campaign")
    if normalized_scope == "campaign":
        return campaign_visibility
    return most_private_visibility(
        campaign_visibility,
        get_campaign_scope_visibility(campaign_slug, normalized_scope),
    )


def role_satisfies_visibility(role: str | None, visibility: str) -> bool:
    if visibility == VISIBILITY_PUBLIC:
        return True
    if visibility == VISIBILITY_PLAYERS:
        return role in {"player", "dm"}
    if visibility == VISIBILITY_DM:
        return role == "dm"
    return False


def get_accessible_campaign_entries(repository: Repository | None = None) -> list[CampaignAccessEntry]:
    user = get_current_user()
    if user is None:
        return []

    repository = repository or get_repository()
    if user.is_admin:
        entries = [CampaignAccessEntry(campaign=campaign, role="admin") for campaign in repository.campaigns.values()]
        return sorted(entries, key=lambda entry: entry.campaign.title.lower())

    entries: list[CampaignAccessEntry] = []
    for campaign in repository.campaigns.values():
        if not can_access_campaign_scope(campaign.slug, "campaign"):
            continue
        entries.append(CampaignAccessEntry(campaign=campaign, role=get_campaign_role(campaign.slug) or "public"))

    return sorted(entries, key=lambda entry: entry.campaign.title.lower())


def get_public_campaign_entries(repository: Repository | None = None) -> list[CampaignAccessEntry]:
    repository = repository or get_repository()
    entries = [
        CampaignAccessEntry(campaign=campaign, role="public")
        for campaign in repository.campaigns.values()
        if get_effective_campaign_visibility(campaign.slug, "campaign") == VISIBILITY_PUBLIC
    ]
    return sorted(entries, key=lambda entry: entry.campaign.title.lower())


def can_access_campaign(campaign_slug: str) -> bool:
    return can_access_campaign_scope(campaign_slug, "campaign")


def can_access_campaign_scope(campaign_slug: str, scope: str) -> bool:
    if get_campaign_access_facts(campaign_slug) is None:
        return False

    user = get_current_user()
    if user is not None and user.is_admin:
        return True

    effective_visibility = get_effective_campaign_visibility(campaign_slug, scope)
    if effective_visibility == VISIBILITY_PUBLIC:
        return True
    return role_satisfies_visibility(get_campaign_role(campaign_slug), effective_visibility)


def get_campaign_role(campaign_slug: str) -> str | None:
    user = get_current_user()
    if user is None:
        return None
    if user.is_admin:
        return "admin"
    membership = next(
        (item for item in get_current_memberships() if item.campaign_slug == campaign_slug and item.status == "active"),
        None,
    )
    return membership.role if membership else None


def get_owned_character_slugs(campaign_slug: str) -> set[str]:
    user = get_current_user()
    if (
        user is None
        or get_campaign_role(campaign_slug) != "player"
        or not can_access_campaign_scope(campaign_slug, "campaign")
    ):
        return set()
    assignments = get_auth_store().list_character_assignments_for_user(
        user.id,
        campaign_slug=campaign_slug,
    )
    return {assignment.character_slug for assignment in assignments}

def can_access_own_character(campaign_slug: str, character_slug: str) -> bool:
    user = get_current_user()
    if user is None or get_campaign_role(campaign_slug) != "player":
        return False
    if not can_access_campaign_scope(campaign_slug, "campaign"):
        return False
    assignment = get_auth_store().get_character_assignment(campaign_slug, character_slug)
    return assignment is not None and assignment.user_id == user.id


def can_access_campaign_route_scope(
    campaign_slug: str,
    scope: str,
    *,
    scope_access: Callable[[str, str], bool],
    character_access: Callable[[str, str], bool],
    own_character: bool,
    character_slug: object,
) -> bool:
    return scope_access(campaign_slug, scope) or (
        own_character
        and scope == "characters"
        and isinstance(character_slug, str)
        and character_access(campaign_slug, character_slug)
    )


def can_edit_character(campaign_slug: str, character_slug: str) -> bool:
    user = get_current_user()
    if user is None:
        return False
    if user.is_admin:
        return True
    if get_campaign_role(campaign_slug) == "dm":
        return any(
            can_access_campaign_scope(campaign_slug, scope)
            for scope in ("characters", "session", "combat")
        )
    return can_access_own_character(campaign_slug, character_slug)


def has_session_mode_access(campaign_slug: str, character_slug: str) -> bool:
    return can_edit_character(campaign_slug, character_slug)


def _can_manage_campaign_scope(campaign_slug: str, scope: str) -> bool:
    if not can_access_campaign_scope(campaign_slug, scope):
        return False
    user = get_current_user()
    if user is None:
        return False
    if user.is_admin:
        return True
    return get_campaign_role(campaign_slug) == "dm"


def can_manage_campaign_session(campaign_slug: str) -> bool:
    return _can_manage_campaign_scope(campaign_slug, "session")


def can_manage_campaign_combat(campaign_slug: str) -> bool:
    return _can_manage_campaign_scope(campaign_slug, "combat")


def can_manage_campaign_dm_content(campaign_slug: str) -> bool:
    return _can_manage_campaign_scope(campaign_slug, "dm_content")


def can_manage_campaign_systems(campaign_slug: str) -> bool:
    return _can_manage_campaign_scope(campaign_slug, "systems")


def can_edit_shared_systems_entries(campaign_slug: str) -> bool:
    user = get_current_user()
    if user is None:
        return False
    if get_campaign_access_facts(campaign_slug) is None:
        return False
    if user.is_admin:
        return True
    if get_campaign_role(campaign_slug) != "dm":
        return False
    if not can_manage_campaign_systems(campaign_slug):
        return False
    policy = get_systems_service().get_campaign_policy(campaign_slug)
    return bool(policy and policy.allow_dm_shared_core_entry_edits)


def _can_manage_campaign(campaign_slug: str) -> bool:
    user = get_current_user()
    if user is None:
        return False
    if user.is_admin:
        return get_campaign_access_facts(campaign_slug) is not None
    return get_campaign_role(campaign_slug) == "dm" and can_access_campaign_scope(campaign_slug, "campaign")


def can_manage_campaign_content(campaign_slug: str) -> bool:
    return _can_manage_campaign(campaign_slug)


def get_effective_campaign_systems_source_visibility(campaign_slug: str, source_id: str) -> str:
    service = get_systems_service()
    source_state = service.get_campaign_source_state(campaign_slug, source_id)
    if source_state is None or not source_state.is_enabled:
        return VISIBILITY_PRIVATE
    return most_private_visibility(
        get_effective_campaign_visibility(campaign_slug, "systems"),
        source_state.default_visibility,
    )


def can_access_campaign_systems_source(campaign_slug: str, source_id: str) -> bool:
    if get_campaign_access_facts(campaign_slug) is None:
        return False
    user = get_current_user()
    if user is not None and user.is_admin:
        return True
    effective_visibility = get_effective_campaign_systems_source_visibility(campaign_slug, source_id)
    if effective_visibility == VISIBILITY_PUBLIC:
        return True
    return role_satisfies_visibility(get_campaign_role(campaign_slug), effective_visibility)


def get_effective_campaign_systems_entry_visibility(
    campaign_slug: str, entry_slug: str, *, systems_service=None,
    campaign_visibility: str | None = None,
) -> str:
    service = systems_service if systems_service is not None else get_systems_service()
    entry = service.get_entry_by_slug_for_campaign(campaign_slug, entry_slug)
    if entry is None:
        return VISIBILITY_PRIVATE
    if systems_service is None and not service.is_entry_enabled_for_campaign(campaign_slug, entry):
        return VISIBILITY_PRIVATE
    override = service.store.get_campaign_entry_override(campaign_slug, entry.entry_key)
    source_state = service.get_campaign_source_state(campaign_slug, entry.source_id)
    if source_state is None or not source_state.is_enabled:
        return VISIBILITY_PRIVATE
    # The Character read view has stricter authoring enablement checks. Entry
    # visibility retains the base predicate: enabled source and no disabling
    # entry override. Reuse these current records without changing that policy.
    if systems_service is not None and override is not None and override.is_enabled_override is False:
        return VISIBILITY_PRIVATE
    entry_visibility = (
        override.visibility_override
        if override is not None and override.visibility_override
        else service.get_default_entry_visibility_for_campaign(campaign_slug, entry)
    )
    entry_visibility = service.clamp_visibility_for_source(source_state.source, entry_visibility)
    return most_private_visibility(
        (get_effective_campaign_visibility(campaign_slug, "systems")
         if campaign_visibility is None else campaign_visibility),
        entry_visibility,
    )


def prepare_campaign_systems_entry_access(campaign_slug: str, campaign: Campaign | None):
    """Reuse this catalog's loaded campaign and actor; keep base entry policy."""
    if campaign is None or campaign.slug != campaign_slug:
        return lambda entry_slug: False
    user = get_current_user()
    if user is not None and user.is_admin:
        return lambda entry_slug: True
    # Read the floor once from this campaign and current policy, without either
    # reloading the repository or inheriting an earlier request-cache value.
    settings = build_default_campaign_visibility_by_scope(campaign.system)
    for setting in get_auth_store().list_campaign_visibility_settings(campaign_slug):
        if setting.scope in CAMPAIGN_VISIBILITY_SCOPES:
            settings[setting.scope] = setting.visibility
    floor = most_private_visibility(settings["campaign"], settings["systems"])
    role = get_campaign_role(campaign_slug)

    def can_access(entry_slug: str) -> bool:
        visibility = get_effective_campaign_systems_entry_visibility(
            campaign_slug, entry_slug, campaign_visibility=floor,
        )
        return role_satisfies_visibility(role, visibility)

    return can_access


def can_access_campaign_systems_entry(
    campaign_slug: str, entry_slug: str, *, systems_service=None,
) -> bool:
    if systems_service is not None:
        if not systems_service.campaign_exists_for_read(campaign_slug):
            return False
    elif get_campaign_access_facts(campaign_slug) is None:
        return False
    user = get_current_user()
    if user is not None and user.is_admin:
        return True
    effective_visibility = get_effective_campaign_systems_entry_visibility(
        campaign_slug, entry_slug, systems_service=systems_service,
    )
    if effective_visibility == VISIBILITY_PUBLIC:
        return True
    return role_satisfies_visibility(get_campaign_role(campaign_slug), effective_visibility)


def campaign_systems_search_visibilities(campaign_slug: str) -> tuple[str, ...]:
    """Entry visibilities this effective actor can read after the campaign floor."""
    if get_campaign_access_facts(campaign_slug) is None:
        return ()
    user = get_current_user()
    if user is not None and user.is_admin:
        return tuple(VISIBILITY_ORDER)
    floor = get_effective_campaign_visibility(campaign_slug, "systems")
    role = get_campaign_role(campaign_slug)
    return tuple(
        visibility for visibility in VISIBILITY_ORDER
        if role_satisfies_visibility(role, most_private_visibility(floor, visibility))
    )


def campaign_systems_browse_access(campaign_slug: str) -> tuple[tuple[str, ...], bool]:
    """Resolve this request's audience within the same snapshot as its entries."""
    campaign = get_campaign_access_facts(campaign_slug)
    if campaign is None:
        return (), False
    store = get_auth_store()
    role = None
    user = get_current_user()
    if user is not None:
        actor = get_authenticated_user()
        if actor is None:
            return (), False
        current_actor = store.get_user_by_id(actor.id)
        if (current_actor is None or not current_actor.is_active
                or current_actor.auth_version != actor.auth_version or current_actor.is_admin != actor.is_admin):
            return (), False
        auth_source = get_current_auth_source()
        if auth_source == "api_token":
            token = getattr(g, "current_api_token_record", None)
            current_token = store.get_api_token_by_id(token.id) if token is not None else None
            if current_token is None or current_token.user_id != actor.id or not current_token.is_active:
                return (), False
        elif auth_source in {"browser_session", "view_as"}:
            saved_session = get_current_session_record()
            session_token = session.get(AUTH_SESSION_KEY)
            current_session = store.get_active_session(session_token) if isinstance(session_token, str) else None
            if (saved_session is None or current_session is None
                    or current_session.id != saved_session.id or current_session.user_id != actor.id):
                return (), False
        else:
            return (), False
        if auth_source == "view_as":
            if not current_actor.is_admin:
                return (), False
            current_user = store.get_user_by_id(user.id)
            if (current_user is None or not current_user.is_active
                    or current_user.auth_version != user.auth_version or current_user.is_admin != user.is_admin):
                return (), False
        elif user.id != current_actor.id:
            return (), False
        if user.is_admin:
            return tuple(VISIBILITY_ORDER), True
        membership = store.get_membership(user.id, campaign_slug)
        role = membership.role if membership is not None else None
        if role != get_campaign_role(campaign_slug):
            return (), False

    visible_to = systems_browse_visibilities_for_role(campaign_slug, campaign.system, role, store=store)
    return visible_to, role == "dm" and bool(visible_to)


def systems_browse_visibilities_for_role(
    campaign_slug: str, system_code: str, role: str | None, *, store: AuthStore,
) -> tuple[str, ...]:
    """Evaluate the Systems audience floor for a role already resolved by the caller."""
    settings = build_default_campaign_visibility_by_scope(system_code)
    for setting in store.list_campaign_visibility_settings(campaign_slug):
        if setting.scope in CAMPAIGN_VISIBILITY_SCOPES:
            settings[setting.scope] = setting.visibility
    floor = most_private_visibility(settings["campaign"], settings["systems"])
    visible_to = tuple(
        visibility for visibility in VISIBILITY_ORDER
        if role_satisfies_visibility(role, most_private_visibility(floor, visibility))
    )
    return visible_to


def can_post_campaign_session_messages(campaign_slug: str) -> bool:
    if not can_access_campaign_scope(campaign_slug, "session"):
        return False
    user = get_current_user()
    if user is None:
        return False
    if user.is_admin:
        return True
    return get_campaign_role(campaign_slug) in {"dm", "player"}


def login_required(view, *, sign_in_next_endpoint: str | None = None):
    @wraps(view)
    def wrapped(*args, **kwargs):
        user = get_current_user()
        if user is None:
            access_decision("redirect", "authentication_required")
            next_url = request.full_path if request.query_string else request.path
            if sign_in_next_endpoint is not None:
                next_url = url_for(sign_in_next_endpoint)
            return redirect(url_for("sign_in", next=next_url))
        access_decision("allow", role="admin" if user.is_admin else "member")
        return view(*args, **kwargs)

    return wrapped


def can_manage_campaign_visibility(campaign_slug: str) -> bool:
    return _can_manage_campaign(campaign_slug)


def load_campaign_management_state(
    campaign_slug: str, actor_user_id: int, *, scope: str, campaign_system: str | None = None,
):
    """Read mutable authorization and visibility on the caller's connection."""
    store = get_auth_store()
    user = store.get_user_by_id(actor_user_id)
    if user is None or not user.is_active:
        return None
    if campaign_system is None:
        campaign = get_campaign_access_facts(campaign_slug)
        if campaign is None:
            return None
        campaign_system = campaign.system
    defaults = build_default_campaign_visibility_by_scope(campaign_system)
    configured = {
        setting.scope: setting.visibility
        for setting in store.list_campaign_visibility_settings(campaign_slug)
    }
    if not user.is_admin:
        membership = store.get_membership(user.id, campaign_slug)
        floor = most_private_visibility(
            configured.get("campaign", defaults["campaign"]),
            configured.get(scope, defaults[scope]),
        )
        if membership is None or membership.role != "dm" or not role_satisfies_visibility("dm", floor):
            return None
    return user, defaults, configured


def has_current_character_manager_authority(
    campaign_slug: str, actor_id: int, auth_store: AuthStore, *, campaign_system: str | None = None,
) -> bool:
    """Verify the original request credential and current manager scopes."""
    actor, effective = get_authenticated_user(), get_current_user()
    if actor is None or effective is None or actor.id != actor_id or effective.id != actor_id:
        return False
    management = load_campaign_management_state(
        campaign_slug, actor_id, scope="session", campaign_system=campaign_system,
    )
    if management is None or load_campaign_management_state(
        campaign_slug, actor_id, scope="characters", campaign_system=campaign_system,
    ) is None:
        return False
    current, _, _ = management
    if current.auth_version != actor.auth_version or current.is_admin != actor.is_admin:
        return False
    return _current_request_credential_active(actor_id, auth_store)


def get_current_admin_account(actor: UserAccount | None, auth_store: AuthStore) -> UserAccount | None:
    """Return the current Admin account after rechecking the request credential."""
    if actor is None or not actor.is_admin:
        return None
    current = auth_store.get_user_by_id(actor.id)
    if (current is not None and current.is_active and current.is_admin
            and current.auth_version == actor.auth_version
            and _current_request_credential_active(actor.id, auth_store)):
        return current
    return None


def has_current_admin_authority(actor: UserAccount | None, auth_store: AuthStore) -> bool:
    """Re-admit the Admin request against its current account and credential."""
    return get_current_admin_account(actor, auth_store) is not None


def has_current_request_read_identity() -> bool:
    """Recheck the authenticated credential and effective read identity together."""
    actor, viewer = get_authenticated_user(), get_current_user()
    source = get_current_auth_source()
    if actor is None:
        return viewer is None and source == "anonymous"
    store = get_auth_store()
    if (viewer is None or not actor.is_active or store.get_user_by_id(actor.id) != actor
            or not _current_request_credential_active(actor.id, store, allow_view_as=True)):
        return False
    if source == "view_as":
        if (not actor.is_admin or viewer != get_view_as_user() or not viewer.is_active
                or store.get_user_by_id(viewer.id) != viewer):
            return False
    elif viewer != actor:
        return False
    return store.list_memberships_for_user(viewer.id) == get_current_memberships()


def _current_request_credential_active(
    actor_id: int, auth_store: AuthStore, *, allow_view_as: bool = False,
) -> bool:
    auth_source = get_current_auth_source()
    if auth_source == "api_token":
        observed = getattr(g, "current_api_token_record", None)
        token = auth_store.get_api_token_by_id(observed.id) if observed is not None else None
        return token is not None and token.user_id == actor_id and token.is_active
    if auth_source == "browser_session" or (allow_view_as and auth_source == "view_as"):
        observed = get_current_session_record()
        raw = session.get(AUTH_SESSION_KEY)
        current_session = auth_store.get_active_session(raw) if isinstance(raw, str) else None
        return (observed is not None and current_session is not None
                and current_session.id == observed.id and current_session.user_id == actor_id)
    return False


def has_current_structured_character_editor_access(
    campaign_slug: str, character_slug: str, actor_id: int | None,
) -> bool:
    """Recheck the editor's authenticated actor and exact target in the current transaction."""
    actor, effective = get_authenticated_user(), get_current_user()
    if actor is None or effective is None or actor.id != actor_id or effective.id != actor_id:
        return False
    store = get_auth_store()
    current = store.get_user_by_id(actor.id)
    if (current is None or not current.is_active or current.auth_version != actor.auth_version
            or current.is_admin != actor.is_admin or not _current_request_credential_active(actor.id, store)):
        return False
    campaign = get_campaign_access_facts(campaign_slug)
    if campaign is None:
        return False
    if current.is_admin:
        return True
    membership = store.get_membership(current.id, campaign_slug)
    if membership is None:
        return False
    defaults = build_default_campaign_visibility_by_scope(campaign.system)
    configured = {
        setting.scope: setting.visibility for setting in store.list_campaign_visibility_settings(campaign_slug)
    }
    floor = configured.get("campaign", defaults["campaign"])
    if membership.role == "dm":
        return role_satisfies_visibility("dm", most_private_visibility(
            floor, configured.get("characters", defaults["characters"]),
        ))
    if membership.role == "player" and role_satisfies_visibility("player", floor):
        assignment = store.get_character_assignment(campaign_slug, character_slug)
        return assignment is not None and assignment.user_id == actor.id
    return False


def admin_required(view):
    @wraps(view)
    @login_required
    def wrapped(*args, **kwargs):
        user = get_current_user()
        if user is None or not user.is_admin:
            access_decision("deny", "forbidden", scope="admin")
            abort(403)
        access_decision("allow", scope="admin", role="admin")
        return view(*args, **kwargs)

    return wrapped


def campaign_scope_access_required(scope: str, *, own_character: bool = False):
    normalized_scope = scope.strip().lower()
    if not is_valid_visibility_scope(normalized_scope):
        raise ValueError(f"Unsupported campaign visibility scope: {scope}")

    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            try:
                campaign_slug = kwargs.get("campaign_slug")
                if not isinstance(campaign_slug, str) or get_campaign_access_facts(campaign_slug) is None:
                    access_decision("deny", "missing", scope=normalized_scope)
                    abort(404)

                allowed = can_access_campaign_route_scope(
                    campaign_slug, normalized_scope, own_character=own_character,
                    character_slug=kwargs.get("character_slug"),
                    scope_access=lambda slug, scope: can_access_campaign_scope(slug, scope),
                    character_access=lambda slug, character: can_access_own_character(slug, character),
                )
                if not allowed and get_current_user() is None and get_effective_campaign_visibility(campaign_slug, normalized_scope) != VISIBILITY_PUBLIC:
                    access_decision("redirect", "authentication_required", scope=normalized_scope)
                    return redirect(url_for("sign_in", next=request.full_path if request.query_string else request.path))
            except CommittedSourceConflict:
                return campaign_integrity_unavailable_response()

            if allowed:
                access_decision("allow", scope=normalized_scope)
                return view(*args, **kwargs)
            access_decision("deny", "hidden", scope=normalized_scope)
            abort(404)

        return wrapped

    return decorator


def public_campaign_access_required(view):
    return campaign_scope_access_required("wiki")(view)


def campaign_systems_source_access_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        campaign_slug = kwargs.get("campaign_slug")
        source_id = kwargs.get("source_id")
        if not isinstance(campaign_slug, str) or not isinstance(source_id, str):
            access_decision("deny", "missing", scope="source")
            abort(404)
        if can_access_campaign_systems_source(campaign_slug, source_id):
            access_decision("allow", scope="source")
            return view(*args, **kwargs)
        if get_current_user() is None and get_effective_campaign_systems_source_visibility(campaign_slug, source_id) != VISIBILITY_PUBLIC:
            access_decision("redirect", "authentication_required", scope="source")
            return redirect(url_for("sign_in", next=request.full_path if request.query_string else request.path))
        access_decision("deny", "hidden", scope="source")
        abort(404)

    return wrapped


def campaign_systems_entry_access_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        campaign_slug = kwargs.get("campaign_slug")
        entry_slug = kwargs.get("entry_slug")
        if not isinstance(campaign_slug, str) or not isinstance(entry_slug, str):
            access_decision("deny", "missing", scope="entry")
            abort(404)
        if can_access_campaign_systems_entry(campaign_slug, entry_slug):
            access_decision("allow", scope="entry")
            return view(*args, **kwargs)
        if get_current_user() is None and get_effective_campaign_systems_entry_visibility(campaign_slug, entry_slug) != VISIBILITY_PUBLIC:
            access_decision("redirect", "authentication_required", scope="entry")
            return redirect(url_for("sign_in", next=request.full_path if request.query_string else request.path))
        access_decision("deny", "hidden", scope="entry")
        abort(404)

    return wrapped


def begin_browser_session(raw_token: str) -> None:
    session.clear()
    session.permanent = True
    session[AUTH_SESSION_KEY] = raw_token
    g.browser_session_started = True


def password_field_errors(password: str, password_confirmation: str) -> dict[str, str]:
    errors: dict[str, str] = {}
    if len(password) < MIN_PASSWORD_LENGTH:
        errors["password"] = f"Password must be at least {MIN_PASSWORD_LENGTH} characters."
    if password != password_confirmation:
        errors["password_confirmation"] = "Password confirmation does not match."
    return errors


def validate_password_inputs(password: str, password_confirmation: str) -> list[str]:
    return list(password_field_errors(password, password_confirmation).values())


def is_safe_next_url(target: str) -> bool:
    if not target:
        return False

    base_url = request.host_url
    reference = urlsplit(base_url)
    candidate = urlsplit(urljoin(base_url, target))
    return candidate.scheme in {"http", "https"} and candidate.netloc == reference.netloc


def resolve_next_url(next_url: str) -> str:
    if is_safe_next_url(next_url):
        return next_url
    return url_for("home")


_CURRENT_READ_AUTH_PROVIDERS = tuple(
    (name, _capture_function_recipe(globals()[name]))
    for name in (
        "has_current_request_read_identity", "_current_request_credential_active", "get_auth_store",
        "get_current_user", "get_authenticated_user", "get_view_as_user", "get_current_auth_source",
        "get_current_session_record", "get_current_memberships", "clear_campaign_visibility_cache",
        "_can_manage_campaign", "_can_manage_campaign_scope", "get_campaign_role", "can_access_campaign_scope",
        "get_campaign_access_facts",
        "get_effective_campaign_visibility", "get_campaign_scope_visibility", "get_campaign_visibility_settings",
        "get_campaign_default_scope_visibility", "get_campaign_default_visibility_settings",
        "build_default_campaign_visibility_by_scope", "role_satisfies_visibility", "most_private_visibility",
    )
)
_CURRENT_READ_AUTH_METHODS = tuple(
    (name, _capture_function_recipe(vars(AuthStore)[name]))
    for name in ("get_user_by_id", "get_active_session", "get_api_token_by_id", "list_campaign_visibility_settings",
                 "_map_user", "_map_session", "_map_api_token", "_map_membership", "_map_visibility_setting")
)
_CURRENT_READ_MEMBERSHIPS = AuthStore.list_memberships_for_user
_CURRENT_READ_MEMBERSHIP_CODE = _CURRENT_READ_MEMBERSHIPS.__code__
_CURRENT_READ_MEMBERSHIP_DEFAULTS = _CURRENT_READ_MEMBERSHIPS.__kwdefaults__
_CURRENT_READ_MEMBERSHIP_STATUSES = _CURRENT_READ_MEMBERSHIP_DEFAULTS["statuses"]


def native_current_read_authority() -> bool:
    """Require stock credential and membership readers before a second authorization check."""
    if not all(_function_recipe_matches(recipe, globals().get(name))
               for name, recipe in _CURRENT_READ_AUTH_PROVIDERS):
        return False
    store = get_auth_store()
    declarations = vars(AuthStore)
    membership_defaults = _CURRENT_READ_MEMBERSHIPS.__kwdefaults__
    return (type(store) is AuthStore
            and not {"__getattr__", "__getattribute__"} & declarations.keys()
            and "list_memberships_for_user" not in vars(store)
            and declarations.get("list_memberships_for_user") is _CURRENT_READ_MEMBERSHIPS
            and _CURRENT_READ_MEMBERSHIPS.__code__ is _CURRENT_READ_MEMBERSHIP_CODE
            and membership_defaults is _CURRENT_READ_MEMBERSHIP_DEFAULTS
            and len(membership_defaults) == 1
            and membership_defaults.get("statuses") is _CURRENT_READ_MEMBERSHIP_STATUSES
            and all(name not in vars(store) and _function_recipe_matches(recipe, declarations.get(name))
                    for name, recipe in _CURRENT_READ_AUTH_METHODS))
