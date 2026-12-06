from __future__ import annotations

import json
import logging
from pathlib import Path
import secrets
import time
from contextlib import ExitStack
from typing import TYPE_CHECKING

from flask import Flask, Response, current_app, g, make_response, render_template, request
from werkzeug.exceptions import NotFound, RequestEntityTooLarge
from werkzeug.middleware.proxy_fix import ProxyFix

from .api_errors import API_V1_PREFIX, json_error
from .auth import load_request_identity
from .character_presenter import cleanup_request_campaign_markdown_resources
from .character_read_diagnostics import (
    attach_character_read_diagnostics,
    initialize_character_read_diagnostics,
)
from .csrf import register_csrf
from .db import SourceReadConnectionFatal, get_db_query_metrics, register_db, reset_db_query_metrics
from .fly_sync_gate import acquire_request_capture_lease
from .incident_diagnostics import emit_incident
from .input_limits import buffer_terminated_request_body
from .rich_text import cleanup_request_rich_text_resources
from .runtime_health import HEALTH_PROBE_ENDPOINTS
from .runtime_lease import RuntimeStateLeaseError, acquire_runtime_state_lease
from .security_headers import MECHANICS_IMPACT_BROWSER_ENDPOINTS, register_security_headers
from .session_chat_read import is_session_chat_history_request

if TYPE_CHECKING:
    from .committed_publication import CommittedMirrorRecovery
    from .player_wiki_reconciliation import PlayerWikiReconciler
    from .static_assets import StaticAssetVersions

REQUEST_TRAIL_IGNORED_ENDPOINTS = frozenset({
    "campaign_asset", "campaign_session_article_image", "character_portrait_asset", "static",
})
REQUEST_TRAIL_IGNORED_PATHS = frozenset({"/favicon.ico", "/healthz", "/livez", "/readyz"})


def register_request_lifecycle(
    app: Flask,
    *,
    committed_mirror_recovery: CommittedMirrorRecovery,
    player_wiki_reconciler: PlayerWikiReconciler,
    static_assets: StaticAssetVersions,
) -> None:
    if app.config["TRUST_PROXY"]:
        hops = app.config["PROXY_FIX_HOPS"]
        app.wsgi_app = ProxyFix(  # type: ignore[assignment]
            app.wsgi_app, x_for=hops, x_proto=hops, x_host=hops, x_port=hops, x_prefix=hops,
        )
    if app.config["REQUEST_TRAIL_ENABLED"] or app.config["LIVE_DIAGNOSTICS"]:
        app.logger.setLevel(logging.INFO)

    register_db(app)
    app.before_request(acquire_fly_sync_request_gate)
    app.before_request(initialize_request_diagnostics)
    app.before_request(enforce_request_content_envelope)
    app.before_request(load_request_identity)

    @app.before_request
    def recover_committed_mirrors_or_wiki_journals():
        return _recover_committed_mirrors_or_wiki_journals(
            committed_mirror_recovery, player_wiki_reconciler,
        )

    # Flask runs response and teardown hooks in reverse registration order.
    register_csrf(app)
    register_security_headers(app)
    app.after_request(close_request_body_spool_after_response)
    app.after_request(add_character_read_diagnostics)
    app.after_request(log_incident_request_outcome)
    app.after_request(log_slow_request_trail)

    @app.after_request
    def tune_versioned_static_asset_caching(response):
        return _tune_versioned_static_asset_caching(response, static_assets)

    app.teardown_request(close_request_recovery_runtime_state_lease)
    app.teardown_request(cleanup_request_rich_text_state)
    app.teardown_request(release_fly_sync_request_gate)
    app.teardown_request(close_request_body_spool_after_exception)
    app.teardown_request(log_incident_request_exception)
    app.teardown_request(log_request_trail_exception)

    app.register_error_handler(SourceReadConnectionFatal, source_read_connection_unavailable)
    app.register_error_handler(500, source_read_internal_failure)
    app.register_error_handler(404, not_found)
    app.register_error_handler(RequestEntityTooLarge, request_too_large)

    # The prepared observer runs after admission and recovery, then closes its
    # snapshot before response diagnostics and headers consume the outcome.
    from .prepared_character_runtime import install
    install(app)


def _read_proc_status_kb(field_name: str) -> int | None:
    status_path = Path("/proc/self/status")
    if not status_path.is_file():
        return None
    try:
        for line in status_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            if not line.startswith(f"{field_name}:"):
                continue
            parts = line.split()
            if len(parts) < 2:
                return None
            try:
                return int(parts[1])
            except ValueError:
                return None
    except OSError:
        return None
    return None


