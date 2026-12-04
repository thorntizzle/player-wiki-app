from __future__ import annotations

from flask import Flask
import atexit

from . import create_app
from .config import Config
from .runtime_lease import acquire_runtime_state_lease
from .runtime_health import readiness_payload


def create_runtime_app(*, start_prepared_worker: bool = True) -> Flask:
    """Create the browser app while retaining its shared state lease."""

    lease = acquire_runtime_state_lease(Config.DB_PATH)
    try:
        readiness, status = readiness_payload(database_path=Config.DB_PATH, campaigns_dir=Config.CAMPAIGNS_DIR)
        if status != 200:
            reason = readiness["reason"]
            raise RuntimeError(
                f"CPW startup refused ({reason}). Verify the configured storage, run "
                "manage.py init-db if needed, and prepare the stopped installation with ops.py prepare-runtime."
            )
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
    combat = app.extensions.get("combat_observation_cache")
    if combat is not None:
        combat.close()
    supervisor = app.extensions.get("prepared_character_supervisor")
    if supervisor is not None:
        supervisor.close()
    lease = app.extensions.get("runtime_state_lease")
    if lease is not None:
        lease.close()
