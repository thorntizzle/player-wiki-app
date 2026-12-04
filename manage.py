from __future__ import annotations

import argparse
from base64 import b64decode
from binascii import Error as Base64Error
import getpass
import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import timedelta
from pathlib import Path
import sys

from flask import g
from werkzeug.security import generate_password_hash

from player_wiki import create_app
from player_wiki.auth import validate_password_inputs
from player_wiki.auth_store import AccountAdminValidationError, AuthStore, CredentialIssueConflict, UserAccount, utcnow
from player_wiki.config import Config
from player_wiki.db import init_database
from player_wiki.migrations import MigrationError, inspect_migration_ledger
from player_wiki.runtime_lease import acquire_runtime_state_lease
from player_wiki.systems_importer import Dnd5eSystemsImporter, SUPPORTED_ENTRY_TYPES
from player_wiki.systems_metadata_repair import repair_dnd5e_item_metadata

DEFAULT_DND5E_EXPORT_ROOT = Path.home() / "Documents" / "dnd5e-source-export"
CAMPAIGN_ITEM_REVIEW_STATUS_CHOICES = ("draft", "approved", "reference_only", "manual_review")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Manage local auth and campaign access for Campaign Player Wiki.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("init-db", help="Create or update the local SQLite auth schema.")
    normalize = subparsers.add_parser("normalize-character-state",
        help="Review or apply known legacy inventory defaults before preparation.")
    normalize.add_argument("--campaign", required=True)
    normalize.add_argument("--character", required=True)
    normalize.add_argument("--expected-revision", type=int, required=True)
    normalize.add_argument("--apply", action="store_true", help="Apply the reviewed shape normalization; default is dry-run.")
    prepared = subparsers.add_parser("prepare-character-reads",
        help="Prepare current native character sections outside display requests.")
    prepared.add_argument("--limit", type=int, default=2)
    prepared.add_argument("--campaign")
    prepared.add_argument("--character", action="append", default=[])
    prepared.add_argument("--watch-seconds", type=int, default=0)
    worker = subparsers.add_parser("prepared-character-worker",
        help="Run the runtime-owned scoped preparer (requires its parent pipe).")
    worker.add_argument("--parent-pid", type=int, required=True)
    worker.add_argument("--worker-id", required=True)
    subparsers.add_parser("prepared-character-status",
        help="Read aggregate current-metadata/pending/building/failed state for configured targets.")

    create_admin = subparsers.add_parser("create-admin", help="Create the first active admin user.")
    create_admin.add_argument("email")
    create_admin.add_argument("display_name")
    create_admin.add_argument("--password")

    ensure_admin = subparsers.add_parser(
        "ensure-admin",
        help="Create an active admin user if it does not already exist.",
    )
    ensure_admin.add_argument("email")
    ensure_admin.add_argument("display_name")
    ensure_admin_input = ensure_admin.add_mutually_exclusive_group()
    ensure_admin_input.add_argument("--password")
    ensure_admin_input.add_argument("--password-b64-stdin", action="store_true", help=argparse.SUPPRESS)

    invite_user = subparsers.add_parser("invite-user", help="Create an invited user and print an invite URL.")
    invite_user.add_argument("email")
    invite_user.add_argument("display_name")
    invite_user.add_argument("--admin", action="store_true", help="Grant app-wide admin access.")
    invite_user.add_argument("--actor-email")

    set_membership = subparsers.add_parser("set-membership", help="Create or update a campaign membership.")
    set_membership.add_argument("email")
    set_membership.add_argument("campaign_slug")
    set_membership.add_argument("role", choices=("dm", "player", "observer"))
    set_membership.add_argument("--status", default="active", choices=("active", "invited", "removed"))
    set_membership.add_argument("--actor-email")

    assign_character = subparsers.add_parser("assign-character", help="Assign a character owner inside a campaign.")
    assign_character.add_argument("email")
    assign_character.add_argument("campaign_slug")
    assign_character.add_argument("character_slug")
    assign_character.add_argument("--actor-email")

    disable_user = subparsers.add_parser("disable-user", help="Disable a user and revoke browser sessions and API tokens.")
    disable_user.add_argument("email")
    disable_user.add_argument("--actor-email")

    reset_user = subparsers.add_parser("issue-password-reset", help="Issue an admin-managed password reset URL.")
    reset_user.add_argument("email")
    reset_user.add_argument("--actor-email")

    issue_api_token = subparsers.add_parser("issue-api-token", help="Issue a bearer token for the JSON API.")
    issue_api_token.add_argument("email")
    issue_api_token.add_argument("label")
    issue_api_token.add_argument("--expires-in-days", type=int, default=365)
    issue_api_token.add_argument("--actor-email")

    list_api_tokens = subparsers.add_parser("list-api-tokens", help="List API tokens for a user.")
    list_api_tokens.add_argument("email")

    revoke_api_token = subparsers.add_parser("revoke-api-token", help="Revoke an API token by id.")
    revoke_api_token.add_argument("token_id", type=int)
    revoke_api_token.add_argument("--actor-email")

    import_systems = subparsers.add_parser(
        "import-dnd5e-source",
        help="Import DND 5E mechanics entries from a local source export into the shared systems library.",
    )
    import_systems.add_argument("source_ids", nargs="+", help="One or more source IDs, such as PHB MM XGE.")
    import_systems.add_argument(
        "--data-root",
        default=str(DEFAULT_DND5E_EXPORT_ROOT),
        help="Path to the local DND 5E source export root.",
    )
    import_systems.add_argument(
        "--entry-types",
        nargs="+",
        choices=sorted(SUPPORTED_ENTRY_TYPES),
        help="Optional subset of mechanics entry types to import.",
    )
    import_systems.add_argument("--actor-email")
    replacement = import_systems.add_mutually_exclusive_group()
    replacement.add_argument("--preview-replacement", action="store_true",
                             help="Show the entries and links an explicit source replacement would remove.")
    replacement.add_argument("--confirm-replacement", metavar="CONFIRMATION",
                             help="Confirm the exact plan from --preview-replacement.")

    reconcile_import = subparsers.add_parser(
        "reconcile-systems-import-run",
        help="Record a selected interrupted DND-5E import after the local runtime has stopped.",
    )
    reconcile_import.add_argument("import_run_id", type=int)

    repair_item_metadata = subparsers.add_parser(
        "repair-dnd5e-item-metadata",
        help="Backfill stale DND 5E item metadata in the shared systems library.",
    )
    repair_item_metadata.add_argument(
        "--dry-run",
        action="store_true",
        help="Report repairable rows without writing changes.",
    )
    repair_item_metadata.add_argument(
        "--source-ids",
        nargs="+",
        help="Optional source IDs to limit the repair, such as PHB DMG.",
    )

    import_campaign_items = subparsers.add_parser(
        "import-campaign-item-mechanics",
        help="Create or refresh campaign-owned Systems item records from published campaign item pages.",
    )
    import_campaign_items.add_argument("campaign_slug")
    import_campaign_items.add_argument(
        "page_refs",
        nargs="*",
        help="Optional item page refs. When omitted, all published item pages in the campaign are refreshed.",
    )
    import_campaign_items.add_argument(
        "--review-status",
        default="draft",
        choices=CAMPAIGN_ITEM_REVIEW_STATUS_CHOICES,
        help="Review status to stamp on imported item mechanics.",
    )
    import_campaign_items.add_argument("--visibility")
    import_campaign_items.add_argument("--actor-email")

    return parser


