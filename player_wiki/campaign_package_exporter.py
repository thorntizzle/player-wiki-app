from __future__ import annotations

import ctypes
import json
import os
import hashlib
import re
import sqlite3
import stat
import tempfile
from contextlib import closing
from dataclasses import asdict, is_dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import quote, unquote, urlsplit

import yaml
from flask import g

from .asset_delivery import open_selected_asset, resolve_campaign_asset_file, verify_selected_asset
from .auth_store import isoformat, utcnow
from .campaign_content_service import list_campaign_asset_files
from .character_markdown_exporter import (
    CharacterMarkdownExportError,
    character_export_stems,
    render_dnd_character_markdown,
)
from .character_page_records import list_visible_character_page_records
from .character_presenter import present_character_package
from .db import get_db
from .local_export_output import export_destination, staged_export
from .managed_wiki_images import is_managed_wiki_asset_target
from .migrations import preparation_registry_validation
from .models import Campaign, Page, page_sort_key, section_sort_key, subsection_sort_key
from .repository import render_campaign_page_markdown
from .system_policy import is_dnd_5e_system
from .systems_service import operator_systems_read_cache
from .backup_archive import DEFAULT_LIMITS, _scan_campaign_files
from .snapshot_coherence import SnapshotCoherenceError, inspect_snapshot_coherence
from .sqlite_safety import snapshot_sqlite_database

EXPORT_FORMAT_VERSION = 2
PACKAGE_AUDIENCE = "private_operator"
SYSTEMS_EDIT_HISTORY = "selected_campaign_summary"
SYSTEM_ENTRY_HREF_PATTERN = re.compile(r"/systems/entries/([a-zA-Z0-9._~/-]+)")


class CampaignPackageExportError(ValueError):
    pass


def final_cutover_certification_status(*, committed: bool = False) -> dict[str, Any]:
    """Describe the legacy or committed-source campaign package contract."""

    return {
        "format_version": EXPORT_FORMAT_VERSION if committed else 1,
        "verification_level": "verified_v2" if committed else "legacy_v1",
        "manifest_hashes_verified": committed,
    }


def _activation_enabled(source_path: Path) -> bool:
    with closing(sqlite3.connect(f"{source_path.resolve().as_uri()}?mode=ro", uri=True)) as connection:
        from .committed_publication import active, CommittedSourceConflict
        try:
            return active(connection)
        except CommittedSourceConflict as exc:
            raise CampaignPackageExportError("The campaign activation proof is invalid.") from exc


@preparation_registry_validation()
def export_campaign_package(
    *,
    app: Any,
    campaign_slug: str,
    output_dir: Path,
    provenance_db_path: Path,
    image_report_path: Path | None = None,
    base_url: str = "",
    include_inactive_characters: bool = True,
) -> dict[str, Any]:
    """Assemble private operator reference data from a disposable working database."""
    base_url = normalize_reference_base_url(base_url)
    source_path = Path(app.config["DB_PATH"]).resolve()
    if source_path == provenance_db_path.resolve():
        raise CampaignPackageExportError("Reference export requires a disposable database for preparation.")
    protected_roots = (Path(app.config["CAMPAIGNS_DIR"]),)
    if app.static_folder:
        protected_roots += (Path(app.static_folder),)
    output_dir = export_destination(
        output_dir, database=provenance_db_path, source_roots=protected_roots,
    )
    with staged_export(output_dir, database=provenance_db_path, source_roots=protected_roots) as stage:
        return _assemble_campaign_package(
            app=app, campaign_slug=campaign_slug, output_dir=stage, destination=output_dir,
            image_report_path=image_report_path, base_url=base_url,
            include_inactive_characters=include_inactive_characters,
            source_path=source_path, provenance_db_path=provenance_db_path,
        )


def _assemble_campaign_package(*, app, campaign_slug, output_dir, destination,
                               image_report_path, base_url, include_inactive_characters,
                               source_path, provenance_db_path):
    campaign_root = Path(app.config["CAMPAIGNS_DIR"]) / campaign_slug
    if not campaign_root.is_dir():
        raise CampaignPackageExportError("The campaign source root is missing.")
    preliminary_activated = _activation_enabled(source_path)
    prepared_repository = None
    if not preliminary_activated:
        prepared_repository = app.extensions["repository_store"].get()
        campaign = prepared_repository.get_campaign(campaign_slug)
        if campaign is None:
            raise CampaignPackageExportError(f"Unknown campaign slug: {campaign_slug}")
        app.extensions["campaign_page_store"].sync_campaign_pages(
            campaign_slug, Path(campaign.player_content_dir),
        )
    # Existing built-in Systems materialization may write; finish it before
    # opening the query-only snapshot used for all package database reads.
    app.extensions["systems_service"].get_campaign_library(campaign_slug)
    with tempfile.TemporaryDirectory(prefix="cpw-package-view-") as temp_name:
        snapshot_path = Path(temp_name) / "view.sqlite3"
        snapshot = snapshot_sqlite_database(
            source_path=source_path, destination_path=snapshot_path,
        )
        connection = sqlite3.connect(f"{snapshot_path.resolve().as_uri()}?mode=ro&immutable=1", uri=True)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only=ON")
        try:
            activated = _activation_enabled(snapshot_path)
            if activated != preliminary_activated:
                raise CampaignPackageExportError("Campaign activation changed during export preparation.")
            before = None
            evidence = None
            if activated:
                before = _scan_campaign_files(campaign_root, DEFAULT_LIMITS)
                evidence = inspect_snapshot_coherence(
                    connection,
                    files=((f"{campaign_slug}/{path}", size, digest)
                           for path, _, size, digest, _ in before),
                    require_current=True,
                    visible_campaigns={campaign_slug},
                )
                if len(json.dumps(evidence, sort_keys=True).encode("utf-8")) > 16 * 1024 * 1024:
                    raise CampaignPackageExportError("The canonical evidence exceeds its package bound.")
            snapshot_identity = None if evidence is None else {
                "sha256": snapshot.sha256, "canonical_sha256": evidence["canonical_sha256"],
            }
            previous = g.pop("db_connection", None)
            g.db_connection = connection
            try:
                files = _PackageFiles(output_dir)
                result = _export_campaign_package_view(
                    app=app, campaign_slug=campaign_slug, output_dir=output_dir, files=files,
                    image_report_path=image_report_path, base_url=base_url,
                    include_inactive_characters=include_inactive_characters,
                    committed=activated, destination=destination, provenance_db_path=provenance_db_path,
                    snapshot_identity=snapshot_identity, prepared_repository=prepared_repository,
                    campaign_file_metadata={path.absolute(): (size, digest)
                                            for _, path, size, digest, _ in before or ()},
                )
            finally:
                g.pop("db_connection", None)
                if previous is not None:
                    g.db_connection = previous
            if activated:
                after = _scan_campaign_files(campaign_root, DEFAULT_LIMITS)
                if before != after:
                    raise CampaignPackageExportError("Campaign files changed during package export.")
                files.write_json(output_dir / "canonical-evidence.json", evidence)
            _self_verify_campaign_package(files, snapshot.sha256, evidence)
            return result
        except SnapshotCoherenceError as exc:
            raise CampaignPackageExportError("The campaign snapshot is incoherent.") from exc
        finally:
            connection.close()


