"""Measure real turn application in three browser contexts on a synthetic CPW runtime."""
from __future__ import annotations

import argparse
from contextlib import contextmanager, redirect_stdout
import json
import logging
import os
from pathlib import Path
import secrets
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import time
from unittest.mock import patch
from urllib.parse import urlsplit

from flask import g, request
from playwright.sync_api import sync_playwright
from werkzeug.security import generate_password_hash
from werkzeug.serving import make_server

from player_wiki.committed_runtime_setup import prepare_runtime
from player_wiki.config import Config
from player_wiki.db import get_db_query_metrics, init_database
from player_wiki.runtime_app import close_runtime_app, create_runtime_app
from scripts.measure_live_latency import format_table, sign_in, summarize_numeric, write_report_pair


SLUG = "table-measurement"
CAMPAIGN = f"/campaigns/{SLUG}"
PLAY = CAMPAIGN + "/play?view=combat"
POLL = CAMPAIGN + "/play/combat-reference"
ADVANCE = CAMPAIGN + "/combat/advance-turn"
BOARD = "[data-play-combat-reference]"
BUTTON = f'form[action="{ADVANCE}"] button[type="submit"]'
ACQUISITION = "native_acquisition_intent"
ROLES = ("dm", "player_1", "player_2")
NPC_COUNT = 3
TIMEOUT_MS = 20_000
REQUEST_METRICS = ("server_ms", "query_count", "query_ms", "bytes")
BOARD_METRICS = ("action_to_dom_ms", "response_to_dom_ms", "dom_to_frame_ms", "action_to_frame_ms")

OBSERVE = """
({boardSelector, buttonSelector}) => {
  const seen = new Map();
  const clock = () => performance.timeOrigin + performance.now();
  window.playCombatMeasurement = {seen, click: null};
  document.addEventListener("click", (event) => {
    if (event.target.closest(buttonSelector)) window.playCombatMeasurement.click = clock();
  }, true);
  new MutationObserver(() => {
    const board = document.querySelector(boardSelector);
    const revision = board?.dataset.liveRevision;
    if (!board || !revision || document.hidden || board.closest("[hidden]") || seen.has(revision)) return;
    const current = board.querySelector("[data-play-combat-current]")?.closest("li");
    if (!current) return;
    const observation = {dom: clock(), current: current.id, frame: null};
    seen.set(revision, observation);
    requestAnimationFrame(() => {
      if (board.isConnected && !document.hidden && !board.closest("[hidden]")) observation.frame = clock();
    });
  }).observe(document, {childList: true, subtree: true});
}
"""
CLOCK = "() => performance.timeOrigin + performance.now()"


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def seed_runtime(app, password, character_count):
    emails = {role: f"{role}@example.invalid" for role in ("setup", *ROLES)}
    with app.app_context():
        auth = app.extensions["auth_store"]
        digest = generate_password_hash(password)
        actors = {
            role: auth.create_user(email, role, is_admin=role == "setup", status="active", password_hash=digest)
            for role, email in emails.items()
        }
        for role in ROLES:
            auth.upsert_membership(actors[role].id, SLUG, role="dm" if role == "dm" else "player", status="active")
        catalog = app.extensions["systems_service"].store
        for kind, title, slug, metadata in (
            ("class", "Fighter", "phb-class-fighter",
             {"hit_die": {"number": 1, "faces": 10}, "proficiency": ["str", "con"]}),
            ("race", "Human", "phb-race-human", {"speed": 30}),
            ("background", "Synthetic Background", "phb-background-table", {}),
        ):
            catalog.upsert_entry("DND-5E", "PHB", entry_key=f"table|{kind}|{slug}",
                                 entry_type=kind, slug=slug, title=title, metadata=metadata)
    client = app.test_client()
    login = client.post("/sign-in", data={"email": emails["setup"], "password": password})
    require(login.status_code == 302, "Synthetic setup sign-in failed.")
    require(client.get(f"{CAMPAIGN}/characters/new").status_code == 200, "Synthetic Character form failed.")
    with client.session_transaction() as session:
        token = session["csrf_token"]
    api = f"/api/v1{CAMPAIGN}/characters/create"
    slugs = []
    for index in range(character_count):
        slug = f"table-pc-{index + 1}"
        values = {
            "name": f"Table PC {index + 1}", "character_slug": slug, "class_slug": "phb-class-fighter",
            "species_slug": "phb-race-human", "background_slug": "phb-background-table",
            **dict.fromkeys(("str", "dex", "con", "int", "wis", "cha"), "10"),
        }
        context = client.get(api, query_string=values)
        require(context.status_code == 200, f"Synthetic Character preview failed for {slug}.")
        values[ACQUISITION] = context.json["create"]["values"][ACQUISITION]
        saved = client.post(api, json={"values": values}, headers={"X-CSRF-Token": token})
        require(saved.status_code == 200, f"Synthetic Character creation failed for {slug}.")
        slugs.append(slug)
    with app.app_context():
        combat = app.extensions["campaign_combat_service"]
        dm = actors["dm"].id
        order = []
        for index, slug in enumerate(slugs):
            role = ROLES[1 + index % 2]
            auth.upsert_character_assignment(actors[role].id, SLUG, slug)
            row = combat.add_player_character(SLUG, character_slug=slug, turn_value=30 - index, created_by_user_id=dm)
            order.append(row.id)
        for index in range(NPC_COUNT):
            row = combat.add_npc_combatant(SLUG, display_name=f"Table NPC {index + 1}", turn_value=15 - index,
                                          max_hp=8, current_hp=8, movement_total=30, created_by_user_id=dm)
            order.append(row.id)
        tracker = combat.set_current_turn(SLUG, order[0], updated_by_user_id=dm)
    return emails, order, tracker.revision


