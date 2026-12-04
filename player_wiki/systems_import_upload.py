from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from .systems_ingest import SystemsIngestError


def normalize_import_values(
    values: Iterable[object], *, case: Callable[[str], str], deduplicate: bool = False,
) -> list[str]:
    normalized = [case(str(value or "").strip()) for value in values]
    nonempty = [value for value in normalized if value]
    return list(dict.fromkeys(nonempty)) if deduplicate else nonempty


@dataclass(frozen=True)
class Dnd5eUploadSelection:
    source_ids: list[str]
    entry_types: list[str] | None
    archive_filename: str
    import_version: str
    source_path_label: str
    preview_replacement: bool = False
    replacement_confirmation: str | None = None


def run_dnd5e_upload(
    selection: Dnd5eUploadSelection, archive_spool, *, archive_limits,
    extract_archive, build_importer, actor_user_id: int, require_nonempty: bool = False,
):
    """Run the existing importer with the caller's bounded archive and selection."""
    import_version = selection.import_version or Path(selection.archive_filename).stem
    with archive_spool as archive_stream:
        if require_nonempty:
            archive_stream.seek(0, 2)
            if archive_stream.tell() == 0:
                raise SystemsIngestError("Choose a non-empty ZIP archive to import.")
            archive_stream.seek(0)
        with extract_archive(archive_stream, limits=archive_limits) as data_root:
            importer = build_importer(data_root)
            if selection.preview_replacement:
                return importer.preview_replacement(
                    selection.source_ids,
                    entry_types=selection.entry_types,
                    started_by_user_id=actor_user_id,
                    import_version=import_version,
                    source_path_label=selection.source_path_label,
                )
            return importer.import_sources(
                selection.source_ids,
                entry_types=selection.entry_types,
                started_by_user_id=actor_user_id,
                import_version=import_version,
                source_path_label=selection.source_path_label,
                replacement_confirmation=selection.replacement_confirmation,
            )


def write_dnd5e_upload_audit(
    auth_store, selection: Dnd5eUploadSelection, results, *,
    actor_user_id: int, library_slug: str, source_ids: list[str], audit_source: str,
    campaign_slug: str | None = None,
) -> None:
    """Record the transport's summary after all requested source receipts are durable."""
    scope = {"campaign_slug": campaign_slug} if campaign_slug is not None else {}
    auth_store.write_audit_event(
        event_type="systems_dnd5e_source_imported",
        actor_user_id=actor_user_id,
        metadata={
            "library_slug": library_slug,
            "source_ids": source_ids,
            "entry_types": list(dict.fromkeys(selection.entry_types or ["all"])),
            "import_run_ids": [result.import_run_id for result in results],
            "archive_filename": selection.archive_filename,
            "source": audit_source,
        },
        **scope,
    )