def prompt_for_password() -> str:
    password = getpass.getpass("Password: ")
    confirmation = getpass.getpass("Confirm password: ")
    errors = validate_password_inputs(password, confirmation)
    if errors:
        raise SystemExit("\n".join(errors))
    return password


def read_bootstrap_password() -> str:
    try:
        encoded = sys.stdin.buffer.readline().rstrip(b"\r\n")
        password = b64decode(encoded, validate=True).decode("utf-8")
    except (OSError, Base64Error, UnicodeError):
        raise SystemExit("Could not read the local admin password from standard input.") from None
    if not password or password.isspace():
        raise SystemExit("The local admin password is required.")
    return password


def require_user(store: AuthStore, email: str) -> UserAccount:
    user = store.get_user_by_email(email)
    if user is None:
        raise SystemExit(f"User not found: {email}")
    return user


def resolve_actor_id(store: AuthStore, actor_email: str | None) -> int | None:
    if not actor_email:
        return None

    actor = store.get_user_by_email(actor_email)
    if actor is None:
        raise SystemExit(f"Actor user not found: {actor_email}")
    return actor.id


def ensure_campaign_exists(app, campaign_slug: str) -> None:
    repository = app.extensions["repository_store"].get()
    if repository.get_campaign(campaign_slug) is None:
        raise SystemExit(f"Unknown campaign slug: {campaign_slug}")