@contextmanager
def synthetic_runtime(root, character_count):
    database, campaigns = root / "table.sqlite3", root / "campaigns"
    content = campaigns / SLUG / "content"
    content.mkdir(parents=True)
    (content.parent / "campaign.yaml").write_text(
        f"title: Synthetic Table\nslug: {SLUG}\nsystem: DND-5E\n"
        "systems_sources:\n  - source_id: PHB\n    enabled: true\n    default_visibility: players\n",
        encoding="utf-8",
    )
    init_database(database)
    prepared = prepare_runtime(db_path=database, campaigns_dir=campaigns, backup_root=root / "backups",
                               confirmed_target=str(database))
    require(prepared["outcome"] == "ready", "Synthetic campaign preparation failed.")
    password = secrets.token_urlsafe(24)
    with patch.multiple(
        Config, DB_PATH=database, CAMPAIGNS_DIR=campaigns, SECRET_KEY=secrets.token_hex(32),
        TRUST_PROXY=False, SESSION_COOKIE_SECURE=False, BASE_URL="http://127.0.0.1",
        LIVE_DIAGNOSTICS=True, REQUEST_TRAIL_ENABLED=False, INCIDENT_DIAGNOSTICS_ENABLED=False,
        PREPARED_CHARACTER_READS=False, PREPARED_CHARACTER_WRITES=False,
    ):
        app = create_runtime_app(start_prepared_worker=False)
    try:
        require(app.config["DB_PATH"] == database and app.config["CAMPAIGNS_DIR"] == campaigns,
                "The measurement runtime did not use its temporary storage.")
        app.logger.setLevel(logging.WARNING)
        logging.getLogger("werkzeug").setLevel(logging.WARNING)

        @app.after_request
        def measure_action(response):
            if request.path == ADVANCE and response.status_code == 200:
                metrics = get_db_query_metrics()
                response.headers["X-Table-Server-Ms"] = str((time.perf_counter() - g.request_started_at) * 1000)
                for name in ("query_count", "query_time_ms", "write_count", "commit_count"):
                    response.headers["X-Table-" + name.replace("_", "-")] = str(metrics[name])
            return response

        emails, order, revision = seed_runtime(app, password, character_count)
        server = make_server("127.0.0.1", 0, app, threaded=True)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", emails, password, order, revision, app
        finally:
            server.shutdown()
            thread.join()
            server.server_close()
    finally:
        close_runtime_app(app)


