from __future__ import annotations

import re
import secrets

from flask import Flask, current_app, g, request

from .runtime_health import HEALTH_PROBE_ENDPOINTS
from .session_chat_read import is_session_chat_history_request

_NONCE_BYTES = 32
_AUTH_HTML_ENDPOINTS = frozenset(
    {
        "sign_in",
        "sign_in_submit",
        "invite_setup",
        "password_reset",
        "account_settings_view",
        "account_theme_update",
        "account_session_chat_order_update",
    }
)

_CREDENTIAL_RESPONSE_ENDPOINTS = frozenset({
    "admin_invite_user",
    "admin_issue_invite",
    "admin_issue_password_reset",
    "admin_access_link_receipt",
    "api.admin_invite_user_api",
    "api.admin_issue_invite_api",
    "api.admin_issue_password_reset_api",
})

MECHANICS_IMPACT_BROWSER_ENDPOINTS = frozenset({
    "campaign_systems_mechanics_impact_queue",
    "campaign_systems_mechanics_impact_detail",
})
_PRIVATE_DIAGNOSTIC_ENDPOINTS = MECHANICS_IMPACT_BROWSER_ENDPOINTS | {
    "campaign_manager_tools_view",
    "campaign_session_readiness_view",
    "campaign_session_closeouts_view",
    "campaign_session_closeout_view",
    "campaign_session_closeout_open",
    "campaign_session_closeout_item_update",
    "campaign_session_closeout_complete",
    "campaign_session_closeout_reopen",
    "campaign_session_closeout_delete_session_history",
    "campaign_source_health_view",
    "campaign_dm_content_preview_player_wiki_page",
    "character_update_preview_view",
}
_PRIVATE_DIAGNOSTIC_PATH = re.compile(
    r"/campaigns/[^/]+/(?:manager-tools(?:/session-readiness|/session-closeouts(?:/.*)?)?"
    r"|source-health|systems/mechanics-impact(?:/review)?)"
)

_PERMISSIONS_POLICY = "camera=(), geolocation=(), microphone=(), payment=(), usb=()"
_HSTS_POLICY = "max-age=31536000; includeSubDomains"
_RESTRICTED_ASSET_CSP = "default-src 'none'; sandbox; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"


def register_security_headers(app: Flask) -> None:
    app.jinja_env.globals["csp_nonce"] = get_csp_nonce

    @app.after_request
    def apply_security_headers(response):
        production_secure = app.config.get("APP_ENV") == "production" and request.is_secure
        response.headers["Content-Security-Policy"] = (
            _RESTRICTED_ASSET_CSP
            if getattr(g, "restrict_campaign_asset_csp", False)
            else build_content_security_policy(
                get_csp_nonce(),
                upgrade_insecure_requests=production_secure,
            )
        )
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = _PERMISSIONS_POLICY

        if production_secure:
            response.headers["Strict-Transport-Security"] = _HSTS_POLICY
        else:
            response.headers.pop("Strict-Transport-Security", None)

        apply_response_privacy(response)
        return response


def apply_response_privacy(response) -> None:
    if request.endpoint == "static" or request.path.startswith("/static/"):
        return

    data_response = response.is_json or response.mimetype == "text/csv"
    if data_response:
        response.vary.add("Authorization")
        response.vary.add("Cookie")

    from .committed_publication import DM_CONTENT_FORM_ENDPOINTS

    private_form_recovery = (
        request.method == "POST" and response.status_code in {400, 409}
        and request.endpoint in DM_CONTENT_FORM_ENDPOINTS
    )
    private_document = (
        request.endpoint in _CREDENTIAL_RESPONSE_ENDPOINTS
        or request.endpoint in _PRIVATE_DIAGNOSTIC_ENDPOINTS
        or _PRIVATE_DIAGNOSTIC_PATH.fullmatch(request.path) is not None
        or private_form_recovery
        or (response.status_code == 409 and request.endpoint == "campaign_systems_control_panel_update_shared_entry")
        or is_session_chat_history_request()
    )
    if private_document or (data_response and _request_has_private_data_context(response.status_code)):
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
    elif getattr(g, "managed_wiki_asset_request", False) or (
        response.mimetype == "text/html" and (
            _is_auth_or_token_html_endpoint()
            or getattr(g, "current_session_record", None) is not None
            or getattr(g, "current_api_token_record", None) is not None
            or getattr(g, "csrf_token_rendered", False)
            or getattr(g, "browser_session_started", False)
        )
    ):
        response.headers["Cache-Control"] = "private, no-store"


def _request_has_private_data_context(status_code: int) -> bool:
    if request.endpoint not in HEALTH_PROBE_ENDPOINTS:
        if "authenticated_user" in g:
            return g.authenticated_user is not None
        if status_code < 400:
            return False
    # Protect probes and early ingress errors using credential presence alone.
    return bool(
        request.headers.get("Authorization")
        or request.cookies.get(current_app.config["SESSION_COOKIE_NAME"])
    )


def get_csp_nonce() -> str:
    nonce = getattr(g, "csp_nonce", None)
    if isinstance(nonce, str) and nonce:
        return nonce

    nonce = secrets.token_urlsafe(_NONCE_BYTES)
    g.csp_nonce = nonce
    return nonce


def build_content_security_policy(
    nonce: str,
    *,
    upgrade_insecure_requests: bool = False,
) -> str:
    directives = [
        "default-src 'self'",
        "base-uri 'none'",
        "object-src 'none'",
        "frame-ancestors 'none'",
        "frame-src 'none'",
        "form-action 'self'",
        f"script-src 'self' 'nonce-{nonce}'",
        "script-src-attr 'none'",
        f"style-src-elem 'self' 'nonce-{nonce}'",
        "style-src-attr 'unsafe-inline'",
        "img-src 'self' data:",
        "font-src 'self'",
        "connect-src 'self'",
        "media-src 'self'",
        "worker-src 'none'",
        "manifest-src 'self'",
    ]
    if upgrade_insecure_requests:
        directives.append("upgrade-insecure-requests")
    return "; ".join(directives)


def _is_auth_or_token_html_endpoint() -> bool:
    endpoint = str(request.endpoint or "")
    return endpoint in _AUTH_HTML_ENDPOINTS or endpoint.startswith("admin_")
