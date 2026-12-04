"""Prepare a stopped CPW installation for its committed player runtime."""
from __future__ import annotations

import hashlib
import sqlite3
from collections import defaultdict
from collections.abc import Callable
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

from yaml import YAMLError

from .backup_archive import (
    DEFAULT_LIMITS, BackupArchiveError, StagedBackupArchive, _scan_campaign_files,
    write_backup_archive, stage_backup_archive,
)
from .campaign_content_service import validated_campaign_asset_media_type
from .campaign_page_refresh import build_page_payload, normalize_page_ref
from .campaign_page_store import CampaignPageStore
from .character_models import CharacterDefinition
from .character_operation_holds import matches_legacy_journals
from .character_service import build_initial_state
from .character_store import CharacterStateStore
from .committed_activation import (
    ActivationRefused, ActivationUncertain, _activate_locked, _canonical_mirror_dir, _connection, _inventory, _paths,
)
from .committed_publication import CommittedSourceConflict, active
from .committed_schema_support import COMMITTED_SCHEMA_MAX
from .committed_source_store import (
    AdmissionResult, _decode_mapping, _definition_portrait_ref, _runtime_corpus_admission, _validate_config_payload,
)
from .legacy_page_exclusion import proved_exclusions
from .managed_wiki_images import is_canonical_managed_wiki_image_ref
from .migrations import MigrationError, inspect_migration_ledger
from .repository import parse_frontmatter
from .repository_store import RepositoryStore
from .runtime_lease import (
    RuntimeStateLeaseError, acquire_exclusive_state_lease, has_active_restore_journal,
)
from .sqlite_safety import SQLiteSnapshotError
from .system_policy import resolve_systems_library_slug, systems_library_matches_ruleset
from .systems_service import SystemsService, SystemsSetupConflict
from .systems_store import SystemsStore


class RuntimePreparationRefused(ActivationRefused):
    """A bounded outcome when an installation needs operator review."""

    def __init__(self, reason_code: str, *, issues=(), progress: dict[str, object] | None = None):
        super().__init__(reason_code)
        self.reason_code = reason_code
        self.issues = tuple(issues)
        self.progress = dict(progress or {})

    def as_receipt(self) -> dict[str, object]:
        return {
            "outcome": "uncertain" if isinstance(self, ActivationUncertain) else "refused",
            "reason_code": self.reason_code, "issues": self.issues, **self.progress,
        }


class RuntimePreparationUncertain(RuntimePreparationRefused, ActivationUncertain):
    """A preparation call whose durable outcome needs readback."""


def _preparation_failure(progress: dict[str, object], error: Exception) -> RuntimePreparationRefused:
    if progress["phase"] == "cleanup":
        return RuntimePreparationUncertain("preparation_cleanup_unconfirmed", progress=progress)
    if progress["phase"] == "activation":
        if isinstance(error, ActivationUncertain):
            return RuntimePreparationUncertain("ActivationUncertain", progress=progress)
        if isinstance(error, ActivationRefused):
            return RuntimePreparationRefused("ActivationRefused", progress={**progress, "activation_outcome": "refused"})
        return RuntimePreparationUncertain("activation_outcome_unconfirmed", progress=progress)
    if progress["admission_outcome"] == "committed":
        return RuntimePreparationRefused("admission_cleanup_failed", progress=progress)
    return RuntimePreparationUncertain("admission_commit_unconfirmed", progress=progress)