def _export_campaign_package_view(
    *, app: Any, campaign_slug: str, output_dir: Path, files: _PackageFiles,
    image_report_path: Path | None, base_url: str,
    include_inactive_characters: bool,
    committed: bool,
    destination: Path,
    provenance_db_path: Path,
    snapshot_identity: dict[str, str] | None,
    prepared_repository: Any | None,
    campaign_file_metadata: dict[Path, tuple[int, str]],
) -> dict[str, Any]:
    base_url = base_url.rstrip("/")

    repository = prepared_repository or app.extensions["repository_store"].get()
    campaign = repository.get_campaign(campaign_slug)
    if campaign is None:
        raise CampaignPackageExportError(f"Unknown campaign slug: {campaign_slug}")

    _install_reference_systems_scope(get_db(), campaign, repository, app.extensions["systems_service"])

    manifest = _build_manifest(
        app=app,
        campaign=campaign,
        output_dir=destination,
        provenance_db_path=provenance_db_path,
        base_url=base_url,
        include_inactive_characters=include_inactive_characters,
        committed=committed,
    )
    if snapshot_identity is not None:
        manifest["snapshot"] = snapshot_identity
    files.write_json(output_dir / "manifest.json", manifest)
    files.write_text(output_dir / "README.md", _render_readme(campaign))

    page_records = _export_campaign_pages(
        app=app,
        campaign=campaign,
        output_dir=output_dir,
        files=files,
        repository=repository,
        base_url=base_url,
        committed=committed,
    )
    report_by_page_ref = {} if committed else _image_report_associations(
        image_report_path, campaign.slug, page_records, base_url=base_url,
    )
    asset_records = _export_asset_metadata(
        campaign=campaign,
        output_dir=output_dir,
        files=files,
        page_records=page_records,
        report_by_page_ref=report_by_page_ref,
        base_url=base_url,
        committed=committed,
        campaign_file_metadata=campaign_file_metadata,
    )
    files.write_jsonl(output_dir / "campaign" / "pages.jsonl", page_records)
    systems_summary = _export_systems(app=app, campaign=campaign, output_dir=output_dir, files=files)
    with operator_systems_read_cache(app.extensions["systems_service"]):
        character_summary = _export_characters(
            app=app,
            campaign=campaign,
            output_dir=output_dir,
            files=files,
            include_inactive_characters=include_inactive_characters,
            committed=committed,
        )
    sqlite_table_summary = _export_campaign_sqlite_rows(campaign.slug, output_dir, files)
    audit = _build_audit(
        campaign=campaign,
        page_records=page_records,
        asset_records=asset_records,
        systems_summary=systems_summary,
        character_summary=character_summary,
        committed=committed,
    )
    files.write_json(output_dir / "audit" / "unresolved-references.json", audit)
    files.write_text(output_dir / "audit" / "export-report.md", _render_audit_report(audit, manifest))

    summary = {
        "output_dir": str(destination),
        "campaign_slug": campaign.slug,
        "page_count": len(page_records),
        "visible_page_count": sum(1 for record in page_records if record["is_visible"]),
        "image_association_count": len(asset_records["image_associations"]),
        "systems_entry_count": systems_summary["entry_count"],
        "character_count": character_summary["character_count"],
        "sqlite_table_count": len(sqlite_table_summary),
        "audit_issue_count": _count_audit_issues(audit),
    }
    files.write_json(output_dir / "summary.json", summary)
    return summary


def _image_report_associations(
    report_path: Path | None, campaign_slug: str, pages: list[dict[str, Any]], *, base_url: str,
) -> dict[str, str]:
    """Bind supplemental PNG paths to the selected campaign's pages and assets."""
    if report_path is None:
        return {}
    if not report_path.exists():
        raise CampaignPackageExportError("The image association report is missing.")

    prefix = f"/campaigns/{campaign_slug}"
    by_article_path = {
        f"{prefix}/pages/{page['route_slug']}": page
        for page in pages if page["image"].get("asset_ref")
    }
    base_path, base_origin = _report_link(base_url)
    base_path = base_path.rstrip("/")
    associations: dict[str, Path] = {}
    conflicts: set[str] = set()
    for raw_line in report_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line.startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if len(cells) != 6:
            continue

        article, _, page_ref, live_asset, source_png, _ = cells
        _, article_url = _parse_markdown_link(article)
        live_asset_ref, live_asset_url = _parse_markdown_link(live_asset)
        article_path, article_origin = _report_link(article_url)
        asset_path, asset_origin = _report_link(live_asset_url)
        origins = {origin for origin in (article_origin, asset_origin) if origin is not None}
        if len(origins) > 1 or (base_origin is not None and origins - {base_origin}):
            continue

        article_route = _report_route(article_path, article_origin, base_path)
        asset_route = _report_route(asset_path, asset_origin, base_path)
        page = by_article_path.get(article_route)
        if page is None or _strip_markdown_code(page_ref) not in (page["page_ref"], page["route_slug"]):
            continue
        asset_ref = page["image"]["asset_ref"]
        if _strip_markdown_code(live_asset_ref) != asset_ref or asset_route != f"{prefix}/assets/{asset_ref}":
            continue
        source_png_path = _existing_report_png(_strip_markdown_code(source_png))
        if source_png_path is None:
            continue
        ref = page["page_ref"]
        if associations.setdefault(ref, source_png_path) != source_png_path:
            conflicts.add(ref)

    return {ref: str(path) for ref, path in associations.items() if ref not in conflicts}


def _report_link(url: str) -> tuple[str, tuple[str, str, int] | None]:
    try:
        parts = urlsplit(url)
        if not parts.scheme and not parts.netloc:
            return unquote(parts.path), None
        if parts.scheme in ("http", "https") and parts.hostname and parts.username is None:
            port = parts.port
            if port is None:
                port = 443 if parts.scheme == "https" else 80
            return unquote(parts.path), (parts.scheme, parts.hostname, port)
    except ValueError:
        pass
    return "", None


def _report_route(path: str, origin: tuple[str, str, int] | None, base_path: str) -> str:
    if not base_path:
        return path
    if path.startswith(f"{base_path}/"):
        return path[len(base_path):]
    return path if origin is None else ""


def normalize_reference_base_url(value: str) -> str:
    """Accept an optional HTTP(S) origin and application path prefix."""
    normalized = value.strip().rstrip("/")
    if not normalized and not value.strip():
        return ""
    _, origin = _report_link(normalized)
    if (origin is None or not origin[2] or any(char in normalized for char in "?#\\")
            or any(char.isspace() or ord(char) < 32 for char in normalized)):
        raise CampaignPackageExportError("The reference export base URL must be a valid HTTP(S) app URL.")
    return normalized


def _existing_report_png(value: str) -> Path | None:
    path = Path(value)
    if (value.startswith(("//", "\\\\")) or not path.is_absolute() or ".." in path.parts
            or path.suffix.lower() != ".png"):
        return None
    if os.name == "nt" and not _local_windows_report_path(path):
        return None
    try:
        for parent in reversed(path.parents):
            details = parent.lstat()
            attributes = getattr(details, "st_file_attributes", 0)
            if not stat.S_ISDIR(details.st_mode) or attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                return None
        stream, selected = open_selected_asset(path)
        with stream:
            if stat.S_ISREG(os.fstat(stream.fileno()).st_mode) and stream.read(8) == b"\x89PNG\r\n\x1a\n":
                verify_selected_asset(path, stream, selected)
                return path
    except (OSError, ValueError, RuntimeError):
        pass
    return None


def _local_windows_report_path(path: Path) -> bool:
    if not re.fullmatch(r"[a-zA-Z]:", path.drive) or any(
        ":" in part or part.endswith((".", " ")) or Path(part).is_reserved()
        for part in path.parts[1:]
    ):
        return False
    # Removable, fixed, optical, and RAM disk roots are local drive types.
    get_drive_type = ctypes.WinDLL("kernel32").GetDriveTypeW
    get_drive_type.argtypes = [ctypes.c_wchar_p]
    get_drive_type.restype = ctypes.c_uint
    return get_drive_type(path.anchor) in (2, 3, 5, 6)


def _build_manifest(
    *,
    app: Any,
    campaign: Campaign,
    output_dir: Path,
    provenance_db_path: Path,
    base_url: str,
    include_inactive_characters: bool,
    committed: bool,
) -> dict[str, Any]:
    config = app.config
    return {
        "export_format": "campaign-player-wiki-campaign-package",
        "export_format_version": EXPORT_FORMAT_VERSION if committed else 1,
        "audience": PACKAGE_AUDIENCE,
        "systems_edit_history": SYSTEMS_EDIT_HISTORY,
        "exported_at": isoformat(utcnow()),
        "campaign": {
            "slug": campaign.slug,
            "title": campaign.title,
            "system": campaign.system,
            "current_session": campaign.current_session,
            "systems_library_slug": campaign.systems_library_slug,
        },
        "source": (
            {"base_url": base_url, "source_view": "pinned_sqlite_snapshot"}
            if committed else {
                "campaigns_dir": str(Path(config["CAMPAIGNS_DIR"]).resolve()),
                "db_path": str(provenance_db_path.resolve()),
                "base_url": base_url,
            }
        ),
        "app": {
            "version": str(config.get("APP_VERSION", "")),
            "build_id": str(config.get("APP_BUILD_ID", "")),
            "git_sha": str(config.get("APP_GIT_SHA", "")),
            "git_dirty": bool(config.get("APP_GIT_DIRTY", False)),
            "runtime": str(config.get("APP_RUNTIME", "")),
            "instance_name": str(config.get("APP_INSTANCE_NAME", "")),
        },
        "options": {
            "include_inactive_characters": include_inactive_characters,
            "include_binary_assets": False,
            "image_assets_mode": "metadata-only",
        },
        "output_dir": str(output_dir.resolve()),
    }


