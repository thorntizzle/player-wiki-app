"""Runtime ownership of one separate, explicitly scoped preparation process.

The monitor never compiles character data. A child owns its native application,
runtime lease and DB connections; existing publication proofs remain unchanged.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from uuid import uuid4

from .prepared_character_signing import producer_identity_available


class PreparedWorkerSupervisor:
    def __init__(self, app):
        from .prepared_character_worker import configured_targets
        self.app = app
        self.targets = configured_targets(app)
        self.stop_event = threading.Event()
        self.lock = threading.Lock()
        self.process = None
        self.state = "starting"
        self.restart_count = 0
        self.last_exit_code = None
        self.thread = threading.Thread(target=self._monitor,
            name="prepared-character-monitor", daemon=True)

    def start(self):
        self.thread.start()

    def status(self):
        with self.lock:
            alive = self.process is not None and self.process.poll() is None
            return {"enabled": True, "state": self.state, "alive": alive,
                    "restart_count": self.restart_count, "last_exit_code": self.last_exit_code}

    def _event(self, event, **values):
        self.app.logger.warning("prepared_worker_event %s",
            json.dumps({"event": event, **values}, sort_keys=True))

    def _launch(self, worker_id):
        root = Path(__file__).resolve().parent.parent
        config = self.app.config
        if not producer_identity_available(config):
            raise ValueError("Prepared workers require a canonical commit identity.")
        env = dict(os.environ)
        fields = {
            "PLAYER_WIKI_DB_PATH": str(Path(config["DB_PATH"]).resolve()),
            "PLAYER_WIKI_CAMPAIGNS_DIR": str(Path(config["CAMPAIGNS_DIR"]).resolve()),
            "PLAYER_WIKI_ENV": config["APP_ENV"], "PLAYER_WIKI_BASE_URL": config["BASE_URL"],
            "PLAYER_WIKI_SECRET_KEY": config["SECRET_KEY"],
            "PLAYER_WIKI_BUILD_ID": config["APP_BUILD_ID"],
            "PLAYER_WIKI_GIT_SHA": config["APP_GIT_SHA"],
            "PLAYER_WIKI_GIT_DIRTY": str(bool(config["APP_GIT_DIRTY"])).lower(),
            "PLAYER_WIKI_RUNTIME": config["APP_RUNTIME"],
            "PLAYER_WIKI_PREPARED_CHARACTER_READS": str(bool(config["PREPARED_CHARACTER_EXPLICIT_READS"])).lower(),
            "PLAYER_WIKI_PREPARED_CHARACTER_WRITES": str(bool(config["PREPARED_CHARACTER_WRITES"])).lower(),
            "PLAYER_WIKI_PREPARED_CHARACTER_WORKER": "true",
            "PLAYER_WIKI_PREPARED_CHARACTER_CAMPAIGNS": ",".join(config["PREPARED_CHARACTER_CAMPAIGNS"]),
            "PLAYER_WIKI_PREPARED_CHARACTER_SLUGS": ",".join(config["PREPARED_CHARACTER_SLUGS"]),
        }
        env.update(fields)
        executable = sys.executable
        flags = 0
        if os.name == "nt":
            # Avoid the venv launcher creating an extra unmanaged process.
            executable = getattr(sys, "_base_executable", executable)
            env["__PYVENV_LAUNCHER__"] = sys.executable
            flags = subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS
        bootstrap = ("import runpy,sys;from pathlib import Path;entry=Path(sys.argv[1]);"
            "sys.path.insert(0,str(entry.parent));sys.argv=sys.argv[1:];"
            "runpy.run_path(str(entry),run_name='__main__')")
        return subprocess.Popen([executable, "-I", "-B", "-u", "-c", bootstrap, str(root / "manage.py"),
            "prepared-character-worker", "--parent-pid", str(os.getpid()),
            "--worker-id", worker_id], cwd=root, env=env, stdin=subprocess.PIPE,
            creationflags=flags)

    def _release_owned_leases(self, worker_id):
        # Called only after this exact Popen instance has terminated/reaped.
        # Never clear a foreign lease, failed-token marker or published head.
        from .db import get_db
        from .prepared_character_store import release
        with self.app.app_context():
            db = get_db()
            rows = db.execute("""SELECT campaign_slug,character_slug,lease_owner,lease_token
                FROM main.prepared_character_heads WHERE lease_owner LIKE ?""",
                (worker_id + ":%",)).fetchall()
            for row in rows:
                campaign, character, owner, token = tuple(row)
                if ((self.targets is None or (campaign, character) in self.targets)
                        and owner.startswith(worker_id + ":")):
                    release(db, campaign, character, owner, token)

    def _stop_child(self, process):
        if process.poll() is None:
            try:
                process.stdin.write(b"stop\n")
                process.stdin.flush()
                process.stdin.close()
            except (OSError, ValueError):
                pass
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=3)
        if process.stdin is not None and not process.stdin.closed:
            process.stdin.close()

    def _monitor(self):
        delay = 1
        while not self.stop_event.is_set():
            process = None
            worker_id = uuid4().hex
            began = time.monotonic()
            try:
                process = self._launch(worker_id)
                with self.lock:
                    self.process, self.state = process, "running"
                self._event("started", pid=process.pid, generation=self.restart_count + 1)
                while process.poll() is None and not self.stop_event.wait(0.25):
                    pass
            except Exception:
                self._event("launch_failed")
            finally:
                if process is not None:
                    try:
                        self._stop_child(process)
                    except Exception:
                        # Keep ownership and stop the monitor: do not launch a
                        # replacement while an older child has uncertain life.
                        with self.lock:
                            self.state = "shutdown_failed"
                        self._event("shutdown_failed", pid=process.pid)
                        return
                    with self.lock:
                        self.last_exit_code = process.returncode
                        self.process = None
                    self._event("exited", pid=process.pid, exit_code=process.returncode)
                    try:
                        self._release_owned_leases(worker_id)
                    except Exception:
                        # Native lease expiry remains the safe fallback.
                        self._event("lease_cleanup_deferred")
            if self.stop_event.is_set():
                break
            with self.lock:
                self.restart_count += 1
                self.state = "backoff"
            if time.monotonic() - began >= 60:
                delay = 1
            self._event("restart_backoff", seconds=delay)
            if self.stop_event.wait(delay):
                break
            delay = min(delay * 2, 30)
        with self.lock:
            self.state = "stopped"

    def close(self):
        self.stop_event.set()
        self.thread.join(timeout=15)
        if self.thread.is_alive() or (self.process is not None and self.process.poll() is None):
            raise RuntimeError("Prepared worker shutdown did not complete.")


def attach_prepared_worker(app):
    if not app.config.get("PREPARED_CHARACTER_WORKER"):
        return None
    if not producer_identity_available(app.config):
        app.logger.warning("Prepared worker unavailable: canonical commit identity is unknown.")
        return None
    existing = app.extensions.get("prepared_character_supervisor")
    if existing is not None:
        return existing
    try:
        supervisor = PreparedWorkerSupervisor(app)
    except ValueError:
        app.logger.warning("Prepared worker unavailable: invalid explicit Character scope.")
        return None
    app.extensions["prepared_character_supervisor"] = supervisor
    supervisor.start()
    return supervisor
