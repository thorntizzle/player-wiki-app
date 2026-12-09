from __future__ import annotations

import argparse
import json
import os
from pathlib import Path, PureWindowsPath
import sys
from tempfile import TemporaryDirectory

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from player_wiki.config import Config
from player_wiki.local_export_output import export_destination, staged_export
from player_wiki.migrations import preparation_registry_validation
from player_wiki.sqlite_safety import SQLiteSnapshotError, snapshot_sqlite_database


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Export DND-5E app character sheets to presentation Markdown."
    )
    parser.add_argument("campaign_slug", help="Campaign slug to export from.")
    parser.add_argument(
        "character_slug",
        nargs="?",
        help="Optional character slug. When omitted, all visible DND-5E characters are exported.",
    )
    output = parser.add_mutually_exclusive_group()
    output.add_argument(
        "--output",
        help="New Markdown file for a single-character export. Defaults to stdout.",
    )
    output.add_argument(
        "--output-dir",
        help=(
            "New directory for sheets and their Character-to-filename manifest. "
            "Defaults to .local/character-exports/<campaign_slug> for campaign-wide exports."
        ),
    )
    parser.add_argument(
        "--include-inactive",
        action="store_true",
        help="Include inactive characters when listing/exporting a campaign or resolving a specific slug.",
    )
    parser.add_argument(
        "--campaigns-dir",
        help="Optional campaign content root. Defaults to PLAYER_WIKI_CAMPAIGNS_DIR or repo campaigns/.",
    )
    parser.add_argument(
        "--db-path",
        help="Existing SQLite DB path. Defaults to PLAYER_WIKI_DB_PATH or .local/player_wiki.sqlite3.",
    )
    return parser


def _destination(args, database: Path, campaigns_dir: Path) -> Path | None:
    if args.output or args.output_dir:
        path = Path(args.output or args.output_dir)
    elif args.character_slug:
        return None
    else:
        slug = args.campaign_slug
        if not slug or slug in {".", ".."} or Path(slug).name != slug or PureWindowsPath(slug).name != slug:
            raise ValueError("The campaign slug cannot name an export path.")
        path = REPO_ROOT / ".local" / "character-exports" / slug
    return export_destination(path, database=database, source_roots=(campaigns_dir,))


@preparation_registry_validation()
def _read_sheets(args, database: Path, campaigns_dir: Path, destination: Path | None):
    from player_wiki.app import create_app
    from player_wiki.character_markdown_exporter import character_export_stems, render_dnd_character_markdown
    from player_wiki.character_page_records import list_visible_character_page_records
    from player_wiki.character_repository import load_campaign_character_config
    from player_wiki.db import init_database
    from player_wiki.system_policy import is_dnd_5e_system
    from player_wiki.systems_service import operator_systems_read_cache

    with TemporaryDirectory(prefix="cpw-character-export-input-") as workspace:
        working_db = Path(workspace) / "character-export.sqlite3"
        snapshot_sqlite_database(source_path=database, destination_path=working_db)
        old_database, old_campaigns = Config.DB_PATH, Config.CAMPAIGNS_DIR
        try:
            Config.DB_PATH, Config.CAMPAIGNS_DIR = working_db, campaigns_dir
            app = create_app()
        finally:
            Config.DB_PATH, Config.CAMPAIGNS_DIR = old_database, old_campaigns

        with app.app_context():
            init_database()
            campaign = app.extensions["repository_store"].get().get_campaign(args.campaign_slug)
            if campaign is None:
                raise ValueError(f"Unknown campaign slug: {args.campaign_slug}")

            character_config = load_campaign_character_config(campaigns_dir, args.campaign_slug)
            source_roots = (
                campaigns_dir, Path(campaign.player_content_dir), Path(campaign.assets_dir),
                character_config.characters_dir,
            )
            if destination is not None:
                export_destination(destination, database=database, source_roots=source_roots)
            repository = app.extensions["character_repository"]
            if args.character_slug:
                getter = repository.get_character if args.include_inactive else repository.get_visible_character
                record = getter(args.campaign_slug, args.character_slug)
                if record is None:
                    raise ValueError(f"Character not found or not visible: {args.campaign_slug}/{args.character_slug}")
                records = [record]
            else:
                lister = repository.list_characters if args.include_inactive else repository.list_visible_characters
                records = [record for record in lister(args.campaign_slug) if is_dnd_5e_system(record.definition.system)]
                if not records:
                    raise ValueError(f"No DND-5E characters found for campaign: {args.campaign_slug}")

            artifact_stems = character_export_stems(record.definition.character_slug for record in records)
            filenames = {slug: f"{stem}.md" for slug, stem in artifact_stems.items()}
            pages = list_visible_character_page_records(
                app.extensions["campaign_page_store"], args.campaign_slug, campaign,
                include_body=True, excluded_sections={"Sessions"},
            )
            systems_service = app.extensions["systems_service"]
            with operator_systems_read_cache(systems_service):
                sheets = {
                    record.definition.character_slug: render_dnd_character_markdown(
                        campaign, record, systems_service=systems_service,
                        campaign_page_records=pages,
                    )
                    for record in records
                }
    return sheets, filenames, source_roots


def _write_and_verify_stage(stage, args, sheets, filenames):
    if args.output is not None:
        artifacts = {stage: sheets[args.character_slug]}
    else:
        artifacts = {stage / name: sheets[slug] for slug, name in filenames.items()}
        manifest = {"campaign_slug": args.campaign_slug, "characters": filenames}
        artifacts[stage / "manifest.json"] = json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"

    for path, content in artifacts.items():
        with path.open("x", encoding="utf-8") as artifact:
            artifact.write(content)
    if args.output is None and {path.name for path in stage.iterdir()} != {path.name for path in artifacts}:
        raise ValueError("The staged Character export inventory is incomplete.")
    for path, content in artifacts.items():
        if (path.is_symlink() or not path.is_file()
                or path.read_bytes() != content.replace("\n", os.linesep).encode("utf-8")):
            raise ValueError("A staged Character export artifact failed verification.")


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    if "" in (args.output, args.output_dir):
        parser.error("The output path cannot be empty.")
    if "" in (args.db_path, args.campaigns_dir):
        parser.error("The source path cannot be empty.")
    if "" in (args.campaign_slug, args.character_slug):
        parser.error("Campaign and Character slugs cannot be empty.")
    if args.output is not None and args.character_slug is None:
        parser.error("--output can only be used when character_slug is provided.")

    database = Path(args.db_path or Config.DB_PATH).resolve()
    campaigns_dir = Path(args.campaigns_dir or Config.CAMPAIGNS_DIR).resolve()
    try:
        destination = _destination(args, database, campaigns_dir)
        if not database.is_file():
            raise ValueError("The export requires an existing source database.")
        sheets, filenames, source_roots = _read_sheets(args, database, campaigns_dir, destination)
        if destination is None:
            print(sheets[args.character_slug], end="")
            return 0

        with staged_export(destination, directory=args.output is None, database=database, source_roots=source_roots) as stage:
            _write_and_verify_stage(stage, args, sheets, filenames)
        if args.output:
            print(f"Wrote {destination}")
        else:
            for filename in filenames.values():
                print(f"Wrote {destination / filename}")
    except (OSError, ValueError, SQLiteSnapshotError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