def _strip_cookie_vary_header(response):
    vary_header = response.headers.get("Vary")
    if not vary_header:
        return
    vary_headers = [
        token.strip()
        for token in vary_header.split(",")
        if token.strip().lower() != "cookie"
    ]
    if vary_headers:
        response.headers["Vary"] = ", ".join(vary_headers)
        return
    response.headers.pop("Vary", None)


def current_request_duration_ms() -> float:
    request_started_at = getattr(g, "request_started_at", None)
    if not isinstance(request_started_at, float):
        return 0.0
    return max(0.0, (time.perf_counter() - request_started_at) * 1000)


def should_log_request_trail() -> bool:
    if not current_app.config["REQUEST_TRAIL_ENABLED"]:
        return False
    if request.method == "OPTIONS":
        return False
    path = str(request.path or "").strip()
    if not path or path in REQUEST_TRAIL_IGNORED_PATHS or path.startswith("/static/"):
        return False
    endpoint = str(request.endpoint or "").strip()
    if endpoint in REQUEST_TRAIL_IGNORED_ENDPOINTS:
        return False
    return True


def build_request_trail_payload(
    *,
    response=None,
    request_time_ms: float | None = None,
    exception: BaseException | None = None,
) -> dict[str, object]:
    query_metrics = get_db_query_metrics()
    payload: dict[str, object] = {
        "request_id": str(getattr(g, "request_trail_id", "") or ""),
        "method": request.method,
        "endpoint": str(request.endpoint or ""),
        # Admission/completion of the dedicated writer, not a commit claim:
        # interpret alongside status, write/commit and rollback metrics.
        "prepared_character_write": getattr(g, "prepared_character_write", False) is True,
        # Bounded branch diagnosis, not a commit or authority claim.
        "prepared_inventory_quantity_reason": (
            getattr(g, "prepared_inventory_quantity_reason", "")
            if getattr(g, "prepared_inventory_quantity_reason", "") in {
                "request_unsupported", "current_constraints_unavailable", "plan_unavailable",
                "revision_changed", "state_changed", "target_unsupported", "entered", "consumed"}
            else ""),
        # Branch admission only; status and the closing freshness result
        # distinguish a delivered display from a concurrent refusal.
        "prepared_equipment_dependency": getattr(g, "prepared_equipment_dependency_admitted", False) is True,
        "prepared_full_equipment": getattr(g, "prepared_full_equipment_admitted", False) is True,
        "session_equipment_shell_counts_combined": getattr(g, "session_equipment_shell_counts_combined", False) is True,
        "session_inventory_shell_counts_combined": getattr(g, "session_inventory_shell_counts_combined", False) is True,
        "session_roster_prepared_cards": int(getattr(g, "session_roster_prepared_cards", 0)),
        "session_roster_native_cards": int(getattr(g, "session_roster_native_cards", 0)),
        "query_count": int(query_metrics["query_count"] or 0),
        "query_time_ms": round(float(query_metrics["query_time_ms"] or 0.0), 2),
        "write_count": int(query_metrics["write_count"] or 0),
        "write_time_ms": round(float(query_metrics["write_time_ms"] or 0.0), 2),
        "commit_count": int(query_metrics["commit_count"] or 0),
        "commit_time_ms": round(float(query_metrics["commit_time_ms"] or 0.0), 2),
        "rollback_count": int(query_metrics["rollback_count"] or 0),
        "rollback_time_ms": round(float(query_metrics["rollback_time_ms"] or 0.0), 2),
    }
    if request.content_length is not None:
        payload["content_length"] = int(request.content_length)
    if request_time_ms is not None:
        payload["request_time_ms"] = round(max(0.0, request_time_ms), 2)
    if response is not None:
        payload["status_code"] = int(response.status_code or 0)
        # Werkzeug may consume an iterator to calculate its length.
        response_bytes = response.content_length
        if response.is_sequence and not response.direct_passthrough:
            response_bytes = response.calculate_content_length()
        if response_bytes is not None:
            payload["response_bytes"] = int(response_bytes)
    process_rss_kb = _read_proc_status_kb("VmRSS")
    if process_rss_kb is not None:
        payload["process_rss_kb"] = process_rss_kb
    process_hwm_kb = _read_proc_status_kb("VmHWM")
    if process_hwm_kb is not None:
        payload["process_hwm_kb"] = process_hwm_kb
    if exception is not None:
        payload["exception_type"] = type(exception).__name__
    return payload


def initialize_request_diagnostics():
    reset_db_query_metrics()
    request_started_at = time.perf_counter()
    g.incident_started_at = request_started_at
    try:
        g.incident_request_id = secrets.token_hex(12)
    except Exception:
        pass
    g.request_started_at = request_started_at
    g.live_request_started_at = request_started_at
    initialize_character_read_diagnostics(request_started_at=request_started_at)
    g.request_trail_id = secrets.token_hex(6)
    g.request_trail_should_log = should_log_request_trail()
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        emit_incident("request_start", operation="http_mutation")
    if getattr(g, "request_trail_should_log", False):
        current_app.logger.info(
            "request_trail_start %s",
            json.dumps(build_request_trail_payload(), sort_keys=True),
        )
    return None


