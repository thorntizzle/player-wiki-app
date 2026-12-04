from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import stat
import unicodedata
import uuid
from contextlib import ExitStack, closing
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Callable

from .backup_archive import (
    DEFAULT_LIMITS,
    BackupArchiveEvidence,
    BackupArchiveError,
    BackupArchiveLimits,
    VERIFIED_FORMAT_VERSION,
    CampaignFileEvidence,
    MigrationEvidence,
    StagedBackupArchive,
    canonical_json_bytes,
    write_backup_archive,
    stage_backup_archive,
)
from .committed_publication import CommittedSourceConflict, active
from .migrations import MigrationError, inspect_migration_ledger
from .runtime_lease import (
    RuntimeStateBusyError,
    acquire_exclusive_state_lease,
    acquire_state_lease,
    active_restore_journal_path,
)
from .sqlite_safety import snapshot_sqlite_database
from .snapshot_coherence import SnapshotCoherenceError, inspect_snapshot_coherence


JOURNAL_VERSION = 1
PHASES = (
    "prepared",
    "db_swap_intent",
    "db_published",
    "campaign_swap_intent",
    "campaigns_published",
    "verifying",
    "verified",
    "cleanup_intent",
    "committed",
    "rollback_intent",
    "rolled_back",
    "recovery_required",
)
RECOVERY_ORIGIN_PHASES = frozenset(PHASES) - {"recovery_required"}


class RestoreTransactionError(RuntimeError):
    """Raised when local restore cannot complete safely."""


class RestoreTamperError(RestoreTransactionError):
    """Raised when durable recovery artifacts no longer match evidence."""


class RestoreRecoveryRequiredError(RestoreTransactionError):
    """Raised when explicit resume or rollback is required."""


@dataclass(frozen=True, slots=True)
class RestoreHooks:
    on_event: Callable[[str], None] | None = None


@dataclass(frozen=True, slots=True)
class DatabaseRestoreEvidence:
    byte_count: int
    sha256: str
    integrity_check: tuple[str, ...]
    foreign_key_violations: tuple[tuple[object, ...], ...]
    migration: MigrationEvidence
    committed_authority_active: bool

    @property
    def runtime_status(self) -> str:
        if not self.migration.is_current:
            return "migration_required" if self.committed_authority_active else "migration_and_preparation_required"
        return "ready" if self.committed_authority_active else "preparation_required"


@dataclass(frozen=True, slots=True)
class CampaignRestoreEvidence:
    file_count: int
    total_bytes: int
    files: tuple[CampaignFileEvidence, ...]
    hashes_verified: bool


@dataclass(frozen=True, slots=True)
class RestoreResult:
    archive_path: Path
    restored_campaign_files: int
    database_path: Path
    evidence: BackupArchiveEvidence
    transaction_id: str
    action: str
    outcome: str
    recovery_state: str
    prebackup_evidence: BackupArchiveEvidence | None
    database_verification: DatabaseRestoreEvidence
    campaign_verification: CampaignRestoreEvidence
    migration_required: bool


@dataclass(frozen=True, slots=True)
class RecoveryResult:
    transaction_id: str | None
    action: str
    outcome: str
    recovery_state: str
    runtime_status: str | None = None


@dataclass(frozen=True, slots=True)
class RecoveryStatus:
    transaction_id: str | None
    phase: str | None
    recovery_origin: str | None
    recommended_action: str
    recovery_state: str


@dataclass(frozen=True, slots=True)
class _RollbackPlan:
    observed_paths: tuple[Path, ...]
    present: frozenset[Path]
    removals: tuple[Path, ...]
    replacements: tuple[tuple[Path, Path], ...]
    allow_partial_removal: bool


def inspect_restore_recovery(*, db_path: Path) -> RecoveryStatus:
    """Inspect durable restore state without invoking the startup lease guard."""

    database = _safe_target_path(db_path)
    journal = active_restore_journal_path(database)
    with acquire_state_lease(database, mode="shared"):
        if not _artifact_present(journal):
            return RecoveryStatus(None, None, None, "none", "clean")

        state = _read_journal(journal)
        _validate_recovery_state(state, database)
        phase = str(state["phase"])
        origin_value = state.get("recovery_from_phase")
        recovery_origin = str(origin_value) if origin_value is not None else None
        effective_phase = _effective_phase(state)
        if effective_phase in ("cleanup_intent", "committed"):
            _validate_source_evidence(state)
            _validate_cleanup_artifacts(state, committed=effective_phase == "committed")
            _verify_published(state)
        elif effective_phase == "rolled_back":
            _validate_source_evidence(state)
            _validate_cleaned_rollback(state)
        elif effective_phase == "rollback_intent":
            _validate_source_evidence(state)
            _prepare_rollback(state, allow_partial_removal=True)
        else:
            _validate_artifact_evidence(state)
            _validate_resumable_targets(state)

        if effective_phase in ("rollback_intent", "rolled_back"):
            recommendation = "rollback"
        elif effective_phase in ("cleanup_intent", "committed"):
            recommendation = "resume"
        else:
            try:
                _prepare_rollback(state)
            except RestoreTransactionError:
                recommendation = "resume"
            else:
                recommendation = "resume_or_rollback"

        return RecoveryStatus(
            transaction_id=str(state["transaction_id"]),
            phase=phase,
            recovery_origin=recovery_origin,
            recommended_action=recommendation,
            recovery_state="required",
        )


def _validate_cleanup_artifacts(
    state: dict[str, object], *, committed: bool,
) -> tuple[Path, ...]:
    _validate_transaction_sidecars(state)
    # Both staged paths were consumed by publication before cleanup began.
    for group in (("staging", "rollback") if committed else ("staging",)):
        for value in _mapping(state, group).values():
            if isinstance(value, str) and _artifact_present(Path(value)):
                raise RestoreTamperError("A published restore retained an unexpected transaction artifact.")
    if committed:
        return ()
    return _validate_retained_rollback_evidence(state, allow_partial_cleanup=True)


def _validate_resumable_targets(state: dict[str, object]) -> None:
    targets = _mapping(state, "targets")
    staging = _mapping(state, "staging")
    expected = _mapping(state, "expected")
    phase = PHASES.index(_effective_phase(state))
    if _artifact_present(Path(_string(staging, "database"))):
        if phase >= PHASES.index("db_published"):
            raise RestoreTamperError("The published database retained its staging file.")
    else:
        actual = _safe_file_record(Path(_string(targets, "database")))
        expected_database = _mapping(expected, "database")
        if (
            actual["byte_count"] != expected_database.get("byte_count")
            or actual["sha256"] != expected_database.get("sha256")
        ):
            raise RestoreTamperError(
                "The published database no longer matches evidence."
            )
    if _artifact_present(Path(_string(staging, "campaigns"))):
        if phase >= PHASES.index("campaigns_published"):
            raise RestoreTamperError("The published campaign tree retained its staging path.")
    else:
        expected_campaigns = _campaign_evidence_from_records(
            _list(expected, "campaigns")
        )
        _verify_campaign_tree(
            Path(_string(targets, "campaigns")),
            expected_campaigns.files,
        )