def _export_campaign_pages(
    *,
    app: Any,
    campaign: Campaign,
    output_dir: Path,
    files: _PackageFiles,
    repository: Any,
    base_url: str,
    committed: bool,
) -> list[dict[str, Any]]:
    page_store = app.extensions["campaign_page_store"]
    records = page_store.list_page_records(
        campaign.slug,
        include_body=True,
    )

    page_payloads: list[dict[str, Any]] = []
    pages_markdown_dir = output_dir / "campaign" / "pages" / "markdown"
    pages_html_dir = output_dir / "campaign" / "pages" / "html"
    pages_source_dir = output_dir / "campaign" / "pages" / "source"

    if committed:
        config_source = _current_source(campaign.slug, "config", "")
        files.write_bytes(output_dir / "campaign" / "campaign.yaml", config_source["primary_bytes"])
    else:
        campaign_config_path = Path(app.config["CAMPAIGNS_DIR"]) / campaign.slug / "campaign.yaml"
        files.write_text(output_dir / "campaign" / "campaign.yaml", campaign_config_path.read_text(encoding="utf-8"))

    for record in records:
        page = campaign.pages.get(record.page.route_slug) or record.page
        # The pinned store projection has already proved the committed page
        # against its generation. Operator exports include unpublished records.
        body_markdown = record.body_markdown
        resolved_links: list[str] = []
        rendered_html = render_campaign_page_markdown(campaign, body_markdown, resolved_links=resolved_links)
        page.resolved_links = resolved_links
        is_visible = campaign.is_page_visible(page)
        payload = _page_payload(record, page, body_markdown, rendered_html, is_visible, base_url, committed)
        page_payloads.append(payload)

        output_page_path = _safe_relative_output_path(record.page_ref, ".md")
        files.write_text(
            pages_markdown_dir / output_page_path,
            _markdown_with_frontmatter(record.metadata, body_markdown),
        )
        files.write_text(
            pages_html_dir / output_page_path.with_suffix(".html"),
            rendered_html,
        )
        if committed:
            source = _current_source(campaign.slug, "page", record.page_ref)
            files.write_bytes(pages_source_dir / output_page_path, source["primary_bytes"])
        else:
            source_path = Path(campaign.player_content_dir) / Path(*PurePosixPath(record.relative_path).parts)
            if source_path.exists():
                files.write_text(pages_source_dir / output_page_path, source_path.read_text(encoding="utf-8"))

    page_payloads.sort(key=lambda item: item["sort_key"])
    for item in page_payloads:
        item.pop("sort_key", None)

    files.write_json(output_dir / "campaign" / "navigation.json", _build_navigation(campaign, page_payloads))
    files.write_json(output_dir / "campaign" / "presentation.json", _build_campaign_presentation_contract())
    return page_payloads


def _page_payload(
    record: Any,
    page: Page,
    body_markdown: str,
    rendered_html: str,
    is_visible: bool,
    base_url: str,
    committed: bool,
) -> dict[str, Any]:
    page_url = f"{base_url}/campaigns/{record.campaign_slug}/pages/{page.route_slug}" if base_url else ""
    asset_url = (
        f"{base_url}/campaigns/{record.campaign_slug}/assets/{page.image_path}"
        if base_url and page.image_path and not committed
        else ""
    )
    return {
        "campaign_slug": record.campaign_slug,
        "page_ref": record.page_ref,
        "route_slug": page.route_slug,
        "title": page.title,
        "section": page.section,
        "subsection": page.subsection,
        "page_type": page.page_type,
        "display_order": page.display_order,
        "published": page.published,
        "is_visible": is_visible,
        "is_pinned": page.is_pinned,
        "display_type": page.display_type,
        "aliases": list(page.aliases),
        "summary": page.summary,
        "image": {
            "asset_ref": page.image_path,
            "asset_url": asset_url,
            "alt": page.image_alt,
            "caption": page.image_caption,
        },
        "reveal_after_session": page.reveal_after_session,
        "source_ref": page.source_ref,
        "source": {
            "relative_path": record.relative_path,
            "source_path": (
                f"db://{record.campaign_slug}/{record.page_ref}" if committed
                else str(Path(record.file_path).resolve()) if getattr(record, "file_path", None) else ""
            ),
            "updated_at": record.updated_at,
        },
        "metadata": dict(record.metadata),
        "body_markdown": body_markdown,
        "rendered_html": rendered_html,
        "raw_link_targets": list(page.raw_link_targets),
        "resolved_links": list(page.resolved_links),
        "backlinks": list(page.backlinks),
        "url": page_url,
        "sort_key": list(page_sort_key(page)),
    }


def _build_navigation(campaign: Campaign, pages: list[dict[str, Any]]) -> dict[str, Any]:
    sections: list[dict[str, Any]] = []
    pages_by_section: dict[str, list[dict[str, Any]]] = {}
    for page in pages:
        pages_by_section.setdefault(page["section"], []).append(page)

    for section_name in sorted(pages_by_section, key=section_sort_key):
        section_pages = pages_by_section[section_name]
        subsections: list[dict[str, Any]] = []
        pages_by_subsection: dict[str, list[dict[str, Any]]] = {}
        for page in section_pages:
            pages_by_subsection.setdefault(page["subsection"], []).append(page)
        for subsection_name in sorted(
            pages_by_subsection,
            key=lambda value: subsection_sort_key(section_name, value),
        ):
            subsection_pages = pages_by_subsection[subsection_name]
            subsections.append(
                {
                    "name": subsection_name,
                    "pages": [_navigation_page(page) for page in subsection_pages],
                }
            )
        sections.append(
            {
                "name": section_name,
                "slug": _section_slug(section_name),
                "pages": [_navigation_page(page) for page in section_pages if not page["subsection"]],
                "subsections": subsections,
            }
        )

    return {
        "campaign_slug": campaign.slug,
        "current_session": campaign.current_session,
        "sections": sections,
    }


def _navigation_page(page: dict[str, Any]) -> dict[str, Any]:
    return {
        "title": page["title"],
        "page_ref": page["page_ref"],
        "route_slug": page["route_slug"],
        "page_type": page["page_type"],
        "display_type": page["display_type"],
        "is_visible": page["is_visible"],
        "is_pinned": page["is_pinned"],
        "published": page["published"],
        "reveal_after_session": page["reveal_after_session"],
        "summary": page["summary"],
        "image_asset_ref": page["image"]["asset_ref"],
    }


def _build_campaign_presentation_contract() -> dict[str, Any]:
    return {
        "campaign_home": {
            "latest_session_card": "visible pages with section 'Sessions' and type 'session', highest reveal_after_session wins",
            "section_cards": "sections sorted by Campaign Player Wiki SECTION_ORDER, with subsections and pinned pages surfaced first",
        },
        "page_detail": {
            "lead": "title, optional summary, optional page image, rendered body",
            "internal_links": "Obsidian links are resolved through the campaign alias index into page route slugs",
            "backlinks": "visible incoming page links are shown from the read model",
        },
        "visibility": {
            "visible_page_rule": "published, not a legacy overview page, and reveal_after_session <= campaign.current_session",
        },
    }


def _committed_legacy_asset_metadata(
    campaign: Campaign, asset_ref: str, campaign_file_metadata: dict[Path, tuple[int, str]],
) -> dict[str, Any] | None:
    """Use the Wiki route's legacy selection and the checked campaign file scan."""
    if is_managed_wiki_asset_target(campaign.assets_dir, asset_ref):
        return None
    try:
        assets_root = Path(campaign.assets_dir).resolve()
        candidate = resolve_campaign_asset_file(campaign, asset_ref, _assets_root=assets_root)
        if candidate is None:
            return None
        selected = candidate.relative_to(assets_root)
        if not selected.parts:
            return None
        relative_path = selected.as_posix()
        if is_managed_wiki_asset_target(assets_root, relative_path):
            return None
    except (OSError, RuntimeError, ValueError):
        return None
    observed = campaign_file_metadata.get(candidate)
    if observed is None:
        return None
    size, digest = observed
    return {
        "asset_ref": asset_ref, "source_kind": "legacy_file", "relative_path": relative_path,
        "sha256": digest, "size_bytes": size,
    }