def prepare_runtime(
    *, db_path: Path, campaigns_dir: Path, backup_root: Path, confirmed_target: str,
) -> dict[str, object]:
    """Admit one exact corpus, then reuse verified one-way activation."""
    db, campaigns = _paths(db_path, campaigns_dir, backup_root)
    if confirmed_target != str(db):
        raise RuntimePreparationRefused("target_confirmation_mismatch")
    backup_root = Path(backup_root).resolve()
    progress: dict[str, object] = {}

    def record_activation_backup(path: Path) -> None:
        progress["activation_backup"] = str(path)

    try:
        with acquire_exclusive_state_lease(db):
            if has_active_restore_journal(db):
                raise RuntimePreparationRefused("restore_recovery_required")
            with closing(_connection(db, readonly=False)) as connection:
                connection.execute("PRAGMA synchronous=FULL")
                if int(connection.execute("PRAGMA synchronous").fetchone()[0]) < 2:
                    raise RuntimePreparationRefused("durable_preparation_unavailable")
                connection.execute("BEGIN IMMEDIATE")
                with connection:
                    ledger = inspect_migration_ledger(connection)
                    if not ledger.is_current or not 18 <= ledger.applied_version <= COMMITTED_SCHEMA_MAX:
                        raise RuntimePreparationRefused("current_schema_required")
                    if not matches_legacy_journals(connection):
                        raise RuntimePreparationRefused("character_operation_hold_mismatch")
                    if active(connection):
                        return {"outcome": "already_ready", "schema_version": ledger.applied_version}
                    # The archive's independent WAL-aware reader can observe
                    # the reserved state while competing SQLite writers wait.
                    now = datetime.now(UTC)
                    backup = write_backup_archive(
                        db_path=db, campaigns_dir=campaigns, backup_root=backup_root,
                        archive_basename=f"pre-runtime-preparation-{now:%Y%m%dT%H%M%S%fZ}",
                        created_at=now.strftime("%Y-%m-%dT%H:%M:%SZ"), verified_committed=True,
                    )
                    with stage_backup_archive(backup.archive_path) as staged:
                        readiness = _admit_snapshot(connection, campaigns, staged)
                    admission_details = {
                        "schema_version": ledger.applied_version,
                        "campaign_count": readiness["campaign_count"],
                        "object_count": readiness["object_count"],
                    }
                    # Reaching the end of the writer block attempts the commit.
                    progress.update(phase="admission", admission_outcome="uncertain",
                                    activation_outcome="not_started", preparation_backup=str(backup.archive_path))
                progress.update(admission_outcome="committed", **admission_details)
            progress.update(phase="activation", activation_outcome="uncertain")
            activation = _activate_locked(
                db, campaigns, backup_root, readiness["readiness_sha256"],
                on_verified_backup=record_activation_backup,
            )
            progress.update(phase="cleanup", activation_outcome="confirmed")
            return {
                "outcome": "ready", **admission_details,
                "preparation_backup": str(backup.archive_path), "activation_backup": activation["backup_path"],
            }
    except RuntimePreparationRefused:
        raise
    except Exception as exc:
        if progress:
            raise _preparation_failure(progress, exc) from None
        if isinstance(exc, RuntimeStateLeaseError):
            raise RuntimePreparationRefused("application_must_be_stopped") from None
        if isinstance(exc, (BackupArchiveError, CommittedSourceConflict, MigrationError,
                            SQLiteSnapshotError, sqlite3.Error, OSError)):
            raise RuntimePreparationRefused("verified_preparation_unavailable") from None
        raise


def _admit_snapshot(connection: sqlite3.Connection, campaigns: Path, staged: StagedBackupArchive) -> dict:
    if staged.evidence.verification_level != "verified_v3":
        raise RuntimePreparationRefused("verified_backup_required")
    with _runtime_corpus_admission(connection) as admit:
        _admit_corpus(connection, staged, admit)
    readiness = _inventory(connection, campaigns)
    if not readiness["ready"]:
        raise RuntimePreparationRefused("activation_readiness_blocked", issues=readiness["issues"])
    saved = tuple((item.relative_path, item.byte_count, item.sha256) for item in staged.campaign_files)
    observed = tuple((path, size, digest)
                     for path, _, size, digest, _ in _scan_campaign_files(campaigns, DEFAULT_LIMITS))
    if observed != saved:
        raise RuntimePreparationRefused("campaign_files_changed")
    return readiness