def _validate_cleaned_rollback(state: dict[str, object]) -> None:
    _validate_transaction_sidecars(state)
    for group in ("staging", "rollback"):
        for value in _mapping(state, group).values():
            if isinstance(value, str) and _artifact_present(Path(value)):
                raise RestoreTamperError(
                    "A completed rollback retained a transaction artifact."
                )
    targets = _mapping(state, "targets")
    database = Path(_string(targets, "database"))
    campaigns = Path(_string(targets, "campaigns"))
    _verify_original_database(state, database, database if _artifact_present(database) else None)
    _verify_original_campaigns(state, campaigns if _artifact_present(campaigns) else None)


def restore_backup_archive_atomic(
    *,
    archive_path: Path,
    db_path: Path,
    campaigns_dir: Path,
    backup_root: Path | None = None,
    limits: BackupArchiveLimits = DEFAULT_LIMITS,
    hooks: RestoreHooks | None = None,
) -> RestoreResult:
    with ExitStack() as staging:
        try:
            archive = _canonical_regular_file(archive_path, require_single_link=True)
            staged = staging.enter_context(stage_backup_archive(archive, limits=limits, copy_source=True))
            if staged.evidence.format_version != VERIFIED_FORMAT_VERSION:
                raise RestoreTransactionError(
                    "Pre-rework archives are inspectable only. Open one in a separate "
                    "compatible old-app copy, then use reviewed import into the upgraded app."
                )
            if staged.source_identity is None:
                raise RestoreTransactionError("The staged archive lacks source identity.")
            size, digest = staged.source_identity
            initial_archive = {"path": str(archive), "byte_count": size, "sha256": digest}
        except FileNotFoundError:
            raise FileNotFoundError("Backup archive not found.") from None
        except (BackupArchiveError, RestoreTransactionError):
            raise
        except (OSError, RuntimeError):
            raise RestoreTransactionError("The restore archive is unavailable.") from None
        return _restore_staged_backup_archive(
            archive, staged, initial_archive, db_path=db_path, campaigns_dir=campaigns_dir,
            source_size=size, release_source=staging.close,
            backup_root=backup_root, limits=limits, hooks=hooks or RestoreHooks(),
        )


def _restore_staged_backup_archive(
    archive: Path,
    staged: StagedBackupArchive,
    initial_archive: dict[str, object],
    *,
    source_size: int,
    release_source: Callable[[], None],
    db_path: Path,
    campaigns_dir: Path,
    backup_root: Path | None,
    limits: BackupArchiveLimits,
    hooks: RestoreHooks,
) -> RestoreResult:
    database = _safe_target_path(db_path)
    campaigns = _safe_target_path(campaigns_dir)
    for parent in {database.parent, campaigns.parent}:
        if not parent.exists():
            _validate_path_chain(parent.parent, require_existing=True)
            try:
                parent.mkdir()
            except OSError:
                raise RestoreTransactionError(
                    "The restore target parent is unavailable."
                ) from None
    journal = active_restore_journal_path(database)
    state: dict[str, object] | None = None
    prepared_paths: list[Path] = []

    try:
        with acquire_exclusive_state_lease(database):
            if _artifact_present(journal):
                raise RestoreRecoveryRequiredError(
                    "An unfinished restore requires explicit resume or rollback."
                )
            if _file_record(archive, expected_size=source_size) != initial_archive:
                raise RestoreTamperError("The restore archive changed during validation.")
            _validate_restore_boundaries(
                archive=archive,
                database=database,
                campaigns=campaigns,
                backup_root=backup_root,
                journal=journal,
            )

            transaction_id = uuid.uuid4().hex
            artifact_paths = _restore_artifact_paths(database, campaigns, transaction_id)
            stage_db = artifact_paths["stage_database"]
            stage_campaigns = artifact_paths["stage_campaigns"]
            old_db = artifact_paths["old_database"]
            old_campaigns = artifact_paths["old_campaigns"]
            for candidate in (stage_db, stage_campaigns, old_db, old_campaigns):
                if _artifact_present(candidate):
                    raise RestoreTransactionError("A restore staging name is unavailable.")
                prepared_paths.append(candidate)

            _event(hooks, "before_stage_database")
            shutil.copy2(staged.database_path, stage_db)
            _sync_file(stage_db)
            _event(hooks, "after_stage_database")
            _copy_campaign_tree(staged.campaigns_dir, stage_campaigns)
            _sync_tree(stage_campaigns)
            _sync_directory(stage_campaigns.parent)
            _event(hooks, "after_stage_campaigns")
            staged_database = _database_evidence(stage_db)
            if (
                staged_database.byte_count != staged.evidence.database_byte_count
                or staged_database.sha256 != staged.evidence.database_sha256
                or staged_database.migration != staged.evidence.migration
            ):
                raise RestoreTamperError("The staged database evidence does not match.")
            staged_campaigns_evidence = _verify_campaign_tree(
                stage_campaigns,
                staged.campaign_files,
            )
            _verify_committed_bundle(stage_db, staged.campaign_files)
            release_source()

            target_campaign_files = _scan_regular_tree(campaigns) if _artifact_present(campaigns) else ()
            target_nonempty = _artifact_present(database) or bool(target_campaign_files)
            if not _artifact_present(database) and target_campaign_files:
                raise RestoreTransactionError("The active restore targets are inconsistent.")
            if _artifact_present(database):
                try:
                    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as target_db:
                        target_version = inspect_migration_ledger(target_db).applied_version
                        target_active = active(target_db)
                    if target_version >= 18 and staged.evidence.migration.applied_version < 18:
                        raise RestoreTransactionError(
                            "An older archive cannot restore over upgraded authority."
                        )
                    if target_active:
                        with closing(sqlite3.connect(stage_db.as_uri() + "?mode=ro", uri=True)) as staged_db:
                            if not active(staged_db):
                                raise RestoreTransactionError(
                                    "Restore cannot deactivate committed authority."
                                )
                except CommittedSourceConflict as exc:
                    raise RestoreTransactionError("Restore target activation proof is unavailable.") from exc

            prebackup: BackupArchiveEvidence | None = None
            if target_nonempty:
                destination = (
                    Path(backup_root).expanduser().resolve(strict=False)
                    if backup_root is not None
                    else archive.parent
                )
                _event(hooks, "before_prebackup")
                prebackup = _create_prebackup(
                    database=database,
                    campaigns=campaigns,
                    backup_root=destination,
                    transaction_id=transaction_id,
                    limits=limits,
                )
                precheck = (
                    database.parent
                    / f".{database.name}.restore-{transaction_id}.precheck"
                )
                prepared_paths.append(precheck)
                with stage_backup_archive(
                    prebackup.archive_path, limits=limits
                ) as staged_prebackup:
                    _event(hooks, "after_prebackup")
                    backup_digest = _database_logical_sha256(staged_prebackup.database_path)
                    if (
                        backup_digest != _database_logical_sha256(stage_db)
                        or staged_prebackup.campaign_files != staged.campaign_files
                    ):
                        raise RestoreTransactionError(
                            "The target differs from the archive. Resolve later committed "
                            "edits and file-only drafts through reviewed admission/import."
                        )
                    _quiesce_database(database)
                    _verify_prebackup_matches_targets(
                        database=database,
                        campaigns=campaigns,
                        backup_digest=backup_digest,
                        staged_campaign_files=staged_prebackup.campaign_files,
                        snapshot_path=precheck,
                    )
                _remove_path(precheck)
                target_campaign_files = (
                    _scan_regular_tree(campaigns) if _artifact_present(campaigns) else ()
                )
            else:
                _quiesce_database(database)
            original_db_bundle = _db_bundle_records(database)
            original_campaigns = (
                _campaign_records(target_campaign_files) if _artifact_present(campaigns) else []
            )
            state = {
                "journal_version": JOURNAL_VERSION,
                "transaction_id": transaction_id,
                "phase": "prepared",
                "archive": initial_archive,
                "prebackup": _evidence_record(prebackup) if prebackup else None,
                "targets": {
                    "database": str(database),
                    "campaigns": str(campaigns),
                    "database_existed": _artifact_present(database),
                    "campaigns_existed": _artifact_present(campaigns),
                },
                "staging": {
                    "database": str(stage_db),
                    "campaigns": str(stage_campaigns),
                },
                "rollback": {
                    "database": str(old_db),
                    "campaigns": str(old_campaigns),
                },
                "expected": {
                    "database": _database_record(staged_database),
                    "campaigns": _campaign_records(staged.campaign_files),
                },
                "original": {
                    "database_bundle": original_db_bundle,
                    "campaigns": original_campaigns,
                },
            }
            _write_journal(journal, state, hooks)

            try:
                result = _resume_locked(state, journal, hooks)
            except BaseException:
                if state.get("phase") in ("cleanup_intent", "committed"):
                    _mark_recovery_required(state, journal)
                    raise RestoreRecoveryRequiredError(
                        "Restore cleanup failed and explicit recovery is required."
                    ) from None
                try:
                    plan = _prepare_rollback(state)
                    _rollback_locked(state, journal, hooks, plan)
                except BaseException:
                    _mark_recovery_required(state, journal)
                    raise RestoreRecoveryRequiredError(
                        "Restore failed and explicit recovery is required."
                    ) from None
                raise
            return RestoreResult(
                archive_path=archive,
                restored_campaign_files=staged_campaigns_evidence.file_count,
                database_path=database,
                evidence=staged.evidence,
                transaction_id=transaction_id,
                action="restore",
                outcome="committed",
                recovery_state="clean",
                prebackup_evidence=prebackup,
                database_verification=result[0],
                campaign_verification=result[1],
                migration_required=not staged.evidence.migration.is_current,
            )
    except (BackupArchiveError, FileNotFoundError, RuntimeStateBusyError, RestoreTransactionError):
        raise
    except BaseException:
        raise RestoreTransactionError("The restore transaction failed safely.") from None
    finally:
        if state is None or not _artifact_present(journal):
            _cleanup_prepared_paths(prepared_paths)