def enforce_request_content_envelope():
    if (
        "CONTENT_LENGTH" not in request.environ
        and request.environ.get("wsgi.input_terminated") is True
    ):
        request_body_spool = buffer_terminated_request_body(
            request.environ,
            max_content_length=int(current_app.config["MAX_CONTENT_LENGTH"]),
        )
        g.request_body_spool = request_body_spool
        request.__dict__.pop("content_length", None)

    # Declared bodies stay streaming. Accessing the guarded Werkzeug stream
    # performs their Content-Length check without consuming valid data.
    _ = request.stream
    return None


def should_skip_request_recovery() -> bool:
    return (
        request.path in REQUEST_TRAIL_IGNORED_PATHS
        or request.endpoint in MECHANICS_IMPACT_BROWSER_ENDPOINTS
        or request.endpoint in {"static", "api.app_state"}
        or is_session_chat_history_request()
    )


def _recover_committed_mirrors_or_wiki_journals(committed_mirror_recovery, player_wiki_reconciler):
    from .committed_publication import active

    if should_skip_request_recovery():
        return None
    recovery_name = "request_recovery"
    try:
        if active():
            recovery_name = "committed_mirror_recovery"
            if request_recovery_runtime_state_lease() is None:
                return None
            outcome = committed_mirror_recovery.recover_pending(limit=8)
        else:
            recovery_name = "player_wiki_recovery"
            outcome = player_wiki_reconciler.recover_pending(limit=8)
    except Exception as exc:
        emit_incident(
            "operation_outcome", operation="wiki_recovery",
            decision="uncertain", reason="error",
        )
        current_app.logger.warning(
            "%s_failed exception_type=%s",
            recovery_name, type(exc).__name__,
        )
        return None
    finally:
        release_request_recovery_runtime_state_lease()
    if outcome["conflict"] or outcome["pending"]:
        current_app.logger.warning(
            "%s_attention conflict=%d pending=%d",
            recovery_name, outcome["conflict"],
            outcome["pending"],
        )
    return None


def request_recovery_runtime_state_lease():
    retained_runtime_state_lease = current_app.extensions.get("runtime_state_lease")
    if retained_runtime_state_lease is not None:
        return retained_runtime_state_lease
    if getattr(g, "_recovery_runtime_state_lease_failed", False):
        return None
    request_runtime_state_lease = getattr(
        g,
        "_recovery_runtime_state_lease",
        None,
    )
    if request_runtime_state_lease is None:
        try:
            request_runtime_state_lease = acquire_runtime_state_lease(
                Path(current_app.config["DB_PATH"])
            )
        except Exception as exc:
            g._recovery_runtime_state_lease_failed = True
            current_app.logger.warning(
                "request_recovery_lease_acquire_failed exception_type=%s",
                type(exc).__name__,
            )
            return None
        g._recovery_runtime_state_lease = request_runtime_state_lease
    return request_runtime_state_lease


def release_request_recovery_runtime_state_lease() -> None:
    request_runtime_state_lease = g.pop(
        "_recovery_runtime_state_lease",
        None,
    )
    if request_runtime_state_lease is None:
        return
    try:
        request_runtime_state_lease.close()
    except Exception as exc:
        current_app.logger.warning(
            "request_recovery_lease_close_failed exception_type=%s",
            type(exc).__name__,
        )


def close_request_recovery_runtime_state_lease(_error):
    release_request_recovery_runtime_state_lease()
    return None


def cleanup_request_rich_text_state(_error):
    for cleanup in (
        cleanup_request_campaign_markdown_resources,
        cleanup_request_rich_text_resources,
    ):
        try:
            cleanup()
        except Exception as exc:
            current_app.logger.warning(
                "rich_text_request_cleanup_failed exception_type=%s",
                type(exc).__name__,
            )
    return None


def close_request_body_spool() -> None:
    request_body_spool = g.pop("request_body_spool", None)
    if request_body_spool is not None:
        request_body_spool.close()


def acquire_fly_sync_request_gate():
    # Fly's health checks are read-only and must stay available during capture.
    if request.method in {"GET", "HEAD"} and request.endpoint in HEALTH_PROBE_ENDPOINTS:
        return None
    try:
        g.fly_sync_capture_lease = acquire_request_capture_lease(
            Path(current_app.config["DB_PATH"])
        )
    except RuntimeStateLeaseError:
        response = make_response("App state is briefly unavailable. Retry shortly.", 503)
        response.headers["Retry-After"] = "5"
        return response
    return None