def _admit_corpus(
    connection: sqlite3.Connection, staged: StagedBackupArchive, admit: Callable[..., AdmissionResult],
) -> None:
    root = staged.campaigns_dir
    files = {item.relative_path: item for item in staged.campaign_files}
    excluded = proved_exclusions(
        connection, {name: (item.byte_count, item.sha256) for name, item in files.items()},
        source_files={name: root / name for name in files},
    )
    page_store = CampaignPageStore()
    systems = SystemsService(
        SystemsStore(), RepositoryStore(root, page_store=page_store, reload_enabled=False, scan_interval_seconds=0),
    )
    existing_libraries = {
        row["library_slug"]: row["system_code"]
        for row in connection.execute("SELECT library_slug, system_code FROM systems_libraries")
    }
    checked_libraries = set()
    configurations = []
    paths_by_campaign = defaultdict(list)
    for name in files:
        slug, _, leaf = name.partition("/")
        # Case-fold only for grouping and comparisons. Admission still checks
        # the exact spelling, including a differently cased campaign directory.
        paths_by_campaign[slug.casefold()].append((name, name.casefold()))
        if leaf.casefold() == "campaign.yaml":
            configurations.append((slug, leaf, name))

    for slug, leaf, config_path in configurations:
        if leaf != "campaign.yaml":
            _refuse(slug, "config", config_path, "noncanonical_source_path")
        primary = (root / config_path).read_bytes()
        config = _decode_mapping(primary)
        reason, settings = _validate_config_payload(config, slug)
        if reason is not None:
            _refuse(slug, "config", "", reason)
        campaign_path = root / slug
        content_dir = _canonical_mirror_dir(campaign_path, config.get("player_content_dir", "content"))
        character_dir = _canonical_mirror_dir(campaign_path, settings.character_dir)
        asset_dir = _canonical_mirror_dir(campaign_path, config.get("asset_dir", "assets"))
        if content_dir is None or character_dir is None or asset_dir is None:
            _refuse(slug, "config", "", "noncanonical_source_path")
        _admit(admit, slug, "config", "", primary)
        configured_library = config.get("systems_library", "").strip()
        library = resolve_systems_library_slug(settings.system_code, configured_library)
        if not library:
            _refuse(slug, "config", "", "systems_library_ruleset_mismatch")
        if configured_library and library not in existing_libraries:
            _refuse(slug, "config", "", "systems_library_unavailable")
        binding = (settings.system_code, library)
        if binding not in checked_libraries:
            if library in existing_libraries and not systems_library_matches_ruleset(
                settings.system_code, existing_libraries[library],
            ):
                _refuse(slug, "config", "", "systems_library_ruleset_mismatch")
            try:
                seeded = systems.ensure_builtin_library_seeded(library, connection=connection)
            except (SystemsSetupConflict, sqlite3.IntegrityError):
                _refuse(slug, "config", "", "systems_catalog_requires_repair")
            if seeded is None:
                _refuse(slug, "config", "", "systems_library_unavailable")
            if seeded.status != "active":
                _refuse(slug, "config", "", "systems_library_unavailable")
            checked_libraries.add(binding)
        page_prefix = f"{slug}/{content_dir}/"
        character_prefix = f"{slug}/{character_dir}/"
        folded_page_prefix = page_prefix.casefold()
        folded_character_prefix = character_prefix.casefold()
        for name, folded in paths_by_campaign[slug.casefold()]:
            if folded.startswith(folded_page_prefix) and folded.endswith(".md"):
                if not name.startswith(page_prefix) or not name.endswith(".md"):
                    _refuse(slug, "page", name, "noncanonical_source_path")
                ref = name[len(page_prefix):-3]
                if (slug, "page", ref) not in excluded:
                    _admit_page(connection, admit, page_store, root, slug, ref, root / name, asset_dir)
            elif folded.startswith(folded_character_prefix):
                parent, _, leaf = name.rpartition("/")
                if leaf.casefold() not in {"definition.yaml", "import.yaml"}:
                    continue
                if not name.startswith(character_prefix) or leaf != leaf.casefold():
                    _refuse(slug, "character", name, "noncanonical_source_path")
                ref = parent[len(character_prefix):]
                if ref and "/" not in ref and leaf == "definition.yaml":
                    _admit_character(connection, admit, root, slug, ref, root / name, asset_dir)


def _refuse(slug: str, kind: str, ref: str, reason: str) -> None:
    raise RuntimePreparationRefused("source_admission_blocked", issues=({
        "campaign_slug": slug, "kind": kind, "ref": ref, "reason_code": reason,
    },))