def resume_restore(
    *,
    db_path: Path,
    hooks: RestoreHooks | None = None,
) -> RecoveryResult:
    hooks = hooks or RestoreHooks()
    database = _safe_target_path(db_path)
    journal = active_restore_journal_path(database)
    with acquire_exclusive_state_lease(database):
        if not _artifact_present(journal):
            return RecoveryResult(None, "resume", "no_active_transaction", "clean")
        state = _read_journal(journal)
        _validate_recovery_state(state, database)
        transaction_id = str(state["transaction_id"])
        try:
            verified_database, _ = _resume_locked(state, journal, hooks)
        except RestoreTransactionError:
            raise
        except BaseException:
            _mark_recovery_required(state, journal)
            raise RestoreRecoveryRequiredError(
                "Resume failed and explicit recovery is still required."
            ) from None
        return RecoveryResult(transaction_id, "resume", "committed", "clean", verified_database.runtime_status)


def rollback_restore(
    *,
    db_path: Path,
    hooks: RestoreHooks | None = None,
) -> RecoveryResult:
    hooks = hooks or RestoreHooks()
    database = _safe_target_path(db_path)
    journal = active_restore_journal_path(database)
    with acquire_exclusive_state_lease(database):
        if not _artifact_present(journal):
            return RecoveryResult(None, "rollback", "no_active_transaction", "clean")
        state = _read_journal(journal)
        _validate_recovery_state(state, database)
        phase = _effective_phase(state)
        if phase == "committed":
            raise RestoreTransactionError("A committed restore cannot be rolled back.")
        transaction_id = str(state["transaction_id"])
        if phase == "rolled_back":
            try:
                _finish_rolled_back(state, journal)
            except RestoreTransactionError:
                raise
            except BaseException:
                _mark_recovery_required(state, journal)
                raise RestoreRecoveryRequiredError(
                    "Rollback finalization failed and explicit recovery is still required."
                ) from None
            return RecoveryResult(transaction_id, "rollback", "rolled_back", "clean")
        plan = _prepare_rollback(state, allow_partial_removal=phase == "rollback_intent")
        try:
            _rollback_locked(state, journal, hooks, plan)
        except BaseException:
            _mark_recovery_required(state, journal)
            raise RestoreRecoveryRequiredError(
                "Rollback failed and explicit recovery is still required."
            ) from None
        return RecoveryResult(transaction_id, "rollback", "rolled_back", "clean")


def _resume_locked(
    state: dict[str, object],
    journal: Path,
    hooks: RestoreHooks,
) -> tuple[DatabaseRestoreEvidence, CampaignRestoreEvidence]:
    phase = _effective_phase(state)
    if phase in ("rollback_intent", "rolled_back"):
        raise RestoreTransactionError("Rollback has started; continue rollback instead.")
    if phase in ("cleanup_intent", "committed"):
        _validate_source_evidence(state)
        evidence = _verify_published(state)
    else:
        _validate_artifact_evidence(state)
        _validate_resumable_targets(state)
        if phase in ("prepared", "db_swap_intent"):
            if phase == "prepared":
                _set_phase(state, journal, "db_swap_intent", hooks)
            _publish_database(state, hooks)
            _set_phase(state, journal, "db_published", hooks)
            phase = "db_published"
        if phase in ("db_published", "campaign_swap_intent"):
            if phase == "db_published":
                _set_phase(state, journal, "campaign_swap_intent", hooks)
            _publish_campaigns(state, hooks)
            _set_phase(state, journal, "campaigns_published", hooks)
            phase = "campaigns_published"
        if phase == "campaigns_published":
            _set_phase(state, journal, "verifying", hooks)
        _event(hooks, "before_verify")
        evidence = _verify_published(state)
        _event(hooks, "after_verify")
        if phase != "verified":
            _set_phase(state, journal, "verified", hooks)
        _set_phase(state, journal, "cleanup_intent", hooks)

    needs_cleanup = phase != "committed"
    if needs_cleanup:
        _event(hooks, "before_cleanup")
        _cleanup_transaction_artifacts(state)
        _event(hooks, "after_cleanup")
    _validate_cleanup_artifacts(state, committed=True)
    if needs_cleanup:
        _set_phase(state, journal, "committed", hooks)
        _validate_cleanup_artifacts(state, committed=True)
    _remove_journal(journal, state)
    return evidence