def _export_asset_metadata(
    *,
    campaign: Campaign,
    output_dir: Path,
    files: _PackageFiles,
    page_records: list[dict[str, Any]],
    report_by_page_ref: dict[str, str],
    base_url: str,
    committed: bool,
    campaign_file_metadata: dict[Path, tuple[int, str]],
) -> dict[str, Any]:
    if committed:
        asset_files = get_db().execute(
            "SELECT i.page_ref,i.revision,i.asset_ref,i.sha256,LENGTH(i.image_bytes) AS size_bytes "
            "FROM committed_page_images AS i JOIN committed_source_current AS c ON "
            "c.campaign_slug=i.campaign_slug AND c.object_kind='page' AND c.object_ref=i.page_ref "
            "AND c.revision=i.revision WHERE i.campaign_slug=? ORDER BY i.page_ref,i.asset_ref",
            (campaign.slug,),
        ).fetchall()
        asset_payloads = [
            {"asset_ref": asset["asset_ref"], "page_ref": asset["page_ref"],
             "revision": asset["revision"], "sha256": asset["sha256"],
             "size_bytes": asset["size_bytes"]}
            for asset in asset_files
        ]
    else:
        asset_files = list_campaign_asset_files(campaign)
        asset_payloads = [
            {"asset_ref": asset.asset_ref, "relative_path": asset.relative_path,
             "asset_path": str(asset.file_path.resolve()),
             "size_bytes": asset.size_bytes, "media_type": asset.media_type,
             "updated_at": asset.updated_at}
            for asset in asset_files
        ]
    asset_by_ref = {asset["asset_ref"]: asset for asset in asset_payloads}

    image_associations: list[dict[str, Any]] = []
    for page in page_records:
        asset_ref = str(page["image"].get("asset_ref") or "")
        if not asset_ref:
            continue
        if committed and asset_ref not in asset_by_ref:
            observed = _committed_legacy_asset_metadata(campaign, asset_ref, campaign_file_metadata)
            asset_by_ref[asset_ref] = observed
            if observed is not None:
                asset_payloads.append(observed)
        asset_record = asset_by_ref.get(asset_ref)
        relative_path = asset_record.get("relative_path", asset_ref) if asset_record else ""
        source_png = report_by_page_ref.get(page["page_ref"], "")
        if committed:
            live_asset_url = (
                f"{base_url}/campaigns/{campaign.slug}/assets/{quote(relative_path)}"
                if base_url and asset_record else ""
            )
            page["image"]["asset_url"] = live_asset_url
        else:
            live_asset_url = f"{base_url}/campaigns/{campaign.slug}/assets/{asset_ref}" if base_url or source_png else ""
        image_associations.append(
            {
                "page_ref": page["page_ref"],
                "route_slug": page["route_slug"],
                "article": page["title"],
                "section": page["section"],
                "subsection": page["subsection"],
                "page_url": page["url"],
                "campaign_asset_ref": asset_ref,
                "campaign_asset_path": PurePosixPath("assets", relative_path).as_posix() if asset_record else "",
                "campaign_asset_exists": asset_record is not None,
                "live_webp_asset_ref": asset_ref,
                "live_webp_asset_url": live_asset_url,
                "source_png_path": source_png,
                "source_png_exists": bool(source_png),
                "source_match": "report" if source_png else "unresolved",
                "image_alt": page["image"].get("alt") or "",
                "image_caption": page["image"].get("caption") or "",
            }
        )

    files.write_jsonl(output_dir / "assets" / "assets-manifest.jsonl", asset_payloads)
    files.write_jsonl(output_dir / "assets" / "image-associations.jsonl", image_associations)
    files.write_text(
        output_dir / "assets" / "image-associations.md",
        _render_image_associations_markdown(campaign, image_associations),
    )

    return {
        "asset_manifest": asset_payloads,
        "image_associations": image_associations,
    }


def _install_reference_systems_scope(connection, campaign: Campaign, repository, systems_service) -> None:
    """Keep every package Systems reader on the same scoped, pinned SQLite view."""
    library_slug = systems_service.get_campaign_library_slug(campaign.slug)
    from .systems_custom_entry_writes import unambiguous_campaign_custom_source_id

    custom_source_id = unambiguous_campaign_custom_source_id(
        connection, campaign.slug, repository.campaigns, systems_service.get_campaign_custom_source_id,
    )

    if connection.in_transaction:
        raise CampaignPackageExportError("The reference Systems scope requires its own snapshot connection.")
    # The main database is opened read-only and immutable by the assembler.
    # These temporary objects exist only for this package's snapshot reads.
    connection.execute("PRAGMA query_only=OFF")
    try:
        connection.create_function(
            "reference_normalized_entry_key", 1,
            lambda key: key.strip() if isinstance(key, str) else "", deterministic=True,
        )
        connection.execute(
            "CREATE TEMP TABLE reference_systems_scope (campaign_slug TEXT, library_slug TEXT, custom_source_id TEXT)"
        )
        connection.execute(
            "INSERT INTO reference_systems_scope VALUES (?, ?, ?)",
            (campaign.slug, library_slug, custom_source_id),
        )
        connection.executescript(
            """
            CREATE TEMP VIEW systems_sources AS
                SELECT source.* FROM main.systems_sources AS source
                JOIN reference_systems_scope AS scope USING (library_slug)
                WHERE (lower(trim(source.license_class)) = 'custom_campaign' AND source.source_id = scope.custom_source_id)
                   OR (lower(trim(source.license_class)) <> 'custom_campaign'
                       AND upper(trim(source.source_id)) NOT LIKE 'CUSTOM-%');

            CREATE TEMP TABLE reference_systems_entry_keys (
                entry_key TEXT PRIMARY KEY, normalized_key TEXT NOT NULL
            ) WITHOUT ROWID;
            INSERT INTO reference_systems_entry_keys
                SELECT entry.entry_key, reference_normalized_entry_key(entry.entry_key)
                FROM main.systems_entries AS entry
                JOIN temp.systems_sources AS source USING (library_slug, source_id)
                JOIN reference_systems_scope AS scope USING (library_slug)
                WHERE (
                    instr(reference_normalized_entry_key(entry.entry_key), lower(entry.library_slug) || '|custom|') <> 1
                    OR (
                        source.source_id = scope.custom_source_id
                        AND instr(reference_normalized_entry_key(entry.entry_key),
                                  lower(entry.library_slug) || '|custom|' || scope.campaign_slug || '|') = 1
                    )
                )
                AND CASE WHEN json_valid(entry.metadata_json) THEN
                    json_type(entry.metadata_json) = 'object' AND NOT EXISTS (
                        SELECT 1 FROM json_each(entry.metadata_json) AS owner
                        WHERE owner.key = 'custom_campaign_slug' AND (
                            owner.type NOT IN ('text', 'null') OR
                            (owner.type = 'text' AND trim(owner.value) <> '' AND (
                                lower(trim(source.license_class)) <> 'custom_campaign'
                                OR trim(owner.value) <> scope.campaign_slug
                            ))
                        )
                    )
                ELSE 0 END;

            CREATE TEMP VIEW systems_entries AS
                SELECT entry.* FROM main.systems_entries AS entry
                JOIN reference_systems_scope AS scope USING (library_slug)
                JOIN reference_systems_entry_keys USING (entry_key);

            CREATE TEMP VIEW campaign_enabled_sources AS
                SELECT binding.* FROM main.campaign_enabled_sources AS binding
                JOIN reference_systems_scope AS scope USING (campaign_slug, library_slug)
                JOIN temp.systems_sources USING (library_slug, source_id);

            CREATE TEMP VIEW campaign_entry_overrides AS
                SELECT binding.* FROM main.campaign_entry_overrides AS binding
                JOIN reference_systems_scope AS scope USING (campaign_slug, library_slug)
                WHERE binding.entry_key IN (
                    SELECT entry_key FROM reference_systems_entry_keys
                    UNION SELECT normalized_key FROM reference_systems_entry_keys WHERE normalized_key <> ''
                );

            CREATE TEMP VIEW systems_import_runs AS
                SELECT run.* FROM main.systems_import_runs AS run
                JOIN temp.systems_sources USING (library_slug, source_id);
            """
        )
        admitted_sources = {
            row["source_id"].casefold() for row in connection.execute("SELECT source_id FROM temp.systems_sources")
        }
        admits_custom = custom_source_id is not None and custom_source_id.casefold() in admitted_sources

        def scoped_missing_key(key):
            if not isinstance(key, str):
                return False
            parts = key.split("|", 3)
            if len(parts) != 4 or parts[0] != library_slug.casefold() or not parts[1] or not parts[3]:
                return False
            if parts[1] == "custom":
                return admits_custom and parts[2] == campaign.slug
            return parts[2] in admitted_sources

        connection.create_function("reference_scoped_missing_key", 1, scoped_missing_key, deterministic=True)
        connection.execute(
            """
            CREATE TEMP VIEW systems_entry_links AS
                SELECT link.* FROM main.systems_entry_links AS link
                JOIN reference_systems_scope AS scope USING (library_slug)
                LEFT JOIN reference_systems_entry_keys AS origin ON origin.entry_key = link.from_entry_key
                LEFT JOIN reference_systems_entry_keys AS target ON target.entry_key = link.to_entry_key
                WHERE (origin.entry_key IS NOT NULL AND target.entry_key IS NOT NULL)
                   OR (origin.entry_key IS NOT NULL AND reference_scoped_missing_key(link.to_entry_key)
                       AND NOT EXISTS (SELECT 1 FROM main.systems_entries AS other
                                       WHERE other.library_slug = link.library_slug AND other.entry_key = link.to_entry_key))
                   OR (target.entry_key IS NOT NULL AND reference_scoped_missing_key(link.from_entry_key)
                       AND NOT EXISTS (SELECT 1 FROM main.systems_entries AS other
                                       WHERE other.library_slug = link.library_slug AND other.entry_key = link.from_entry_key))
            """
        )
    finally:
        connection.execute("PRAGMA query_only=ON")