def _admit(admit: Callable[..., AdmissionResult], slug: str, kind: str, ref: str, primary: bytes, **kwargs) -> int:
    try:
        result = admit(
            campaign_slug=slug, object_kind=kind, object_ref=ref, primary_bytes=primary, **kwargs,
        )
    except ValueError:
        _refuse(slug, kind, ref, "invalid_source_admission")
    if result.status != "admitted" or result.revision is None:
        _refuse(slug, kind, ref, result.reason_code)
    return result.revision


def _admit_page(connection: sqlite3.Connection, admit: Callable[..., AdmissionResult],
                page_store: CampaignPageStore, root: Path, slug: str, ref: str, source: Path, asset_dir: str) -> None:
    primary = source.read_bytes()
    try:
        if normalize_page_ref(ref) != ref:
            raise ValueError
        metadata, body = parse_frontmatter(primary.decode("utf-8"))
        if not isinstance(metadata, dict) or not metadata or ("published" in metadata and type(metadata["published"]) is not bool):
            raise ValueError
        payload = build_page_payload(slug, ref, metadata=metadata, body_markdown=body, updated_at="")
    except (UnicodeError, ValueError, TypeError, OverflowError, RecursionError, YAMLError):
        _refuse(slug, "page", ref, "invalid_page_source")
    present = connection.execute(
        "SELECT 1 FROM campaign_pages WHERE campaign_slug=? AND page_ref=?", (slug, ref),
    ).fetchone()
    if present is None:
        if connection.execute(
            "SELECT 1 FROM player_wiki_deletion_operations WHERE campaign_slug=? AND page_ref=? LIMIT 1", (slug, ref),
        ).fetchone():
            _refuse(slug, "page", ref, "page_has_deletion_history")
        page_store._persist_page_payload(slug, payload, connection=connection)
    revision = _admit(admit, slug, "page", ref, primary)
    image = payload["image_path"]
    if image.startswith("wiki-managed"):
        if not is_canonical_managed_wiki_image_ref(image):
            _refuse(slug, "page", ref, "invalid_current_image")
        path = root / slug / asset_dir / image
        if not path.is_file():
            _refuse(slug, "page", ref, "missing_current_image")
        data = path.read_bytes()
        if validated_campaign_asset_media_type(PurePosixPath(image), data_blob=data) is None:
            _refuse(slug, "page", ref, "invalid_current_image")
        connection.execute(
            "INSERT INTO committed_page_images(campaign_slug,page_ref,revision,asset_ref,sha256,image_bytes) "
            "VALUES (?,?,?,?,?,?) ON CONFLICT DO NOTHING",
            (slug, ref, revision, image, hashlib.sha256(data).hexdigest(), data),
        )


def _admit_character(connection: sqlite3.Connection, admit: Callable[..., AdmissionResult],
                     root: Path, slug: str, ref: str, source: Path, asset_dir: str) -> None:
    primary = source.read_bytes()
    sidecar = source.with_name("import.yaml")
    secondary = sidecar.read_bytes() if sidecar.is_file() else None
    reason, portrait = _definition_portrait_ref(primary, ref)
    if reason is not None:
        _refuse(slug, "character", ref, reason)
    if portrait:
        candidate = root / slug / asset_dir / portrait
        image = candidate.read_bytes() if candidate.is_file() else None
    else:
        image = None
    _admit(admit, slug, "character", ref, primary, secondary_bytes=secondary,
           portrait_asset_ref=portrait, portrait_bytes=image)
    present = connection.execute(
        "SELECT 1 FROM character_state WHERE campaign_slug=? AND character_slug=?", (slug, ref),
    ).fetchone()
    if present:
        return
    if (
        connection.execute("SELECT 1 FROM campaign_combatants WHERE campaign_slug=? AND character_slug=? LIMIT 1",
                           (slug, ref)).fetchone()
        or connection.execute("SELECT 1 FROM character_operation_holds WHERE campaign_slug=? AND character_slug=? AND kind='deletion' LIMIT 1",
                              (slug, ref)).fetchone()
    ):
        _refuse(slug, "character", ref, "missing_existing_character_state")
    definition = CharacterDefinition.from_dict(_decode_mapping(primary))
    prepared = CharacterStateStore.prepare_initial_state(definition, build_initial_state(definition))
    CharacterStateStore.insert_initial_state_in_transaction(
        connection, definition, prepared, updated_at=datetime.now(UTC).isoformat(),
    )

