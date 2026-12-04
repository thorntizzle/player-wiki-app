from __future__ import annotations

from typing import Any

from flask import jsonify

API_V1_PREFIX = "/api/v1"


def json_error(
    message: str,
    status_code: int,
    *,
    code: str = "error",
    details: dict[str, Any] | None = None,
):
    payload: dict[str, Any] = {
        "ok": False,
        "error": {
            "code": code,
            "message": message,
        },
    }
    if details:
        payload["error"]["details"] = details
    return jsonify(payload), status_code