class CaptureBoundStreamResponse(Response):
    """Keep an admitted request's capture lease through its response's close."""

    def __init__(self, body, *, resources: ExitStack, mimetype: str):
        super().__init__(body, mimetype=mimetype)
        self._stream_resources = resources.pop_all()
        g.pending_capture_stream_resources = self._stream_resources

    def __call__(self, environ, start_response):
        app_iter = super().__call__(environ, start_response)
        # Transfer only after Flask selected this response and WSGI accepted
        # its headers. Until then, request teardown owns both resources.
        g.pop("pending_capture_stream_resources")
        lease = g.pop("fly_sync_capture_lease", None)
        if lease is not None:
            cleanup = ExitStack()
            cleanup.callback(lease.close)
            cleanup.callback(self._stream_resources.close)
            self._stream_resources = cleanup
        return app_iter

    def close(self):
        try:
            super().close()
        finally:
            self._stream_resources.close()


def release_fly_sync_request_gate(_error):
    try:
        pending = g.pop("pending_capture_stream_resources", None)
        if pending is not None:
            pending.close()
    finally:
        lease = g.pop("fly_sync_capture_lease", None)
        if lease is not None:
            lease.close()


def close_request_body_spool_after_response(response):
    close_request_body_spool()
    return response


def add_character_read_diagnostics(response):
    query_metrics = get_db_query_metrics()
    return attach_character_read_diagnostics(
        response,
        query_count=int(query_metrics["query_count"] or 0),
        db_time_ms=float(query_metrics["query_time_ms"] or 0.0),
    )


def close_request_body_spool_after_exception(_: BaseException | None):
    close_request_body_spool()


def log_incident_request_outcome(response):
    try:
        if current_app.config["INCIDENT_DIAGNOSTICS_ENABLED"]:
            response.headers["X-Incident-Request-ID"] = g.incident_request_id
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            emit_incident(
                "request_outcome", operation="http_mutation",
                status=response.status_code,
            )
    except Exception:
        pass
    return response


def log_slow_request_trail(response):
    if not getattr(g, "request_trail_should_log", False):
        return response
    slow_log_threshold_ms = float(current_app.config.get("REQUEST_SLOW_LOG_THRESHOLD_MS") or 0.0)
    request_time_ms = current_request_duration_ms()
    if slow_log_threshold_ms > 0 and request_time_ms >= slow_log_threshold_ms:
        current_app.logger.warning(
            "slow_request %s",
            json.dumps(
                build_request_trail_payload(
                    response=response,
                    request_time_ms=request_time_ms,
                ),
                sort_keys=True,
            ),
        )
    return response


def _tune_versioned_static_asset_caching(response, static_assets):
    if request.endpoint != "static":
        return response
    if response.status_code >= 400:
        response.headers["Cache-Control"] = "no-store"
        return response
    if response.status_code not in {200, 206, 304} or not static_assets.is_versioned_request():
        return response

    if current_app.config["APP_ENV"] == "production":
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"

    _strip_cookie_vary_header(response)
    return response


def log_incident_request_exception(exc: BaseException | None):
    if exc is not None and request.method not in {"GET", "HEAD", "OPTIONS"}:
        emit_incident("request_exception", operation="http_mutation", decision="uncertain", reason="error")


def log_request_trail_exception(exc: BaseException | None):
    if exc is None or not getattr(g, "request_trail_should_log", False):
        return None
    current_app.logger.error(
        "request_exception %s",
        json.dumps(
            build_request_trail_payload(
                request_time_ms=current_request_duration_ms(),
                exception=exc,
            ),
            sort_keys=True,
        ),
    )
    return None


def source_read_connection_unavailable(_error):
    return "Character source connection is unavailable.", 503, {"Content-Type": "text/plain; charset=utf-8"}


def source_read_internal_failure(error):
    if isinstance(getattr(error, "original_exception", None), SourceReadConnectionFatal):
        return source_read_connection_unavailable(error)
    return error


class WikiPageUnavailable(NotFound):
    def __init__(self, recovery_url: str) -> None:
        super().__init__()
        self.recovery_url = recovery_url


def not_found(error: Exception):
    if request.path == API_V1_PREFIX or request.path.startswith(f"{API_V1_PREFIX}/"):
        response, status_code = json_error("The requested resource is unavailable.", 404, code="not_found")
        response.vary.add("Cookie")
        return response, status_code
    if isinstance(error, WikiPageUnavailable):
        return render_template("not_found.html", wiki_recovery_url=error.recovery_url), 404, {
            "Cache-Control": "private, no-store",
        }
    return render_template("not_found.html"), 404


def request_too_large(error: RequestEntityTooLarge):
    if request.path.startswith(f"{API_V1_PREFIX}/"):
        return json_error("The request is too large.", 413, code="request_too_large")
    return error.get_response()