def build_local_url(app, path: str) -> str:
    return f"{app.config['BASE_URL'].rstrip('/')}{path}"


def format_optional_timestamp(value) -> str:
    return value.strftime("%Y-%m-%d %H:%M UTC") if value is not None else "-"


def format_api_token_status(token) -> str:
    if token.revoked_at is not None:
        return "revoked"
    if token.expires_at is not None and token.expires_at <= utcnow():
        return "expired"
    return "active"


def report_dnd5e_item_backfill(app, args) -> None:
    result = repair_dnd5e_item_metadata(
        app.extensions["systems_store"],
        dry_run=bool(args.dry_run),
        source_ids=list(args.source_ids or []),
    )
    action = "Would repair" if args.dry_run else "Repaired"
    affected_count = result.repairable_count if args.dry_run else result.repaired_count
    print(f"Scanned {result.scanned_count} DND 5E item entries.")
    print(f"{action} {affected_count} entries.")
    for change in result.changes:
        fields = ", ".join(change.fields)
        print(f"  {change.source_id} {change.slug}: {change.title} ({fields})")
        if args.dry_run:
            print(f"    {json.dumps(change.values, sort_keys=True)}")
    for entry_key in result.skipped_unreadable_entries:
        print(f"  Skipped unreadable item metadata for {entry_key}.")


@contextmanager
def read_current_database(app, operation: str):
    database = Path(app.config["DB_PATH"])
    try:
        with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
            connection.row_factory = sqlite3.Row
            if not inspect_migration_ledger(connection).is_current:
                raise SystemExit(f"{operation} requires a current database schema.")
            g.db_connection = connection
            try:
                yield
            finally:
                g.pop("db_connection", None)
    except (MigrationError, sqlite3.Error):
        raise SystemExit(f"{operation} could not read current database storage.") from None


def preview_dnd5e_item_backfill(app, args) -> None:
    with read_current_database(app, "DND-5E metadata preview"):
        report_dnd5e_item_backfill(app, args)


def run_dnd5e_source_import(app, args) -> None:
    importer = Dnd5eSystemsImporter(
        store=app.extensions["systems_store"],
        systems_service=app.extensions["systems_service"],
        data_root=Path(args.data_root),
    )
    actor_user_id = resolve_actor_id(app.extensions["auth_store"], args.actor_email)
    entry_types = list(args.entry_types) if args.entry_types else None
    try:
        if args.preview_replacement:
            preview = importer.preview_replacement(
                list(args.source_ids), entry_types=entry_types, started_by_user_id=actor_user_id,
            )
            print(json.dumps(preview, indent=2, sort_keys=True))
            return
        results = importer.import_sources(
            list(args.source_ids), entry_types=entry_types, started_by_user_id=actor_user_id,
            replacement_confirmation=args.confirm_replacement,
        )
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    for result in results:
        print(f"Imported {result.source_id}: {result.imported_count} entries across {len(result.imported_by_type)} entry types.")
        for entry_type, count in sorted(result.imported_by_type.items()):
            print(f"  {entry_type}: {count}")