def open_board(browser, address, email, password, role, order, revision):
    page = browser.new_context().new_page()
    page.set_default_timeout(TIMEOUT_MS)
    sign_in(page, address, email, password)
    finished, failed = [], []

    def capture(buffer, req):
        if req.url.startswith(address + "/") and urlsplit(req.url).path in (POLL, ADVANCE):
            buffer.append(req)

    page.on("requestfinished", lambda req: capture(finished, req))
    page.on("requestfailed", lambda req: capture(failed, req))
    configuration = {"boardSelector": BOARD, "buttonSelector": BUTTON}
    page.add_init_script(f"({OBSERVE})({json.dumps(configuration)})")
    loaded = page.goto(address + PLAY, wait_until="domcontentloaded")
    require(loaded is not None and loaded.ok and page.url == address + PLAY, f"{role} did not open Compact Combat.")
    board = page.locator(BOARD)
    board.wait_for()
    require(page.evaluate("!document.hidden") and board.get_attribute("data-live-revision") == str(revision),
            f"{role} did not show the initial revision.")
    require(board.locator(".play-combat-order > li").count() == len(order), f"{role} saw the wrong roster.")
    require(page.locator(BUTTON).count() == int(role == "dm"), f"{role} saw the wrong turn controls.")
    require(page.locator("[data-combat-live-root]").count() == 0, f"{role} opened standalone Combat.")
    return page, finished, failed


def wait_for_steady_poll(page, revision):
    with page.expect_response(lambda reply: urlsplit(reply.url).path == POLL
                              and reply.request.headers.get("x-live-revision") == str(revision)) as ready:
        pass
    response = ready.value
    payload = response.json()
    require(response.ok and payload["live_revision"] == revision and payload["changed"] is False
            and payload["html"] is None, "Expected a conditional unchanged Compact Combat poll.")


def request_sample(req):
    response = req.response()
    require(response is not None and response.ok, "A Compact Combat measurement request failed.")
    payload = response.json()
    headers = response.headers
    started = req.timing["startTime"]
    elapsed = req.timing["responseEnd"]
    require(elapsed >= 0, "The browser did not report response completion.")
    if req.method == "POST":
        require(urlsplit(req.url).path == ADVANCE and payload["ok"] is True and payload["changed"] is True,
                "Advance turn did not produce a successful changed board.")
        prefix = "x-table-"
        category = "advance"
        server = headers[prefix + "server-ms"]
    else:
        require(req.method == "GET" and urlsplit(req.url).path == POLL and headers["x-live-view"] == "play-combat",
                "The request did not use the Compact Combat poll.")
        prefix = "x-live-"
        category = "changed_poll" if payload["changed"] else "unchanged_poll"
        server = headers[prefix + "request-time-ms"]
        require(isinstance(payload["html"], str) if payload["changed"] else payload["html"] is None,
                "The Compact Combat poll returned an unexpected fragment.")
    return {
        "category": category, "revision": payload["live_revision"],
        "started": started, "ended": started + elapsed,
        "server_ms": float(server), "bytes": len(response.body()),
        "query_count": int(headers[prefix + "query-count"]), "query_ms": float(headers[prefix + "query-time-ms"]),
        "write_count": int(headers[prefix + "write-count"]), "commit_count": int(headers[prefix + "commit-count"]),
    }


def action_observations(clients, revision, current_id):
    observations = {}
    for role, (page, _, _) in clients.items():
        page.wait_for_function("(revision) => Number.isFinite(window.playCombatMeasurement.seen.get(revision)?.frame)",
                               arg=str(revision))
        result = page.evaluate("(revision) => window.playCombatMeasurement.seen.get(revision)", str(revision))
        require(result["current"] == f"combatant-{current_id}", f"{role} rendered the wrong active combatant.")
        require(page.locator(f'{BOARD}[data-live-revision="{revision}"] [data-play-combat-current]').is_visible(),
                f"{role} did not show the changed board.")
        observations[role] = result
    return observations


