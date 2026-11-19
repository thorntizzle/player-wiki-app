from __future__ import annotations

import argparse
import getpass
from datetime import timedelta
from pathlib import Path

from werkzeug.security import generate_password_hash

from player_wiki import create_app
from player_wiki.auth import validate_password_inputs
from player_wiki.auth_store import AuthStore, UserAccount, utcnow
from player_wiki.config import Config
from player_wiki.db import init_database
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
    ensure_admin.add_argument("--password")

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

    disable_user = subparsers.add_parser("disable-user", help="Disable a user and revoke active sessions.")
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


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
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

    if args.command in {"prepare-character-reads", "normalize-character-state", "prepared-character-worker"} and not app.config.get("SERVER_NAME"):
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
            import json
            from player_wiki.prepared_character_worker import head_status
            print(json.dumps(head_status(app), sort_keys=True), flush=True)
            return

        init_database()

        if args.command == "normalize-character-state":
            import json
            from player_wiki.committed_character_publication import load_for_write
            record = load_for_write(app.extensions["character_repository"], args.campaign, args.character)
            if record is None:
                raise SystemExit("Character normalization target is unavailable.")
            result = app.extensions["character_state_service"].normalize_legacy_state(
                record, expected_revision=args.expected_revision, apply=args.apply)
            print(json.dumps(result, sort_keys=True), flush=True)
            return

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
            import json
            import time
            from player_wiki.prepared_character_compiler import drain_pending
            if not app.config.get("PREPARED_CHARACTER_READS"):
                raise SystemExit("Enable prepared character reads for this local target first.")
            if not 1 <= args.limit <= 256 or not 0 <= args.watch_seconds <= 300:
                raise SystemExit("Use limit 1..256 and watch-seconds 0..300.")
            deadline = time.monotonic() + args.watch_seconds
            while True:
                result = drain_pending(app, limit=args.limit,
                    campaign_slug=args.campaign, character_slugs=tuple(args.character))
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

        if args.command == "invite-user":
            if store.get_user_by_email(args.email) is not None:
                raise SystemExit(f"User already exists: {args.email}")

            actor_user_id = resolve_actor_id(store, args.actor_email)
            user = store.create_user(
                args.email,
                args.display_name,
                is_admin=bool(args.admin),
                status="invited",
            )
            invite_token = store.issue_invite_token(
                user.id,
                expires_in=timedelta(hours=app.config["INVITE_TTL_HOURS"]),
                created_by_user_id=actor_user_id,
            )
            store.write_audit_event(
                event_type="user_created",
                actor_user_id=actor_user_id,
                target_user_id=user.id,
                metadata={"is_admin": bool(args.admin), "source": "manage.py"},
            )
            store.write_audit_event(
                event_type="user_invited",
                actor_user_id=actor_user_id,
                target_user_id=user.id,
                metadata={"source": "manage.py"},
            )
            print(f"Created invited user {user.email}")
            print(build_local_url(app, f"/invite/{invite_token}"))
            return

        if args.command == "set-membership":
            ensure_campaign_exists(app, args.campaign_slug)
            actor_user_id = resolve_actor_id(store, args.actor_email)
            user = require_user(store, args.email)
            previous = store.get_membership(user.id, args.campaign_slug, statuses=None)
            membership = store.upsert_membership(
                user.id,
                args.campaign_slug,
                role=args.role,
                status=args.status,
            )
            if previous is None or previous.status == "removed":
                event_type = "membership_created"
            elif membership.status == "removed":
                event_type = "membership_removed"
            else:
                event_type = "membership_role_changed"
            store.write_audit_event(
                event_type=event_type,
                actor_user_id=actor_user_id,
                target_user_id=user.id,
                campaign_slug=args.campaign_slug,
                metadata={
                    "role": membership.role,
                    "status": membership.status,
                    "source": "manage.py",
                },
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
            store.disable_user(user.id)
            store.revoke_all_user_sessions(user.id)
            store.revoke_all_user_api_tokens(user.id)
            store.write_audit_event(
                event_type="user_disabled",
                actor_user_id=actor_user_id,
                target_user_id=user.id,
                metadata={"source": "manage.py"},
            )
            print(f"Disabled user {user.email}")
            return

        if args.command == "issue-password-reset":
            actor_user_id = resolve_actor_id(store, args.actor_email)
            user = require_user(store, args.email)
            if not user.is_active:
                raise SystemExit(f"User is not active: {user.email}")

            reset_token = store.issue_password_reset_token(
                user.id,
                expires_in=timedelta(hours=app.config["RESET_TTL_HOURS"]),
                created_by_user_id=actor_user_id,
            )
            store.write_audit_event(
                event_type="password_reset_issued",
                actor_user_id=actor_user_id,
                target_user_id=user.id,
                metadata={"source": "manage.py"},
            )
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

            raw_token, token_record = store.create_api_token(
                user.id,
                label=args.label,
                expires_in=timedelta(days=args.expires_in_days),
                created_by_user_id=actor_user_id,
            )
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

        if args.command == "list-api-tokens":
            user = require_user(store, args.email)
            tokens = store.list_api_tokens_for_user(user.id)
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
            actor_user_id = resolve_actor_id(store, args.actor_email)
            importer = Dnd5eSystemsImporter(
                store=app.extensions["systems_store"],
                systems_service=app.extensions["systems_service"],
                data_root=Path(args.data_root),
            )
            results = importer.import_sources(
                list(args.source_ids),
                entry_types=list(args.entry_types) if args.entry_types else None,
                started_by_user_id=actor_user_id,
            )
            for result in results:
                print(
                    f"Imported {result.source_id}: {result.imported_count} entries "
                    f"across {len(result.imported_by_type)} entry types."
                )
                for entry_type, count in sorted(result.imported_by_type.items()):
                    print(f"  {entry_type}: {count}")
            return

        if args.command == "repair-dnd5e-item-metadata":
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