def reconcile_systems_import_run(database: Path, import_run_id: int) -> None:
    from player_wiki.runtime_lease import (
        RuntimeStateBusyError,
        RuntimeStateLeaseError,
        acquire_exclusive_state_lease,
        has_active_restore_journal,
    )
    from player_wiki.systems_store import SystemsStore

    if not 1 <= import_run_id <= 2**63 - 1:
        raise SystemExit("Choose a Systems import run ID between 1 and 9223372036854775807.")
    if not database.is_file():
        raise SystemExit("Systems import reconciliation requires an existing database.")
    try:
        with acquire_exclusive_state_lease(database) as lease:
            if has_active_restore_journal(lease.database_path):
                raise SystemExit("Systems import reconciliation requires completed restore recovery.")
            uri = f"{lease.database_path.as_uri()}?mode=rw"
            with closing(sqlite3.connect(uri, uri=True, timeout=0)) as connection:
                connection.row_factory = sqlite3.Row
                connection.execute("PRAGMA foreign_keys = ON")
                if not inspect_migration_ledger(connection).is_current:
                    raise SystemExit("Systems import reconciliation requires a current database schema.")
                run = SystemsStore().record_interrupted_import_run(import_run_id, connection=connection)
    except RuntimeStateBusyError:
        raise SystemExit("Systems import reconciliation requires the local runtime and imports to be stopped.") from None
    except (RuntimeStateLeaseError, MigrationError, OSError, sqlite3.Error):
        raise SystemExit("Systems import reconciliation could not verify or update the current database safely.") from None
    except (ValueError, RuntimeError) as exc:
        raise SystemExit(str(exc)) from None

    print(json.dumps({
        "id": run.id,
        "source_id": run.source_id,
        "status": run.status,
        "failure_kind": run.summary.get("failure_kind"),
    }, sort_keys=True))


def list_api_tokens(database: Path, email: str) -> None:
    if not database.is_file():
        raise SystemExit("Token listing requires an existing initialized database.")
    store = AuthStore()
    try:
        with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA query_only=ON")
            connection.execute("BEGIN")
            if not inspect_migration_ledger(connection).is_current:
                raise SystemExit("Token listing requires a current database schema.")
            user = store.get_user_by_email(email, connection=connection)
            if user is None:
                raise SystemExit(f"User not found: {email}")
            tokens = store.list_api_tokens_for_user(user.id, connection=connection)
    except (MigrationError, sqlite3.Error):
        raise SystemExit("Token listing could not read current database storage.") from None

    if not tokens:
        print(f"No API tokens found for {user.email}")
        return

    print(f"API tokens for {user.email}")
    for token in tokens:
        print(
            f"[{token.id}] {token.label} | {format_api_token_status(token)} | "
            f"created {format_optional_timestamp(token.created_at)} | "
            f"last used {format_optional_timestamp(token.last_used_at)} | "
            f"expires {format_optional_timestamp(token.expires_at)}"
        )
    return