def _rollback_locked(
    state: dict[str, object],
    journal: Path,
    hooks: RestoreHooks,
    plan: _RollbackPlan,
) -> None:
    if _effective_phase(state) != "rollback_intent":
        _set_phase(state, journal, "rollback_intent", hooks)
    # The intent is durable. Recheck the same plan before moving or removing anything.
    if _prepare_rollback(state, allow_partial_removal=plan.allow_partial_removal) != plan:
        raise RestoreTamperError("The rollback artifact layout changed before execution.")

    replacements = dict(plan.replacements)
    active_paths = plan.observed_paths[:2]
    for target in active_paths:
        if target in plan.removals:
            _remove_path(target)
        if target in replacements:
            os.replace(replacements[target], target)
    for path in plan.removals:
        if path not in active_paths:
            _remove_path(path)
    _sync_affected_parents({path.parent for path in plan.observed_paths})
    _validate_cleaned_rollback(state)
    _set_phase(state, journal, "rolled_back", hooks)
    _validate_cleaned_rollback(state)
    _remove_journal(journal, state)


def _finish_rolled_back(
    state: dict[str, object],
    journal: Path,
) -> None:
    _validate_source_evidence(state)
    _validate_cleaned_rollback(state)
    _remove_journal(journal, state)


def _publish_database(state: dict[str, object], hooks: RestoreHooks) -> None:
    targets = _mapping(state, "targets")
    staging = _mapping(state, "staging")
    rollback = _mapping(state, "rollback")
    database = Path(_string(targets, "database"))
    stage = Path(_string(staging, "database"))
    old = Path(_string(rollback, "database"))
    expected = _mapping(_mapping(state, "expected"), "database")

    if _artifact_present(stage):
        _validate_original_database_location(state, database, old)
        if _artifact_present(database):
            if _artifact_present(old):
                raise RestoreTamperError("The database rollback bundle is ambiguous.")
            _event(hooks, f"before_rename_old_{database.name}")
            _validate_transaction_sidecars(state)
            os.replace(database, old)
            _event(hooks, f"after_rename_old_{database.name}")
        _event(hooks, "before_publish_database")
        _validate_transaction_sidecars(state)
        os.replace(stage, database)
        _event(hooks, "after_publish_database")
    else:
        try:
            record = _file_record(database)
        except (FileNotFoundError, OSError, RestoreTransactionError):
            raise RestoreTamperError(
                "The published database does not match evidence."
            ) from None
        if record != {
            "path": str(database),
            "byte_count": int(expected["byte_count"]),
            "sha256": str(expected["sha256"]),
        }:
            raise RestoreTamperError("The published database does not match evidence.")
    _sync_directory(database.parent)


def _publish_campaigns(state: dict[str, object], hooks: RestoreHooks) -> None:
    targets = _mapping(state, "targets")
    staging = _mapping(state, "staging")
    rollback = _mapping(state, "rollback")
    campaigns = Path(_string(targets, "campaigns"))
    stage = Path(_string(staging, "campaigns"))
    old = Path(_string(rollback, "campaigns"))
    if _artifact_present(stage):
        _validate_original_campaign_location(state, campaigns, old)
        if _artifact_present(campaigns):
            if _artifact_present(old):
                raise RestoreTamperError("The campaign rollback target is ambiguous.")
            _event(hooks, "before_rename_old_campaigns")
            _validate_transaction_sidecars(state)
            os.replace(campaigns, old)
            _event(hooks, "after_rename_old_campaigns")
        _event(hooks, "before_publish_campaigns")
        _validate_transaction_sidecars(state)
        os.replace(stage, campaigns)
        _event(hooks, "after_publish_campaigns")
    else:
        expected = _campaign_evidence_from_records(
            _list(_mapping(state, "expected"), "campaigns")
        )
        _verify_campaign_tree(campaigns, expected.files)
    _sync_directory(campaigns.parent)


def _verify_published(
    state: dict[str, object],
) -> tuple[DatabaseRestoreEvidence, CampaignRestoreEvidence]:
    targets = _mapping(state, "targets")
    expected = _mapping(state, "expected")
    database_path = Path(_string(targets, "database"))
    campaigns_path = Path(_string(targets, "campaigns"))
    _validate_transaction_sidecars(state)
    try:
        _validate_regular(database_path, single_link=True)
        _validate_directory(campaigns_path)
    except (OSError, RestoreTransactionError):
        raise RestoreTamperError("A published restore target is unavailable or unsafe.") from None
    database = _database_evidence(database_path)
    expected_database = _mapping(expected, "database")
    if _database_record(database) != expected_database:
        raise RestoreTamperError("The restored database failed verification.")
    campaign_files = tuple(
        CampaignFileEvidence(
            _string(item, "relative_path"),
            int(item["byte_count"]),
            str(item["sha256"]),
        )
        for item in _list(expected, "campaigns")
        if isinstance(item, dict)
    )
    campaigns = _verify_campaign_tree(campaigns_path, campaign_files)
    _verify_committed_bundle(database_path, campaign_files)
    return database, campaigns