def _export_systems(*, app: Any, campaign: Campaign, output_dir: Path, files: _PackageFiles) -> dict[str, Any]:
    systems_service = app.extensions["systems_service"]
    systems_store = app.extensions["systems_store"]
    library = systems_service.get_campaign_library(campaign.slug)
    edit_event_count = get_db().execute(
        "SELECT COUNT(*) FROM systems_shared_entry_edit_events WHERE campaign_slug = ?",
        (campaign.slug,),
    ).fetchone()[0]
    if library is None:
        empty_summary = {
            "library_slug": "",
            "entry_count": 0,
            "shared_entry_edit_event_count": edit_event_count,
            "entry_keys": [],
            "entry_slugs": [],
        }
        files.write_json(output_dir / "systems" / "summary.json", empty_summary)
        return empty_summary

    source_states = systems_service.list_campaign_source_states(campaign.slug)
    sources = systems_store.list_sources(library.library_slug)
    entries = _list_all_systems_entries(systems_store, library.library_slug)
    entry_keys = sorted({entry.entry_key for entry in entries})
    entry_slugs = sorted({entry.slug for entry in entries})
    entry_payloads = [_systems_entry_payload(entry) for entry in entries]

    files.write_json(output_dir / "systems" / "library.json", _json_ready(library))
    files.write_jsonl(output_dir / "systems" / "sources.jsonl", [_json_ready(source) for source in sources])
    files.write_jsonl(
        output_dir / "systems" / "campaign-source-states.jsonl",
        [_campaign_source_state_payload(state) for state in source_states],
    )
    files.write_json(
        output_dir / "systems" / "campaign-policy.json",
        _json_ready(systems_service.get_campaign_policy(campaign.slug)),
    )
    files.write_jsonl(
        output_dir / "systems" / "campaign-enabled-sources.jsonl",
        _query_table_rows(
            "campaign_enabled_sources",
            "SELECT * FROM campaign_enabled_sources WHERE campaign_slug = ? ORDER BY source_id ASC",
            (campaign.slug,),
        ),
    )
    files.write_jsonl(
        output_dir / "systems" / "campaign-entry-overrides.jsonl",
        _query_table_rows(
            "campaign_entry_overrides",
            "SELECT * FROM campaign_entry_overrides WHERE campaign_slug = ? ORDER BY entry_key ASC",
            (campaign.slug,),
        ),
    )
    files.write_jsonl(output_dir / "systems" / "entries.jsonl", entry_payloads)
    admitted_keys = set(entry_keys)
    files.write_jsonl(
        output_dir / "systems" / "entry-links.jsonl",
        [
            link for link in _query_table_rows(
                "systems_entry_links",
                "SELECT * FROM systems_entry_links WHERE library_slug = ? ORDER BY from_entry_key ASC, to_entry_key ASC, relation_type ASC",
                (library.library_slug,),
            )
            if link["from_entry_key"] in admitted_keys and link["to_entry_key"] in admitted_keys
        ],
    )
    import_runs = _query_table_rows(
        "systems_import_runs",
        "SELECT * FROM systems_import_runs WHERE library_slug = ? ORDER BY started_at DESC, id DESC",
        (library.library_slug,),
    )
    for run in import_runs:
        # Exact retired link evidence can name other campaigns' entries.
        # Keep it in the admin receipt and protected SQLite backup.
        summary = run["summary_json"]
        if not isinstance(summary, dict):
            raise ValueError("A Systems import receipt has an unreadable summary.")
        summary.pop("replacement_history", None)
    files.write_jsonl(output_dir / "systems" / "import-runs.jsonl", import_runs)
    files.write_json(output_dir / "systems" / "indexes.json", _build_systems_indexes(entry_payloads, source_states))
    summary = {
        "library_slug": library.library_slug,
        "source_count": len(sources),
        "configured_source_count": len([state for state in source_states if state.is_configured]),
        "enabled_source_count": len([state for state in source_states if state.is_enabled]),
        "entry_count": len(entries),
        "shared_entry_edit_event_count": edit_event_count,
        "entry_keys": entry_keys,
        "entry_slugs": entry_slugs,
    }
    files.write_json(output_dir / "systems" / "summary.json", summary)
    return summary


def _list_all_systems_entries(systems_store: Any, library_slug: str) -> list[Any]:
    entries: list[Any] = []
    offset = 0
    page_size = 1000
    while True:
        page = systems_store.list_entries(library_slug, limit=page_size, offset=offset)
        if not page:
            break
        entries.extend(page)
        if len(page) < page_size:
            break
        offset += page_size
    return entries


def _systems_entry_payload(entry: Any) -> dict[str, Any]:
    payload = _json_ready(entry)
    payload["full_text_fields"] = {
        "body_json": payload.get("body", {}),
        "rendered_html": payload.get("rendered_html", ""),
        "search_text": payload.get("search_text", ""),
    }
    return payload


def _campaign_source_state_payload(state: Any) -> dict[str, Any]:
    return {
        "source": _json_ready(state.source),
        "is_enabled": bool(state.is_enabled),
        "default_visibility": state.default_visibility,
        "is_configured": bool(state.is_configured),
    }


def _build_systems_indexes(entries: list[dict[str, Any]], source_states: list[Any]) -> dict[str, Any]:
    by_source: dict[str, dict[str, Any]] = {}
    by_type: dict[str, int] = {}
    for entry in entries:
        source_id = entry["source_id"]
        entry_type = entry["entry_type"]
        source_bucket = by_source.setdefault(source_id, {"count": 0, "entry_types": {}})
        source_bucket["count"] += 1
        source_bucket["entry_types"][entry_type] = source_bucket["entry_types"].get(entry_type, 0) + 1
        by_type[entry_type] = by_type.get(entry_type, 0) + 1
    enabled_sources = [state.source.source_id for state in source_states if state.is_enabled]
    return {
        "enabled_sources": enabled_sources,
        "entry_counts_by_source": by_source,
        "entry_counts_by_type": dict(sorted(by_type.items())),
    }


