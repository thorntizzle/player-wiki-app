from __future__ import annotations

from flask import Flask
import atexit

from . import create_app
from .config import Config
from .runtime_lease import acquire_runtime_state_lease


def create_runtime_app(*, start_prepared_worker: bool = True) -> Flask:
    """Create the browser app while retaining its shared state lease."""

    lease = acquire_runtime_state_lease(Config.DB_PATH)
    try:
        app = create_app()
        app.extensions["runtime_state_lease"] = lease
        if start_prepared_worker:
            from .prepared_character_supervisor import attach_prepared_worker
            attach_prepared_worker(app)
    except BaseException:
        lease.close()
        raise
    atexit.register(close_runtime_app, app)
    return app


def close_runtime_app(app) -> None:
    supervisor = app.extensions.get("prepared_character_supervisor")
    if supervisor is not None:
        supervisor.close()
    lease = app.extensions.get("runtime_state_lease")
    if lease is not None:
        lease.close()