def _verify_committed_bundle(
    database: Path, files: tuple[CampaignFileEvidence, ...],
) -> None:
    try:
        with closing(sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro&immutable=1", uri=True)) as connection:
            inspect_snapshot_coherence(
                connection,
                files=((item.relative_path, item.byte_count, item.sha256) for item in files),
                require_current=True,
            )
    except (sqlite3.Error, SnapshotCoherenceError) as exc:
        raise RestoreTamperError("The staged or published committed source is incoherent.") from exc


def _validate_artifact_evidence(state: dict[str, object]) -> None:
    _validate_source_evidence(state)
    _validate_transaction_sidecars(state)
    staging = _mapping(state, "staging")
    expected = _mapping(state, "expected")
    stage_db = Path(_string(staging, "database"))
    target_db = Path(_string(_mapping(state, "targets"), "database"))
    if _artifact_present(stage_db):
        expected_db = _mapping(expected, "database")
        record = _safe_file_record(stage_db)
        if record["byte_count"] != expected_db["byte_count"] or record["sha256"] != expected_db["sha256"]:
            raise RestoreTamperError("The staged database no longer matches evidence.")
    elif not _artifact_present(target_db):
        raise RestoreTamperError("The staged or published database is missing.")
    stage_campaigns = Path(_string(staging, "campaigns"))
    if _artifact_present(stage_campaigns):
        expected_campaigns = _campaign_evidence_from_records(
            _list(expected, "campaigns")
        )
        _verify_campaign_tree(stage_campaigns, expected_campaigns.files)
    _validate_retained_rollback_evidence(state)


def _validate_source_evidence(state: dict[str, object]) -> None:
    archive = _mapping(state, "archive")
    if _safe_file_record(Path(_string(archive, "path"))) != archive:
        raise RestoreTamperError("The restore archive no longer matches evidence.")
    prebackup = state.get("prebackup")
    if prebackup is not None:
        value = prebackup if isinstance(prebackup, dict) else {}
        record = _mapping(value, "file")
        if _safe_file_record(Path(_string(record, "path"))) != record:
            raise RestoreTamperError("The pre-restore backup no longer matches evidence.")


def _validate_retained_rollback_evidence(
    state: dict[str, object], *, allow_partial_cleanup: bool = False,
) -> tuple[Path, ...]:
    rollback = _mapping(state, "rollback")
    original = _mapping(state, "original")
    staging = _mapping(state, "staging")
    targets = _mapping(state, "targets")
    old_database = Path(_string(rollback, "database"))
    old_campaigns = Path(_string(rollback, "campaigns"))
    database_records = _list(original, "database_bundle")
    retained: list[Path] = []
    cleanup_started = _effective_phase(state) in ("cleanup_intent", "committed")
    if _artifact_present(old_database):
        if len(database_records) != 1 or not isinstance(database_records[0], dict):
            raise RestoreTamperError("The database rollback evidence is invalid.")
        actual = _safe_file_record(old_database)
        expected = database_records[0]
        if (
            actual["byte_count"] != expected.get("byte_count")
            or actual["sha256"] != expected.get("sha256")
        ):
            raise RestoreTamperError("The database rollback evidence changed.")
        retained.append(old_database)
    elif (
        bool(targets["database_existed"])
        and not _artifact_present(Path(_string(staging, "database")))
        and not cleanup_started
    ):
        if _rollback_retry_uses_active_originals(state):
            _validate_original_database_location(state, Path(_string(targets, "database")), old_database)
        else:
            raise RestoreTamperError("The database rollback evidence is missing.")
    if _artifact_present(old_campaigns):
        if not bool(targets["campaigns_existed"]):
            raise RestoreTamperError("The campaign rollback directory was not present originally.")
        campaigns = _campaign_evidence_from_records(_list(original, "campaigns"))
        # A stopped tree removal can leave a subset of the old campaign files.
        _verify_campaign_tree(old_campaigns, campaigns.files, allow_missing=allow_partial_cleanup)
        retained.append(old_campaigns)
    elif (
        bool(targets["campaigns_existed"])
        and not _artifact_present(Path(_string(staging, "campaigns")))
        and not cleanup_started
    ):
        if _rollback_retry_uses_active_originals(state):
            _validate_original_campaign_location(
                state,
                Path(_string(targets, "campaigns")),
                old_campaigns,
            )
        else:
            raise RestoreTamperError("The campaign rollback evidence is missing.")
    return tuple(retained)


def _prepare_rollback(
    state: dict[str, object], *, allow_partial_removal: bool = False,
) -> _RollbackPlan:
    targets = _mapping(state, "targets")
    staging = _mapping(state, "staging")
    rollback = _mapping(state, "rollback")
    expected = _mapping(state, "expected")
    database = Path(_string(targets, "database"))
    campaigns = Path(_string(targets, "campaigns"))
    old_database = Path(_string(rollback, "database"))
    old_campaigns = Path(_string(rollback, "campaigns"))
    stage_database = Path(_string(staging, "database"))
    stage_campaigns = Path(_string(staging, "campaigns"))
    observed_paths = (campaigns, database, old_campaigns, old_database, stage_campaigns, stage_database)
    present = frozenset(path for path in observed_paths if _artifact_present(path))
    _validate_transaction_sidecars(state)

    def original_path(active: Path, retained: Path) -> Path | None:
        if retained in present:
            return retained
        return active if active in present else None

    campaign_original = original_path(campaigns, old_campaigns) if (
        old_campaigns in present or bool(targets["campaigns_existed"])
    ) else None
    database_original = original_path(database, old_database) if (
        old_database in present or bool(targets["database_existed"])
    ) else None

    try:
        _verify_original_campaigns(state, campaign_original)
    except RestoreTamperError:
        if _effective_phase(state) == "cleanup_intent" and old_campaigns not in present:
            raise RestoreTransactionError(
                "Rollback evidence was already cleaned; resume the restore instead."
            ) from None
        raise
    try:
        _verify_original_database(state, database, database_original)
    except RestoreTamperError:
        if _effective_phase(state) == "cleanup_intent" and old_database not in present:
            raise RestoreTransactionError(
                "Rollback evidence was already cleaned; resume the restore instead."
            ) from None
        raise

    removable = tuple(
        path for path in (campaigns, database, stage_campaigns, stage_database)
        if path in present and path not in (campaign_original, database_original)
    )
    for path in removable:
        if path in (campaigns, stage_campaigns):
            evidence = _campaign_evidence_from_records(_list(expected, "campaigns"))
            _verify_campaign_tree(path, evidence.files, allow_missing=allow_partial_removal)
        else:
            message = (
                "The staged database no longer matches evidence."
                if path == stage_database else "The published database no longer matches evidence."
            )
            _verify_database_file(path, _mapping(expected, "database"), message)

    # An absence at the first probe cannot authorize acting on a path that reappears.
    if frozenset(path for path in observed_paths if _artifact_present(path)) != present:
        raise RestoreTamperError("The rollback artifact layout changed during verification.")
    _validate_transaction_sidecars(state)

    replacements = tuple(
        (active, old) for active, old in ((campaigns, old_campaigns), (database, old_database))
        if old in present
    )
    return _RollbackPlan(observed_paths, present, removable, replacements, allow_partial_removal)


def _validate_transaction_sidecars(state: dict[str, object]) -> None:
    sidecars = tuple(
        Path(f"{_string(_mapping(state, group), 'database')}{suffix}")
        for group in ("targets", "staging", "rollback")
        for suffix in ("-wal", "-shm", "-journal")
    )
    message = "An unexpected SQLite sidecar blocks restore recovery."
    if any(_artifact_present(path) for path in sidecars):
        raise RestoreTamperError(message)

    # All three database names are siblings. Confirm apparent absence against
    # directory entries so an inconsistent lookup cannot authorize a mutation.
    names = {os.path.normcase(path.name) for path in sidecars}
    try:
        with os.scandir(sidecars[0].parent) as entries:
            present = any(os.path.normcase(entry.name) in names for entry in entries)
    except OSError:
        raise RestoreTamperError("The restore database directory could not be inspected.") from None
    if present:
        raise RestoreTamperError(message)


def _verify_database_file(path: Path, record: dict[str, object], message: str) -> None:
    actual = _safe_file_record(path)
    if actual["byte_count"] != record.get("byte_count") or actual["sha256"] != record.get("sha256"):
        raise RestoreTamperError(message)


def _verify_original_database(state: dict[str, object], database: Path, original_path: Path | None) -> None:
    existed = bool(_mapping(state, "targets")["database_existed"])
    records = _list(_mapping(state, "original"), "database_bundle")
    if not existed and not records and original_path is None:
        return
    if (
        not existed or original_path is None or len(records) != 1
        or not isinstance(records[0], dict) or Path(_string(records[0], "path")) != database
    ):
        raise RestoreTamperError("The original database rollback evidence is missing or invalid.")
    _verify_database_file(original_path, records[0], "The original database rollback evidence changed.")


def _verify_original_campaigns(state: dict[str, object], original_path: Path | None) -> None:
    files = _campaign_evidence_from_records(_list(_mapping(state, "original"), "campaigns")).files
    existed = bool(_mapping(state, "targets")["campaigns_existed"])
    if original_path is not None:
        if not existed:
            raise RestoreTamperError("An unexpected campaign rollback directory appeared.")
        _verify_campaign_tree(original_path, files)
    elif existed or files:
        raise RestoreTamperError("The original campaign rollback evidence is missing.")


def _restore_artifact_paths(
    database: Path,
    campaigns: Path,
    transaction_id: str,
) -> dict[str, Path]:
    return {
        "stage_database": database.parent / f".{database.name}.restore-{transaction_id}.new",
        "stage_campaigns": campaigns.parent / f".c.restore-{transaction_id}.new",
        "old_database": database.parent / f".{database.name}.restore-{transaction_id}.old",
        "old_campaigns": campaigns.parent / f".c.restore-{transaction_id}.old",
    }


def _validate_recovery_state(state: dict[str, object], database: Path) -> None:
    if int(state.get("journal_version", 0)) != JOURNAL_VERSION:
        raise RestoreTamperError("The restore journal version is unsupported.")
    phase = state.get("phase")
    if phase not in PHASES:
        raise RestoreTamperError("The restore journal phase is invalid.")
    recovery_origin = state.get("recovery_from_phase")
    if phase == "recovery_required":
        if not isinstance(recovery_origin, str) or recovery_origin not in RECOVERY_ORIGIN_PHASES:
            raise RestoreTamperError("The restore recovery origin is invalid.")
    elif "recovery_from_phase" in state:
        raise RestoreTamperError("The restore recovery origin is inconsistent.")
    transaction_id = str(state.get("transaction_id", ""))
    if len(transaction_id) != 32 or any(character not in "0123456789abcdef" for character in transaction_id):
        raise RestoreTamperError("The restore transaction identity is invalid.")
    target = Path(_string(_mapping(state, "targets"), "database"))
    if target != database:
        raise RestoreTamperError("The restore journal target does not match.")
    transaction_id = str(state["transaction_id"])
    targets = _mapping(state, "targets")
    campaigns = Path(_string(targets, "campaigns"))
    try:
        _validate_path_chain(campaigns.parent, require_existing=True)
    except RestoreTransactionError:
        raise RestoreTamperError("The restore campaign path is unavailable or unsafe.") from None
    staging = _mapping(state, "staging")
    rollback = _mapping(state, "rollback")
    if staging.keys() != {"database", "campaigns"} or rollback.keys() != {"database", "campaigns"}:
        raise RestoreTamperError("The restore journal artifact paths are invalid.")
    expected_paths = _restore_artifact_paths(database, campaigns, transaction_id)
    actual_paths = {
        "stage_database": Path(_string(staging, "database")),
        "stage_campaigns": Path(_string(staging, "campaigns")),
        "old_database": Path(_string(rollback, "database")),
        "old_campaigns": Path(_string(rollback, "campaigns")),
    }
    if actual_paths != expected_paths:
        raise RestoreTamperError("The restore journal artifact paths are invalid.")


def _validate_original_database_location(
    state: dict[str, object],
    database: Path,
    old: Path,
) -> None:
    original = _list(_mapping(state, "original"), "database_bundle")
    expected = {
        Path(_string(item, "path")).name: item
        for item in original
        if isinstance(item, dict)
    }
    for name, record in expected.items():
        active = database.parent / name
        candidate = old if _artifact_present(old) else active
        actual = _safe_file_record(candidate)
        if actual["byte_count"] != record.get("byte_count") or actual["sha256"] != record.get("sha256"):
            raise RestoreTamperError("The original database rollback evidence changed.")
    expected_names = set(expected)
    for active in (database, Path(f"{database}-wal"), Path(f"{database}-shm")):
        if _artifact_present(active) and active.name not in expected_names:
            raise RestoreTamperError("An unexpected database artifact appeared.")


def _validate_original_campaign_location(
    state: dict[str, object],
    campaigns: Path,
    old: Path,
) -> None:
    original = _campaign_evidence_from_records(
        _list(_mapping(state, "original"), "campaigns")
    )
    candidate = old if _artifact_present(old) else campaigns
    existed = bool(_mapping(state, "targets")["campaigns_existed"])
    if _artifact_present(candidate):
        if not existed:
            raise RestoreTamperError("An unexpected campaign rollback directory appeared.")
        _verify_campaign_tree(candidate, original.files)
    elif existed or original.file_count:
        raise RestoreTamperError("The original campaign rollback evidence is missing.")


def _validate_restore_boundaries(
    *,
    archive: Path,
    database: Path,
    campaigns: Path,
    backup_root: Path | None,
    journal: Path,
) -> None:
    _validate_path_chain(database.parent, require_existing=True)
    _validate_path_chain(campaigns.parent, require_existing=True)
    if _artifact_present(database):
        _validate_regular(database, single_link=True)
    elif any(os.path.lexists(Path(f"{database}{suffix}"))
             for suffix in ("-wal", "-shm", "-journal")):
        # Opening a new database at this name can discard an orphan sidecar.
        # Such a target is not proven empty and has no complete prebackup.
        raise RestoreTransactionError("An absent database has orphaned SQLite sidecars.")
    if _artifact_present(campaigns):
        _validate_directory(campaigns)
        _scan_regular_tree(campaigns)
    paths = [archive, database, campaigns, journal]
    if backup_root is not None:
        resolved_backup = _safe_target_path(backup_root)
        if resolved_backup.exists():
            _validate_directory(resolved_backup)
        else:
            _validate_path_chain(resolved_backup.parent, require_existing=True)
        paths.append(resolved_backup)
    normalized = [_path_key(path) for path in paths]
    if len(normalized) != len(set(normalized)):
        raise RestoreTransactionError("Restore paths overlap or alias each other.")
    if _contains(database, campaigns) or _contains(campaigns, database):
        raise RestoreTransactionError("Restore targets overlap.")
    for value in (archive, journal, *(paths[4:])):
        if (
            _contains(value, campaigns)
            or _contains(campaigns, value)
            or _contains(value, database)
            or _contains(database, value)
        ):
            raise RestoreTransactionError("Restore storage paths overlap.")


def _create_prebackup(
    *,
    database: Path,
    campaigns: Path,
    backup_root: Path,
    transaction_id: str,
    limits: BackupArchiveLimits,
) -> BackupArchiveEvidence:
    created_at = datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    return write_backup_archive(
        db_path=database,
        campaigns_dir=campaigns,
        backup_root=backup_root,
        archive_basename=f"pre-restore-{transaction_id}",
        created_at=created_at,
        limits=limits,
        snapshotter=snapshot_sqlite_database,
    )


def _verify_prebackup_matches_targets(
    *,
    database: Path,
    campaigns: Path,
    backup_digest: str,
    staged_campaign_files: tuple[CampaignFileEvidence, ...],
    snapshot_path: Path,
) -> None:
    try:
        snapshot = snapshot_sqlite_database(
            source_path=database,
            destination_path=snapshot_path,
        )
        if _database_logical_sha256(snapshot.final_path) != backup_digest:
            raise RestoreTamperError(
                "The active database changed after its mandatory prebackup."
            )
        if staged_campaign_files or _artifact_present(campaigns):
            _verify_campaign_tree(campaigns, staged_campaign_files)
    finally:
        _remove_path(snapshot_path)


def _database_logical_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    uri = f"{path.resolve().as_uri()}?mode=ro&immutable=1"
    try:
        with closing(sqlite3.connect(uri, uri=True)) as connection:
            for pragma in ("application_id", "user_version", "encoding"):
                row = connection.execute(f"PRAGMA {pragma}").fetchone()
                _hash_logical_value(digest, f"pragma:{pragma}:{row!r}")
            for statement in connection.iterdump():
                _hash_logical_value(digest, statement)
    except sqlite3.Error:
        raise RestoreTamperError(
            "The mandatory prebackup database could not be compared safely."
        ) from None
    return digest.hexdigest()


def _hash_logical_value(digest, value: str) -> None:
    payload = value.encode("utf-8")
    digest.update(len(payload).to_bytes(8, "big"))
    digest.update(payload)


def _quiesce_database(database: Path) -> None:
    if not _artifact_present(database):
        return
    try:
        with closing(sqlite3.connect(database, timeout=0)) as connection:
            connection.execute("PRAGMA busy_timeout = 0")
            checkpoint = connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            if checkpoint is not None and int(checkpoint[0]) != 0:
                raise RestoreTransactionError("The active database is busy.")
            journal_mode = str(connection.execute("PRAGMA journal_mode = DELETE").fetchone()[0]).lower()
            if journal_mode != "delete":
                raise RestoreTransactionError("The active database could not be quiesced.")
    except RestoreTransactionError:
        raise
    except sqlite3.Error:
        raise RestoreTransactionError("The active database is busy or invalid.") from None
    if any(_artifact_present(Path(f"{database}{suffix}")) for suffix in ("-wal", "-shm", "-journal")):
        raise RestoreTransactionError(
            "The active database retained SQLite sidecars after quiescing."
        )


def _database_evidence(path: Path) -> DatabaseRestoreEvidence:
    try:
        byte_count, digest = _hash_file(path)
        uri = f"{path.resolve().as_uri()}?mode=ro&immutable=1"
        with closing(sqlite3.connect(uri, uri=True)) as connection:
            integrity = tuple(str(row[0]) for row in connection.execute("PRAGMA integrity_check"))
            foreign_keys = tuple(tuple(row) for row in connection.execute("PRAGMA foreign_key_check"))
            inspection = inspect_migration_ledger(connection)
            committed_authority_active = active(connection)
            row = None
            if inspection.applied_version:
                row = connection.execute(
                    "SELECT name, checksum FROM schema_migrations WHERE version = ?",
                    (inspection.applied_version,),
                ).fetchone()
    except (OSError, sqlite3.Error, MigrationError, CommittedSourceConflict):
        raise RestoreTamperError("The restored database is invalid.") from None
    if integrity != ("ok",) or foreign_keys:
        raise RestoreTamperError("The restored database failed integrity checks.")
    migration = MigrationEvidence(
        ledger_exists=inspection.ledger_exists,
        applied_version=inspection.applied_version,
        current_version=inspection.current_version,
        is_current=inspection.is_current,
        applied_name=str(row[0]) if row else None,
        applied_checksum=str(row[1]) if row else None,
    )
    return DatabaseRestoreEvidence(byte_count, digest, integrity, foreign_keys, migration, committed_authority_active)


def _copy_campaign_tree(source: Path, destination: Path) -> None:
    if source.exists():
        shutil.copytree(source, destination, copy_function=shutil.copy2)
    else:
        destination.mkdir()


def _verify_campaign_tree(
    root: Path,
    expected: tuple[CampaignFileEvidence, ...],
    *,
    allow_missing: bool = False,
) -> CampaignRestoreEvidence:
    try:
        actual = _scan_regular_tree(root)
    except RestoreTamperError:
        raise
    except (OSError, RestoreTransactionError):
        raise RestoreTamperError(
            "Restored campaign file identities are unsafe."
        ) from None
    actual_evidence = tuple(
        CampaignFileEvidence(relative, size, digest)
        for relative, _, size, digest in actual
    )
    if actual_evidence != expected and (
        not allow_missing or not set(actual_evidence).issubset(expected)
    ):
        raise RestoreTamperError("Restored campaign files do not match evidence.")
    return CampaignRestoreEvidence(
        len(actual_evidence),
        sum(item.byte_count for item in actual_evidence),
        actual_evidence,
        True,
    )


def _scan_regular_tree(root: Path) -> tuple[tuple[str, Path, int, str], ...]:
    _validate_directory(root)

    def unreadable_directory(error: OSError) -> None:
        raise RestoreTamperError("A restore campaign directory could not be read.") from error

    files: list[tuple[str, Path, int, str]] = []
    for directory, dirnames, filenames in os.walk(root, followlinks=False, onerror=unreadable_directory):
        directory_path = Path(directory)
        for name in dirnames:
            _validate_directory(directory_path / name)
        for name in filenames:
            path = directory_path / name
            _validate_regular(path, single_link=True)
            size, digest = _hash_file(path)
            relative = path.relative_to(root).as_posix()
            files.append((relative, path, size, digest))
    files.sort(key=lambda item: item[0].encode("utf-8"))
    return tuple(files)


def _db_bundle_records(database: Path) -> list[dict[str, object]]:
    records = []
    for path in (database, Path(f"{database}-wal"), Path(f"{database}-shm")):
        if path.exists():
            records.append(_file_record(path))
    return records


def _campaign_records(files) -> list[dict[str, object]]:
    records = []
    for item in files:
        if isinstance(item, CampaignFileEvidence):
            records.append(asdict(item))
        else:
            relative, _, size, digest = item
            records.append({"relative_path": relative, "byte_count": size, "sha256": digest})
    return records


def _database_record(evidence: DatabaseRestoreEvidence) -> dict[str, object]:
    return {
        "byte_count": evidence.byte_count,
        "sha256": evidence.sha256,
        "integrity_check": list(evidence.integrity_check),
        "foreign_key_violations": [list(row) for row in evidence.foreign_key_violations],
        "migration": asdict(evidence.migration),
    }


def _campaign_evidence_from_records(records: list[object]) -> CampaignRestoreEvidence:
    files = tuple(
        CampaignFileEvidence(
            _string(item, "relative_path"), int(item["byte_count"]), str(item["sha256"])
        )
        for item in records
        if isinstance(item, dict)
    )
    return CampaignRestoreEvidence(len(files), sum(item.byte_count for item in files), files, True)


def _evidence_record(evidence: BackupArchiveEvidence) -> dict[str, object]:
    return {
        "file": _file_record(evidence.archive_path),
        "format_version": evidence.format_version,
        "verification_level": evidence.verification_level,
    }


def _file_record(path: Path, *, expected_size: int | None = None) -> dict[str, object]:
    resolved = _canonical_regular_file(path, require_single_link=True)
    if expected_size is not None and resolved.stat(follow_symlinks=False).st_size != expected_size:
        raise RestoreTamperError("The restore archive changed during validation.")
    size, digest = _hash_file(resolved, maximum_bytes=expected_size)
    return {"path": str(resolved), "byte_count": size, "sha256": digest}


def _artifact_present(path: Path) -> bool:
    try:
        os.lstat(path)
    except FileNotFoundError:
        return False
    except OSError:
        raise RestoreTamperError("A restore artifact could not be inspected.") from None
    return True


def _safe_file_record(path: Path) -> dict[str, object]:
    try:
        return _file_record(path)
    except (FileNotFoundError, OSError, RuntimeError):
        raise RestoreTamperError("A restore evidence file is unavailable.") from None


def _hash_file(path: Path, *, maximum_bytes: int | None = None) -> tuple[int, str]:
    digest = hashlib.sha256()
    total = 0
    with path.open("rb") as handle:
        read_size = 1024 * 1024
        if maximum_bytes is not None:
            read_size = min(read_size, maximum_bytes + 1)
        while chunk := handle.read(read_size):
            total += len(chunk)
            if maximum_bytes is not None:
                if total > maximum_bytes:
                    raise RestoreTamperError("The restore archive changed during validation.")
                read_size = min(read_size, maximum_bytes - total + 1)
            digest.update(chunk)
    return total, digest.hexdigest()


def _write_journal(
    journal: Path,
    state: dict[str, object],
    hooks: RestoreHooks,
) -> None:
    _event(hooks, f"before_journal_{state['phase']}")
    payload = dict(state)
    payload.pop("journal_sha256", None)
    checksum = hashlib.sha256(canonical_json_bytes(payload)).hexdigest()
    payload["journal_sha256"] = checksum
    temporary = journal.parent / f".{journal.name}.{uuid.uuid4().hex}.tmp"
    try:
        temporary.write_bytes(canonical_json_bytes(payload))
        _sync_file(temporary)
        os.replace(temporary, journal)
        _sync_directory(journal.parent)
    finally:
        _remove_path(temporary)
    state["journal_sha256"] = checksum
    _event(hooks, f"after_journal_{state['phase']}")


def _read_journal(journal: Path) -> dict[str, object]:
    try:
        _validate_regular(journal, single_link=True)
        raw = journal.read_bytes()
        value = json.loads(raw)
    except (OSError, RestoreTransactionError, UnicodeError, json.JSONDecodeError):
        raise RestoreTamperError("The restore journal is invalid.") from None
    if not isinstance(value, dict) or raw != canonical_json_bytes(value):
        raise RestoreTamperError("The restore journal encoding is invalid.")
    checksum = value.pop("journal_sha256", None)
    if not isinstance(checksum, str) or hashlib.sha256(canonical_json_bytes(value)).hexdigest() != checksum:
        raise RestoreTamperError("The restore journal checksum is invalid.")
    value["journal_sha256"] = checksum
    return value


def _set_phase(
    state: dict[str, object],
    journal: Path,
    phase: str,
    hooks: RestoreHooks,
) -> None:
    if phase not in PHASES:
        raise RestoreTransactionError("The restore phase is invalid.")
    if phase != "recovery_required":
        state.pop("recovery_from_phase", None)
    state["phase"] = phase
    _write_journal(journal, state, hooks)


def _mark_recovery_required(state: dict[str, object], journal: Path) -> None:
    try:
        if state.get("phase") != "recovery_required":
            state["recovery_from_phase"] = state.get("phase")
        state["phase"] = "recovery_required"
        _write_journal(journal, state, RestoreHooks())
    except BaseException:
        pass


def _effective_phase(state: dict[str, object]) -> str:
    return _string(state, "recovery_from_phase" if state["phase"] == "recovery_required" else "phase")


def _rollback_retry_uses_active_originals(state: dict[str, object]) -> bool:
    return _effective_phase(state) in ("rollback_intent", "rolled_back")


def _cleanup_prepared_paths(paths: list[Path]) -> None:
    affected_parents: set[Path] = set()
    for path in paths:
        if not os.path.lexists(path):
            continue
        _remove_path(path)
        affected_parents.add(path.parent)
    _sync_affected_parents(affected_parents)


def _cleanup_transaction_artifacts(state: dict[str, object]) -> None:
    verified_paths = _validate_cleanup_artifacts(state, committed=False)
    _validate_transaction_sidecars(state)
    for path in verified_paths:
        _remove_path(path)
    # Sync both parents even if an interrupted attempt already removed a path.
    rollback = _mapping(state, "rollback")
    _sync_affected_parents({Path(_string(rollback, key)).parent for key in ("database", "campaigns")})


def _sync_affected_parents(parents: set[Path]) -> None:
    for parent in sorted(parents, key=_path_key):
        _sync_directory(parent)


def _remove_journal(journal: Path, state: dict[str, object]) -> None:
    _validate_transaction_sidecars(state)
    _remove_path(journal)
    _sync_directory(journal.parent)


def _sync_file(path: Path) -> None:
    with path.open("r+b") as handle:
        os.fsync(handle.fileno())


def _sync_tree(root: Path) -> None:
    for path in sorted(root.rglob("*")):
        if path.is_file():
            _sync_file(path)
    for path in sorted((item for item in root.rglob("*") if item.is_dir()), reverse=True):
        _sync_directory(path)
    _sync_directory(root)


def _sync_directory(path: Path) -> None:
    if os.name == "nt":
        return
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _remove_path(path: Path) -> None:
    try:
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()
    except FileNotFoundError:
        pass


def _canonical_regular_file(path: Path, *, require_single_link: bool) -> Path:
    candidate = Path(os.path.abspath(Path(path).expanduser()))
    if not os.path.lexists(candidate):
        raise FileNotFoundError
    _validate_path_chain(candidate.parent, require_existing=True)
    if candidate.is_symlink() or _is_reparse(candidate):
        raise RestoreTransactionError("A restore file identity is unsafe.")
    resolved = candidate.resolve(strict=True)
    _validate_regular(resolved, single_link=require_single_link)
    return resolved


def _safe_target_path(path: Path) -> Path:
    candidate = Path(os.path.abspath(Path(path).expanduser()))
    _validate_path_chain(candidate, require_existing=False)
    if os.path.lexists(candidate) and (candidate.is_symlink() or _is_reparse(candidate)):
        raise RestoreTransactionError("A restore path identity is unsafe.")
    return candidate


def _validate_regular(path: Path, *, single_link: bool) -> None:
    if path.is_symlink() or _is_reparse(path):
        raise RestoreTransactionError("A restore file identity is unsafe.")
    details = path.stat(follow_symlinks=False)
    if not stat.S_ISREG(details.st_mode) or (single_link and details.st_nlink != 1):
        raise RestoreTransactionError("A restore file identity is unsafe.")


def _validate_directory(path: Path) -> None:
    if path.is_symlink() or _is_reparse(path):
        raise RestoreTransactionError("A restore directory identity is unsafe.")
    details = path.stat(follow_symlinks=False)
    if not stat.S_ISDIR(details.st_mode):
        raise RestoreTransactionError("A restore directory identity is unsafe.")


def _validate_path_chain(path: Path, *, require_existing: bool) -> None:
    absolute = Path(os.path.abspath(path))
    current = Path(absolute.anchor)
    for part in absolute.parts[1:]:
        current = current / part
        if not os.path.lexists(current):
            if require_existing:
                raise RestoreTransactionError("A restore path parent is unavailable.")
            return
        if current.is_symlink() or _is_reparse(current):
            raise RestoreTransactionError("A restore path contains an unsafe alias.")


def _is_reparse(path: Path) -> bool:
    try:
        return bool(path.lstat().st_file_attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))
    except (AttributeError, FileNotFoundError):
        return False


def _path_key(path: Path) -> str:
    return unicodedata.normalize("NFC", str(path.resolve(strict=False))).casefold()


def _contains(path: Path, parent: Path) -> bool:
    try:
        path.resolve(strict=False).relative_to(parent.resolve(strict=False))
        return True
    except ValueError:
        return False


def _event(hooks: RestoreHooks, name: str) -> None:
    if hooks.on_event is not None:
        hooks.on_event(name)


def _mapping(value: dict[str, object], key: str) -> dict[str, object]:
    item = value.get(key)
    if not isinstance(item, dict):
        raise RestoreTamperError("The restore journal structure is invalid.")
    return item


def _list(value: dict[str, object], key: str) -> list[object]:
    item = value.get(key)
    if not isinstance(item, list):
        raise RestoreTamperError("The restore journal structure is invalid.")
    return item


def _string(value: dict[str, object], key: str) -> str:
    item = value.get(key)
    if not isinstance(item, str) or not item:
        raise RestoreTamperError("The restore journal structure is invalid.")
    return item