def _export_characters(
    *,
    app: Any,
    campaign: Campaign,
    output_dir: Path,
    files: _PackageFiles,
    include_inactive_characters: bool,
    committed: bool,
) -> dict[str, Any]:
    character_repository = app.extensions["character_repository"]
    records = (
        character_repository.list_characters(campaign.slug)
        if include_inactive_characters
        else character_repository.list_visible_characters(campaign.slug)
    )
    records = sorted(records, key=lambda record: record.definition.character_slug)
    artifact_stems = character_export_stems(record.definition.character_slug for record in records)
    campaign_page_records = list_visible_character_page_records(
        app.extensions["campaign_page_store"],
        campaign.slug,
        campaign,
        include_body=True,
        excluded_sections={"Sessions"},
    )
    systems_service = app.extensions["systems_service"]
    systems_store = app.extensions["systems_store"]
    library = systems_service.get_campaign_library(campaign.slug)

    character_index: list[dict[str, Any]] = []
    unresolved_system_slugs: dict[str, list[str]] = {}
    for record in records:
        slug = record.definition.character_slug
        artifact_stem = artifact_stems[slug]
        structured_dir = output_dir / "characters" / "structured" / artifact_stem
        resolved_path = output_dir / "characters" / "resolved-systems" / f"{artifact_stem}.json"
        if committed:
            source = _current_source(campaign.slug, "character", slug)
            files.write_bytes(structured_dir / "definition.yaml", source["primary_bytes"])
            files.write_bytes(structured_dir / "import.yaml", source["secondary_bytes"])
        else:
            files.write_yaml(structured_dir / "definition.yaml", record.definition.to_dict())
            files.write_yaml(structured_dir / "import.yaml", record.import_metadata.to_dict())
        files.write_json(
            structured_dir / "state.json",
            {
                "campaign_slug": record.state_record.campaign_slug,
                "character_slug": record.state_record.character_slug,
                "revision": record.state_record.revision,
                "state": record.state_record.state,
                "updated_at": isoformat(record.state_record.updated_at),
                "updated_by_user_id": record.state_record.updated_by_user_id,
            },
        )
        presented = present_character_package(
            campaign,
            record,
            systems_service=systems_service,
            campaign_page_records=campaign_page_records,
        )
        if presented.get("state_revision") != record.state_record.revision:
            raise CampaignPackageExportError("Presented character state revision changed during export.")
        files.write_json(structured_dir / "presented.json", _json_ready(presented))

        markdown_path = ""
        if is_dnd_5e_system(record.definition.system):
            try:
                markdown = render_dnd_character_markdown(
                    campaign,
                    record,
                    systems_service=systems_service,
                    campaign_page_records=campaign_page_records,
                    presented_character=presented,
                )
            except CharacterMarkdownExportError:
                markdown = ""
            if markdown:
                markdown_file = output_dir / "characters" / "markdown" / f"{artifact_stem}.md"
                files.write_text(markdown_file, markdown)
                markdown_path = str(markdown_file.relative_to(output_dir).as_posix())

        resolved_entries, unresolved = _resolve_presented_system_entries(
            presented,
            systems_store=systems_store,
            library_slug=library.library_slug if library else "",
        )
        unresolved_system_slugs[slug] = unresolved
        files.write_json(
            resolved_path,
            {
                "character_slug": slug,
                "referenced_entry_slugs": [entry["slug"] for entry in resolved_entries],
                "entries": resolved_entries,
                "unresolved_entry_slugs": unresolved,
            },
        )

        index_entry = {
                "character_slug": slug,
                "name": record.definition.name,
                "status": record.definition.status,
                "system": record.definition.system,
                "state_revision": record.state_record.revision,
                "markdown_path": markdown_path,
                "structured_dir": structured_dir.relative_to(output_dir).as_posix(),
                "resolved_systems_path": resolved_path.relative_to(output_dir).as_posix(),
            }
        if committed:
            index_entry.update({
                "definition_basis": (
                    "historical_raw_committed_generation"
                    if record.committed_revision is not None else "historical_raw_mirror_definition"
                ),
                "source_authority_identity": presented.get("source_authority_identity") or "",
                "projection_warning_codes": [
                    str(warning.get("code") or "")
                    for warning in presented.get("projection_warnings") or []
                    if isinstance(warning, dict)
                ],
            })
        character_index.append(index_entry)

    files.write_jsonl(output_dir / "characters" / "characters.jsonl", character_index)
    return {
        "character_count": len(records),
        "character_slugs": [record.definition.character_slug for record in records],
        "unresolved_system_slugs": unresolved_system_slugs,
    }


def _resolve_presented_system_entries(
    presented: Any,
    *,
    systems_store: Any,
    library_slug: str,
) -> tuple[list[dict[str, Any]], list[str]]:
    slugs = sorted(_collect_system_entry_slugs(presented))
    if not library_slug:
        return [], slugs
    entries: list[dict[str, Any]] = []
    unresolved: list[str] = []
    for slug in slugs:
        entry = systems_store.get_entry_by_slug(library_slug, slug)
        if entry is None:
            unresolved.append(slug)
            continue
        entries.append(_systems_entry_payload(entry))
    return entries, unresolved


def _collect_system_entry_slugs(value: Any) -> set[str]:
    slugs: set[str] = set()
    if isinstance(value, dict):
        for child in value.values():
            slugs.update(_collect_system_entry_slugs(child))
    elif isinstance(value, list):
        for child in value:
            slugs.update(_collect_system_entry_slugs(child))
    elif isinstance(value, str):
        slugs.update(match.group(1).strip("/") for match in SYSTEM_ENTRY_HREF_PATTERN.finditer(value))
    return slugs


def _export_campaign_sqlite_rows(campaign_slug: str, output_dir: Path, files: _PackageFiles) -> dict[str, int]:
    table_exports: dict[str, list[dict[str, Any]]] = {
        "campaign_memberships": _query_table_rows(
            "campaign_memberships",
            "SELECT * FROM campaign_memberships WHERE campaign_slug = ? ORDER BY id ASC",
            (campaign_slug,),
        ),
        "campaign_visibility_settings": _query_table_rows(
            "campaign_visibility_settings",
            "SELECT * FROM campaign_visibility_settings WHERE campaign_slug = ? ORDER BY scope ASC",
            (campaign_slug,),
        ),
        "character_assignments": _query_table_rows(
            "character_assignments",
            "SELECT * FROM character_assignments WHERE campaign_slug = ? ORDER BY character_slug ASC",
            (campaign_slug,),
        ),
        "character_state": _query_table_rows(
            "character_state",
            "SELECT * FROM character_state WHERE campaign_slug = ? ORDER BY character_slug ASC",
            (campaign_slug,),
        ),
        "campaign_pages": _query_table_rows(
            "campaign_pages",
            "SELECT * FROM campaign_pages WHERE campaign_slug = ? ORDER BY page_ref ASC",
            (campaign_slug,),
        ),
        "campaign_page_sync_state": _query_table_rows(
            "campaign_page_sync_state",
            "SELECT * FROM campaign_page_sync_state WHERE campaign_slug = ?",
            (campaign_slug,),
        ),
        "campaign_sessions": _query_table_rows(
            "campaign_sessions",
            "SELECT * FROM campaign_sessions WHERE campaign_slug = ? ORDER BY id ASC",
            (campaign_slug,),
        ),
        "campaign_session_closeouts": _query_table_rows(
            "campaign_session_closeouts",
            "SELECT * FROM campaign_session_closeouts WHERE campaign_slug = ? ORDER BY id ASC",
            (campaign_slug,),
        ),
        "campaign_session_closeout_items": _query_table_rows(
            "campaign_session_closeout_items",
            "SELECT * FROM campaign_session_closeout_items WHERE campaign_slug = ? ORDER BY closeout_id ASC, item_key ASC",
            (campaign_slug,),
        ),
        "campaign_session_states": _query_table_rows(
            "campaign_session_states",
            "SELECT * FROM campaign_session_states WHERE campaign_slug = ?",
            (campaign_slug,),
        ),
        "campaign_session_articles": _query_table_rows(
            "campaign_session_articles",
            "SELECT * FROM campaign_session_articles WHERE campaign_slug = ? ORDER BY id ASC",
            (campaign_slug,),
        ),
        "campaign_session_messages": _query_table_rows(
            "campaign_session_messages",
            "SELECT * FROM campaign_session_messages WHERE campaign_slug = ? ORDER BY session_id ASC, created_at ASC, id ASC",
            (campaign_slug,),
        ),
        "campaign_session_article_images": _query_table_rows(
            "campaign_session_article_images",
            """
            SELECT
                campaign_session_article_images.article_id,
                campaign_session_article_images.filename,
                campaign_session_article_images.media_type,
                campaign_session_article_images.alt_text,
                campaign_session_article_images.caption,
                LENGTH(campaign_session_article_images.data_blob) AS data_blob_size_bytes,
                campaign_session_article_images.updated_at
            FROM campaign_session_article_images
            JOIN campaign_session_articles
              ON campaign_session_articles.id = campaign_session_article_images.article_id
            WHERE campaign_session_articles.campaign_slug = ?
            ORDER BY campaign_session_article_images.article_id ASC
            """,
            (campaign_slug,),
        ),
        "campaign_dm_statblocks": _query_table_rows(
            "campaign_dm_statblocks",
            "SELECT * FROM campaign_dm_statblocks WHERE campaign_slug = ? ORDER BY title ASC, id ASC",
            (campaign_slug,),
        ),
        "campaign_dm_condition_definitions": _query_table_rows(
            "campaign_dm_condition_definitions",
            "SELECT * FROM campaign_dm_condition_definitions WHERE campaign_slug = ? ORDER BY name ASC, id ASC",
            (campaign_slug,),
        ),
        "campaign_combatants": _query_table_rows(
            "campaign_combatants",
            "SELECT * FROM campaign_combatants WHERE campaign_slug = ? ORDER BY display_name ASC, id ASC",
            (campaign_slug,),
        ),
        "campaign_combat_trackers": _query_table_rows(
            "campaign_combat_trackers",
            "SELECT * FROM campaign_combat_trackers WHERE campaign_slug = ?",
            (campaign_slug,),
        ),
        "campaign_combat_conditions": _query_table_rows(
            "campaign_combat_conditions",
            """
            SELECT campaign_combat_conditions.*
            FROM campaign_combat_conditions
            JOIN campaign_combatants
              ON campaign_combatants.id = campaign_combat_conditions.combatant_id
            WHERE campaign_combatants.campaign_slug = ?
            ORDER BY campaign_combat_conditions.combatant_id ASC, campaign_combat_conditions.id ASC
            """,
            (campaign_slug,),
        ),
        "campaign_combatant_resource_counters": _query_table_rows(
            "campaign_combatant_resource_counters",
            """
            SELECT campaign_combatant_resource_counters.*
            FROM campaign_combatant_resource_counters
            JOIN campaign_combatants
              ON campaign_combatants.id = campaign_combatant_resource_counters.combatant_id
            WHERE campaign_combatants.campaign_slug = ?
            ORDER BY campaign_combatant_resource_counters.combatant_id ASC, campaign_combatant_resource_counters.id ASC
            """,
            (campaign_slug,),
        ),
        "campaign_combatant_resource_notes": _query_table_rows(
            "campaign_combatant_resource_notes",
            """
            SELECT campaign_combatant_resource_notes.*
            FROM campaign_combatant_resource_notes
            JOIN campaign_combatants
              ON campaign_combatants.id = campaign_combatant_resource_notes.combatant_id
            WHERE campaign_combatants.campaign_slug = ?
            ORDER BY campaign_combatant_resource_notes.combatant_id ASC, campaign_combatant_resource_notes.id ASC
            """,
            (campaign_slug,),
        ),
    }

    summary: dict[str, int] = {}
    for table_name, rows in table_exports.items():
        files.write_jsonl(output_dir / "state" / "sqlite-tables" / f"{table_name}.jsonl", rows)
        summary[table_name] = len(rows)
    files.write_json(output_dir / "state" / "sqlite-table-summary.json", summary)
    return summary


