from __future__ import annotations

import argparse
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from player_wiki.config import Config
from player_wiki.local_export_output import export_destination
from player_wiki.sqlite_safety import snapshot_sqlite_database


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Export a private operator reference package for one local campaign."
    )
    parser.add_argument("campaign_slug", help="Campaign slug to export.")
    parser.add_argument(
        "--output-dir",
        help=(
            "New package directory. Defaults to "
            ".local/campaign-exports/<campaign_slug>-<timestamp>."
        ),
    )
    parser.add_argument(
        "--campaigns-dir",
        help="Optional campaign content root. Defaults to PLAYER_WIKI_CAMPAIGNS_DIR or repo campaigns/.",
    )
    parser.add_argument(
        "--db-path",
        help="Optional SQLite DB path. Defaults to PLAYER_WIKI_DB_PATH or .local/player_wiki.sqlite3.",
    )
    parser.add_argument(
        "--image-report",
        help=(
            "Optional legacy Markdown report with campaign page, live asset, and source PNG links. "
            "Matched source PNG paths appear in assets/image-associations.jsonl."
        ),
    )
    parser.add_argument(
        "--base-url",
        default="",
        help="Optional live app base URL used to write page and protected asset URLs.",
    )
    parser.add_argument(
        "--visible-characters-only",
        action="store_true",
        help="Export only active/visible characters instead of all character definitions.",
    )
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    source_path = Path(args.db_path or Config.DB_PATH).resolve()
    campaigns_dir = Path(args.campaigns_dir or Config.CAMPAIGNS_DIR).resolve()

    output_dir = (
        Path(args.output_dir)
        if args.output_dir
        else REPO_ROOT
        / ".local"
        / "campaign-exports"
        / f"{args.campaign_slug}-{_timestamp_for_path()}"
    )
    try:
        output_dir = export_destination(
            output_dir, database=source_path,
            source_roots=(campaigns_dir, REPO_ROOT / "player_wiki" / "static"),
        )
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    if not (campaigns_dir / args.campaign_slug).is_dir():
        parser.error("The campaign source root is missing.")
    image_report_path = Path(args.image_report).resolve() if args.image_report else None

    from player_wiki.app import create_app
    from player_wiki.campaign_package_exporter import (
        CampaignPackageExportError, export_campaign_package, normalize_reference_base_url,
    )
    from player_wiki.db import init_database

    try:
        base_url = normalize_reference_base_url(args.base_url)
    except CampaignPackageExportError as exc:
        parser.error(str(exc))

    old_db, old_campaigns = Config.DB_PATH, Config.CAMPAIGNS_DIR
    with TemporaryDirectory(prefix="cpw-reference-input-") as workspace:
        working_db = Path(workspace) / "reference.sqlite3"
        if source_path.exists():
            snapshot_sqlite_database(source_path=source_path, destination_path=working_db)
        try:
            Config.DB_PATH = working_db
            Config.CAMPAIGNS_DIR = campaigns_dir
            app = create_app()
            with app.app_context():
                init_database()
                summary = export_campaign_package(
                    app=app, campaign_slug=args.campaign_slug, output_dir=output_dir,
                    provenance_db_path=source_path, image_report_path=image_report_path,
                    base_url=base_url, include_inactive_characters=not args.visible_characters_only,
                )
        finally:
            Config.DB_PATH, Config.CAMPAIGNS_DIR = old_db, old_campaigns

    print(f"Wrote {summary['output_dir']}")
    print(
        "Exported "
        f"{summary['page_count']} pages, "
        f"{summary['systems_entry_count']} Systems entries, "
        f"{summary['character_count']} characters, "
        f"{summary['image_association_count']} image associations."
    )
    if summary["audit_issue_count"]:
        print(f"Audit issues: {summary['audit_issue_count']} (see audit/export-report.md)")
    else:
        print("Audit issues: 0")
    return 0


def _timestamp_for_path() -> str:
    from datetime import datetime

    return datetime.now().strftime("%Y%m%d-%H%M%S")


if __name__ == "__main__":
    raise SystemExit(main())
