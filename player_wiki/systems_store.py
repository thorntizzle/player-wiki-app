from __future__ import annotations

import json
import copy
import re
from collections import Counter, defaultdict
from contextlib import contextmanager
from contextvars import ContextVar
from hashlib import sha256
from itertools import batched
import sqlite3
from dataclasses import fields
from typing import Any, Callable

from .auth_store import isoformat, parse_timestamp, utcnow
from .campaign_visibility import normalize_visibility_choice
from .db import get_db, _source_read_function_registrar
from .dnd5e_rules_reference import DND5E_RULES_REFERENCE_SOURCE_ID
from .rich_text import sanitize_nested_html_fields, sanitize_rich_html
from .repository import normalize_lookup, slugify
from .system_policy import DND_5E_SYSTEM_CODE
from .source_health import (
    SourceHealthReference,
    SourceHealthResolution,
    SourceHealthTarget,
)
from .systems_custom_entry_writes import campaign_custom_entry_key_owner, is_reserved_custom_source_id
from .systems_models import (
    CampaignEnabledSourceRecord,
    CampaignEntryOverrideRecord,
    CampaignSystemsPolicyRecord,
    RulesReferenceEntry,
    SystemsEntryRecord,
    SystemsImportRunRecord,
    SystemsLibraryRecord,
    SystemsSearchEntry,
    SystemsSharedEntryEditEventRecord,
    SystemsSourceRecord,
)

# Match the str.strip() used for retained keys, owner markers and source IDs.
_ENTRY_IDENTITY_WHITESPACE = (
    "\t\n\v\f\r\x1c\x1d\x1e\x1f \x85\xa0\u1680"
    "\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a"
    "\u2028\u2029\u202f\u205f\u3000"
)
_SHARED_MANAGEMENT_ENTRY_FILTER = """
    substr(trim(entry.entry_key, ?), 1, ?) <> ?
    AND CASE WHEN json_valid(entry.metadata_json) THEN
        json_type(entry.metadata_json) = 'object'
        AND NOT EXISTS (
            SELECT 1 FROM json_each(entry.metadata_json) AS owner
            WHERE owner.key = 'custom_campaign_slug'
        )
    ELSE 0 END
"""


def _shared_management_entry_parameters(library_slug):
    prefix = f"{library_slug.lower()}|custom|"
    return _ENTRY_IDENTITY_WHITESPACE, len(prefix), prefix


def _normalize_source_health_rule_key(value: object) -> str:
    normalized = str(value or "").strip().lower().replace("_", "-")
    normalized = re.sub(r"\s+", "-", normalized)
    normalized = re.sub(r"[^a-z0-9-]+", "-", normalized)
    normalized = re.sub(r"-{2,}", "-", normalized)
    return normalized.strip("-")


def _stored_import_identity_bases(library_slug, source_id, entry_type, title, metadata):
    """Recover the import family from the stored title and typed rule context."""
    parts = [normalize_lookup(title) or slugify(title) or "entry"]
    fields = {
        "subclass": ("class_name", "class_source"),
        "classfeature": ("class_name", "class_source", "level"),
        "subclassfeature": ("class_name", "class_source", "subclass_name", "subclass_source", "level"),
    }.get(entry_type, ())
    parts.extend(normalize_lookup(str(metadata.get(field) or "")) for field in fields)
    seed = "-".join(part for part in parts if part)
    source = source_id.lower()
    return f"{library_slug.lower()}|{entry_type}|{source}|{seed}", f"{source}-{entry_type}-{seed}"


class SystemsReplacementOwnershipError(ValueError):
    """The caller must not commit import bookkeeping over an unowned transaction."""


_ENTRY_REPLACEMENT_COLUMNS = (
    "entry_key, entry_type, slug, title, source_page, source_path, search_text, "
    "player_safe_default, dm_heavy, metadata_json, body_json, rendered_html"
)


def entry_replacement_fields(entry: dict[str, Any]) -> tuple:
    return (
        str(entry["entry_key"]),
        str(entry["entry_type"]),
        str(entry["slug"]),
        str(entry["title"]),
        str(entry.get("source_page", "") or ""),
        str(entry.get("source_path", "") or ""),
        str(entry.get("search_text", "") or ""),
        int(bool(entry.get("player_safe_default", False))),
        int(bool(entry.get("dm_heavy", False))),
        json.dumps(entry.get("metadata", {}), sort_keys=True),
        json.dumps(
            sanitize_nested_html_fields(entry.get("body", {})),
            sort_keys=True,
        ),
        sanitize_rich_html(entry.get("rendered_html", "")),
    )


def reference_catalog_identity(source_id: str, rows) -> str:
    # Retained SQLite rows can hold valid JSON in a BLOB. Keep its storage
    # identity distinct from TEXT while allowing setup to preserve both.
    encoded_rows = sorted(
        json.dumps(
            row, ensure_ascii=False, separators=(",", ":"),
            default=lambda blob: {"blob_hex": blob.hex()},
        )
        for row in rows
    )
    payload = json.dumps((source_id, encoded_rows), ensure_ascii=False, separators=(",", ":"))
    return sha256(payload.encode("utf-8")).hexdigest()