def _query_table_rows(table_name: str, sql: str, parameters: tuple[Any, ...]) -> list[dict[str, Any]]:
    rows = get_db().execute(sql, parameters).fetchall()
    return [_row_to_dict(row, table_name=table_name) for row in rows]


def _row_to_dict(row: Any, *, table_name: str) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    for key in row.keys():
        value = row[key]
        if isinstance(value, bytes):
            payload[key] = {
                "binary_omitted": True,
                "size_bytes": len(value),
            }
        elif key.endswith("_json") and isinstance(value, str):
            payload[key] = _loads_json(value)
        else:
            payload[key] = value
    payload["_source_table"] = table_name
    return payload


def _build_audit(
    *,
    campaign: Campaign,
    page_records: list[dict[str, Any]],
    asset_records: dict[str, Any],
    systems_summary: dict[str, Any],
    character_summary: dict[str, Any],
    committed: bool,
) -> dict[str, Any]:
    assets_by_ref = {asset["asset_ref"] for asset in asset_records["asset_manifest"]}
    exported_entry_keys = set(systems_summary.get("entry_keys") or [])

    unresolved_page_links: list[dict[str, Any]] = []
    for page in page_records:
        resolved_count = len(page.get("resolved_links") or [])
        raw_targets = list(page.get("raw_link_targets") or [])
        if len(raw_targets) > resolved_count:
            unresolved_page_links.append(
                {
                    "page_ref": page["page_ref"],
                    "route_slug": page["route_slug"],
                    "raw_link_targets": raw_targets,
                    "resolved_links": page.get("resolved_links") or [],
                }
            )

    image_associations = list(asset_records["image_associations"])
    missing_asset_files = [
        {
            "page_ref": image["page_ref"],
            "route_slug": image["route_slug"],
            "campaign_asset_ref": image["campaign_asset_ref"],
        }
        for image in image_associations
        if image["campaign_asset_ref"] not in assets_by_ref and not image["live_webp_asset_url"]
    ]
    unresolved_source_pngs = [] if committed else [
        {"page_ref": image["page_ref"], "route_slug": image["route_slug"],
         "campaign_asset_ref": image["campaign_asset_ref"],
         "source_png_path": image["source_png_path"], "source_match": image["source_match"]}
        for image in image_associations if not image["source_png_path"]
    ]
    missing_source_pngs = [] if committed else [
        {"page_ref": image["page_ref"], "route_slug": image["route_slug"],
         "source_png_path": image["source_png_path"], "source_match": image["source_match"]}
        for image in image_associations
        if image["source_png_path"] and not image["source_png_exists"]
    ]

    systems_link_targets_missing: list[dict[str, Any]] = []
    for link in _query_table_rows(
        "systems_entry_links",
        "SELECT * FROM systems_entry_links WHERE library_slug = ? ORDER BY from_entry_key ASC, to_entry_key ASC",
        (systems_summary.get("library_slug") or campaign.systems_library_slug,),
    ):
        if link.get("from_entry_key") not in exported_entry_keys or link.get("to_entry_key") not in exported_entry_keys:
            systems_link_targets_missing.append(link)

    return {
        "unresolved_page_links": unresolved_page_links,
        "missing_campaign_asset_files": missing_asset_files,
        "unresolved_source_pngs": unresolved_source_pngs,
        "missing_source_pngs": missing_source_pngs,
        "systems_link_targets_missing": systems_link_targets_missing,
        "character_unresolved_system_slugs": {
            slug: unresolved
            for slug, unresolved in character_summary.get("unresolved_system_slugs", {}).items()
            if unresolved
        },
    }


def _count_audit_issues(audit: dict[str, Any]) -> int:
    total = 0
    for value in audit.values():
        if isinstance(value, dict):
            total += sum(len(item) for item in value.values() if isinstance(item, list))
        elif isinstance(value, list):
            total += len(value)
    return total


def _render_audit_report(audit: dict[str, Any], manifest: dict[str, Any]) -> str:
    lines = [
        "# Export Audit Report",
        "",
        f"- Campaign: {manifest['campaign']['title']} (`{manifest['campaign']['slug']}`)",
        f"- Exported at: {manifest['exported_at']}",
        f"- Binary assets included: {str(manifest['options']['include_binary_assets']).lower()}",
        "",
        "## Issue Counts",
        "",
    ]
    for key, value in audit.items():
        count = len(value) if isinstance(value, list) else sum(len(item) for item in value.values())
        lines.append(f"- {key}: {count}")
    lines.extend(
        [
            "",
            "## Notes",
            "",
            "- Image binaries are intentionally omitted. `assets/image-associations.jsonl` records page association, live asset location, and source PNG path.",
            "- Campaign Player Wiki auth secrets, password hashes, invite tokens, API tokens, and web sessions are intentionally omitted from this campaign package.",
            "- Systems entries are exported with structured body JSON and rendered HTML so references can be rendered without a second lookup source.",
            "",
        ]
    )
    return "\n".join(lines)


def _render_image_associations_markdown(campaign: Campaign, image_associations: list[dict[str, Any]]) -> str:
    lines = [
        "# Image Associations",
        "",
        f"- Campaign: {campaign.title} (`{campaign.slug}`)",
        "- Binary image assets are not included in this export.",
        "- `Campaign Asset Path` uses the logical `assets/` prefix followed by the path under the campaign's configured asset directory.",
        "- `Source PNG` points at the original or canon-linked vault source path when known.",
        "",
        "| Article | Section | Page Ref | Campaign Asset | Campaign Asset Path | Source PNG | Source Match |",
        "|---|---|---|---|---|---|---|",
    ]
    for image in image_associations:
        lines.append(
            "| "
            + " | ".join(
                _markdown_table_cell(value)
                for value in [
                    image["article"],
                    image["section"],
                    f"`{image['route_slug']}`",
                    (
                        f"[`{image['campaign_asset_ref']}`]({image['live_webp_asset_url']})"
                        if image["live_webp_asset_url"]
                        else f"`{image['campaign_asset_ref']}`"
                    ),
                    f"`{image['campaign_asset_path']}`" if image["campaign_asset_path"] else "",
                    f"`{image['source_png_path']}`" if image["source_png_path"] else "",
                    image["source_match"],
                ]
            )
            + " |"
        )
    lines.append("")
    return "\n".join(lines)