def summarize_rows(rows, metrics):
    return {"count": len(rows), **{name: summarize_numeric([row[name] for row in rows]) for name in metrics}}


def report_viewer(role, finished, failed, actions, started, ended):
    complete = []
    for req in finished:
        timing = req.timing
        if started <= timing["startTime"] and timing["startTime"] + timing["responseEnd"] <= ended:
            complete.append(req)
    samples = [request_sample(req) for req in complete]
    aborts = [req for req in failed if started <= req.timing["startTime"] <= ended]
    require(all(role == "dm" and req.method == "GET" and req.failure == "net::ERR_ABORTED" for req in aborts),
            f"{role} had an unexplained request failure.")
    grouped = {key: [row for row in samples if row["category"] == key]
               for key in ("advance", "changed_poll", "unchanged_poll")}
    require(grouped["unchanged_poll"], f"{role} did not capture steady polling.")
    require(len(grouped["advance"]) == (len(actions) if role == "dm" else 0), f"{role} sent unexpected turn writes.")
    boards = []
    for revision, click, result in actions:
        category = "advance" if role == "dm" else "changed_poll"
        matching = [row for row in grouped[category] if row["revision"] == revision]
        require(len(matching) == 1, f"{role} did not receive exactly one changed response for turn {revision}.")
        response = matching[0]
        observation = result[role]
        require(click <= response["ended"] <= observation["dom"] <= observation["frame"],
                f"{role} returned inconsistent browser timing for turn {revision}.")
        boards.append({
            "revision": revision, "combatant": observation["current"], "response": category,
            "action_to_dom_ms": round(observation["dom"] - click, 2),
            "response_to_dom_ms": round(observation["dom"] - response["ended"], 2),
            "dom_to_frame_ms": round(observation["frame"] - observation["dom"], 2),
            "action_to_frame_ms": round(observation["frame"] - click, 2),
        })
    require(all(row["write_count"] == row["commit_count"] == 0 for row in samples if row["category"] != "advance"),
            f"{role} observed writes during a poll.")
    require(all(row["commit_count"] > 0 for row in grouped["advance"]), "An Advance action had no recorded commit.")
    duration = ended - started
    per_minute = 60_000 / duration
    for row in samples:
        row["network_ms"] = round(row.pop("ended") - row.pop("started"), 2)
    return {
        "board": summarize_rows(boards, BOARD_METRICS), "board_samples": boards, "dm_poll_aborts": len(aborts),
        "requests": {kind: summarize_rows(group, (*REQUEST_METRICS, "network_ms")) for kind, group in grouped.items()},
        "request_samples": samples,
        "observed_per_minute": {
            "requests": round(len(samples) * per_minute, 2),
            "query_count": round(sum(row["query_count"] for row in samples) * per_minute, 2),
            "bytes": round(sum(row["bytes"] for row in samples) * per_minute, 2),
            "server_ms": round(sum(row["server_ms"] for row in samples) * per_minute, 2),
        },
    }