def normalize_character_state(args) -> None:
    from urllib.parse import urlsplit

    from player_wiki.character_source_reads import SourceReadConflict
    from player_wiki.character_store import CharacterStateConflictError
    from player_wiki.committed_character_publication import load_for_write
    from player_wiki.committed_publication import CommittedSourceConflict
    from player_wiki.db import _InstrumentedConnection
    from player_wiki.player_wiki_reconciliation_inspection import (
        ReconciliationInspectionError,
        _open_read_only_database,
        _select_read_only_mode,
        _state_identity,
        _validate_database_path,
    )
    from player_wiki.prepared_character_compiler import PreparedCompileError
    from player_wiki.runtime_lease import (
        RuntimeStateLeaseError,
        acquire_exclusive_state_lease,
        has_active_restore_journal,
    )

    try:
        database = _validate_database_path(Config.DB_PATH)
    except ReconciliationInspectionError:
        raise SystemExit("Character normalization requires an existing database.") from None

    try:
        with acquire_exclusive_state_lease(database) as lease:
            database = _validate_database_path(lease.database_path)
            if has_active_restore_journal(database):
                raise SystemExit("Character normalization requires completed restore recovery.")
            app = create_app()
            if not app.config.get("SERVER_NAME"):
                app.config["SERVER_NAME"] = urlsplit(app.config["BASE_URL"]).netloc
            identity = None if args.apply else _state_identity(database)
            try:
                with app.app_context():
                    if identity is None:
                        connection = sqlite3.connect(f"{database.as_uri()}?mode=rw", uri=True, timeout=0)
                        g.db_connection = _InstrumentedConnection(connection)
                        connection.row_factory = sqlite3.Row
                        connection.execute("PRAGMA foreign_keys = ON")
                    else:
                        immutable = _select_read_only_mode(database, identity)
                        connection = _open_read_only_database(database, immutable=immutable)
                        g.db_connection = _InstrumentedConnection(connection)
                    if not inspect_migration_ledger(connection).is_current:
                        raise SystemExit("Character normalization requires a current database schema.")
                    record = load_for_write(app.extensions["character_repository"], args.campaign, args.character)
                    if record is None:
                        raise SystemExit("Character normalization target is unavailable.")
                    result = app.extensions["character_state_service"].normalize_legacy_state(
                        record, expected_revision=args.expected_revision, apply=args.apply)
            finally:
                if identity is not None and _state_identity(database) != identity:
                    raise SystemExit("Database storage changed during Character normalization preview.")
    except RuntimeStateLeaseError:
        raise SystemExit("Character normalization requires a stopped runtime.") from None
    except (MigrationError, ReconciliationInspectionError, OSError, sqlite3.Error):
        raise SystemExit("Character normalization could not open current database storage safely.") from None
    except CharacterStateConflictError:
        raise SystemExit("Character state changed before normalization.") from None
    except (CommittedSourceConflict, PreparedCompileError, SourceReadConflict, ValueError):
        raise SystemExit("Character normalization target or source validation is unavailable.") from None
    print(json.dumps(result, sort_keys=True), flush=True)


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    if args.command == "list-api-tokens":
        list_api_tokens(Path(Config.DB_PATH), args.email)
        return
    if args.command == "normalize-character-state":
        normalize_character_state(args)
        return
    if args.command == "reconcile-systems-import-run":
        reconcile_systems_import_run(Path(Config.DB_PATH), args.import_run_id)
        return
    metadata_preview = args.command == "repair-dnd5e-item-metadata" and args.dry_run
    if metadata_preview and not Config.DB_PATH.is_file():
        parser.error("DND-5E metadata preview requires an existing initialized database.")
    source_replacement = args.command == "import-dnd5e-source" and (
        args.preview_replacement or args.confirm_replacement is not None
    )
    if source_replacement and not Config.DB_PATH.is_file():
        parser.error("DND-5E source replacement requires an existing initialized database.")
    worker_stop = None
    if args.command == "prepared-character-worker":
        from player_wiki.prepared_character_worker import start_parent_control
        worker_stop = start_parent_control(args.parent_pid)
    lease = acquire_runtime_state_lease(Config.DB_PATH)
    try:
        app = create_app()
    except BaseException:
        lease.close()
        raise

    if args.command in {"prepare-character-reads", "prepared-character-worker"} and not app.config.get("SERVER_NAME"):
        # A real worker application context needs an explicit URL adapter; it
        # does not fabricate an HTTP request/actor to render stable references.
        from urllib.parse import urlsplit
        app.config["SERVER_NAME"] = urlsplit(app.config["BASE_URL"]).netloc
    with lease, app.app_context():
        store: AuthStore = app.extensions["auth_store"]

        if args.command == "init-db":
            result = init_database()
            print(f"Initialized auth database at {app.config['DB_PATH']}")
            print(f"Schema version: {result.from_version} -> {result.to_version}")
            if result.applied_names:
                print(f"Applied migrations: {', '.join(result.applied_names)}")
            else:
                print("Applied migrations: none (already current)")
            if result.backup_evidence is None:
                print("Pre-migration backup: not required")
            else:
                evidence = result.backup_evidence
                print(f"Pre-migration backup: {evidence.final_path}")
                print(f"Backup verification: sha256={evidence.sha256} bytes={evidence.byte_count}")
            return

        if args.command == "prepared-character-status":
            from player_wiki.prepared_character_worker import head_status
            print(json.dumps(head_status(app), sort_keys=True), flush=True)
            return

        if metadata_preview:
            preview_dnd5e_item_backfill(app, args)
            return

        if source_replacement:
            with read_current_database(app, "DND-5E source replacement"):
                if args.preview_replacement:
                    run_dnd5e_source_import(app, args)
                    return
            run_dnd5e_source_import(app, args)
            return

        init_database()

        if args.command == "prepared-character-worker":
            from player_wiki.prepared_character_worker import run_worker
            try:
                run_worker(app, worker_id=args.worker_id, stop_event=worker_stop)
            except Exception:
                # Process supervision uses a bounded failure signal; raw source
                # or database exception details are not published as progress.
                raise SystemExit("Prepared worker stopped after an internal failure.") from None
            return

        if args.command == "prepare-character-reads":
            import time
            from player_wiki.prepared_character_compiler import CampaignSummaryRetry, drain_pending
            if not app.config.get("PREPARED_CHARACTER_READS"):
                raise SystemExit("Enable prepared character reads for this local target first.")
            if not 1 <= args.limit <= 256 or not 0 <= args.watch_seconds <= 300:
                raise SystemExit("Use limit 1..256 and watch-seconds 0..300.")
            deadline = time.monotonic() + args.watch_seconds
            summary_retry = CampaignSummaryRetry()
            while True:
                result = drain_pending(app, limit=args.limit,
                    campaign_slug=args.campaign, character_slugs=tuple(args.character), summary_retry=summary_retry)
                print(json.dumps(result, sort_keys=True), flush=True)
                if not args.watch_seconds or time.monotonic() >= deadline:
                    return
                time.sleep(0.5)

        if args.command == "create-admin":
            if store.get_user_by_email(args.email) is not None:
                raise SystemExit(f"User already exists: {args.email}")

            password = args.password or prompt_for_password()
            user = store.create_user(
                args.email,
                args.display_name,
                is_admin=True,
                status="active",
                password_hash=generate_password_hash(password),
            )
            store.write_audit_event(
                event_type="user_created",
                target_user_id=user.id,
                metadata={"is_admin": True, "source": "manage.py"},
            )
            print(f"Created admin user {user.email}")
            return

        if args.command == "ensure-admin":
            existing = store.get_user_by_email(args.email)
            if existing is not None:
                if not existing.is_admin:
                    raise SystemExit(f"User exists but is not an admin: {existing.email}")
                print(f"Admin user already exists: {existing.email}")
                return

            password = (read_bootstrap_password() if args.password_b64_stdin
                        else args.password or prompt_for_password())
            user = store.create_user(
                args.email,
                args.display_name,
                is_admin=True,
                status="active",
                password_hash=generate_password_hash(password),
            )
            store.write_audit_event(
                event_type="user_created",
                target_user_id=user.id,
                metadata={"is_admin": True, "source": "manage.py"},
            )
            print(f"Created admin user {user.email}")
            return

        if args.command == "invite-user":
            if store.get_user_by_email(args.email) is not None:
                raise SystemExit(f"User already exists: {args.email}")
            actor_user_id = resolve_actor_id(store, args.actor_email)
            try:
                user, invite_token = store.create_invited_account(
                    args.email, args.display_name, is_admin=bool(args.admin),
                    expires_in=timedelta(hours=app.config["INVITE_TTL_HOURS"]),
                    actor_user_id=actor_user_id, source="manage.py",
                )
            except AccountAdminValidationError as exc:
                raise SystemExit(str(exc)) from None
            print(f"Created invited user {user.email}")
            print(build_local_url(app, f"/invite/{invite_token}"))
            return

        if args.command == "set-membership":
            ensure_campaign_exists(app, args.campaign_slug)
            actor_user_id = resolve_actor_id(store, args.actor_email)
            user = require_user(store, args.email)
            membership = store.change_account_membership(
                user.id, args.campaign_slug, role=args.role, status=args.status,
                actor_user_id=actor_user_id, source="manage.py",
            )
            print(
                f"Membership updated for {user.email}: {membership.campaign_slug} -> {membership.role} ({membership.status})"
            )
            return

        if args.command == "assign-character":
            ensure_campaign_exists(app, args.campaign_slug)
            actor_user_id = resolve_actor_id(store, args.actor_email)
            user = require_user(store, args.email)
            previous = store.get_character_assignment(args.campaign_slug, args.character_slug)
            assignment = store.upsert_character_assignment(
                user.id,
                args.campaign_slug,
                args.character_slug,
            )
            store.write_audit_event(
                event_type="character_assignment_created",
                actor_user_id=actor_user_id,
                target_user_id=user.id,
                campaign_slug=args.campaign_slug,
                character_slug=args.character_slug,
                metadata={
                    "previous_user_id": previous.user_id if previous is not None else None,
                    "assignment_type": assignment.assignment_type,
                    "source": "manage.py",
                },
            )
            print(
                f"Character assignment updated for {user.email}: {assignment.campaign_slug}/{assignment.character_slug}"
            )
            return

        if args.command == "disable-user":
            actor_user_id = resolve_actor_id(store, args.actor_email)
            user = require_user(store, args.email)
            disabled = store.disable_user(user.id, actor_user_id=actor_user_id, source="manage.py")
            if disabled is None:
                raise SystemExit(f"User not found: {args.email}")
            print(f"Disabled user {disabled.email}")
            return

        if args.command == "issue-password-reset":
            actor_user_id = resolve_actor_id(store, args.actor_email)
            user = require_user(store, args.email)
            if not user.is_active:
                raise SystemExit(f"User is not active: {user.email}")

            try:
                reset_token = store.issue_account_access_link(
                    user.id, invite=False, expires_in=timedelta(hours=app.config["RESET_TTL_HOURS"]),
                    actor_user_id=actor_user_id, source="manage.py",
                )
            except AccountAdminValidationError:
                raise SystemExit(f"User is not active: {user.email}") from None
            print(f"Issued password reset for {user.email}")
            print(build_local_url(app, f"/reset/{reset_token}"))
            return

        if args.command == "issue-api-token":
            actor_user_id = resolve_actor_id(store, args.actor_email)
            user = require_user(store, args.email)
            if not user.is_active:
                raise SystemExit(f"User is not active: {user.email}")
            if args.expires_in_days <= 0:
                raise SystemExit("--expires-in-days must be greater than 0.")

            try:
                raw_token, token_record = store.create_api_token(
                    user.id,
                    label=args.label,
                    expires_in=timedelta(days=args.expires_in_days),
                    created_by_user_id=actor_user_id,
                    expected_auth_version=user.auth_version,
                )
            except CredentialIssueConflict:
                raise SystemExit(f"User changed before API token issuance: {user.email}") from None
            store.write_audit_event(
                event_type="api_token_issued",
                actor_user_id=actor_user_id,
                target_user_id=user.id,
                metadata={
                    "label": token_record.label,
                    "token_id": token_record.id,
                    "source": "manage.py",
                },
            )
            print(f"Issued API token {token_record.id} for {user.email} ({token_record.label})")
            print(f"Expires: {format_optional_timestamp(token_record.expires_at)}")
            print(raw_token)
            return

        if args.command == "revoke-api-token":
            actor_user_id = resolve_actor_id(store, args.actor_email)
            token = store.get_api_token_by_id(args.token_id)
            if token is None:
                raise SystemExit(f"API token not found: {args.token_id}")

            store.revoke_api_token(token.id)
            store.write_audit_event(
                event_type="api_token_revoked",
                actor_user_id=actor_user_id,
                target_user_id=token.user_id,
                metadata={
                    "label": token.label,
                    "token_id": token.id,
                    "source": "manage.py",
                },
            )
            print(f"Revoked API token {token.id} ({token.label})")
            return

        if args.command == "import-dnd5e-source":
            run_dnd5e_source_import(app, args)
            return

        if args.command == "repair-dnd5e-item-metadata":
            report_dnd5e_item_backfill(app, args)
            return

        if args.command == "import-campaign-item-mechanics":
            ensure_campaign_exists(app, args.campaign_slug)
            actor_user_id = resolve_actor_id(store, args.actor_email)
            systems_service = app.extensions["systems_service"]
            page_refs = list(args.page_refs or [])
            if not page_refs:
                page_refs = [str(row["page_ref"]) for row in systems_service.list_campaign_item_page_rows(args.campaign_slug)]
            if not page_refs:
                raise SystemExit(f"No published item pages found for {args.campaign_slug}.")
            for page_ref in page_refs:
                entry = systems_service.upsert_campaign_item_mechanics_entry_from_page(
                    args.campaign_slug,
                    page_ref,
                    visibility=str(args.visibility or ""),
                    item_mechanics_review_status=args.review_status,
                    actor_user_id=actor_user_id,
                    can_set_private=True,
                )
                store.write_audit_event(
                    event_type="campaign_systems_item_mechanics_imported",
                    actor_user_id=actor_user_id,
                    campaign_slug=args.campaign_slug,
                    metadata={
                        "entry_key": entry.entry_key,
                        "entry_slug": entry.slug,
                        "entry_type": entry.entry_type,
                        "page_ref": page_ref,
                        "source": "manage.py",
                    },
                )
                print(f"Imported {page_ref}: {entry.title} ({entry.slug})")
            return

    raise SystemExit(f"Unknown command: {args.command}")


if __name__ == "__main__":
    main()