def _render_readme(campaign: Campaign) -> str:
    return f"""# {campaign.title} Campaign Export

This private operator package contains operational data for the selected campaign.
Store it in a restricted local directory. It can include unpublished pages, private
Session messages, and Character records.

It contains both source-shaped data and presentation-shaped data:

- `campaign/` has page metadata, Markdown, rendered HTML, navigation, visibility, and presentation rules.
- `systems/` has shared ruleset entries and the selected campaign's custom Systems content, with source policy, overrides, linked records, body JSON, and rendered HTML in that scope.
  `systems/summary.json` counts shared-entry edit events recorded by this campaign.
  Raw edit evidence belongs in the protected backup.
- `characters/` has character definitions, imports, Fly/local state, presented JSON, Markdown sheets when supported, and per-character resolved Systems entries.
  DND `structured/definition.yaml` is historical raw source; `state.json` owns effective equip, attune, and wield choices. `presented.json` and Markdown sheets share one revisioned projection, label unverified numeric and charge values as historical table references, and show source warnings.
- `assets/` has metadata-only image associations and asset locations. Binary images are intentionally not copied.
- `state/sqlite-tables/` has campaign-scoped SQLite rows useful for rebuilding live/session/combat/DM-content state without auth secrets.
- `audit/` records dangling or intentionally unresolved references.
"""


class _PackageFiles:
    def __init__(self, root: Path):
        self.root = root
        self.expected: dict[str, tuple[int, str]] = {}

    def write_bytes(self, path: Path, data: bytes) -> None:
        relative = path.relative_to(self.root)
        if ".." in relative.parts:
            raise CampaignPackageExportError("An artifact path escapes the staging directory.")
        self.expected[relative.as_posix()] = (len(data), hashlib.sha256(data).hexdigest())
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def write_text(self, path: Path, text: str) -> None:
        self.write_bytes(path, text.replace("\n", os.linesep).encode("utf-8"))

    def write_json(self, path: Path, payload: Any) -> None:
        self.write_text(path, json.dumps(_json_ready(payload), indent=2, sort_keys=True) + "\n")

    def write_jsonl(self, path: Path, rows: list[Any]) -> None:
        self.write_text(path, "".join(json.dumps(_json_ready(row), sort_keys=True) + "\n" for row in rows))

    def write_yaml(self, path: Path, payload: Any) -> None:
        self.write_text(
            path,
            yaml.safe_dump(_json_ready(payload), sort_keys=False, allow_unicode=True, default_flow_style=False),
        )

    def verify(self) -> None:
        actual = set()
        for path in self.root.rglob("*"):
            if path.is_symlink() or path.is_junction():
                raise CampaignPackageExportError("The package contains an unsafe link.")
            if path.is_dir():
                continue
            relative = path.relative_to(self.root).as_posix()
            if (not path.is_file() or relative not in self.expected
                    or _hash_package_file(path) != self.expected[relative]):
                raise CampaignPackageExportError("A package artifact failed verification.")
            actual.add(relative)
        if actual != self.expected.keys():
            raise CampaignPackageExportError("The package inventory is incomplete.")


def _current_source(campaign_slug: str, kind: str, ref: str) -> sqlite3.Row:
    row = get_db().execute(
        "SELECT g.* FROM committed_source_current AS c "
        "JOIN committed_source_generations AS g ON "
        "g.campaign_slug=c.campaign_slug AND g.object_kind=c.object_kind "
        "AND g.object_ref=c.object_ref AND g.revision=c.revision "
        "WHERE c.campaign_slug=? AND c.object_kind=? AND c.object_ref=?",
        (campaign_slug, kind, ref),
    ).fetchone()
    if row is None or row["tombstone"] or not isinstance(row["primary_bytes"], bytes):
        raise CampaignPackageExportError("Effective content lacks committed source bytes.")
    if hashlib.sha256(row["primary_bytes"]).hexdigest() != row["primary_sha256"]:
        raise CampaignPackageExportError("Effective primary bytes changed during export.")
    if kind == "character" and (
        not isinstance(row["secondary_bytes"], bytes)
        or hashlib.sha256(row["secondary_bytes"]).hexdigest() != row["secondary_sha256"]
    ):
        raise CampaignPackageExportError("Effective Character import bytes are incomplete.")
    return row


def _self_verify_campaign_package(
    files: _PackageFiles, snapshot_sha256: str, coherence: dict[str, object] | None,
) -> None:
    output_dir = files.root
    if len(files.expected) > 100_000:
        raise CampaignPackageExportError("The package contains too many artifacts.")
    artifacts = [{"path": path, "size": size, "sha256": digest}
                 for path, (size, digest) in sorted(files.expected.items())]
    required = {
        "manifest.json", "summary.json", "README.md", "campaign/campaign.yaml", "campaign/pages.jsonl",
        "campaign/navigation.json", "campaign/presentation.json", "assets/assets-manifest.jsonl",
        "assets/image-associations.jsonl", "systems/summary.json", "characters/characters.jsonl",
        "state/sqlite-table-summary.json", "audit/export-report.md", "audit/unresolved-references.json",
    }
    if coherence is not None:
        required.add("canonical-evidence.json")
    if not required.issubset({item["path"] for item in artifacts}):
        raise CampaignPackageExportError("The package inventory is incomplete.")
    verification = {
        "version": 2 if coherence is not None else 1,
        "snapshot_sha256": snapshot_sha256, "artifacts": artifacts,
    }
    if coherence is not None:
        verification["canonical_sha256"] = coherence["canonical_sha256"]
    files.write_json(output_dir / "verification.json", verification)
    files.verify()
    manifest = json.loads((output_dir / "manifest.json").read_text(encoding="utf-8"))
    if (
        manifest.get("audience") != PACKAGE_AUDIENCE
        or manifest.get("systems_edit_history") != SYSTEMS_EDIT_HISTORY
        or "systems/shared-entry-edit-events.jsonl" in files.expected
    ):
        raise CampaignPackageExportError("The private operator export policy is invalid.")
    if coherence is None:
        if manifest.get("export_format_version") != 1:
            raise CampaignPackageExportError("The reference package format is invalid.")
        return
    if _json_ready(json.loads((output_dir / "canonical-evidence.json").read_text(encoding="utf-8"))) != coherence:
        raise CampaignPackageExportError("The package canonical evidence changed.")
    if manifest.get("snapshot") != {
        "sha256": snapshot_sha256,
        "canonical_sha256": coherence["canonical_sha256"],
    } or manifest.get("export_format_version") != EXPORT_FORMAT_VERSION:
        raise CampaignPackageExportError("The package snapshot identity is invalid.")


def _hash_package_file(path: Path) -> tuple[int, str]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            size += len(block)
            if size > 16 * 1024**3:
                raise CampaignPackageExportError("A package artifact exceeds its size bound.")
            digest.update(block)
    return size, digest.hexdigest()


def _json_ready(value: Any) -> Any:
    if is_dataclass(value):
        return _json_ready(asdict(value))
    if isinstance(value, datetime):
        return isoformat(value)
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {str(key): _json_ready(child) for key, child in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_ready(child) for child in value]
    return value


def _loads_json(value: str) -> Any:
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return value


def _markdown_with_frontmatter(metadata: dict[str, Any], body_markdown: str) -> str:
    frontmatter = yaml.safe_dump(
        metadata,
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=False,
    ).strip()
    return f"---\n{frontmatter}\n---\n\n{body_markdown.strip()}\n"


def _safe_relative_output_path(ref: str, suffix: str) -> Path:
    pure_path = PurePosixPath(str(ref or "").strip().replace("\\", "/").strip("/"))
    parts = [part for part in pure_path.parts if part not in {"", ".", ".."}]
    if not parts:
        parts = ["index"]
    return Path(*parts).with_suffix(suffix)


def _section_slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.strip().lower()).strip("-")


def _parse_markdown_link(value: str) -> tuple[str, str]:
    match = re.match(r"^\[([^\]]*)\]\(([^)]*)\)$", value.strip())
    if not match:
        return (_strip_markdown_code(value), "")
    return match.group(1).strip(), match.group(2).strip()


def _strip_markdown_code(value: str) -> str:
    stripped = value.strip()
    if stripped.startswith("`") and stripped.endswith("`"):
        return stripped[1:-1].strip()
    return stripped


def _markdown_table_cell(value: Any) -> str:
    return str(value or "").replace("\n", " ").replace("|", "\\|")