def measure(address, emails, password, order, initial_revision, action_count):
    with sync_playwright() as playwright:
        installed = Path(playwright.chromium.executable_path).is_file()
        options = {} if installed else {"channel": "chrome"}
        browser = playwright.chromium.launch(headless=True, **options)
        try:
            clients = {
                role: open_board(browser, address, emails[role], password, role, order, initial_revision)
                for role in ROLES
            }
            dm = clients["dm"][0]
            for page, _, _ in clients.values():
                wait_for_steady_poll(page, initial_revision)
            started = dm.evaluate(CLOCK)
            actions = []
            for index in range(action_count):
                dm.wait_for_timeout((250, 650, 1050, 1450)[index % 4])
                with dm.expect_response(lambda reply: urlsplit(reply.url).path == ADVANCE
                                        and reply.request.method == "POST") as posted:
                    dm.locator(BUTTON).click()
                revision = initial_revision + index + 1
                response = posted.value
                require(response.ok and response.json()["live_revision"] == revision, "Advance turn skipped a revision.")
                click = dm.evaluate("window.playCombatMeasurement.click")
                require(isinstance(click, (float, int)), "The browser did not report the Advance click.")
                current_id = order[(index + 1) % len(order)]
                actions.append((revision, click, action_observations(clients, revision, current_id)))
            for page, _, _ in clients.values():
                wait_for_steady_poll(page, actions[-1][0])
            ended = dm.evaluate(CLOCK)
            return {
                "surface": "play-combat", "browser_version": browser.version, "browser_contexts": len(clients),
                "browser_channel": "bundled Chromium" if installed else "Chrome",
                "runtime_profile": "synthetic DND-5E, background preparation disabled",
                "tracked_characters": len(order) - NPC_COUNT, "npc_rows": NPC_COUNT, "actions": action_count,
                "initial_revision": initial_revision, "final_revision": actions[-1][0],
                "observation_window_ms": round(ended - started, 2),
                "viewers": {role: report_viewer(role, *clients[role][1:], actions, started, ended) for role in ROLES},
            }
        finally:
            browser.close()


def render_summary(report):
    headers = ["Viewer", "Turns", "Action to DOM p50 / p95", "Response to DOM p50 / p95",
               "Action to next frame p95", "Unchanged poll queries p50", "Unchanged poll bytes p50",
               "Unchanged poll server p95",
               "Requests/min", "Bytes/min"]
    rows = []
    for role, viewer in report["viewers"].items():
        board = viewer["board"]
        unchanged = viewer["requests"]["unchanged_poll"]
        pressure = viewer["observed_per_minute"]
        rows.append([
            role.replace("_", " ").upper() if role == "dm" else role.replace("_", " ").title(),
            str(board["count"]),
            f'{board["action_to_dom_ms"]["p50"]} / {board["action_to_dom_ms"]["p95"]} ms',
            f'{board["response_to_dom_ms"]["p50"]} / {board["response_to_dom_ms"]["p95"]} ms',
            f'{board["action_to_frame_ms"]["p95"]} ms',
            str(unchanged["query_count"]["p50"]), str(unchanged["bytes"]["p50"]), f'{unchanged["server_ms"]["p95"]} ms',
            str(pressure["requests"]), str(pressure["bytes"]),
        ])
    return (
        "# Compact Combat turn measurement\n\n"
        f'{report["tracked_characters"]} linked PCs, {report["npc_rows"]} NPCs, '
        f'{report["actions"]} turns and {report["browser_contexts"]} isolated browser contexts on loopback.\n\n'
        + format_table([headers, *rows])
        + "\n\nAction timing starts at the DM click. DOM timing observes the new revision and current row. "
          "The next animation frame is a rendering opportunity. Rates normalize completed requests "
          "over the active observation window and include turn submissions in the DM context.\n"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True, help="Parent directory for this run's reports")
    parser.add_argument("--actions", type=int, default=8, choices=range(1, 17), metavar="1–16")
    parser.add_argument("--tracked-characters", type=int, default=7, choices=range(2, 13), metavar="2–12")
    args = parser.parse_args()
    with redirect_stdout(sys.stderr), TemporaryDirectory(prefix="cpw-compact-combat-") as directory:
        with synthetic_runtime(Path(directory), args.tracked_characters) as fixture:
            address, emails, password, order, revision, app = fixture
            report = measure(address, emails, password, order, revision, args.actions)
            with app.app_context():
                tracker = app.extensions["campaign_combat_service"].get_tracker(SLUG)
                require(tracker.revision == report["final_revision"], "The stored turn revision did not match the browsers.")
                require(tracker.current_combatant_id == order[args.actions % len(order)],
                        "The stored active combatant did not match the browsers.")
    json_path, _ = write_report_pair(
        Path(os.path.abspath(args.output_dir)),
        prefix="play-combat",
        json_text=json.dumps(report, indent=2) + "\n",
        markdown_text=render_summary(report),
        directory_mode=0o700,
    )
    print(json_path.parent)


if __name__ == "__main__":
    main()