class SystemsStore:
    def assert_import_ownership(self, *, connection=None) -> Any:
        """Admit a standalone import step without altering caller-owned work."""
        if connection is None:
            connection = get_db()
        if connection.in_transaction:
            raise SystemsReplacementOwnershipError("Systems import requires no active caller transaction or savepoint.")
        return connection

    @staticmethod
    def _rollback_owned_import_write(connection: Any) -> None:
        """Clean only a write admitted on a transaction-free connection."""
        try:
            if connection.in_transaction:
                connection.rollback()
            if connection.in_transaction:
                raise RuntimeError("Import write rollback did not close its transaction.")
        except BaseException:
            # A closed connection cannot be committed by later failure bookkeeping.
            connection.close()
            raise

    def get_durable_revision(self, *, connection=None) -> str:
        """Read the transaction's opaque Systems identity without service caches."""
        return str((connection if connection is not None else get_db()).execute(
            "SELECT token FROM systems_revision WHERE singleton = 1"
        ).fetchone()["token"])

    def get_library_with_revision(
        self, library_slug: str, *, connection=None,) -> tuple[SystemsLibraryRecord | None, str]:
        """Read library eligibility and its revision from one SQLite snapshot."""
        row = (connection if connection is not None else get_db()).execute(
            """
            SELECT library.*, revision.token AS revision_token
            FROM systems_revision AS revision
            LEFT JOIN systems_libraries AS library ON library.library_slug = ?
            WHERE revision.singleton = 1
            """,
            (library_slug,),
        ).fetchone()
        library = self._map_library(row) if row["library_slug"] is not None else None
        return library, str(row["revision_token"])

    def _coerce_int(self, value: Any, *, default: int) -> int:
        try:
            return int(str(value).strip())
        except (TypeError, ValueError, AttributeError):
            return default

    def _entry_source_browse_sort_key(self, entry: SystemsEntryRecord) -> tuple[int, int, int, int, str, int]:
        if entry.entry_type == "book":
            metadata = dict(entry.metadata or {})
            return (
                0,
                self._coerce_int(metadata.get("chapter_index"), default=10_000),
                self._coerce_int(metadata.get("target_order"), default=10_000),
                self._coerce_int(entry.source_page, default=10_000),
                entry.title.lower(),
                entry.id,
            )
        return (
            1,
            10_000,
            10_000,
            self._coerce_int(entry.source_page, default=10_000),
            entry.title.lower(),
            entry.id,
        )

    def _sort_entries_for_source_browse(self, entries: list[SystemsEntryRecord]) -> list[SystemsEntryRecord]:
        if not any(entry.entry_type == "book" for entry in entries):
            return entries
        return sorted(entries, key=self._entry_source_browse_sort_key)

    def upsert_library(
        self,
        library_slug: str,
        *,
        title: str,
        system_code: str,
        status: str = "active",
        connection=None,
    ) -> SystemsLibraryRecord:
        now = isoformat(utcnow())
        owned = connection is None
        connection = get_db() if owned else connection
        if not owned and not connection.in_transaction:
            raise ValueError("Systems setup requires an active writer transaction.")
        connection.execute(
            """
            INSERT INTO systems_libraries (
                library_slug,
                title,
                system_code,
                status,
                created_at,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(library_slug) DO UPDATE SET
                title = excluded.title,
                system_code = excluded.system_code,
                status = excluded.status,
                updated_at = excluded.updated_at
            """,
            (library_slug, title, system_code, status, now, now),
        )
        if owned:
            connection.commit()
        library = self.get_library(library_slug, connection=connection)
        if library is None:
            raise RuntimeError("Failed to persist systems library.")
        return library

    def get_library(self, library_slug: str, *, connection=None) -> SystemsLibraryRecord | None:
        row = (connection if connection is not None else get_db()).execute(
            "SELECT * FROM systems_libraries WHERE library_slug = ?",
            (library_slug,),
        ).fetchone()
        return self._map_library(row)

    def upsert_source(
        self,
        library_slug: str,
        source_id: str,
        *,
        title: str,
        license_class: str,
        license_url: str = "",
        attribution_text: str = "",
        public_visibility_allowed: bool = False,
        requires_unofficial_notice: bool = True,
        status: str = "active",
        connection=None,
    ) -> SystemsSourceRecord:
        now = isoformat(utcnow())
        owned = connection is None
        connection = get_db() if owned else connection
        if not owned and not connection.in_transaction:
            raise ValueError("Systems setup requires an active writer transaction.")
        connection.execute(
            """
            INSERT INTO systems_sources (
                library_slug,
                source_id,
                title,
                license_class,
                license_url,
                attribution_text,
                public_visibility_allowed,
                requires_unofficial_notice,
                status,
                created_at,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(library_slug, source_id) DO UPDATE SET
                title = excluded.title,
                license_class = excluded.license_class,
                license_url = excluded.license_url,
                attribution_text = excluded.attribution_text,
                public_visibility_allowed = excluded.public_visibility_allowed,
                requires_unofficial_notice = excluded.requires_unofficial_notice,
                status = excluded.status,
                updated_at = excluded.updated_at
            """,
            (
                library_slug,
                source_id,
                title,
                license_class,
                license_url,
                attribution_text,
                int(public_visibility_allowed),
                int(requires_unofficial_notice),
                status,
                now,
                now,
            ),
        )
        if owned:
            connection.commit()
        source = self.get_source(library_slug, source_id, connection=connection)
        if source is None:
            raise RuntimeError("Failed to persist systems source.")
        return source

    def get_source(self, library_slug: str, source_id: str, *, connection=None) -> SystemsSourceRecord | None:
        row = (connection if connection is not None else get_db()).execute(
            """
            SELECT *
            FROM systems_sources
            WHERE library_slug = ? AND source_id = ?
            """,
            (library_slug, source_id),
        ).fetchone()
        return self._map_source(row)

    def list_sources(self, library_slug: str, *, connection=None) -> list[SystemsSourceRecord]:
        rows = (connection if connection is not None else get_db()).execute(
            """
            SELECT *
            FROM systems_sources
            WHERE library_slug = ?
            ORDER BY title ASC, source_id ASC
            """,
            (library_slug,),
        ).fetchall()
        return [self._map_source(row) for row in rows]

    def get_campaign_policy(self, campaign_slug: str, *, connection=None) -> CampaignSystemsPolicyRecord | None:
        row = (connection if connection is not None else get_db()).execute(
            """
            SELECT *
            FROM campaign_system_policies
            WHERE campaign_slug = ?
            """,
            (campaign_slug,),
        ).fetchone()
        return self._map_campaign_policy(row)

    def upsert_campaign_policy(
        self,
        campaign_slug: str,
        *,
        library_slug: str,
        status: str = "active",
        allow_dm_shared_core_entry_edits: bool | None = None,
        proprietary_acknowledged_at: str | None = None,
        proprietary_acknowledged_by_user_id: int | None = None,
        updated_by_user_id: int | None = None,
        commit: bool = True,
    ) -> CampaignSystemsPolicyRecord:
        existing = self.get_campaign_policy(campaign_slug)
        if existing is not None and existing.library_slug != library_slug:
            existing = None
        now = isoformat(utcnow())
        connection = get_db()
        connection.execute(
            """
            INSERT INTO campaign_system_policies (
                campaign_slug,
                library_slug,
                status,
                allow_dm_shared_core_entry_edits,
                proprietary_acknowledged_at,
                proprietary_acknowledged_by_user_id,
                created_at,
                updated_at,
                updated_by_user_id
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(campaign_slug) DO UPDATE SET
                library_slug = excluded.library_slug,
                status = excluded.status,
                allow_dm_shared_core_entry_edits = excluded.allow_dm_shared_core_entry_edits,
                proprietary_acknowledged_at = excluded.proprietary_acknowledged_at,
                proprietary_acknowledged_by_user_id = excluded.proprietary_acknowledged_by_user_id,
                updated_at = excluded.updated_at,
                updated_by_user_id = excluded.updated_by_user_id
            """,
            (
                campaign_slug,
                library_slug,
                status,
                int(allow_dm_shared_core_entry_edits) if allow_dm_shared_core_entry_edits is not None else (
                    int(existing.allow_dm_shared_core_entry_edits) if existing else 0
                ),
                proprietary_acknowledged_at if proprietary_acknowledged_at is not None else (
                    isoformat(existing.proprietary_acknowledged_at) if existing and existing.proprietary_acknowledged_at else None
                ),
                proprietary_acknowledged_by_user_id if proprietary_acknowledged_by_user_id is not None else (
                    existing.proprietary_acknowledged_by_user_id if existing else None
                ),
                isoformat(existing.created_at) if existing is not None else now,
                now,
                updated_by_user_id,
            ),
        )
        if commit:
            connection.commit()
        policy = self.get_campaign_policy(campaign_slug)
        if policy is None:
            raise RuntimeError("Failed to persist campaign systems policy.")
        return policy

    def get_campaign_enabled_source(
        self,
        campaign_slug: str,
        source_id: str, *, connection=None,) -> CampaignEnabledSourceRecord | None:
        row = (connection if connection is not None else get_db()).execute(
            """
            SELECT *
            FROM campaign_enabled_sources
            WHERE campaign_slug = ? AND source_id = ?
            """,
            (campaign_slug, source_id),
        ).fetchone()
        return self._map_campaign_enabled_source(row)

    def list_campaign_enabled_sources(self, campaign_slug: str, *, connection=None) -> list[CampaignEnabledSourceRecord]:
        rows = (connection if connection is not None else get_db()).execute(
            """
            SELECT *
            FROM campaign_enabled_sources
            WHERE campaign_slug = ?
            ORDER BY source_id ASC
            """,
            (campaign_slug,),
        ).fetchall()
        return [self._map_campaign_enabled_source(row) for row in rows]

    def upsert_campaign_enabled_source(
        self,
        campaign_slug: str,
        *,
        library_slug: str,
        source_id: str,
        is_enabled: bool,
        default_visibility: str,
        updated_by_user_id: int | None = None,
        commit: bool = True,
    ) -> CampaignEnabledSourceRecord:
        now = isoformat(utcnow())
        connection = get_db()
        connection.execute(
            """
            INSERT INTO campaign_enabled_sources (
                campaign_slug,
                library_slug,
                source_id,
                is_enabled,
                default_visibility,
                updated_at,
                updated_by_user_id
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(campaign_slug, source_id) DO UPDATE SET
                library_slug = excluded.library_slug,
                is_enabled = excluded.is_enabled,
                default_visibility = excluded.default_visibility,
                updated_at = excluded.updated_at,
                updated_by_user_id = excluded.updated_by_user_id
            """,
            (
                campaign_slug,
                library_slug,
                source_id,
                int(is_enabled),
                default_visibility,
                now,
                updated_by_user_id,
            ),
        )
        if commit:
            connection.commit()
        record = self.get_campaign_enabled_source(campaign_slug, source_id)
        if record is None:
            raise RuntimeError("Failed to persist campaign source policy.")
        return record

    def get_campaign_entry_override(
        self,
        campaign_slug: str,
        entry_key: str, *, connection=None,) -> CampaignEntryOverrideRecord | None:
        row = (connection if connection is not None else get_db()).execute(
            """
            SELECT *
            FROM campaign_entry_overrides
            WHERE campaign_slug = ? AND entry_key = ?
            """,
            (campaign_slug, entry_key),
        ).fetchone()
        return self._map_campaign_entry_override(row)

    def list_campaign_entry_overrides(
        self,
        campaign_slug: str,
        library_slug: str, *, connection=None,) -> list[CampaignEntryOverrideRecord]:
        rows = (connection if connection is not None else get_db()).execute(
            """
            SELECT *
            FROM campaign_entry_overrides
            WHERE campaign_slug = ?
              AND library_slug = ?
            ORDER BY entry_key ASC
            """,
            (campaign_slug, library_slug),
        ).fetchall()
        records: list[CampaignEntryOverrideRecord] = []
        for row in rows:
            record = self._map_campaign_entry_override(row)
            if record is not None:
                records.append(record)
        return records

    def upsert_campaign_entry_override(
        self,
        campaign_slug: str,
        *,
        library_slug: str,
        entry_key: str,
        visibility_override: str | None,
        is_enabled_override: bool | None,
        updated_by_user_id: int | None = None,
        commit: bool = True,
    ) -> CampaignEntryOverrideRecord:
        now = isoformat(utcnow())
        connection = get_db()
        connection.execute(
            """
            INSERT INTO campaign_entry_overrides (
                campaign_slug,
                library_slug,
                entry_key,
                visibility_override,
                is_enabled_override,
                updated_at,
                updated_by_user_id
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(campaign_slug, entry_key) DO UPDATE SET
                library_slug = excluded.library_slug,
                visibility_override = excluded.visibility_override,
                is_enabled_override = excluded.is_enabled_override,
                updated_at = excluded.updated_at,
                updated_by_user_id = excluded.updated_by_user_id
            """,
            (
                campaign_slug,
                library_slug,
                entry_key,
                visibility_override,
                None if is_enabled_override is None else int(is_enabled_override),
                now,
                updated_by_user_id,
            ),
        )
        if commit:
            connection.commit()
        record = self.get_campaign_entry_override(campaign_slug, entry_key)
        if record is None:
            raise RuntimeError("Failed to persist campaign entry override.")
        return record

    def get_entry(self, library_slug: str, entry_key: str, *, connection=None) -> SystemsEntryRecord | None:
        row = (connection if connection is not None else get_db()).execute(
            """
            SELECT *
            FROM systems_entries
            WHERE library_slug = ? AND entry_key = ?
            """,
            (library_slug, entry_key),
        ).fetchone()
        return self._map_entry(row)

    def monster_reference_candidates(
        self, campaign_slug: str, library_slug: str, entry_keys: set[str], *, check_slug_access: bool,
    ):
        for batch in batched(sorted(entry_keys), 128):
            placeholders = ", ".join("?" for _ in batch)
            yield from get_db().execute(
                f"""
                SELECT entry.entry_key, entry.source_id, override.library_slug AS override_library,
                       override.is_enabled_override,
                       access_entry.source_id AS access_source_id, access_entry.entry_type AS access_entry_type,
                       access_override.is_enabled_override AS access_enabled,
                       access_override.visibility_override AS access_visibility
                FROM systems_entries AS entry
                LEFT JOIN campaign_entry_overrides AS override
                  ON override.campaign_slug = ? AND override.entry_key = entry.entry_key
                LEFT JOIN systems_entries AS access_entry
                  ON ? AND access_entry.library_slug = entry.library_slug
                   AND access_entry.slug = trim(entry.slug, ?)
                LEFT JOIN campaign_entry_overrides AS access_override
                  ON access_override.campaign_slug = ? AND access_override.entry_key = access_entry.entry_key
                WHERE entry.library_slug = ? AND entry.entry_type = 'monster'
                  AND entry.entry_key IN ({placeholders})
                """,
                (campaign_slug, check_slug_access, _ENTRY_IDENTITY_WHITESPACE, campaign_slug, library_slug, *batch),
            ).fetchall()

    def get_entry_seed_metadata(self, library_slug: str, entry_key: str, *, connection=None) -> dict[str, str] | None:
        """Read a seed sentinel without loading or rendering its content."""
        row = (connection if connection is not None else get_db()).execute(
            """
            SELECT source_id, metadata_json
            FROM systems_entries
            WHERE library_slug = ? AND entry_key = ?
            """,
            (library_slug, entry_key),
        ).fetchone()
        if row is None:
            return None
        metadata = self._load_json_object(row["metadata_json"])
        return {
            "source_id": str(row["source_id"]),
            "seed_version": str(metadata.get("seed_version") or ""),
        }

    def get_entry_by_slug(self, library_slug: str, slug: str, *, connection=None) -> SystemsEntryRecord | None:
        row = (connection if connection is not None else get_db()).execute(
            """
            SELECT *
            FROM systems_entries
            WHERE library_slug = ? AND slug = ?
            """,
            (library_slug, slug),
        ).fetchone()
        return self._map_entry(row)

    def get_entry_by_identity(
        self,
        library_slug: str,
        source_id: str,
        entry_key: str, *, connection=None,) -> SystemsEntryRecord | None:
        """Resolve the full canonical Systems identity without fallback matching."""

        row = (connection if connection is not None else get_db()).execute(
            """
            SELECT *
            FROM systems_entries
            WHERE library_slug = ? AND source_id = ? AND entry_key = ?
            """,
            (library_slug, source_id, entry_key),
        ).fetchone()
        return self._map_entry(row)

    def mechanics_impact_metadata_snapshot(self, library_slug: str) -> str:
        """Return a compact revision binding without loading entry bodies."""

        return self._mechanics_impact_snapshot(library_slug, self.get_durable_revision())

    @staticmethod
    def _mechanics_impact_snapshot(library_slug: str, revision: str) -> str:
        payload = f"{library_slug}\n{revision}"
        from hashlib import sha256

        return sha256(payload.encode("utf-8")).hexdigest()

    def mechanics_impact_identity_at_snapshot(
        self, library_slug: str, row_id: int, snapshot: str,
    ) -> tuple[str, str] | None:
        row = get_db().execute(
            """SELECT e.source_id, e.entry_key, r.token
               FROM systems_entries AS e CROSS JOIN systems_revision AS r
               WHERE e.library_slug = ? AND e.id = ? AND r.singleton = 1""",
            (library_slug, row_id),
        ).fetchone()
        if row is None or self._mechanics_impact_snapshot(library_slug, row["token"]) != snapshot:
            return None
        return row["source_id"], row["entry_key"]

    def scan_mechanics_impact_metadata(
        self,
        library_slug: str,
        *,
        after: tuple[int, str, str, int] | None = None,
        limit: int = 50,
        with_snapshot: bool = False,
    ) -> tuple[list[object], bool] | tuple[list[object], bool, str]:
        """Read one bounded, metadata-only, attention-ordered queue window."""

        from .mechanics_impact import (
            MECHANICS_IMPACT_QUEUE_SCAN_LIMIT,
            MechanicsImpactIdentity,
            MechanicsImpactMetadataRow,
            mechanics_impact_queue_rank,
        )

        page_limit = min(max(int(limit), 1), 50)
        scan_limit = min(page_limit + 1, MECHANICS_IMPACT_QUEUE_SCAN_LIMIT)
        connection = get_db()
        _source_read_function_registrar(connection, "cpw_mechanics_impact_rank", 1, deterministic=True)(
            "cpw_mechanics_impact_rank", 1,
            lambda raw: mechanics_impact_queue_rank(self._load_json_object(raw)),
            deterministic=True,
        )
        parameters: list[object] = [library_slug]
        seek_clause = ""
        if after is not None:
            seek_clause = (
                " AND (attention_rank > ? "
                "OR (attention_rank = ? AND source_id > ? COLLATE BINARY) "
                "OR (attention_rank = ? AND source_id = ? AND entry_key > ? COLLATE BINARY) "
                "OR (attention_rank = ? AND source_id = ? AND entry_key = ? AND id > ?))"
            )
            rank, source_id, entry_key, row_id = after
            parameters.extend(
                [
                    rank,
                    rank,
                    source_id,
                    rank,
                    source_id,
                    entry_key,
                    rank,
                    source_id,
                    entry_key,
                    row_id,
                ]
            )
        parameters.append(scan_limit)
        rows = connection.execute(
            f"""
            WITH ranked AS MATERIALIZED (
                SELECT id, cpw_mechanics_impact_rank(metadata_json) AS attention_rank
                FROM systems_entries WHERE library_slug = ?
            )
            SELECT mechanics_queue.*, revision.token AS revision_token
            FROM systems_revision AS revision
            LEFT JOIN (
            SELECT *
            FROM (
                SELECT id, library_slug, source_id, entry_key, entry_type, slug,
                       metadata_json, updated_at, attention_rank
                FROM ranked JOIN systems_entries USING(id)
            ) AS mechanics_queue
            WHERE attention_rank IS NOT NULL{seek_clause}
            ORDER BY attention_rank ASC,
                     source_id COLLATE BINARY ASC,
                     entry_key COLLATE BINARY ASC,
                     id ASC
            LIMIT ?
            ) AS mechanics_queue ON 1 = 1
            WHERE revision.singleton = 1
            ORDER BY mechanics_queue.attention_rank ASC,
                     mechanics_queue.source_id COLLATE BINARY ASC,
                     mechanics_queue.entry_key COLLATE BINARY ASC,
                     mechanics_queue.id ASC
            """,
            tuple(parameters),
        ).fetchall()
        snapshot = self._mechanics_impact_snapshot(library_slug, rows[0]["revision_token"])
        rows = [row for row in rows if row["id"] is not None]
        has_more = len(rows) > page_limit
        selected = rows[:page_limit]
        records: list[object] = []
        for row in selected:
            records.append(
                MechanicsImpactMetadataRow(
                    row_id=int(row["id"]),
                    attention_rank=int(row["attention_rank"]),
                    identity=MechanicsImpactIdentity(
                        library_slug=str(row["library_slug"]),
                        source_id=str(row["source_id"]),
                        entry_key=str(row["entry_key"]),
                    ),
                    entry_type=str(row["entry_type"]),
                    slug=str(row["slug"]),
                    metadata=self._load_json_object(row["metadata_json"]),
                    updated_at=parse_timestamp(row["updated_at"]) or utcnow(),
                )
            )
        if with_snapshot:
            return records, has_more, snapshot
        return records, has_more

    def resolve_source_health_targets(
        self,
        campaign_slug: str,
        *,
        campaign_library_slug: str,
        campaign_system_code: str,
        references: tuple[SourceHealthReference, ...],
        default_source_policy: dict[str, tuple[bool, str]] | None = None,
        can_view_private: bool = False,
    ) -> dict[SourceHealthReference, SourceHealthResolution]:
        """Resolve exact identities, including disabled rows, in one metadata-only query."""

        systems_references = tuple(
            reference
            for reference in references
            if reference.target_kind == "systems" and reference.has_exact_locator()
        )
        if not systems_references:
            return {}
        library_slugs = sorted(
            {
                reference.library_slug or campaign_library_slug
                for reference in systems_references
                if reference.library_slug or campaign_library_slug
            }
        )
        entry_keys = sorted({reference.entry_key for reference in systems_references if reference.entry_key})
        slugs = sorted({reference.slug for reference in systems_references if reference.slug})
        rule_keys = sorted(
            {
                _normalize_source_health_rule_key(reference.rule_key)
                for reference in systems_references
                if _normalize_source_health_rule_key(reference.rule_key)
            }
        )
        if not library_slugs or not (entry_keys or slugs or rule_keys):
            return {reference: SourceHealthResolution() for reference in systems_references}

        library_placeholders = ", ".join("?" for _ in library_slugs)
        identity_clauses: list[str] = []
        identity_parameters: list[object] = []
        if entry_keys:
            placeholders = ", ".join("?" for _ in entry_keys)
            identity_clauses.append(f"systems_entries.entry_key IN ({placeholders})")
            identity_parameters.extend(entry_keys)
        if slugs:
            placeholders = ", ".join("?" for _ in slugs)
            identity_clauses.append(f"systems_entries.slug IN ({placeholders})")
            identity_parameters.extend(slugs)
        if rule_keys:
            placeholders = ", ".join("?" for _ in rule_keys)
            identity_clauses.append(
                "(systems_entries.source_id = 'RULES' "
                "AND systems_entries.entry_type = 'rule' "
                f"AND json_extract(systems_entries.metadata_json, '$.rule_key') IN ({placeholders}))"
            )
            identity_parameters.extend(rule_keys)

        rows = get_db().execute(
            f"""
            SELECT
                systems_entries.library_slug,
                systems_entries.source_id,
                systems_entries.entry_key,
                systems_entries.entry_type,
                systems_entries.slug,
                systems_entries.metadata_json,
                systems_libraries.system_code,
                systems_libraries.status AS library_status,
                systems_sources.status AS source_status,
                campaign_system_policies.status AS policy_status,
                campaign_enabled_sources.is_enabled AS configured_source_enabled,
                campaign_enabled_sources.default_visibility AS configured_visibility,
                campaign_entry_overrides.is_enabled_override AS entry_enabled_override,
                campaign_entry_overrides.visibility_override AS entry_visibility_override
            FROM systems_entries
            JOIN systems_libraries
              ON systems_libraries.library_slug = systems_entries.library_slug
            JOIN systems_sources
              ON systems_sources.library_slug = systems_entries.library_slug
             AND systems_sources.source_id = systems_entries.source_id
            LEFT JOIN campaign_system_policies
              ON campaign_system_policies.campaign_slug = ?
             AND campaign_system_policies.library_slug = systems_entries.library_slug
            LEFT JOIN campaign_enabled_sources
              ON campaign_enabled_sources.campaign_slug = ?
             AND campaign_enabled_sources.library_slug = systems_entries.library_slug
             AND campaign_enabled_sources.source_id = systems_entries.source_id
            LEFT JOIN campaign_entry_overrides
              ON campaign_entry_overrides.campaign_slug = ?
             AND campaign_entry_overrides.library_slug = systems_entries.library_slug
             AND campaign_entry_overrides.entry_key = systems_entries.entry_key
            WHERE systems_entries.library_slug IN ({library_placeholders})
              AND ({' OR '.join(identity_clauses)})
            ORDER BY systems_entries.library_slug ASC,
                     systems_entries.entry_key ASC,
                     systems_entries.id ASC
            """,
            (
                campaign_slug,
                campaign_slug,
                campaign_slug,
                *library_slugs,
                *identity_parameters,
            ),
        ).fetchall()
        default_policy = dict(default_source_policy or {})
        candidates: list[tuple[sqlite3.Row, dict[str, Any], str]] = []
        for row in rows:
            try:
                metadata = json.loads(str(row["metadata_json"] or "{}"))
            except json.JSONDecodeError:
                metadata = {}
            if not isinstance(metadata, dict):
                metadata = {}
            candidates.append(
                (
                    row,
                    metadata,
                    _normalize_source_health_rule_key(metadata.get("rule_key")),
                )
            )

        def candidate_is_accessible(
            candidate: tuple[sqlite3.Row, dict[str, Any], str],
        ) -> bool:
            row = candidate[0]
            source_id = str(row["source_id"] or "").strip()
            _fallback_enabled, fallback_visibility = default_policy.get(
                source_id,
                (False, "private"),
            )
            visibility = str(
                row["entry_visibility_override"]
                or row["configured_visibility"]
                or fallback_visibility
                or "private"
            ).strip().lower()
            return bool(can_view_private or visibility != "private")

        resolutions: dict[SourceHealthReference, SourceHealthResolution] = {}
        for reference in systems_references:
            expected_library = reference.library_slug or campaign_library_slug
            expected_rule_key = _normalize_source_health_rule_key(reference.rule_key)
            matches = [
                candidate
                for candidate in candidates
                if str(candidate[0]["library_slug"]) == expected_library
                and (
                    (reference.entry_key and str(candidate[0]["entry_key"]) == reference.entry_key)
                    or (reference.slug and str(candidate[0]["slug"]) == reference.slug)
                    or (
                        expected_rule_key
                        and str(candidate[0]["source_id"] or "").strip().upper() == "RULES"
                        and str(candidate[0]["entry_type"] or "").strip().lower() == "rule"
                        and candidate[2] == expected_rule_key
                    )
                )
            ]
            identities = {
                (str(candidate[0]["library_slug"]), str(candidate[0]["entry_key"]))
                for candidate in matches
            }
            if len(identities) > 1:
                resolutions[reference] = SourceHealthResolution(
                    ambiguous=True,
                    contains_inaccessible=any(
                        not candidate_is_accessible(candidate)
                        for candidate in matches
                    ),
                )
                continue
            if not matches:
                resolutions[reference] = SourceHealthResolution()
                continue
            row, metadata, row_rule_key = matches[0]
            locator_conflict = bool(
                (reference.entry_key and reference.entry_key != str(row["entry_key"]))
                or (reference.slug and reference.slug != str(row["slug"]))
                or (
                    expected_rule_key
                    and (
                        expected_rule_key != row_rule_key
                        or str(row["source_id"] or "").strip().upper() != "RULES"
                        or str(row["entry_type"] or "").strip().lower() != "rule"
                    )
                )
                or (
                    reference.source_id
                    and reference.source_id != str(row["source_id"] or "").strip().upper()
                )
            )
            if locator_conflict:
                resolutions[reference] = SourceHealthResolution(
                    ambiguous=True,
                    contains_inaccessible=not candidate_is_accessible(matches[0]),
                )
                continue

            source_id = str(row["source_id"] or "").strip()
            fallback_enabled, fallback_visibility = default_policy.get(
                source_id,
                (False, "private"),
            )
            configured_enabled = row["configured_source_enabled"]
            source_enabled = (
                bool(configured_enabled)
                if configured_enabled is not None
                else bool(fallback_enabled)
            )
            visibility = str(
                row["entry_visibility_override"]
                or row["configured_visibility"]
                or fallback_visibility
                or "private"
            ).strip().lower()
            enabled = bool(
                str(row["library_status"] or "").strip() == "active"
                and str(row["source_status"] or "").strip() == "active"
                and str(row["policy_status"] or "active").strip() == "active"
                and source_enabled
                and row["entry_enabled_override"] is not False
                and row["entry_enabled_override"] != 0
            )
            review_status = str(
                metadata.get("campaign_item_mechanics_review_status")
                or metadata.get("review_status")
                or ""
            ).strip().lower().replace("-", "_")
            support_state = str(
                metadata.get("campaign_item_mechanics_support_state")
                or metadata.get("support_state")
                or metadata.get("xianxia_support_state")
                or ""
            ).strip().lower().replace("-", "_")
            review_blocked = bool(
                review_status in {"draft", "pending", "manual_review", "blocked", "rejected"}
                or support_state in {"unsupported", "needs_implementation", "manual_review", "blocked", "rejected"}
            )
            target_version = str(
                metadata.get("source_version")
                or metadata.get("version")
                or metadata.get("seed_version")
                or ""
            ).strip()
            version_scheme = str(metadata.get("version_scheme") or "").strip()
            library_slug = str(row["library_slug"])
            entry_key = str(row["entry_key"])
            target = SourceHealthTarget(
                target_kind="systems",
                canonical_identity=f"{library_slug}:{entry_key}",
                system_code=str(row["system_code"] or ""),
                target_type=str(row["entry_type"] or ""),
                source_id=source_id,
                enabled=enabled,
                accessible=bool(can_view_private or visibility != "private"),
                review_blocked=review_blocked,
                wrong_system=bool(
                    library_slug != campaign_library_slug
                    or str(row["system_code"] or "") != campaign_system_code
                ),
                target_version=target_version,
                version_scheme=version_scheme,
                destination=f"/campaigns/{campaign_slug}/systems/entries/{str(row['slug'])}",
            )
            resolutions[reference] = SourceHealthResolution(
                targets=(target,),
                policy_destination=f"/campaigns/{campaign_slug}/systems/control-panel",
            )
        return resolutions

    def get_entry_preimage(self, library_slug: str, entry_slug: str) -> dict[str, Any] | None:
        """Return the exact stored row for administrative compare-and-swap."""
        row = get_db().execute(
            "SELECT * FROM systems_entries WHERE library_slug = ? AND slug = ?",
            (library_slug, entry_slug),
        ).fetchone()
        return dict(row) if row is not None else None

    def get_shared_editor_entry(self, library_slug: str, entry_slug: str):
        """Map the exact row the shared editor will sign and display."""
        row = self._get_shared_management_entry_row(library_slug, entry_slug, by_slug=True)
        if row is None:
            return None, None
        preimage = dict(row)
        preimage.pop("management_license_class")
        return self._map_entry(preimage), preimage

    def list_item_metadata_backfill_rows(self, source_ids, *, limit, offset, connection):
        """Validate stored metadata before ordinary entry mapping can lose evidence."""
        rows = self._list_entry_rows(
            DND_5E_SYSTEM_CODE, source_ids=source_ids, entry_type="item",
            limit=limit, offset=offset, connection=connection,
        )

        def unique_keys(pairs):
            result = dict(pairs)
            if len(result) != len(pairs):
                raise ValueError("Stored item metadata has duplicate keys.")
            return result

        results = []
        for row in rows:
            raw = row["metadata_json"]
            entry = None
            if type(raw) is str:
                try:
                    metadata = json.loads(raw, object_pairs_hook=unique_keys)
                    if type(metadata) is dict:
                        json.dumps(metadata, allow_nan=False)
                        entry = self._map_entry(row)
                except (ValueError, TypeError, RecursionError):
                    pass
            results.append((row["entry_key"], entry, raw))
        return results

    def write_item_metadata_backfill(
        self, entry: SystemsEntryRecord, metadata: dict[str, Any], *, preimage: str, connection,
    ) -> None:
        """Update only metadata on the exact item observed by the reserved scan."""
        if not connection.in_transaction:
            raise ValueError("DND-5E metadata backfill requires a reserved scan.")
        row = connection.execute(
            """UPDATE systems_entries SET metadata_json = ?, updated_at = ?
               WHERE id = ? AND library_slug = ? AND source_id = ? AND entry_key = ?
                 AND entry_type = 'item' AND metadata_json = ?""",
            (json.dumps(metadata, sort_keys=True, allow_nan=False), isoformat(utcnow()), entry.id,
             DND_5E_SYSTEM_CODE, entry.source_id, entry.entry_key, preimage),
        )
        if row.rowcount != 1:
            raise ValueError("DND-5E item identity changed during metadata backfill.")

    def upsert_entry(
        self,
        library_slug: str,
        source_id: str,
        *,
        entry_key: str,
        entry_type: str,
        slug: str,
        title: str,
        source_page: str = "",
        source_path: str = "",
        search_text: str = "",
        player_safe_default: bool = False,
        dm_heavy: bool = False,
        metadata: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
        rendered_html: str = "",
        commit: bool = True,
    ) -> SystemsEntryRecord:
        normalized_entry_key = str(entry_key or "").strip()
        if not normalized_entry_key:
            raise ValueError("Systems entries need an entry key.")
        existing = self.get_entry(library_slug, normalized_entry_key)
        now = isoformat(utcnow())
        created_at = isoformat(existing.created_at) if existing is not None else now
        sanitized_body = sanitize_nested_html_fields(body or {})
        sanitized_rendered_html = sanitize_rich_html(rendered_html)
        connection = get_db()
        connection.execute(
            """
            INSERT INTO systems_entries (
                library_slug,
                source_id,
                entry_key,
                entry_type,
                slug,
                title,
                source_page,
                source_path,
                search_text,
                player_safe_default,
                dm_heavy,
                metadata_json,
                body_json,
                rendered_html,
                created_at,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(library_slug, entry_key) DO UPDATE SET
                source_id = excluded.source_id,
                entry_type = excluded.entry_type,
                slug = excluded.slug,
                title = excluded.title,
                source_page = excluded.source_page,
                source_path = excluded.source_path,
                search_text = excluded.search_text,
                player_safe_default = excluded.player_safe_default,
                dm_heavy = excluded.dm_heavy,
                metadata_json = excluded.metadata_json,
                body_json = excluded.body_json,
                rendered_html = excluded.rendered_html,
                updated_at = excluded.updated_at
            """,
            (
                library_slug,
                source_id,
                normalized_entry_key,
                str(entry_type),
                str(slug),
                str(title),
                str(source_page or ""),
                str(source_path or ""),
                str(search_text or ""),
                int(bool(player_safe_default)),
                int(bool(dm_heavy)),
                json.dumps(metadata or {}, sort_keys=True),
                json.dumps(sanitized_body, sort_keys=True),
                sanitized_rendered_html,
                created_at,
                now,
            ),
        )
        if commit:
            connection.commit()
        entry = self.get_entry(library_slug, normalized_entry_key)
        if entry is None:
            raise RuntimeError("Failed to persist systems entry.")
        return entry

    def record_shared_entry_edit_event(
        self,
        *,
        campaign_slug: str,
        library_slug: str,
        source_id: str,
        entry_key: str,
        entry_slug: str,
        original_source_identity: dict[str, Any],
        edited_fields: list[str],
        actor_user_id: int | None,
        audit_event_type: str,
        audit_metadata: dict[str, Any],
        commit: bool = True,
    ) -> SystemsSharedEntryEditEventRecord:
        now = isoformat(utcnow())
        connection = get_db()
        cursor = connection.execute(
            """
            INSERT INTO systems_shared_entry_edit_events (
                campaign_slug,
                library_slug,
                source_id,
                entry_key,
                entry_slug,
                original_source_identity_json,
                edited_fields_json,
                actor_user_id,
                audit_event_type,
                audit_metadata_json,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(campaign_slug),
                str(library_slug),
                str(source_id),
                str(entry_key),
                str(entry_slug),
                json.dumps(original_source_identity or {}, sort_keys=True),
                json.dumps([str(field) for field in edited_fields], sort_keys=True),
                actor_user_id,
                str(audit_event_type),
                json.dumps(audit_metadata or {}, sort_keys=True),
                now,
            ),
        )
        if commit:
            connection.commit()
        event = self.get_shared_entry_edit_event(int(cursor.lastrowid))
        if event is None:
            raise RuntimeError("Failed to persist shared Systems entry edit event.")
        return event

    def get_shared_entry_edit_event(self, event_id: int) -> SystemsSharedEntryEditEventRecord | None:
        row = get_db().execute(
            """
            SELECT *
            FROM systems_shared_entry_edit_events
            WHERE id = ?
            """,
            (event_id,),
        ).fetchone()
        return self._map_shared_entry_edit_event(row)

    def list_entries_for_source(
        self,
        library_slug: str,
        source_id: str,
        *,
        entry_type: str | None = None,
        query: str = "",
        limit: int | None = None,
        offset: int = 0, connection=None,) -> list[SystemsEntryRecord]:
        normalized_query = query.strip().lower()
        parameters: list[Any] = [library_slug, source_id]
        apply_post_sort_limit = entry_type == "book" and (limit is not None or offset != 0)
        entry_type_clause = ""
        if entry_type:
            entry_type_clause = " AND entry_type = ?"
            parameters.append(entry_type)
        query_clause, query_parameters = self._build_entry_search_clause(
            normalized_query,
            include_source_id=False,
        )
        parameters.extend(query_parameters)
        limit_clause = ""
        if limit is not None and not apply_post_sort_limit:
            limit_clause = " LIMIT ? OFFSET ?"
            parameters.extend([limit, offset])
        rows = (connection if connection is not None else get_db()).execute(
            f"""
            SELECT *
            FROM systems_entries
            WHERE library_slug = ? AND source_id = ?{entry_type_clause}{query_clause}
            ORDER BY title ASC, id ASC
            {limit_clause}
            """,
            tuple(parameters),
        ).fetchall()
        entries = self._sort_entries_for_source_browse([self._map_entry(row) for row in rows])
        if apply_post_sort_limit:
            end = None if limit is None else offset + limit
            return entries[offset:end]
        return entries


    def list_owned_campaign_custom_entries(
        self, campaign_slug: str, library_slug: str, unambiguous_source_id: str | None,
        *, entry_slug: str | None = None, entry_key: str | None = None, entry_type: str | None = None,
    ) -> dict[str, list[SystemsEntryRecord]]:
        rows = self._owned_campaign_custom_entry_rows(
            campaign_slug, library_slug, unambiguous_source_id,
            entry_slug=entry_slug, entry_key=entry_key, entry_type=entry_type,
        )
        grouped: dict[str, list[SystemsEntryRecord]] = {}
        for row in rows:
            grouped.setdefault(row["source_id"], []).append(self._map_entry(row))
        return {source_id: self._sort_entries_for_source_browse(entries) for source_id, entries in grouped.items()}

    def count_owned_campaign_custom_entries(
        self, campaign_slug: str, library_slug: str, unambiguous_source_id: str | None, source_id: str,
    ) -> int:
        return sum(1 for _ in self._owned_campaign_custom_entry_rows(
            campaign_slug, library_slug, unambiguous_source_id, source_id=source_id, identity_only=True,
        ))

    def _owned_campaign_custom_entry_rows(
        self, campaign_slug, library_slug, unambiguous_source_id, *,
        entry_slug=None, entry_key=None, entry_type=None, source_id=None, identity_only=False,
    ):
        predicate = ""
        filters = []
        for column, value in (("slug", entry_slug), ("entry_key", entry_key), ("entry_type", entry_type),
                              ("source_id", source_id)):
            if value is not None:
                predicate += f" AND entry.{column} = ?"
                filters.append(value)
        columns = "entry.library_slug, entry.entry_key" if identity_only else "entry.*"
        rows = get_db().execute(
            f"""
            SELECT {columns}
            FROM systems_entries AS entry
            JOIN systems_sources AS source USING (library_slug, source_id)
            WHERE entry.library_slug = ? AND lower(trim(source.license_class, ?)) = 'custom_campaign'
            AND CASE WHEN json_valid(entry.metadata_json) THEN
                json_type(entry.metadata_json) = 'object'
                AND NOT EXISTS (
                    SELECT 1 FROM json_each(entry.metadata_json) AS owner
                    WHERE owner.key = 'custom_campaign_slug' AND (
                        owner.type NOT IN ('text', 'null') OR
                        (owner.type = 'text' AND trim(owner.value, ?) NOT IN ('', ?))
                    )
                )
                AND (entry.source_id = ? OR EXISTS (
                    SELECT 1 FROM json_each(entry.metadata_json) AS owner
                    WHERE owner.key = 'custom_campaign_slug' AND owner.type = 'text' AND trim(owner.value, ?) = ?
                ))
            ELSE 0 END{predicate}
            ORDER BY entry.title ASC, entry.id ASC
            """,
            (library_slug, _ENTRY_IDENTITY_WHITESPACE, _ENTRY_IDENTITY_WHITESPACE, campaign_slug,
             unambiguous_source_id, _ENTRY_IDENTITY_WHITESPACE, campaign_slug, *filters),
        ).fetchall()
        for row in rows:
            owner = campaign_custom_entry_key_owner(row["library_slug"], row["entry_key"])
            if owner is None or owner == campaign_slug:
                yield row

    def get_shared_management_entry(self, library_slug: str, entry_key: str) -> SystemsEntryRecord | None:
        return self._map_entry(self._get_shared_management_entry_row(library_slug, entry_key))

    def _get_shared_management_entry_row(self, library_slug, identifier, *, by_slug=False):
        field = "slug" if by_slug else "entry_key"
        row = get_db().execute(
            f"""
            SELECT entry.*, source.license_class AS management_license_class
            FROM systems_entries AS entry
            JOIN systems_sources AS source USING (library_slug, source_id)
            WHERE entry.library_slug = ? AND entry.{field} = ?
              AND {_SHARED_MANAGEMENT_ENTRY_FILTER}
            """,
            (library_slug, identifier, *_shared_management_entry_parameters(library_slug)),
        ).fetchone()
        if row is not None and (
            row["management_license_class"].strip().lower() == "custom_campaign"
            or is_reserved_custom_source_id(row["source_id"])
        ):
            return None
        return row

    def count_shared_management_entries(self, campaign_slug: str, library_slug: str, source_id: str) -> int:
        row = get_db().execute(
            f"""
            SELECT COUNT(*) AS count
            FROM systems_entries AS entry
            LEFT JOIN campaign_entry_overrides AS override
              ON override.campaign_slug = ?
             AND override.library_slug = entry.library_slug
             AND override.entry_key = entry.entry_key
            WHERE entry.library_slug = ? AND entry.source_id = ?
              AND COALESCE(override.is_enabled_override, 1) != 0
              AND {_SHARED_MANAGEMENT_ENTRY_FILTER}
            """,
            (campaign_slug, library_slug, source_id, *_shared_management_entry_parameters(library_slug)),
        ).fetchone()
        return int(row["count"])

    def get_source_browse_identity_for_slug(self, library_slug: str, slug: str) -> sqlite3.Row | None:
        return get_db().execute(
            "SELECT source_id, entry_type, entry_key FROM systems_entries WHERE library_slug=? AND slug=?",
            (library_slug, slug),
        ).fetchone()

    def list_campaign_source_browse_rows(
        self, campaign_slug: str, library_slug: str, source_id: str, *, entry_type: str | None,
    ) -> list[sqlite3.Row]:
        """Return entry identities and policy inputs without loading entry content."""
        parameters = [campaign_slug, library_slug, source_id]
        entry_type_clause = ""
        if entry_type is not None:
            entry_type_clause = " AND entry.entry_type = ?"
            parameters.append(entry_type)
        return get_db().execute(
            f"""
            SELECT entry.id, entry.slug, entry.entry_key, entry.entry_type,
                   overrides.library_slug AS override_library,
                   overrides.is_enabled_override, overrides.visibility_override
            FROM systems_entries AS entry
            LEFT JOIN campaign_entry_overrides AS overrides
              ON overrides.campaign_slug = ?
             AND overrides.entry_key = entry.entry_key
            WHERE entry.library_slug = ? AND entry.source_id = ?{entry_type_clause}
              AND COALESCE(CASE WHEN overrides.library_slug = entry.library_slug
                                THEN overrides.is_enabled_override END, 1) != 0
            """,
            parameters,
        ).fetchall()

    def _campaign_source_entry_selection(
        self, campaign_slug: str, library_slug: str, source_id: str, *,
        entry_type: str | None, query: str, entry_ids: list[int] | None,
    ) -> tuple[str, tuple[Any, ...]]:
        normalized_query = query.strip().lower()
        parameters: list[Any] = [campaign_slug, library_slug, source_id]
        entry_type_clause = ""
        if entry_type:
            entry_type_clause = " AND systems_entries.entry_type = ?"
            parameters.append(entry_type)
        selection_clause = ""
        if entry_ids is not None:
            if not entry_ids:
                return "", ()
            selection_clause = " AND systems_entries.id IN (SELECT value FROM json_each(?))"
            parameters.append(json.dumps(entry_ids))
        query_clause, query_parameters = self._build_entry_search_clause(
            normalized_query,
            include_source_id=False,
        )
        parameters.extend(query_parameters)
        return f"""
            FROM systems_entries
            LEFT JOIN campaign_entry_overrides
              ON campaign_entry_overrides.campaign_slug = ?
             AND campaign_entry_overrides.library_slug = systems_entries.library_slug
             AND campaign_entry_overrides.entry_key = systems_entries.entry_key
            WHERE systems_entries.library_slug = ?
              AND systems_entries.source_id = ?{entry_type_clause}{selection_clause}{query_clause}
              AND COALESCE(campaign_entry_overrides.is_enabled_override, 1) != 0
        """, tuple(parameters)

    def list_source_category_entry_ids(
        self, campaign_slug: str, library_slug: str, source_id: str, *,
        entry_type: str, query: str, entry_ids: list[int],
        book_sort_key: Callable[[dict[str, Any], str, str, int], tuple[int, int, int, int, str, int]],
    ) -> list[int]:
        """Order the visible matches without loading full entry bodies."""
        selection, parameters = self._campaign_source_entry_selection(
            campaign_slug, library_slug, source_id, entry_type=entry_type, query=query, entry_ids=entry_ids,
        )
        if not selection:
            return []
        fields = "systems_entries.id"
        if entry_type == "book":
            fields += ", systems_entries.title, systems_entries.source_page, systems_entries.metadata_json"
        rows = get_db().execute(
            f"SELECT {fields} {selection} ORDER BY systems_entries.title ASC, systems_entries.id ASC",
            parameters,
        ).fetchall()
        if entry_type == "book":
            rows.sort(key=lambda row: book_sort_key(
                self._load_json_object(row["metadata_json"]), str(row["source_page"] or ""),
                str(row["title"]), int(row["id"]),
            ))
        return [int(row["id"]) for row in rows]

    def list_source_reference_entries(
        self, campaign_slug: str, library_slug: str, source_id: str, *, entry_ids: list[int],
    ) -> list[RulesReferenceEntry]:
        """Read search and result-card metadata for the caller's selected IDs."""
        selection, parameters = self._campaign_source_entry_selection(
            campaign_slug, library_slug, source_id, entry_type=None, query="", entry_ids=entry_ids,
        )
        if not selection:
            return []
        rows = get_db().execute(
            f"""
            SELECT systems_entries.id, systems_entries.source_id, systems_entries.entry_type,
                   systems_entries.slug, systems_entries.title, systems_entries.source_page,
                   systems_entries.metadata_json
            {selection}
            """,
            parameters,
        ).fetchall()
        return [
            RulesReferenceEntry(
                id=int(row["id"]), source_id=str(row["source_id"]), entry_type=str(row["entry_type"]),
                slug=str(row["slug"]), title=str(row["title"]), source_page=str(row["source_page"] or ""),
                metadata=self._load_json_object(row["metadata_json"]),
            )
            for row in rows
        ]

    def list_entries_for_campaign_source(
        self,
        campaign_slug: str,
        library_slug: str,
        source_id: str,
        *,
        entry_type: str | None = None,
        query: str = "",
        limit: int | None = None,
        offset: int = 0, connection=None,
        entry_ids: list[int] | None = None,
    ) -> list[SystemsEntryRecord]:
        selection, parameters = self._campaign_source_entry_selection(
            campaign_slug, library_slug, source_id, entry_type=entry_type, query=query, entry_ids=entry_ids,
        )
        if not selection:
            return []
        apply_post_sort_limit = entry_type == "book" and (limit is not None or offset != 0)
        limit_clause = ""
        if limit is not None and not apply_post_sort_limit:
            limit_clause = " LIMIT ? OFFSET ?"
            parameters = (*parameters, limit, offset)
        rows = (connection if connection is not None else get_db()).execute(
            f"""
            SELECT systems_entries.* {selection}
            ORDER BY systems_entries.title ASC, systems_entries.id ASC
            {limit_clause}
            """,
            parameters,
        ).fetchall()
        entries = self._sort_entries_for_source_browse([self._map_entry(row) for row in rows])
        if apply_post_sort_limit:
            end = None if limit is None else offset + limit
            return entries[offset:end]
        return entries

    def list_entries_for_campaign(
        self, campaign_slug: str, library_slug: str, source_ids: list[str], *,
        entry_type: str | None = None, query: str = "", limit: int | None = None,
        offset: int = 0, connection=None,
    ) -> list[SystemsEntryRecord]:
        rows = self._entry_rows_for_campaign(campaign_slug, library_slug, source_ids,
            entry_type=entry_type, query=query, limit=limit, offset=offset, connection=connection)
        if rows is None:
            return []
        entries = self._sort_entries_for_source_browse([self._map_entry(row) for row in rows])
        if entry_type == "book" and (limit is not None or offset != 0):
            end = None if limit is None else offset + limit
            return entries[offset:end]
        return entries

    def select_entries_for_campaign(
        self,
        campaign_slug: str,
        library_slug: str,
        source_ids: list[str],
        *,
        entry_type: str,
        select_entry_ids: Callable[[list[tuple]], set[int]],
        include_slug: bool = False,
        include_metadata: bool = False,
    ) -> list[SystemsEntryRecord]:
        """Materialize only the eligible rows selected by the caller."""
        from .committed_publication import read_snapshot

        @read_snapshot
        def load():
            connection = get_db()
            metadata_options = {"include_metadata": True} if include_metadata else {}
            identities = self._entry_rows_for_campaign(
                campaign_slug, library_slug, source_ids, entry_type=entry_type,
                identity_only=True, connection=connection, **metadata_options,
            )
            # Use the same retained-text coercion as _entry_fields.
            selected_ids = select_entry_ids([
                (int(row["id"]), str(row["entry_key"]), str(row["title"]))
                + ((str(row["slug"]),) if include_slug else ())
                + ((self._load_json_object(row["metadata_json"]),) if include_metadata else ())
                for row in identities or ()
            ])
            if not selected_ids:
                return []
            rows = self._entry_rows_for_campaign(
                campaign_slug, library_slug, source_ids, entry_type=entry_type,
                entry_ids=selected_ids, connection=connection,
            )
            return self._sort_entries_for_source_browse([self._map_entry(row) for row in rows or ()])

        return load()

    def list_book_section_entry_candidates(
        self, campaign_slug: str, library_slug: str, identities: set[tuple[str, str, str]],
    ) -> list[SystemsEntryRecord]:
        """Hydrate only requested source, type and normalized title matches."""
        if not identities:
            return []
        connection = get_db()
        _source_read_function_registrar(connection, "cpw_normalize_lookup", 1, deterministic=True)(
            "cpw_normalize_lookup", 1, lambda value: normalize_lookup(str(value)), deterministic=True,
        )
        rows = connection.execute(
            """
            WITH requested AS MATERIALIZED (
                SELECT json_extract(value, '$[0]') AS source_id,
                       json_extract(value, '$[1]') AS entry_type,
                       json_extract(value, '$[2]') AS title
                FROM json_each(?)
            ),
            requested_groups AS (
                SELECT DISTINCT source_id, entry_type FROM requested
            )
            SELECT entry.*
            FROM requested_groups AS scope
            JOIN systems_entries AS entry
              ON entry.library_slug = ? AND entry.source_id = scope.source_id
             AND entry.entry_type = scope.entry_type
            LEFT JOIN campaign_entry_overrides AS overrides
              ON overrides.campaign_slug = ? AND overrides.library_slug = entry.library_slug
             AND overrides.entry_key = entry.entry_key
            WHERE COALESCE(overrides.is_enabled_override, 1) != 0
              AND cpw_normalize_lookup(entry.title) IN (
                  SELECT requested.title FROM requested
                  WHERE requested.source_id = scope.source_id AND requested.entry_type = scope.entry_type
              )
            ORDER BY entry.title ASC, entry.id ASC
            """,
            (json.dumps(sorted(identities)), library_slug, campaign_slug),
        ).fetchall()
        return [self._map_entry(row) for row in rows]

    def _feature_catalog_facts(self, *args, **kwargs):
        """Exact interpreted record signature, without an intermediate record list."""
        from .character_source_reads import freeze
        rows = self._entry_rows_for_campaign(*args, **kwargs)
        sharing = _roster_catalog_inputs(self, rows, args, kwargs)
        if sharing is not None:
            memo, kind, key, charge = sharing
            saved = memo.get(kind)
            if saved is not None and saved[0] == key:
                return saved[1]
        # Legacy mapping interprets every row before freezing the list. Retain
        # that error precedence, then release each interpreted graph as it is
        # converted instead of retaining both complete catalog representations.
        values = [self._entry_fields(row) for row in rows or []]
        for index, fields in enumerate(values):
            values[index] = ("record", SystemsEntryRecord, tuple(
                (name, True, freeze(value)) for name, value in fields.items()))
        observation = ("sequence", list, tuple(values))
        if (sharing is not None and _roster_catalog_policy(self) == key[0]
                and charge + sum(value[2] for name, value in memo.items() if name != kind) <= 32 * 1024 * 1024):
            memo[kind] = key, observation, charge
        return observation

    def _entry_rows_for_campaign(
        self,
        campaign_slug: str,
        library_slug: str,
        source_ids: list[str],
        *,
        entry_type: str | None = None,
        query: str = "",
        limit: int | None = None,
        offset: int = 0,
        connection=None,
        identity_only: bool = False,
        include_metadata: bool = False,
        entry_ids: set[int] | None = None,
    ) -> list | None:
        normalized_source_ids = [
            str(source_id or "").strip()
            for source_id in list(source_ids or [])
            if str(source_id or "").strip()
        ]
        if not normalized_source_ids:
            return None  # Preserve the public no-source early return.

        placeholders = ", ".join("?" for _ in normalized_source_ids)
        normalized_query = query.strip().lower()
        parameters: list[Any] = [campaign_slug, library_slug, *normalized_source_ids]
        apply_post_sort_limit = entry_type == "book" and (limit is not None or offset != 0)
        entry_type_clause = ""
        if entry_type:
            entry_type_clause = " AND systems_entries.entry_type = ?"
            parameters.append(entry_type)
        query_clause = ""
        if normalized_query:
            query_clause, query_parameters = self._build_entry_search_clause(
                normalized_query,
                include_source_id=False,
            )
            parameters.extend(query_parameters)
        identity_clause = ""
        if entry_ids is not None:
            identity_clause = " AND systems_entries.id IN (SELECT value FROM json_each(?))"
            parameters.append(json.dumps(sorted(entry_ids)))
        columns = (
            "systems_entries.id, systems_entries.entry_key, systems_entries.title, systems_entries.slug"
            if identity_only else "systems_entries.*"
        )
        if identity_only and include_metadata:
            columns += ", systems_entries.metadata_json"
        limit_clause = ""
        if limit is not None and not apply_post_sort_limit:
            limit_clause = " LIMIT ? OFFSET ?"
            parameters.extend([limit, offset])
        rows = (connection if connection is not None else get_db()).execute(
            f"""
            SELECT {columns}
            FROM systems_entries
            LEFT JOIN campaign_entry_overrides
              ON campaign_entry_overrides.campaign_slug = ?
             AND campaign_entry_overrides.library_slug = systems_entries.library_slug
             AND campaign_entry_overrides.entry_key = systems_entries.entry_key
            WHERE systems_entries.library_slug = ?
              AND systems_entries.source_id IN ({placeholders}){entry_type_clause}{query_clause}{identity_clause}
              AND COALESCE(campaign_entry_overrides.is_enabled_override, 1) != 0
            ORDER BY systems_entries.title ASC, systems_entries.id ASC
            {limit_clause}
            """,
            tuple(parameters),
        ).fetchall()
        return rows

    def list_entries_for_campaign_by_identity(
        self,
        campaign_slug: str,
        library_slug: str,
        source_ids: list[str],
        *,
        entry_type: str,
        entry_keys: list[str] | None = None,
        entry_slugs: list[str] | None = None,
        exact_titles: list[str] | None = None,
        raw_entry_key: str | None = None,
        connection=None,
    ) -> list[SystemsEntryRecord]:
        """Return policy-enabled exact identity candidates in one bounded query."""
        normalized_source_ids = sorted(
            {
                str(source_id or "").strip()
                for source_id in list(source_ids or [])
                if str(source_id or "").strip()
            }
        )
        normalized_entry_keys = sorted(
            {
                str(entry_key or "").strip()
                for entry_key in list(entry_keys or [])
                if str(entry_key or "").strip()
            }
        )
        normalized_entry_slugs = sorted(
            {
                str(entry_slug or "").strip()
                for entry_slug in list(entry_slugs or [])
                if str(entry_slug or "").strip()
            }
        )
        normalized_exact_titles = sorted(
            {
                normalize_lookup(str(title or ""))
                for title in list(exact_titles or [])
                if normalize_lookup(str(title or ""))
            }
        )
        if not normalized_source_ids or not str(entry_type or "").strip():
            return []
        if raw_entry_key is None and not (normalized_entry_keys or normalized_entry_slugs or normalized_exact_titles):
            return []

        source_placeholders = ", ".join("?" for _ in normalized_source_ids)
        identity_clauses: list[str] = []
        identity_parameters: list[Any] = []
        if raw_entry_key is not None:
            identity_clauses.append("systems_entries.entry_key = ?")
            identity_parameters.append(raw_entry_key)
        if normalized_entry_keys:
            placeholders = ", ".join("?" for _ in normalized_entry_keys)
            identity_clauses.append(f"systems_entries.entry_key IN ({placeholders})")
            identity_parameters.extend(normalized_entry_keys)
        if normalized_entry_slugs:
            placeholders = ", ".join("?" for _ in normalized_entry_slugs)
            identity_clauses.append(f"systems_entries.slug IN ({placeholders})")
            identity_parameters.extend(normalized_entry_slugs)
        if normalized_exact_titles:
            placeholders = ", ".join("?" for _ in normalized_exact_titles)
            identity_clauses.append(
                f"cpw_normalize_lookup(systems_entries.title) IN ({placeholders})"
            )
            identity_parameters.extend(normalized_exact_titles)

        connection = (connection if connection is not None else get_db())
        if raw_entry_key is None or normalized_exact_titles:
            _source_read_function_registrar(connection, "cpw_normalize_lookup", 1, deterministic=True)(
                "cpw_normalize_lookup",
                1,
                lambda value: normalize_lookup(str(value or "")),
                deterministic=True,
            )
        rows = connection.execute(
            f"""
            SELECT systems_entries.*
            FROM systems_entries
            LEFT JOIN campaign_entry_overrides
              ON campaign_entry_overrides.campaign_slug = ?
             AND campaign_entry_overrides.library_slug = systems_entries.library_slug
             AND campaign_entry_overrides.entry_key = systems_entries.entry_key
            WHERE systems_entries.library_slug = ?
              AND systems_entries.source_id IN ({source_placeholders})
              AND systems_entries.entry_type = ?
              AND ({' OR '.join(identity_clauses)})
              AND COALESCE(campaign_entry_overrides.is_enabled_override, 1) != 0
            ORDER BY systems_entries.title ASC,
                     systems_entries.source_id ASC,
                     systems_entries.entry_key ASC,
                     systems_entries.id ASC
            """,
            (
                campaign_slug,
                library_slug,
                *normalized_source_ids,
                str(entry_type).strip(),
                *identity_parameters,
            ),
        ).fetchall()
        return [self._map_entry(row) for row in rows]

    def list_entries(
        self,
        library_slug: str,
        *,
        source_ids: list[str] | None = None,
        entry_type: str | None = None,
        limit: int = 1000,
        offset: int = 0,
    ) -> list[SystemsEntryRecord]:
        rows = self._list_entry_rows(
            library_slug, source_ids=source_ids, entry_type=entry_type,
            limit=limit, offset=offset, connection=get_db(),
        )
        return [self._map_entry(row) for row in rows]

    @staticmethod
    def _list_entry_rows(library_slug, *, source_ids, entry_type, limit, offset, connection):
        filters = ["library_slug = ?"]
        parameters: list[Any] = [library_slug]
        if source_ids:
            placeholders = ", ".join("?" for _ in source_ids)
            filters.append(f"source_id IN ({placeholders})")
            parameters.extend(source_ids)
        if entry_type:
            filters.append("entry_type = ?")
            parameters.append(entry_type)
        parameters.extend([limit, offset])
        return connection.execute(
            f"""
            SELECT *
            FROM systems_entries
            WHERE {' AND '.join(filters)}
            ORDER BY title ASC, id ASC
            LIMIT ? OFFSET ?
            """,
            tuple(parameters),
        ).fetchall()

    def search_entries(
        self,
        library_slug: str,
        *,
        query: str,
        source_ids: list[str] | None = None,
        entry_type: str | None = None,
        limit: int | None = 100,
        offset: int = 0,
        campaign_slug: str | None = None,
        source_visibility: dict[str, dict[str, bool]] | None = None, connection=None,) -> list[SystemsEntryRecord]:
        normalized_query = query.strip().lower()
        if not normalized_query:
            return []
        if campaign_slug is not None:
            return self._search_eligible_campaign_entries(
                library_slug, connection=connection, campaign_slug=campaign_slug, query=normalized_query,
                source_ids=source_ids or [], entry_type=entry_type, limit=limit,
                offset=offset, source_visibility=source_visibility,
            )
        parameters: list[Any] = [library_slug]
        entry_type_clause = ""
        if entry_type:
            entry_type_clause = " AND entry_type = ?"
            parameters.append(entry_type)
        query_clause, query_parameters = self._build_entry_search_clause(
            normalized_query,
            include_source_id=True,
        )
        parameters.extend(query_parameters)
        source_clause = ""
        if source_ids:
            placeholders = ", ".join("?" for _ in source_ids)
            source_clause = f" AND source_id IN ({placeholders})"
            parameters.extend(source_ids)
        limit_clause = ""
        if limit is not None:
            limit_clause = " LIMIT ? OFFSET ?"
            parameters.extend([limit, offset])
        rows = (connection if connection is not None else get_db()).execute(
            f"""
            SELECT *
            FROM systems_entries
            WHERE library_slug = ?{entry_type_clause}{query_clause}{source_clause}
            ORDER BY title ASC, id ASC
            {limit_clause}
            """,
            tuple(parameters),
        ).fetchall()
        return [self._map_entry(row) for row in rows]

    def _search_eligible_campaign_entries(
        self,
        library_slug: str,
        *,
        campaign_slug: str,
        query: str,
        source_ids: list[str],
        entry_type: str | None,
        limit: int | None,
        offset: int,
        source_visibility: dict[str, dict[str, bool]] | None,
        connection=None,
        search_cards: bool = False,
        check_direct_access: bool = False,
    ) -> list[SystemsEntryRecord] | list[SystemsSearchEntry] | None:
        if not source_ids or source_visibility == {}:
            return []
        parameters: list[Any] = [campaign_slug, library_slug, *source_ids]
        clauses = [
            "e.library_slug = ?",
            f"e.source_id IN ({', '.join('?' for _ in source_ids)})",
            "COALESCE(o.is_enabled_override, 1) != 0",
        ]
        if entry_type:
            clauses.append("e.entry_type = ?")
            parameters.append(entry_type)
        query_clause, query_parameters = self._build_entry_search_clause(
            query, include_source_id=True, column_prefix="e."
        )
        parameters.extend(query_parameters)
        visibility_clause = ""
        if source_visibility is not None:
            source_clauses = []
            for source_id, policy in sorted(source_visibility.items()):
                source_clauses.append("""(e.source_id = ? AND CASE
                    WHEN o.visibility_override IS NULL OR o.visibility_override = ''
                        THEN CASE WHEN e.entry_type = 'book' THEN ? ELSE ? END
                    ELSE CASE cpw_visibility_choice(o.visibility_override)
                        WHEN 'public' THEN ? WHEN 'players' THEN ?
                        WHEN 'dm' THEN ? WHEN 'private' THEN ? ELSE ? END
                    END)""")
                parameters.extend([source_id, *[int(bool(policy[key])) for key in ("book", "default", "public", "players", "dm", "private", "fallback")]])
            visibility_clause = f" AND ({' OR '.join(source_clauses)})"
        limit_clause = ""
        if limit is not None:
            limit_clause = " LIMIT ? OFFSET ?"
            parameters.extend([limit, offset])
        fields = "e.*"
        direct_override_join = ""
        if search_cards:
            fields = """
                e.source_id, e.library_slug, e.entry_key, e.entry_type, e.slug, e.title, e.created_at, e.updated_at,
                CASE
                    WHEN typeof(e.metadata_json) <> 'text' OR typeof(e.body_json) <> 'text'
                      OR typeof(e.rendered_html) <> 'text' THEN 0
                    WHEN NOT json_valid(e.metadata_json) OR NOT json_valid(e.body_json) THEN 0
                    ELSE NOT EXISTS (
                        SELECT 1 FROM json_tree(e.metadata_json)
                        WHERE length(path) > 512 OR (type = 'integer' AND typeof(atom) <> 'integer')
                    ) AND NOT EXISTS (
                        SELECT 1 FROM json_tree(e.body_json)
                        WHERE length(path) > 512 OR (type = 'integer' AND typeof(atom) <> 'integer')
                    )
                END AS ordinary_content_shape
            """
        if search_cards or check_direct_access:
            fields += """, direct_override.library_slug AS override_library,
                direct_override.is_enabled_override, direct_override.visibility_override,
                direct_override.updated_at AS override_updated_at, direct_override.updated_by_user_id
            """
            direct_override_join = """
                LEFT JOIN campaign_entry_overrides AS direct_override
                  ON direct_override.campaign_slug = ? AND direct_override.entry_key = e.entry_key
            """
            parameters.append(campaign_slug)
        connection = (connection if connection is not None else get_db())
        _source_read_function_registrar(connection, "cpw_visibility_choice", 1, deterministic=True)(
            "cpw_visibility_choice", 1, normalize_visibility_choice, deterministic=True
        )
        rows = connection.execute(
            f"""
            WITH eligible AS (
                SELECT e.id, e.title
                FROM systems_entries e
                LEFT JOIN campaign_entry_overrides o
                  ON o.campaign_slug = ? AND o.library_slug = e.library_slug AND o.entry_key = e.entry_key
                WHERE {' AND '.join(clauses)}{query_clause}{visibility_clause}
                ORDER BY e.title ASC, e.id ASC{limit_clause}
            )
            SELECT {fields} FROM eligible
            JOIN systems_entries e ON e.id = eligible.id
            {direct_override_join}
            ORDER BY eligible.title ASC, eligible.id ASC
            """,
            tuple(parameters),
        ).fetchall()
        if search_cards or check_direct_access:
            for row in rows:
                # Leave unusual JSON types, integer widths and nesting to the
                # existing mapper without hydrating ordinary bodies.
                if search_cards and not row["ordinary_content_shape"]:
                    return None
                # The ordinary link check resolves a stripped slug and uses a
                # library-independent visibility override. Decline if those
                # lookups could describe different inputs from this selection.
                if any(
                    type(value) is not str or not value or value != value.strip()
                    for value in (row["source_id"], row["slug"], row["entry_key"])
                ):
                    return None
                if row["override_library"] is not None:
                    if (row["override_library"] != row["library_slug"]
                            or type(row["is_enabled_override"]) not in {int, type(None)}
                            or type(row["visibility_override"]) not in {str, type(None)}
                            or type(row["updated_by_user_id"]) not in {int, type(None)}):
                        return None
                    try:
                        parse_timestamp(row["override_updated_at"])
                    except (TypeError, ValueError, OverflowError):
                        return None
                if search_cards:
                    parse_timestamp(row["created_at"])
                    parse_timestamp(row["updated_at"])
        if search_cards:
            return [SystemsSearchEntry(row["source_id"], str(row["entry_type"]),
                                       row["slug"], str(row["title"])) for row in rows]
        return [self._map_entry(row) for row in rows]

    def get_reference_catalog_identity(self, library_slug: str, source_id: str, *, connection) -> str:
        rows = connection.execute(
            """
            SELECT entry_key, entry_type, slug, title, source_page, source_path,
                   search_text, player_safe_default, dm_heavy, metadata_json, body_json, rendered_html
            FROM systems_entries
            WHERE library_slug = ? AND source_id = ?
            """,
            (library_slug, source_id),
        ).fetchall()
        return reference_catalog_identity(source_id, (tuple(row) for row in rows))

    def count_entries_for_source(self, library_slug: str, source_id: str, *, connection=None) -> int:
        row = (connection if connection is not None else get_db()).execute(
            """
            SELECT COUNT(*) AS count
            FROM systems_entries
            WHERE library_slug = ? AND source_id = ?
            """,
            (library_slug, source_id),
        ).fetchone()
        return int(row["count"]) if row is not None else 0

    def count_entries_for_campaign_source(
        self,
        campaign_slug: str,
        library_slug: str,
        source_id: str,
        *,
        entry_type: str | None = None,
    ) -> int:
        parameters: list[Any] = [campaign_slug, library_slug, source_id]
        entry_type_clause = ""
        if entry_type:
            entry_type_clause = " AND systems_entries.entry_type = ?"
            parameters.append(entry_type)
        row = get_db().execute(
            f"""
            SELECT COUNT(*) AS count
            FROM systems_entries
            LEFT JOIN campaign_entry_overrides
              ON campaign_entry_overrides.campaign_slug = ?
             AND campaign_entry_overrides.library_slug = systems_entries.library_slug
             AND campaign_entry_overrides.entry_key = systems_entries.entry_key
            WHERE systems_entries.library_slug = ?
              AND systems_entries.source_id = ?{entry_type_clause}
              AND COALESCE(campaign_entry_overrides.is_enabled_override, 1) != 0
            """,
            tuple(parameters),
        ).fetchone()
        return int(row["count"]) if row is not None else 0

    def list_entry_type_counts_for_campaign_source(
        self,
        campaign_slug: str,
        library_slug: str,
        source_id: str,
    ) -> list[tuple[str, int]]:
        rows = get_db().execute(
            """
            SELECT systems_entries.entry_type AS entry_type, COUNT(*) AS count
            FROM systems_entries
            LEFT JOIN campaign_entry_overrides
              ON campaign_entry_overrides.campaign_slug = ?
             AND campaign_entry_overrides.library_slug = systems_entries.library_slug
             AND campaign_entry_overrides.entry_key = systems_entries.entry_key
            WHERE systems_entries.library_slug = ?
              AND systems_entries.source_id = ?
              AND COALESCE(campaign_entry_overrides.is_enabled_override, 1) != 0
            GROUP BY systems_entries.entry_type
            ORDER BY systems_entries.entry_type ASC
            """,
            (campaign_slug, library_slug, source_id),
        ).fetchall()
        return [
            (str(row["entry_type"]), int(row["count"]))
            for row in rows
        ]

    def replace_entries_for_source(
        self,
        library_slug: str,
        source_id: str,
        *,
        entries: list[dict[str, Any]],
        entry_types: list[str] | None = None,
        preserve_dnd5e_item_choices: bool = False,
        preserve_imported_identities: bool = False,
        import_run_id: int | None = None,
        import_summary: dict[str, Any] | None = None,
    ) -> int:
        if (import_run_id is None) != (import_summary is None):
            raise ValueError("An import result needs both its run and summary.")
        # Every DND source replacement shares this admission point. Even an
        # import omitting item preservation must not race a feature curator and
        # delete its authenticated grant contract after an unlocked read.
        protect_native_grants = (library_slug == DND_5E_SYSTEM_CODE
                                 and source_id != DND5E_RULES_REFERENCE_SOURCE_ID)
        if (preserve_dnd5e_item_choices is False and not protect_native_grants
                and not preserve_imported_identities and import_run_id is None):
            return self._replace_entries_for_source(
                library_slug, source_id, entries=entries, entry_types=entry_types,
            )
        if (preserve_dnd5e_item_choices is not False and
                (preserve_dnd5e_item_choices is not True or library_slug != DND_5E_SYSTEM_CODE
                 or (entry_types and "item" not in entry_types))):
            raise ValueError("Item choice preservation requires a DND-5E item import.")
        connection = self.assert_import_ownership()
        connection.execute("BEGIN IMMEDIATE")
        try:
            run = None
            if import_run_id is not None:
                run = self.get_import_run(import_run_id)
                if (run is None or run.library_slug != library_slug
                        or run.source_id != source_id or run.status != "started"):
                    raise ValueError("The replacement import run does not match the selected source.")
            review = import_summary.get("replacement_history") if import_summary is not None else None
            if review is not None and not preserve_imported_identities:
                raise ValueError("Reviewed replacement requires exact imported identities.")
            merge_import = run is not None and review is None
            merged = self._prepare_source_import_entries(
                connection, library_slug, source_id, entries, entry_types,
                preserve_imported_identities=preserve_imported_identities,
                preserve_dnd5e_item_choices=preserve_dnd5e_item_choices,
                protect_native_grants=protect_native_grants, merge_import=merge_import,
                reviewed_replacement=review is not None,
            )
            if review is not None:
                current_review = self._source_replacement_review(
                    connection, library_slug, source_id, merged, entry_types,
                    source_files=import_summary["source_files"], import_version=run.import_version,
                    source_path=run.source_path, actor_user_id=run.started_by_user_id,
                )
                if review != current_review:
                    raise ValueError("The source or catalog changed after review. Preview the replacement again.")
            imported_count = self._replace_entries_for_source(
                library_slug, source_id, entries=merged, entry_types=entry_types,
                retain_existing_links=preserve_imported_identities, connection=connection,
                merge_import=merge_import,
            )
            if run is not None:
                self._set_import_run_status(connection, import_run_id, "completed", {
                    **import_summary, "imported_count": imported_count,
                    "systems_revision": self.get_durable_revision(connection=connection),
                })
            connection.commit()
            return imported_count
        except BaseException:
            # Import failure bookkeeping commits separately. Never let it commit
            # a partial replacement left pending by a failed merge/serialization.
            try:
                connection.rollback()
                if connection.in_transaction:
                    raise RuntimeError("Replacement rollback did not close its transaction.")
            except BaseException:
                connection.close()
                raise
            raise

    def _prepare_source_import_entries(
        self, connection, library_slug, source_id, entries, entry_types, *,
        preserve_imported_identities, preserve_dnd5e_item_choices, protect_native_grants, merge_import=False,
        reviewed_replacement=False,
    ):
        assigned = (self._preserve_imported_entry_identities(
            connection, library_slug, source_id, entries, entry_types, merge_import=merge_import,
            reviewed_replacement=reviewed_replacement,
        ) if preserve_imported_identities else entries)
        if protect_native_grants:
            keys = {entry["entry_key"] for entry in assigned} if merge_import else None
            self._refuse_native_grant_replacement(library_slug, source_id, entry_types, updating_keys=keys)
        if preserve_dnd5e_item_choices:
            return self._preserve_dnd5e_item_choices(library_slug, source_id, assigned, merge_import=merge_import)
        return assigned

    def preview_source_replacement(
        self, library_slug, source_id, *, entries, entry_types, source_files,
        import_version, source_path, actor_user_id,
    ) -> dict[str, Any]:
        connection = self.assert_import_ownership()
        connection.execute("BEGIN")
        try:
            merged = self._prepare_source_import_entries(
                connection, library_slug, source_id, entries, entry_types,
                preserve_imported_identities=True, preserve_dnd5e_item_choices="item" in entry_types,
                protect_native_grants=True, reviewed_replacement=True,
            )
            return self._source_replacement_review(
                connection, library_slug, source_id, merged, entry_types,
                source_files=source_files, import_version=import_version,
                source_path=source_path, actor_user_id=actor_user_id,
            )
        finally:
            connection.rollback()

    def _source_replacement_review(
        self, connection, library_slug, source_id, entries, entry_types, *,
        source_files, import_version, source_path, actor_user_id,
    ) -> dict[str, Any]:
        if not entry_types:
            raise ValueError("Choose the entry families to replace.")
        identity_columns = "library_slug, source_id, entry_key, entry_type, slug, title, source_page, source_path"
        incoming_keys = {entry["entry_key"] for entry in entries}
        removed_entries = [
            dict(row) for row in connection.execute(
                f"""SELECT {identity_columns} FROM systems_entries
                    WHERE library_slug=? AND source_id=?
                      AND entry_type IN (SELECT value FROM json_each(?)) ORDER BY entry_key""",
                (library_slug, source_id, json.dumps(entry_types)),
            ).fetchall()
            if row["entry_key"] not in incoming_keys
        ]
        removed_keys = json.dumps([entry["entry_key"] for entry in removed_entries])
        removed_links = [dict(row) for row in connection.execute(
            """WITH removed AS (SELECT value FROM json_each(?))
               SELECT * FROM systems_entry_links WHERE library_slug=?
               AND (from_entry_key IN removed OR to_entry_key IN removed) ORDER BY id""",
            (removed_keys, library_slug),
        ).fetchall()]
        endpoint_keys = sorted({row[field] for row in removed_links for field in ("from_entry_key", "to_entry_key")})
        endpoint_identities = dict.fromkeys(endpoint_keys)
        for row in connection.execute(
            f"""SELECT {identity_columns} FROM systems_entries WHERE library_slug=?
                AND entry_key IN (SELECT value FROM json_each(?))""",
            (library_slug, json.dumps(endpoint_keys)),
        ).fetchall():
            endpoint_identities[row["entry_key"]] = dict(row)
        review = {
            "library_slug": library_slug, "source_id": source_id, "entry_types": entry_types,
            "source_files": source_files,
            "removed_entries": removed_entries, "removed_links": removed_links,
            "endpoint_identities": endpoint_identities,
        }
        binding = {
            "review": review, "revision": self.get_durable_revision(connection=connection),
            "incoming": sorted(entry_replacement_fields(entry) for entry in entries),
            "import_version": import_version, "source_path": source_path, "actor_user_id": actor_user_id,
        }
        confirmation = sha256(json.dumps(binding, sort_keys=True, allow_nan=False).encode("utf-8")).hexdigest()
        return {**review, "confirmation": confirmation}

    @staticmethod
    def _preserve_imported_entry_identities(
        connection, library_slug, source_id, entries, entry_types, *, merge_import=False, reviewed_replacement=False,
    ):
        """Bind collisions under the same lock that owns source replacement."""
        groups = defaultdict(list)
        for index, entry in enumerate(entries):
            groups[entry["_import_identity"]].append((index, entry))

        def address(row):
            return row["source_path"], row["source_page"]

        def canonical(value):
            return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)

        def imported_content(entry):
            return canonical((entry["metadata"], sanitize_nested_html_fields(entry["body"])))

        def saved_content(row):
            return canonical((json.loads(row["metadata_json"]), json.loads(row["body_json"])))

        def possible_families(row):
            key, slug = row["entry_key"], row["slug"]
            kind, source = row["entry_type"], source_id.lower()
            key_prefix, slug_prefix = f"{library_slug.lower()}|{kind}|{source}|", f"{source}-{kind}-"
            if (not key.startswith(key_prefix) or not slug.startswith(slug_prefix)
                    or key[len(key_prefix):] != slug[len(slug_prefix):]):
                return {}
            candidates = {(key, slug): ""}
            suffix = re.search(r"(?:-ref-[0-9a-f]{24}|-p[0-9]+|-(?:[2-9]|[1-9][0-9]+))$", key)
            page_labels = {row["source_page"], *prior_page_labels(key, slug, kind)}
            suffixes = {f"-p{label or '0'}" for label in page_labels}
            if suffix:
                suffixes.add(suffix[0])
            for part in suffixes:
                if part and key.endswith(part):
                    candidates[(key[:-len(part)], slug[:-len(part)])] = part
            return candidates

        kinds = sorted(set(entry_types or (entry["entry_type"] for entry in entries)))
        if not kinds:
            return entries
        placeholders = ",".join("?" for _ in kinds)
        retained_rows = connection.execute(
            f"""SELECT entry_key, slug, title, entry_type, source_path, source_page, metadata_json, body_json
                FROM systems_entries WHERE library_slug=? AND source_id=? AND entry_type IN ({placeholders})""",
            (library_slug, source_id, *kinds),
        ).fetchall()
        edit_history = None

        def edits_for(key):
            nonlocal edit_history
            if edit_history is None:
                rows = connection.execute(
                    """SELECT entry_key, edited_fields_json, original_source_identity_json
                       FROM systems_shared_entry_edit_events WHERE library_slug=? AND source_id=?""",
                    (library_slug, source_id),
                ).fetchall()
                edit_history = defaultdict(list)
                for row in rows:
                    fields = json.loads(row["edited_fields_json"])
                    if not isinstance(fields, list) or any(not isinstance(name, str) for name in fields):
                        raise ValueError("Stored import edit history is not readable.")
                    edit_history[row["entry_key"]].append((set(fields), row["original_source_identity_json"]))
            return edit_history[key]

        def edited_fields(key):
            return set().union(*(fields for fields, _ in edits_for(key)))

        def prior_page_labels(key, slug, kind):
            for fields, state in edits_for(key):
                if "source_page" not in fields:
                    continue
                original = json.loads(state)
                if (not isinstance(original, dict) or original.get("entry_key") != key
                        or original.get("entry_slug") != slug or original.get("entry_type") != kind
                        or original.get("library_slug") != library_slug or original.get("source_id") != source_id
                        or not isinstance(original.get("source_page"), str)):
                    raise ValueError("Stored import address history is not readable.")
                yield original["source_page"]

        retained_groups = defaultdict(list)
        unproved_addresses = set()
        for row in retained_rows:
            candidates = possible_families(row)
            incoming = candidates.keys() & groups.keys()
            if not incoming and (merge_import or reviewed_replacement):
                # An omitted row supplies no identity to the incoming archive.
                # Its removal is decided by the explicit review, if any.
                continue
            if len(candidates) > 1:
                key = row["entry_key"]
                metadata = json.loads(row["metadata_json"])
                stored = _stored_import_identity_bases(
                    library_slug, source_id, row["entry_type"], row["title"], metadata,
                )
                identity_edits = {"title", "metadata"} & edited_fields(key)
                typed = row["entry_type"] in {"subclass", "classfeature", "subclassfeature"}
                if typed and identity_edits and (len(incoming) > 1 or any(candidates[base] for base in incoming)):
                    raise ValueError("A retained import identity has edited rules selectors. Reconcile its references.")
                if stored in candidates:
                    # A real level or other typed selector can look like an
                    # old positional suffix. The stored family owns that key.
                    if stored in incoming:
                        incoming = {stored}
                    elif incoming or (candidates[stored] and not merge_import):
                        raise ValueError("A retained import identity changed or disappeared. Reconcile its references.")
                elif not incoming and not merge_import:
                    raise ValueError("A retained import identity disappeared. Reconcile its references.")
            if len(incoming) > 1:
                raise ValueError("A retained import identity has multiple possible owners. Reconcile its references.")
            if incoming:
                family = incoming.pop()
                suffix = candidates[family]
                if suffix.startswith("-p") and suffix != f"-p{row['source_page'] or '0'}":
                    unproved_addresses.add(row["entry_key"])
                retained_groups[family].append(row)

        assigned = list(entries)
        occupied_keys = {row["entry_key"] for row in retained_rows}
        occupied_slugs = {row["slug"] for row in retained_rows}
        retired_keys = defaultdict(set)
        if retained_groups:
            for record in connection.execute(
                """SELECT removal.value FROM systems_import_runs AS run
                   JOIN json_each(
                       CASE WHEN json_valid(run.summary_json) THEN run.summary_json ELSE '{}' END,
                       '$.replacement_history.removed_entries'
                   ) AS removal
                   WHERE run.library_slug=? AND run.source_id=? AND run.status='completed'""",
                (library_slug, source_id),
            ).fetchall():
                retired = json.loads(record["value"])
                for family in possible_families(retired):
                    retired_keys[family, address(retired)].add(retired["entry_key"])
        for (key_base, slug_base), group in groups.items():
            retained = retained_groups[(key_base, slug_base)]
            if not retained and len(group) == 1 and key_base not in occupied_keys and slug_base not in occupied_slugs:
                index, entry = group[0]
                assigned[index] = {**entry, "entry_key": key_base, "slug": slug_base}
                continue
            if any(row["entry_key"] in unproved_addresses
                   or {"source_page", "source_path"} & edited_fields(row["entry_key"])
                   for row in retained):
                raise ValueError("A retained import identity has an edited source address. Reconcile its references.")
            retained_addresses = Counter(address(row) for row in retained)
            incoming_addresses = Counter(address(entry) for _, entry in group)
            by_address = defaultdict(list)
            for row in retained:
                by_address[address(row)].append(row)
            matched = set()
            unmatched_addresses = set()
            for index, entry in group:
                location = address(entry)
                matches = by_address[location]
                needs_content_match = retained_addresses[location] > 1 or incoming_addresses[location] > 1
                if not needs_content_match and matches:
                    [saved] = matches
                    saved_key = saved["entry_key"]
                    location_hash = sha256(canonical(location).encode("utf-8")).hexdigest()[:24]
                    source_address_key = f"{key_base}-ref-{location_hash}"
                    known_content_key = saved_key.startswith(f"{key_base}-ref-") and saved_key != source_address_key
                    other_retired_keys = retired_keys[(key_base, slug_base), location] - {saved_key}
                    needs_content_match = known_content_key or bool(other_retired_keys)
                if needs_content_match:
                    matches = [row for row in matches if saved_content(row) == imported_content(entry)]
                if len(matches) > 1 or (matches and matches[0]["entry_key"] in matched):
                    raise ValueError("Imported entry identity is ambiguous. Reconcile the retained references.")
                if matches:
                    chosen = matches[0]
                    matched.add(chosen["entry_key"])
                    entry_key, slug = chosen["entry_key"], chosen["slug"]
                else:
                    unmatched_addresses.add(location)
                    selector = (location, imported_content(entry)) if needs_content_match else location
                    fingerprint = sha256(canonical(selector).encode("utf-8")).hexdigest()[:24]
                    entry_key, slug = f"{key_base}-ref-{fingerprint}", f"{slug_base}-ref-{fingerprint}"
                    if entry_key in occupied_keys or slug in occupied_slugs:
                        raise ValueError("A new import identity overlaps a retained row. Reconcile its references.")
                assigned[index] = {**entry, "entry_key": entry_key, "slug": slug}
            if len(matched) != len(retained) and not merge_import:
                omitted = [row for row in retained if row["entry_key"] not in matched]
                if not (reviewed_replacement and all(
                    row["source_path"] and address(row) not in unmatched_addresses for row in omitted
                )):
                    raise ValueError("A retained import identity changed or disappeared. Reconcile its references.")

        if (len({entry["entry_key"] for entry in assigned}) != len(assigned)
                or len({entry["slug"] for entry in assigned}) != len(assigned)):
            raise ValueError("Imported entries do not have distinct identities.")
        return assigned

    def _refuse_native_grant_replacement(
        self, library_slug: str, source_id: str, entry_types: list[str] | None, *, updating_keys: set[str] | None = None,
    ) -> None:
        """Retain curated native grants by refusing replacement under its lock.

        Presence, including an invalid/unknown container, is protected. A source
        import is not an approval to rebase a curated rule onto different prose.
        Explicit source reconciliation can later replace the authenticated basis.
        """
        def unique_object(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError("Stored source metadata has duplicate keys.")
                result[key] = value
            return result

        def invalid_constant(value):
            raise ValueError("Stored source metadata contains a nonfinite number.")

        connection = get_db()
        if not connection.in_transaction:
            raise SystemsReplacementOwnershipError("Native grant preservation requires a replacement lock.")
        clause = ""
        parameters = [library_slug, source_id]
        if entry_types:
            clause = " AND entry_type IN (" + ",".join("?" for _ in entry_types) + ")"
            parameters.extend(str(kind) for kind in entry_types)
        rows = connection.execute(
            "SELECT entry_key, metadata_json FROM systems_entries WHERE library_slug=? AND source_id=?" + clause,
            parameters,
        ).fetchall()
        for row in rows:
            if updating_keys is not None and row["entry_key"] not in updating_keys:
                continue
            if type(row["metadata_json"]) is not str:
                raise ValueError("Stored source metadata is unreadable.")
            metadata = json.loads(row["metadata_json"], object_pairs_hook=unique_object,
                                  parse_constant=invalid_constant)
            if type(metadata) is not dict:
                raise ValueError("Stored source metadata must be an object.")
            if "native_spell_grants" in metadata:
                raise ValueError("Curated native spell grants require explicit source reconciliation before import.")

    def _preserve_dnd5e_item_choices(
        self, library_slug: str, source_id: str, entries: list[dict[str, Any]], *, merge_import: bool = False,
    ) -> list[dict[str, Any]]:
        """Merge only exact existing item choices while the replacement lock is held."""
        protected = ("spellcasting_modifiers", "native_spellcasting_modifiers", "spell_property_modifiers", "native_spell_property_modifiers")

        def canonical(value: Any) -> str:
            # JSON's typed representation distinguishes true/1, null/missing,
            # integers/floats and ordered lists; Python equality does not.
            return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)

        def unique_object(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError("Stored item metadata has duplicate keys.")
                result[key] = value
            return result

        def invalid_constant(value):
            raise ValueError("Stored item metadata contains a nonfinite number.")

        if type(entries) is not list:
            raise ValueError("Item replacement requires a complete entry list.")
        by_key: dict[str, dict[str, Any]] = {}
        item_titles: dict[str, int] = {}
        slugs: set[str] = set()
        identity_fields = ("entry_key", "entry_type", "slug", "title", "source_page", "source_path")
        for entry in entries:
            if (type(entry) is not dict or any(type(entry.get(key)) is not str for key in identity_fields)
                    or not all(entry[key] for key in ("entry_key", "entry_type", "slug", "title"))
                    or type(entry.get("metadata")) is not dict):
                raise ValueError("Imported entry identity or metadata is unsupported.")
            key, kind, slug = entry["entry_key"], entry["entry_type"], entry["slug"]
            if (key in by_key or slug in slugs
                    or not key.startswith(f"{library_slug.lower()}|{kind}|{source_id.lower()}|")):
                raise ValueError("Imported entry identity is ambiguous.")
            by_key[key] = entry
            slugs.add(slug)
            canonical(entry["metadata"])
            if kind == "item":
                title = normalize_lookup(entry["title"])
                item_titles[title] = item_titles.get(title, 0) + 1
        rows = get_db().execute(
            "SELECT library_slug,source_id,entry_key,entry_type,slug,title,source_page,source_path,metadata_json "
            "FROM systems_entries WHERE library_slug=? AND source_id=? AND entry_type=?",
            (library_slug, source_id, "item"),
        ).fetchall()
        retained = []
        old_titles: dict[str, int] = {}
        omitted_titles: Counter[str] = Counter()
        for row in rows:
            if any(type(row[key]) is not str for key in ("library_slug", "source_id", *identity_fields, "metadata_json")):
                raise ValueError("Stored item identity or metadata is unreadable.")
            metadata = json.loads(row["metadata_json"], object_pairs_hook=unique_object, parse_constant=invalid_constant)
            if type(metadata) is not dict:
                raise ValueError("Stored item metadata must be an object.")
            canonical(metadata)
            title = normalize_lookup(row["title"])
            old_titles[title] = old_titles.get(title, 0) + 1
            if merge_import and row["entry_key"] not in by_key:
                omitted_titles[title] += 1
            if any(field in metadata for field in protected):
                retained.append((row, metadata))
        replacements: dict[str, dict[str, Any]] = {}
        for row, metadata in retained:
            incoming = by_key.get(row["entry_key"])
            title = normalize_lookup(row["title"])
            if merge_import and incoming is None and title not in item_titles:
                continue
            final_title_count = item_titles.get(title, 0) + omitted_titles[title]
            if (incoming is None or old_titles[title] != 1 or final_title_count != 1
                    or any(incoming[key] != row[key] for key in identity_fields)):
                raise ValueError("Protected item identity changed, disappeared or became ambiguous; reconcile it before import.")
            merged = dict(incoming["metadata"])
            if "spell_property_modifiers" in metadata:
                from .character_spell_properties import normalize_item_spell_properties
                try:
                    reviewed_properties = normalize_item_spell_properties(metadata["spell_property_modifiers"])
                except (ValueError, TypeError) as error:
                    raise ValueError("Stored reviewed spell properties require reconciliation before import.") from error
                if "spell_support" in metadata and canonical(metadata["spell_support"]) == "[]":
                    if "spell_support" in merged and canonical(merged["spell_support"]) != "[]":
                        raise ValueError("Imported spell grants conflict with the reviewed non-entitlement choice.")
                    # Preserve the paired explicit empty; future ordinary prose
                    # saves must not re-infer the superseded cast-clause grant.
                    merged["spell_support"] = []
                elif any(isinstance(rule, dict) and rule.get("legacy_source_row_id")
                         for rule in reviewed_properties):
                    raise ValueError("Reviewed legacy spell reclassification lacks its explicit empty grant choice.")
            property_evidence = "native_spell_property_modifiers"
            if property_evidence in merged and (property_evidence not in metadata
                    or canonical(metadata[property_evidence]) != canonical(merged[property_evidence])):
                raise ValueError("Unreviewed native spell properties changed; reconcile them before import.")
            inert = "native_spellcasting_modifiers"
            active = "spellcasting_modifiers"
            if inert not in metadata and inert in merged:
                raise ValueError("New unreviewed native evidence conflicts with a protected item; reconcile it before import.")
            if (inert in metadata and inert in merged
                    and canonical(metadata[inert]) != canonical(merged[inert])):
                raise ValueError("Unreviewed native item extensions changed; reconcile them before import.")
            # Omitted fresh source data is not an instruction to clear retained
            # pending evidence. Explicit new values above must match by JSON type.
            for field in protected:
                if field == "spell_property_modifiers" and field in metadata and field in merged and canonical(metadata[field]) != canonical(merged[field]):
                    raise ValueError("Reviewed spell properties changed; reconcile them before import.")
                if field in metadata:
                    merged[field] = copy.deepcopy(metadata[field])
            if inert in metadata and active not in metadata:
                merged.pop(active, None)
            replacements[row["entry_key"]] = {**incoming, "metadata": merged}
        return [replacements.get(entry["entry_key"], entry) for entry in entries]

    def bootstrap_reference_entries(
        self, library_slug: str, source_id: str, *, sentinel_key: str, entries: list[dict[str, Any]],
    ) -> None:
        """Fill a managed catalog only inside a standalone writer reservation."""
        connection = get_db()
        if connection.in_transaction:
            return
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            if (self.count_entries_for_source(library_slug, source_id, connection=connection)
                    or self.get_entry_seed_metadata(library_slug, sentinel_key, connection=connection) is not None):
                return
            self._replace_entries_for_source(library_slug, source_id, entries=entries, connection=connection)

    @staticmethod
    def _unchanged_import_entry_keys(connection, scope, parameters, fields) -> set[str]:
        """Retain only unique incoming rows whose persisted fields match exactly."""
        counts = Counter(row[0] for row in fields)
        incoming = {row[0]: row for row in fields if counts[row[0]] == 1}
        if not incoming:
            return set()
        rows = connection.execute(
            f"""SELECT {_ENTRY_REPLACEMENT_COLUMNS} FROM systems_entries
                WHERE {scope} AND entry_key IN (SELECT value FROM json_each(?))""",
            (*parameters, json.dumps(list(incoming))),
        ).fetchall()
        return {row["entry_key"] for row in rows if tuple(row) == incoming[row["entry_key"]]}

    def _replace_entries_for_source(
        self,
        library_slug: str,
        source_id: str,
        *,
        entries: list[dict[str, Any]],
        entry_types: list[str] | None = None,
        connection=None,
        retain_existing_links: bool = False,
        merge_import: bool = False,
    ) -> int:
        now = isoformat(utcnow())
        owned = connection is None
        connection = get_db() if owned else connection
        if not owned and not connection.in_transaction:
            raise ValueError("Systems setup requires an active writer transaction.")
        entry_type_clause = ""
        entry_type_parameters: list[str] = []
        if entry_types:
            placeholders = ", ".join("?" for _ in entry_types)
            entry_type_clause = f" AND entry_type IN ({placeholders})"
            entry_type_parameters = [str(entry_type) for entry_type in entry_types]
        scope = f"library_slug = ? AND source_id = ?{entry_type_clause}"
        parameters = (library_slug, source_id, *entry_type_parameters)
        fields = [entry_replacement_fields(entry) for entry in entries]
        unchanged_keys = (
            self._unchanged_import_entry_keys(connection, scope, parameters, fields)
            if retain_existing_links and fields else set()
        )
        writes = [
            (entry, row) for entry, row in zip(entries, fields, strict=True) if row[0] not in unchanged_keys
        ]
        existing_keys = [] if merge_import else [
            str(row["entry_key"])
            for row in connection.execute(
                f"""
                SELECT entry_key
                FROM systems_entries
                WHERE {scope}
                """,
                parameters,
            ).fetchall()
        ]
        if retain_existing_links:
            surviving_keys = {entry["entry_key"] for entry in entries}
            existing_keys = [key for key in existing_keys if key not in surviving_keys]
        if existing_keys:
            connection.execute(
                """
                WITH removed AS (SELECT value FROM json_each(?))
                DELETE FROM systems_entry_links
                WHERE library_slug = ?
                  AND (
                    from_entry_key IN removed
                    OR to_entry_key IN removed
                  )
                """,
                (json.dumps(existing_keys), library_slug),
            )

        if merge_import:
            if writes:
                connection.executemany(
                    f"DELETE FROM systems_entries WHERE {scope} AND entry_key=?",
                    [(*parameters, entry["entry_key"]) for entry, _ in writes],
                )
        elif existing_keys or writes:
            if unchanged_keys:
                scope += " AND entry_key NOT IN (SELECT value FROM json_each(?))"
                parameters = (*parameters, json.dumps(sorted(unchanged_keys)))
            connection.execute(f"DELETE FROM systems_entries WHERE {scope}", parameters)

        if writes:
            connection.executemany(
                f"""
                INSERT INTO systems_entries (
                    library_slug,
                    source_id,
                    {_ENTRY_REPLACEMENT_COLUMNS},
                    created_at,
                    updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [(library_slug, source_id, *row, now, now) for _, row in writes],
            )

        if owned:
            connection.commit()
        return len(entries)

    def create_import_run(
        self,
        *,
        library_slug: str,
        source_id: str,
        import_version: str = "",
        source_path: str = "",
        summary: dict[str, Any] | None = None,
        started_by_user_id: int | None = None,
    ) -> SystemsImportRunRecord:
        connection = self.assert_import_ownership()
        now = isoformat(utcnow())
        try:
            cursor = connection.execute(
                """
                INSERT INTO systems_import_runs (
                    library_slug,
                    source_id,
                    status,
                    import_version,
                    source_path,
                    summary_json,
                    started_at,
                    started_by_user_id
                )
                VALUES (?, ?, 'started', ?, ?, ?, ?, ?)
                """,
                (
                    library_slug,
                    source_id,
                    import_version,
                    source_path,
                    json.dumps(summary or {}, sort_keys=True),
                    now,
                    started_by_user_id,
                ),
            )
            connection.commit()
        except BaseException:
            self._rollback_owned_import_write(connection)
            raise
        row = get_db().execute(
            "SELECT * FROM systems_import_runs WHERE id = ?",
            (int(cursor.lastrowid),),
        ).fetchone()
        if row is None:
            raise RuntimeError("Failed to create import run.")
        return self._map_import_run(row)

    def get_import_run(self, import_run_id: int, *, connection=None) -> SystemsImportRunRecord | None:
        if connection is None:
            connection = get_db()
        row = connection.execute(
            "SELECT * FROM systems_import_runs WHERE id = ?",
            (import_run_id,),
        ).fetchone()
        return self._map_import_run(row)

    def list_import_runs(
        self,
        *,
        library_slug: str | None = None,
        source_id: str | None = None,
        source_ids: list[str] | None = None,
        limit: int | None = 20,
    ) -> list[SystemsImportRunRecord]:
        clauses: list[str] = []
        parameters: list[object] = []
        if library_slug:
            clauses.append("library_slug = ?")
            parameters.append(str(library_slug).strip())
        if source_id:
            clauses.append("source_id = ?")
            parameters.append(str(source_id).strip().upper())
        if source_ids is not None:
            if not source_ids:
                return []
            clauses.append(f"source_id IN ({','.join('?' for _ in source_ids)})")
            parameters.extend(source_ids)

        query = "SELECT * FROM systems_import_runs"
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY started_at DESC, id DESC"
        if limit is not None:
            query += " LIMIT ?"
            parameters.append(max(1, int(limit)))

        rows = get_db().execute(query, tuple(parameters)).fetchall()
        return [record for row in rows if (record := self._map_import_run(row)) is not None]

    def fail_import_run(self, import_run_id: int, *, summary: dict[str, Any] | None = None) -> None:
        connection = self.assert_import_ownership()
        try:
            self._set_import_run_status(connection, import_run_id, "failed", summary or {})
            connection.commit()
        except BaseException:
            self._rollback_owned_import_write(connection)
            raise

    def record_interrupted_import_run(self, import_run_id: int, *, connection=None) -> SystemsImportRunRecord:
        """Finalize a receipt after its caller has established that the attempt ended."""
        connection = self.assert_import_ownership(connection=connection)
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM systems_import_runs WHERE id = ? AND library_slug = ?",
                (import_run_id, DND_5E_SYSTEM_CODE),
            ).fetchone()
            run = self._map_import_run(row)
            if run is None:
                raise ValueError("That DND-5E Systems import run was not found.")
            if run.status != "started":
                connection.rollback()
                return run
            summary = json.loads(row["summary_json"])
            if not isinstance(summary, dict):
                raise ValueError("The started import run has an invalid receipt summary.")
            summary["failure_kind"] = "interrupted"
            summary.setdefault("error", "Import interrupted before it recorded a completed receipt.")
            self._set_import_run_status(connection, import_run_id, "failed", summary)
            result = self.get_import_run(import_run_id, connection=connection)
            if result is None:
                raise RuntimeError("The interrupted Systems import receipt is unavailable.")
            connection.commit()
            return result
        except BaseException:
            self._rollback_owned_import_write(connection)
            raise

    @staticmethod
    def _set_import_run_status(connection, import_run_id: int, status: str, summary: dict[str, Any]) -> None:
        cursor = connection.execute(
            """
            UPDATE systems_import_runs
            SET status = ?, summary_json = ?, completed_at = ?
            WHERE id = ? AND status = 'started'
            """,
            (status, json.dumps(summary, sort_keys=True), isoformat(utcnow()), import_run_id),
        )
        if cursor.rowcount != 1:
            raise ValueError("The Systems import run no longer accepts a terminal outcome.")

    def _map_library(self, row: sqlite3.Row | None) -> SystemsLibraryRecord | None:
        if row is None:
            return None
        return SystemsLibraryRecord(
            library_slug=str(row["library_slug"]),
            title=str(row["title"]),
            system_code=str(row["system_code"]),
            status=str(row["status"]),
            created_at=parse_timestamp(row["created_at"]) or utcnow(),
            updated_at=parse_timestamp(row["updated_at"]) or utcnow(),
        )

    def _map_source(self, row: sqlite3.Row | None) -> SystemsSourceRecord | None:
        if row is None:
            return None
        return SystemsSourceRecord(
            id=int(row["id"]),
            library_slug=str(row["library_slug"]),
            source_id=str(row["source_id"]),
            title=str(row["title"]),
            license_class=str(row["license_class"]),
            license_url=str(row["license_url"] or ""),
            attribution_text=str(row["attribution_text"] or ""),
            public_visibility_allowed=bool(row["public_visibility_allowed"]),
            requires_unofficial_notice=bool(row["requires_unofficial_notice"]),
            status=str(row["status"]),
            created_at=parse_timestamp(row["created_at"]) or utcnow(),
            updated_at=parse_timestamp(row["updated_at"]) or utcnow(),
        )

    def _map_import_run(self, row: sqlite3.Row | None) -> SystemsImportRunRecord | None:
        if row is None:
            return None
        return SystemsImportRunRecord(
            id=int(row["id"]),
            library_slug=str(row["library_slug"]),
            source_id=str(row["source_id"]),
            status=str(row["status"]),
            import_version=str(row["import_version"] or ""),
            source_path=str(row["source_path"] or ""),
            summary=self._load_json_object(row["summary_json"]),
            started_at=parse_timestamp(row["started_at"]) or utcnow(),
            completed_at=parse_timestamp(row["completed_at"]),
            started_by_user_id=int(row["started_by_user_id"]) if row["started_by_user_id"] is not None else None,
        )

    def _map_entry(self, row: sqlite3.Row | dict[str, Any] | None) -> SystemsEntryRecord | None:
        if row is None:
            return None
        return SystemsEntryRecord(**self._entry_fields(row))

    def _entry_fields(self, row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        return dict(
            id=int(row["id"]),
            library_slug=str(row["library_slug"]),
            source_id=str(row["source_id"]),
            entry_key=str(row["entry_key"]),
            entry_type=str(row["entry_type"]),
            slug=str(row["slug"]),
            title=str(row["title"]),
            source_page=str(row["source_page"] or ""),
            source_path=str(row["source_path"] or ""),
            search_text=str(row["search_text"] or ""),
            player_safe_default=bool(row["player_safe_default"]),
            dm_heavy=bool(row["dm_heavy"]),
            metadata=self._load_json_object(row["metadata_json"]),
            body=sanitize_nested_html_fields(self._load_json_object(row["body_json"])),
            rendered_html=sanitize_rich_html(row["rendered_html"]),
            created_at=parse_timestamp(row["created_at"]) or utcnow(),
            updated_at=parse_timestamp(row["updated_at"]) or utcnow(),
        )

    def _map_shared_entry_edit_event(
        self,
        row: sqlite3.Row | None,
    ) -> SystemsSharedEntryEditEventRecord | None:
        if row is None:
            return None
        return SystemsSharedEntryEditEventRecord(
            id=int(row["id"]),
            campaign_slug=str(row["campaign_slug"]),
            library_slug=str(row["library_slug"]),
            source_id=str(row["source_id"]),
            entry_key=str(row["entry_key"]),
            entry_slug=str(row["entry_slug"]),
            original_source_identity=self._load_json_object(row["original_source_identity_json"]),
            edited_fields=self._load_json_string_list(row["edited_fields_json"]),
            actor_user_id=int(row["actor_user_id"]) if row["actor_user_id"] is not None else None,
            audit_event_type=str(row["audit_event_type"]),
            audit_metadata=self._load_json_object(row["audit_metadata_json"]),
            created_at=parse_timestamp(row["created_at"]) or utcnow(),
        )

    def _map_campaign_policy(self, row: sqlite3.Row | None) -> CampaignSystemsPolicyRecord | None:
        if row is None:
            return None
        return CampaignSystemsPolicyRecord(
            campaign_slug=str(row["campaign_slug"]),
            library_slug=str(row["library_slug"]),
            status=str(row["status"]),
            allow_dm_shared_core_entry_edits=bool(row["allow_dm_shared_core_entry_edits"]),
            proprietary_acknowledged_at=parse_timestamp(row["proprietary_acknowledged_at"]),
            proprietary_acknowledged_by_user_id=(
                int(row["proprietary_acknowledged_by_user_id"])
                if row["proprietary_acknowledged_by_user_id"] is not None
                else None
            ),
            created_at=parse_timestamp(row["created_at"]) or utcnow(),
            updated_at=parse_timestamp(row["updated_at"]) or utcnow(),
            updated_by_user_id=int(row["updated_by_user_id"]) if row["updated_by_user_id"] is not None else None,
        )

    def _map_campaign_enabled_source(
        self,
        row: sqlite3.Row | None,
    ) -> CampaignEnabledSourceRecord | None:
        if row is None:
            return None
        return CampaignEnabledSourceRecord(
            campaign_slug=str(row["campaign_slug"]),
            library_slug=str(row["library_slug"]),
            source_id=str(row["source_id"]),
            is_enabled=bool(row["is_enabled"]),
            default_visibility=str(row["default_visibility"]),
            updated_at=parse_timestamp(row["updated_at"]) or utcnow(),
            updated_by_user_id=int(row["updated_by_user_id"]) if row["updated_by_user_id"] is not None else None,
        )

    def _map_campaign_entry_override(
        self,
        row: sqlite3.Row | None,
    ) -> CampaignEntryOverrideRecord | None:
        if row is None:
            return None
        raw_enabled = row["is_enabled_override"]
        return CampaignEntryOverrideRecord(
            campaign_slug=str(row["campaign_slug"]),
            library_slug=str(row["library_slug"]),
            entry_key=str(row["entry_key"]),
            visibility_override=str(row["visibility_override"]) if row["visibility_override"] is not None else None,
            is_enabled_override=(bool(raw_enabled) if raw_enabled is not None else None),
            updated_at=parse_timestamp(row["updated_at"]) or utcnow(),
            updated_by_user_id=int(row["updated_by_user_id"]) if row["updated_by_user_id"] is not None else None,
        )

    def _load_json_object(self, raw_value: str | None) -> dict[str, Any]:
        if not raw_value:
            return {}
        try:
            parsed = json.loads(raw_value)
        except json.JSONDecodeError:
            return {}
        return parsed if isinstance(parsed, dict) else {}

    def _load_json_string_list(self, raw_value: str | None) -> list[str]:
        if not raw_value:
            return []
        try:
            parsed = json.loads(raw_value)
        except json.JSONDecodeError:
            return []
        if not isinstance(parsed, list):
            return []
        return [str(value) for value in parsed if str(value)]

    def _build_entry_search_clause(
        self,
        normalized_query: str,
        *,
        include_source_id: bool,
        column_prefix: str = "",
    ) -> tuple[str, list[str]]:
        search_terms = [term for term in normalized_query.split() if term]
        if not search_terms:
            return "", []

        clauses: list[str] = []
        parameters: list[str] = []
        ammunition_metadata = f"{column_prefix}metadata_json"
        ammunition_family = f"json_extract({ammunition_metadata}, '$.ammunition.family')"
        ammunition_tier = f"json_extract({ammunition_metadata}, '$.ammunition.tier')"
        ammunition_unit = f"json_extract({ammunition_metadata}, '$.ammunition.unit_kind')"
        for term in search_terms:
            like_value = f"%{term}%"
            term_clauses = [
                f"LOWER({column_prefix}title) LIKE ?",
                f"LOWER({column_prefix}entry_type) LIKE ?",
            ]
            parameters.extend([like_value, like_value])
            if include_source_id:
                term_clauses.append(f"LOWER({column_prefix}source_id) LIKE ?")
                parameters.append(like_value)
            # Only this bounded, structured family label joins ordinary search.
            # Do not search arbitrary item metadata, aliases, or source prose.
            term_clauses.append(f"""(
                {column_prefix}entry_type = 'item'
                AND {ammunition_family} = 'ammunition'
                AND json_type({ammunition_metadata}, '$.ammunition.tier') = 'integer'
                AND {ammunition_tier} BETWEEN 1 AND 3
                AND {ammunition_unit} IN ('single', 'bundle')
                AND ({ammunition_family} || ' +' || {ammunition_tier} || ' ' || {ammunition_unit}) LIKE ?
            )""")
            parameters.append(like_value)
            clauses.append(f"({' OR '.join(term_clauses)})")
        return f" AND {' AND '.join(clauses)}", parameters


_NATIVE_FEATURE_METHODS = {name: getattr(SystemsStore, name) for name in (
    "_map_entry", "_entry_fields", "_entry_rows_for_campaign", "_feature_catalog_facts",
    "_load_json_object", "list_entries_for_campaign", "_sort_entries_for_source_browse")}
_NATIVE_ENTRY_CLASS = SystemsEntryRecord
_NATIVE_ENTRY_INIT = SystemsEntryRecord.__init__
_NATIVE_STORE_CLASS = SystemsStore
_NATIVE_ENTRY_LAYOUT = tuple((name, value) for name, value in vars(SystemsEntryRecord).items()
                             if name != "__slotnames__")
_NATIVE_ENTRY_SLOTNAMES = tuple(SystemsEntryRecord.__slots__)
_NATIVE_SLOT_CACHE_ABSENT = object()
_NATIVE_ENTRY_PROTOCOLS = {name: getattr(SystemsEntryRecord, name) for name in (
    "__new__", "__init__", "__getattribute__", "__setattr__", "__eq__")}
_NATIVE_ENTRY_FIELDS = tuple((field, field.name, field.init) for field in fields(SystemsEntryRecord))
_NATIVE_STORE_ACCESS = SystemsStore.__getattribute__
_NATIVE_STORE_DICT = vars(SystemsStore)["__dict__"]
_NATIVE_INTERPRETERS = (sanitize_nested_html_fields, sanitize_rich_html, parse_timestamp, utcnow)


def _native_entry_layout_matches():
    layout = vars(SystemsEntryRecord)
    slotnames = layout.get("__slotnames__", _NATIVE_SLOT_CACHE_ABSENT)
    has_cache = slotnames is not _NATIVE_SLOT_CACHE_ABSENT
    if has_cache:
        # copyreg lazily records these existing physical slots during ordinary
        # deepcopy. This adds no field or callback to the record's recipe.
        if type(slotnames) is not list or len(slotnames) != len(_NATIVE_ENTRY_SLOTNAMES):
            return False
        if any(type(name) is not str or name != expected
               for name, expected in zip(slotnames, _NATIVE_ENTRY_SLOTNAMES)):
            return False
    return (len(layout) == len(_NATIVE_ENTRY_LAYOUT) + int(has_cache)
            and all(name in layout and layout[name] is value
                    for name, value in _NATIVE_ENTRY_LAYOUT))


def _ordinary_feature_store(store):
    """The existing native backing-store recipe, without phase capability."""
    return (SystemsStore is _NATIVE_STORE_CLASS
        and type(store) is _NATIVE_STORE_CLASS
        and SystemsStore.__getattribute__ is _NATIVE_STORE_ACCESS
        and vars(SystemsStore).get("__dict__") is _NATIVE_STORE_DICT
        and not any(name in object.__getattribute__(store, "__dict__")
                    for name in _NATIVE_FEATURE_METHODS)
        and all(vars(SystemsStore).get(name) is original
                for name, original in _NATIVE_FEATURE_METHODS.items())
        and SystemsEntryRecord is _NATIVE_ENTRY_CLASS
        and SystemsEntryRecord.__init__ is _NATIVE_ENTRY_INIT
        and _native_entry_layout_matches()
        and all(getattr(SystemsEntryRecord, name) is value
                for name, value in _NATIVE_ENTRY_PROTOCOLS.items())
        and len(fields(SystemsEntryRecord)) == len(_NATIVE_ENTRY_FIELDS)
        and all(field is original and field.name is name and field.init is init
                for field, (original, name, init) in zip(fields(SystemsEntryRecord), _NATIVE_ENTRY_FIELDS))
        and all(actual is expected for actual, expected in zip(
            (sanitize_nested_html_fields, sanitize_rich_html, parse_timestamp, utcnow),
            _NATIVE_INTERPRETERS)))


class ConnectionReadSystemsStore:
    """Closed composition view: no seed, refresh or mutation forwarding."""

    __slots__ = ("_store", "_connection", "_phase")

    def __init__(self, store, connection, phase):
        self._store = store
        self._connection = connection
        self._phase = phase

    def __getattr__(self, name):
        # A refusal, never delegation to a mutation/bootstrap API. Optional
        # unsupported-capability probes cannot leave this phase issuable.
        if self._phase is not None:
            self._phase.owner._failed = True
        raise AttributeError("Unsupported phase Systems read capability.")

    def _read(self, method, args, kwargs):
        def load():
            return getattr(self._store, method)(*args, **kwargs, connection=self._connection)
        if self._phase is None:
            return load()
        return self._phase.store_read(method, args, kwargs, load)

    def _supports_feature_facts(self):
        # Identity-only checks over known stock classes/functions. Do not probe
        # __func__ or equality on a caller-provided callable or metaclass.
        return (self._phase is not None and SystemsStore is _NATIVE_STORE_CLASS
            and type(self._store) is _NATIVE_STORE_CLASS
            and SystemsStore.__getattribute__ is _NATIVE_STORE_ACCESS
            and vars(SystemsStore).get("__dict__") is _NATIVE_STORE_DICT
            and not any(name in object.__getattribute__(self._store, "__dict__")
                        for name in _NATIVE_FEATURE_METHODS)
            and all(vars(SystemsStore).get(name) is original
                    for name, original in _NATIVE_FEATURE_METHODS.items())
            and SystemsEntryRecord is _NATIVE_ENTRY_CLASS
            and SystemsEntryRecord.__init__ is _NATIVE_ENTRY_INIT
            and _native_entry_layout_matches()
            and all(getattr(SystemsEntryRecord, name) is value
                    for name, value in _NATIVE_ENTRY_PROTOCOLS.items())
            and len(fields(SystemsEntryRecord)) == len(_NATIVE_ENTRY_FIELDS)
            and all(field is original and field.name is name and field.init is init
                    for field, (original, name, init) in zip(fields(SystemsEntryRecord), _NATIVE_ENTRY_FIELDS))
            and all(actual is expected for actual, expected in zip(
                (sanitize_nested_html_fields, sanitize_rich_html, parse_timestamp, utcnow),
                _NATIVE_INTERPRETERS)))

    def _supports_current_inputs(self):
        return (type(self) is ConnectionReadSystemsStore and self._supports_feature_facts()
            and not any(name in object.__getattribute__(self._store, "__dict__")
                        for name, _original in _CURRENT_INPUT_STORE_METHODS)
            and all(getattr(SystemsStore, name) is original for name, original in _CURRENT_INPUT_STORE_METHODS)
            and all(getattr(ConnectionReadSystemsStore, name) is original
                    for name, original in _CURRENT_INPUT_CONNECTION_METHODS))

    def _feature_catalog_facts(self, *args, **kwargs):
        if not self._supports_feature_facts():
            raise RuntimeError("Native feature facts require an ordinary Systems store.")
        if (kwargs.get("entry_type") not in {"classfeature", "subclassfeature", "item", "spell"}
                or kwargs.get("query", "") != "" or kwargs.get("limit") is not None
                or kwargs.get("offset", 0) != 0):
            raise ValueError("Unsupported native feature catalog selector.")
        return self._phase.store_fact_read("list_entries_for_campaign", args, kwargs,
            lambda: self._store._feature_catalog_facts(*args, **kwargs, connection=self._connection))

    def get_durable_revision(self, *args, **kwargs):
        return self._read("get_durable_revision", args, kwargs)

    def get_library_with_revision(self, *args, **kwargs):
        return self._read("get_library_with_revision", args, kwargs)

    def get_library(self, *args, **kwargs):
        return self._read("get_library", args, kwargs)

    def get_source(self, *args, **kwargs):
        return self._read("get_source", args, kwargs)

    def list_sources(self, *args, **kwargs):
        return self._read("list_sources", args, kwargs)

    def get_campaign_policy(self, *args, **kwargs):
        return self._read("get_campaign_policy", args, kwargs)

    def get_campaign_enabled_source(self, *args, **kwargs):
        return self._read("get_campaign_enabled_source", args, kwargs)

    def list_campaign_enabled_sources(self, *args, **kwargs):
        return self._read("list_campaign_enabled_sources", args, kwargs)

    def get_campaign_entry_override(self, *args, **kwargs):
        return self._read("get_campaign_entry_override", args, kwargs)

    def list_campaign_entry_overrides(self, *args, **kwargs):
        return self._read("list_campaign_entry_overrides", args, kwargs)

    def get_entry(self, *args, **kwargs):
        return self._read("get_entry", args, kwargs)

    def get_entry_by_slug(self, *args, **kwargs):
        return self._read("get_entry_by_slug", args, kwargs)

    def get_entry_by_identity(self, *args, **kwargs):
        return self._read("get_entry_by_identity", args, kwargs)

    def list_entries_for_source(self, *args, **kwargs):
        return self._read("list_entries_for_source", args, kwargs)

    def list_entries_for_campaign_source(self, *args, **kwargs):
        return self._read("list_entries_for_campaign_source", args, kwargs)

    def list_entries_for_campaign(self, *args, **kwargs):
        return self._read("list_entries_for_campaign", args, kwargs)

    def list_entries_for_campaign_by_identity(self, *args, **kwargs):
        return self._read("list_entries_for_campaign_by_identity", args, kwargs)

    def search_entries(self, *args, **kwargs):
        return self._read("search_entries", args, kwargs)

    def _search_eligible_campaign_entries(self, *args, **kwargs):
        return self._read("_search_eligible_campaign_entries", args, kwargs)


_CURRENT_INPUT_STORE_METHODS = tuple((name, getattr(SystemsStore, name)) for name in (
    "get_entry", "get_entry_by_slug", "list_entries_for_campaign_by_identity",
    "get_campaign_entry_override", "list_campaign_enabled_sources", "list_campaign_entry_overrides"))
_CURRENT_INPUT_CONNECTION_METHODS = tuple((name, getattr(ConnectionReadSystemsStore, name)) for name in (
    "__getattribute__", "_read", "_supports_feature_facts", "_supports_current_inputs", "get_entry", "get_entry_by_slug",
    "list_entries_for_campaign_by_identity", "get_campaign_entry_override",
    "list_campaign_enabled_sources", "list_campaign_entry_overrides"))
_CURRENT_INPUT_CONNECTION_CLASS = ConnectionReadSystemsStore
_CURRENT_INPUT_CONNECTION_SUPPORT = ConnectionReadSystemsStore._supports_current_inputs


def ordinary_current_input_store(store):
    if (type(store) is not _CURRENT_INPUT_CONNECTION_CLASS
            or ConnectionReadSystemsStore is not _CURRENT_INPUT_CONNECTION_CLASS
            or any(getattr(_CURRENT_INPUT_CONNECTION_CLASS, name) is not original
                   for name, original in _CURRENT_INPUT_CONNECTION_METHODS)):
        return False
    return _CURRENT_INPUT_CONNECTION_SUPPORT(store)


# These declarations are captured once at ordinary module import. The guard
# still performs fresh SQL/interpretation; only its stock output representation
# may omit an intermediate record list. Unknown hooks retain ordinary reads.
from ._native_read_policy import _capture_function_recipe, _function_recipe_matches
from . import character_source_reads as _source_observations
from . import rich_text as _roster_rich_text

_ROSTER_CATALOG_TEXT_RECIPES = tuple((name, _capture_function_recipe(vars(_roster_rich_text)[name]))
    for name in ("sanitize_rich_html", "sanitize_nested_html_fields", "_rich_html_shared_key",
                 "_allow_rich_text_attribute", "_is_allowed_url", "_decode_url_for_policy",
                 "_build_rich_html_cleaner", "_sanitize_rich_html_uncached"))
_ROSTER_CATALOG_TIMESTAMP = _capture_function_recipe(parse_timestamp)
_ROSTER_CATALOG_JSON_LOADS = _capture_function_recipe(json.loads)
_PREPARATION_CATALOG_CONTENT = ContextVar("preparation_catalog_content", default=None)


@contextmanager
def preparation_catalog_content(app, connection):
    """Retain bounded interpreted content while the worker compiles a batch."""
    from flask import current_app, has_request_context

    if has_request_context() or current_app._get_current_object() is not app or get_db() is not connection:
        raise RuntimeError("Catalog preparation requires the worker connection.")
    token = _PREPARATION_CATALOG_CONTENT.set((app, connection, {}))
    try:
        yield
    finally:
        _PREPARATION_CATALOG_CONTENT.reset(token)


def _roster_catalog_policy(store):
    rich_text = _roster_rich_text
    if (not _ordinary_feature_store(store)
            or not _function_recipe_matches(_ROSTER_CATALOG_JSON_LOADS, json.loads)
            or not _function_recipe_matches(_ROSTER_CATALOG_TIMESTAMP, parse_timestamp)
            or not all(_function_recipe_matches(recipe, vars(SystemsStore).get(name))
                       for name, _original, recipe in _GUARD_STORE_FUNCTIONS)
            or not all(_function_recipe_matches(recipe, function)
                       for function, recipe in _GUARD_INTERPRETATION_FUNCTIONS)
            or not all(_function_recipe_matches(recipe, vars(rich_text).get(name))
                       for name, recipe in _ROSTER_CATALOG_TEXT_RECIPES)):
        return None
    clean = rich_text.qualified_cleaner_method(rich_text.bleach.sanitizer.Cleaner)
    if clean is None:
        return None
    return rich_text._rich_html_shared_key("", clean), frozenset(rich_text._HTML_FIELD_NAMES)


def _roster_catalog_inputs(store, rows, args, kwargs):
    from flask import current_app, has_app_context, has_request_context, request
    from .committed_publication import (
        _snapshot_connection_supported, character_api_campaign_request, character_browser_campaign_request,
        session_passive_score_roster_request,
    )

    if not args:
        return None
    worker = None
    if has_request_context():
        if not ((request.endpoint == "api.character_list" and character_api_campaign_request(args[0]))
                or (request.endpoint == "campaign_play_view" and request.args.get("compare") == "1"
                    and character_browser_campaign_request(args[0]))
                or (request.endpoint == "character_read_view"
                    and request.args.get("page", "").strip().lower() in {"", "quick"}
                    and character_browser_campaign_request(args[0]))
                or (request.endpoint == "character_session_notes" and request.method == "POST"
                    and (request.view_args or {}).get("campaign_slug") == args[0])
                or session_passive_score_roster_request(args[0])):
            return None
    else:
        worker = _PREPARATION_CATALOG_CONTENT.get()
        if (worker is None or not has_app_context() or worker[0] is not current_app._get_current_object()
                or worker[1] is not kwargs.get("connection")):
            return None
    if (type(rows) is not list or not 0 < len(rows) <= 1536
            or kwargs.get("entry_type") not in {"classfeature", "subclassfeature", "item", "spell"}
            or kwargs.get("connection") is not get_db() or not get_db().in_transaction
            or not _snapshot_connection_supported(get_db())):
        return None
    policy = _roster_catalog_policy(store)
    if policy is None or any(type(row) is not sqlite3.Row for row in rows):
        return None
    columns = tuple(rows[0].keys())
    if "created_at" not in columns or "updated_at" not in columns:
        return None
    values = tuple(tuple(row) for row in rows)
    if any(type(value) not in {str, bytes, int, type(None)} for row in values for value in row):
        return None
    # Missing/invalid timestamps use utcnow in the ordinary interpreter.
    # Such rows must be interpreted again, even with identical SQLite bytes.
    created, updated = columns.index("created_at"), columns.index("updated_at")
    try:
        deterministic = all(type(row[created]) is str and type(row[updated]) is str
                            and parse_timestamp(row[created]) and parse_timestamp(row[updated]) for row in values)
    except (ValueError, OverflowError):
        return None
    if not deterministic:
        return None
    charge = sum(len(value) * (4 if type(value) is str else 1)
                 for row in values for value in row if type(value) is str or type(value) is bytes)
    if charge > 12 * 1024 * 1024:
        return None
    if worker is not None:
        memo = worker[2]
    else:
        memo = getattr(request, "_cpw_roster_catalog_observations", None)
        if memo is None:
            memo = request._cpw_roster_catalog_observations = {}
    return memo, kwargs["entry_type"], (policy, store, args[0], columns, values), charge


_GUARD_CONNECTION_CLASS = ConnectionReadSystemsStore
_GUARD_CONNECTION_DECLARATIONS = tuple((name, vars(ConnectionReadSystemsStore).get(name, _NATIVE_SLOT_CACHE_ABSENT))
    for name in ("__new__", "__init__", "__getattribute__", "__getattr__", "__setattr__", "__delattr__",
                 "__dict__", "__slots__", "_store", "_connection", "_phase", "_read", "list_entries_for_campaign", "_supports_feature_facts"))
_GUARD_STORE_FUNCTIONS = tuple((name, value, _capture_function_recipe(value))
    for name, value in _NATIVE_FEATURE_METHODS.items())
_GUARD_CONNECTION_FUNCTIONS = tuple((name, vars(ConnectionReadSystemsStore)[name],
    _capture_function_recipe(vars(ConnectionReadSystemsStore)[name]))
    for name in ("__init__", "__getattr__", "_read", "list_entries_for_campaign", "_supports_feature_facts"))
_GUARD_NATIVE_STORE_HELPER = _ordinary_feature_store
_GUARD_SOURCE_FREEZER_HELPER = _source_observations._ordinary_frozen_record_policy
_GUARD_INTERPRETATION_FUNCTIONS = tuple((function, _capture_function_recipe(function))
    for function in (_NATIVE_ENTRY_INIT, _native_entry_layout_matches,
                     _ordinary_feature_store, _GUARD_SOURCE_FREEZER_HELPER))


def _native_catalog_guard_policy(reader):
    if (SystemsStore is not _NATIVE_STORE_CLASS or SystemsEntryRecord is not _NATIVE_ENTRY_CLASS
            or ConnectionReadSystemsStore is not _GUARD_CONNECTION_CLASS
            or _ordinary_feature_store is not _GUARD_NATIVE_STORE_HELPER
            or _source_observations._ordinary_frozen_record_policy is not _GUARD_SOURCE_FREEZER_HELPER
            or type(reader) is not _GUARD_CONNECTION_CLASS
            or any(vars(_GUARD_CONNECTION_CLASS).get(name, _NATIVE_SLOT_CACHE_ABSENT) is not value
                   for name, value in _GUARD_CONNECTION_DECLARATIONS)
            or not all(_function_recipe_matches(recipe, vars(_GUARD_CONNECTION_CLASS).get(name))
                       for name, original, recipe in _GUARD_CONNECTION_FUNCTIONS)
            or not all(_function_recipe_matches(recipe, vars(SystemsStore).get(name))
                       for name, original, recipe in _GUARD_STORE_FUNCTIONS)
            or not all(_function_recipe_matches(recipe, function)
                       for function, recipe in _GUARD_INTERPRETATION_FUNCTIONS)):
        return False
    # Attribute access is now the captured stock slots/object implementation.
    return (reader._phase is None and _source_observations._ordinary_frozen_record_policy()
            and _native_entry_layout_matches() and _ordinary_feature_store(reader._store))


def _native_catalog_guard_selector(args, kwargs):
    """Inspect only the closed frozen scalar/container argument shape."""
    def scalar(value, kind):
        return (type(value) is tuple and len(value) == 3 and type(value[0]) is str
                and value[0] == "scalar" and value[1] is kind and type(value[2]) is kind)
    def sequence(value, kind):
        return (type(value) is tuple and len(value) == 3 and type(value[0]) is str
                and value[0] == "sequence" and value[1] is kind and type(value[2]) is tuple)
    if not sequence(args, tuple) or len(args[2]) != 3:
        return False
    campaign, library, sources = args[2]
    if (not scalar(campaign, str) or not scalar(library, str)
            or not sequence(sources, list) or not all(scalar(source, str) for source in sources[2])
            or type(kwargs) is not tuple or len(kwargs) != 2
            or type(kwargs[0]) is not str or kwargs[0] != "dict" or type(kwargs[1]) is not tuple):
        return False
    options = {}
    for item in kwargs[1]:
        if type(item) is not tuple or len(item) != 2 or not scalar(item[0], str):
            return False
        name, value = item[0][2], item[1]
        if name not in {"entry_type", "query", "limit", "offset"} or name in options:
            return False
        options[name] = value
    kind = options.get("entry_type")
    if not scalar(kind, str) or kind[2] not in {"classfeature", "subclassfeature", "item", "spell"}:
        return False
    return (("query" not in options or (scalar(options["query"], str) and options["query"][2] == ""))
        and ("limit" not in options or scalar(options["limit"], type(None)))
        and ("offset" not in options or (scalar(options["offset"], int) and options["offset"][2] == 0)))


def _fresh_guard_observation(reader, method, args, kwargs):
    """Fresh full facts; fallback retains getter-before-argument-thaw ordering."""
    if (type(method) is str and method == "list_entries_for_campaign"
            and _native_catalog_guard_policy(reader) and _native_catalog_guard_selector(args, kwargs)):
        positional, keywords = _source_observations.thaw(args), _source_observations.thaw(kwargs)
        observation = reader._store._feature_catalog_facts(
            *positional, **keywords, connection=reader._connection)
        if not _native_catalog_guard_policy(reader):
            raise _source_observations.SourceReadConflict(
                "Native catalog interpretation changed during the freshness read.")
        return observation, True
    return _source_observations.freeze(getattr(reader, method)(
        *_source_observations.thaw(args), **_source_observations.thaw(kwargs))), False
