from __future__ import annotations

from datetime import datetime, timedelta
from itertools import batched
import sqlite3

from .auth_store import isoformat, parse_timestamp, utcnow
from .db import get_db
from .dm_content_models import (
    CampaignDMConditionDefinitionRecord,
    CampaignDMStatblockLibraryEntry,
    CampaignDMStatblockRecord,
)
from .source_health import (
    SourceHealthReference,
    SourceHealthResolution,
    SourceHealthTarget,
)


class CampaignDMContentConflictError(RuntimeError):
    pass


class CampaignDMContentStore:
    def count_statblocks(self, campaign_slug: str) -> int:
        return int(get_db().execute(
            "SELECT COUNT(*) FROM campaign_dm_statblocks WHERE campaign_slug = ?", (campaign_slug,),
        ).fetchone()[0])

    def list_statblocks(self, campaign_slug: str) -> list[CampaignDMStatblockRecord]:
        rows = get_db().execute(
            """
            SELECT *
            FROM campaign_dm_statblocks
            WHERE campaign_slug = ?
            ORDER BY updated_at DESC, title COLLATE NOCASE ASC, id DESC
            """,
            (campaign_slug,),
        ).fetchall()
        return [self._map_statblock(row) for row in rows]

    def list_statblock_summaries(self, campaign_slug: str, *, query: str = "") -> list[dict]:
        rows = get_db().execute(
            """
            SELECT id, title, subsection
            FROM campaign_dm_statblocks
            WHERE campaign_slug = ?
              AND (instr(lower(title), lower(?)) > 0 OR instr(lower(subsection), lower(?)) > 0)
            ORDER BY title COLLATE NOCASE ASC, id ASC
            """,
            (campaign_slug, query, query),
        ).fetchall()
        return [dict(row) for row in rows]

    def list_statblock_library(self, campaign_slug: str) -> list[CampaignDMStatblockLibraryEntry]:
        # Validate the ordinary row metadata without retrieving stored Markdown.
        rows = get_db().execute(
            """
            SELECT id, campaign_slug, title, NULL AS body_markdown, source_filename, subsection,
                   armor_class, max_hp, speed_text, movement_total, initiative_bonus,
                   created_at, updated_at, created_by_user_id, updated_by_user_id
            FROM campaign_dm_statblocks
            WHERE campaign_slug = ?
            ORDER BY updated_at DESC, title COLLATE NOCASE ASC, id DESC
            """,
            (campaign_slug,),
        ).fetchall()
        entries = []
        for row in rows:
            statblock = self._map_statblock(row)
            entries.append(CampaignDMStatblockLibraryEntry(
                id=statblock.id,
                title=statblock.title,
                source_filename=statblock.source_filename,
                subsection=statblock.subsection,
                armor_class=statblock.armor_class,
                max_hp=statblock.max_hp,
                speed_text=statblock.speed_text,
                initiative_bonus=statblock.initiative_bonus,
            ))
        return entries


    def get_statblock(self, campaign_slug: str, statblock_id: int) -> CampaignDMStatblockRecord | None:
        row = get_db().execute(
            """
            SELECT *
            FROM campaign_dm_statblocks
            WHERE campaign_slug = ? AND id = ?
            """,
            (campaign_slug, statblock_id),
        ).fetchone()
        return self._map_statblock(row)

    def existing_statblock_ids(self, campaign_slug: str, statblock_ids: set[int]) -> set[int]:
        existing = set()
        for batch in batched(sorted(statblock_ids), 128):
            placeholders = ", ".join("?" for _ in batch)
            rows = get_db().execute(
                f"""
                SELECT id FROM campaign_dm_statblocks
                WHERE campaign_slug = ? AND id IN ({placeholders})
                """,
                (campaign_slug, *batch),
            ).fetchall()
            existing.update(row["id"] for row in rows)
        return existing

    def resolve_source_health_statblock_targets(
        self,
        campaign_slug: str,
        references: tuple[SourceHealthReference, ...],
    ) -> dict[SourceHealthReference, SourceHealthResolution]:
        statblock_references = tuple(
            reference
            for reference in references
            if reference.target_kind == "dm_statblock" and reference.target_id
        )
        valid_ids: set[int] = set()
        for reference in statblock_references:
            try:
                statblock_id = int(reference.target_id)
            except (TypeError, ValueError):
                continue
            if statblock_id > 0:
                valid_ids.add(statblock_id)
        rows = []
        if valid_ids:
            ordered_ids = sorted(valid_ids)
            placeholders = ", ".join("?" for _ in ordered_ids)
            rows = get_db().execute(
                f"""
                SELECT id, updated_at
                FROM campaign_dm_statblocks
                WHERE campaign_slug = ?
                  AND id IN ({placeholders})
                ORDER BY id ASC
                """,
                (campaign_slug, *ordered_ids),
            ).fetchall()
        by_id = {int(row["id"]): row for row in rows}
        resolutions: dict[SourceHealthReference, SourceHealthResolution] = {}
        for reference in statblock_references:
            try:
                statblock_id = int(reference.target_id)
            except (TypeError, ValueError):
                statblock_id = 0
            if statblock_id not in by_id:
                resolutions[reference] = SourceHealthResolution()
                continue
            resolutions[reference] = SourceHealthResolution(
                targets=(
                    SourceHealthTarget(
                        target_kind="dm_statblock",
                        canonical_identity=f"dm_statblock:{campaign_slug}:{statblock_id}",
                        target_type="dm_statblock",
                        enabled=True,
                        accessible=True,
                        destination=f"/campaigns/{campaign_slug}/dm-content?lane=statblocks",
                    ),
                )
            )
        return resolutions

    def create_statblock(
        self,
        campaign_slug: str,
        *,
        title: str,
        body_markdown: str,
        source_filename: str,
        subsection: str,
        armor_class: int | None,
        max_hp: int,
        speed_text: str,
        movement_total: int,
        initiative_bonus: int,
        created_by_user_id: int | None = None,
    ) -> CampaignDMStatblockRecord:
        connection = get_db()
        now = isoformat(utcnow())
        try:
            cursor = connection.execute(
                """
                INSERT INTO campaign_dm_statblocks (
                    campaign_slug,
                    title,
                    body_markdown,
                    source_filename,
                    subsection,
                    armor_class,
                    max_hp,
                    speed_text,
                    movement_total,
                    initiative_bonus,
                    created_at,
                    updated_at,
                    created_by_user_id,
                    updated_by_user_id
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    campaign_slug,
                    title,
                    body_markdown,
                    source_filename,
                    subsection,
                    armor_class,
                    max_hp,
                    speed_text,
                    movement_total,
                    initiative_bonus,
                    now,
                    now,
                    created_by_user_id,
                    created_by_user_id,
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise CampaignDMContentConflictError(
                f"Unable to create statblock for {campaign_slug}/{title}."
            ) from exc
        connection.commit()

        statblock = self.get_statblock(campaign_slug, int(cursor.lastrowid))
        if statblock is None:
            raise RuntimeError("Failed to persist DM statblock.")
        return statblock

    def update_statblock(
        self,
        campaign_slug: str,
        statblock_id: int,
        *,
        title: str,
        body_markdown: str,
        subsection: str,
        armor_class: int | None,
        max_hp: int,
        speed_text: str,
        movement_total: int,
        initiative_bonus: int,
        updated_by_user_id: int | None = None,
        commit: bool = True,
    ) -> CampaignDMStatblockRecord:
        connection = get_db()
        now = isoformat(utcnow())
        try:
            cursor = connection.execute(
                """
                UPDATE campaign_dm_statblocks
                SET title = ?,
                    body_markdown = ?,
                    subsection = ?,
                    armor_class = ?,
                    max_hp = ?,
                    speed_text = ?,
                    movement_total = ?,
                    initiative_bonus = ?,
                    updated_at = ?,
                    updated_by_user_id = ?
                WHERE campaign_slug = ? AND id = ?
                """,
                (
                    title,
                    body_markdown,
                    subsection,
                    armor_class,
                    max_hp,
                    speed_text,
                    movement_total,
                    initiative_bonus,
                    now,
                    updated_by_user_id,
                    campaign_slug,
                    statblock_id,
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise CampaignDMContentConflictError(
                f"Unable to update statblock for {campaign_slug}/{title}."
            ) from exc
        if commit:
            connection.commit()

        if cursor.rowcount == 0:
            raise CampaignDMContentConflictError(
                f"Unable to update statblock {statblock_id} for {campaign_slug}."
            )
        statblock = self.get_statblock(campaign_slug, statblock_id)
        if statblock is None:
            raise RuntimeError("Failed to reload updated DM statblock.")
        return statblock

    def delete_statblock(
        self,
        campaign_slug: str,
        statblock_id: int,
    ) -> CampaignDMStatblockRecord | None:
        statblock = self.get_statblock(campaign_slug, statblock_id)
        if statblock is None:
            return None

        connection = get_db()
        connection.execute(
            """
            DELETE FROM campaign_dm_statblocks
            WHERE campaign_slug = ? AND id = ?
            """,
            (campaign_slug, statblock_id),
        )
        connection.commit()
        return statblock

    def count_condition_definitions(self, campaign_slug: str) -> int:
        return int(get_db().execute(
            "SELECT COUNT(*) FROM campaign_dm_condition_definitions WHERE campaign_slug = ?", (campaign_slug,),
        ).fetchone()[0])

    def list_condition_definitions(self, campaign_slug: str) -> list[CampaignDMConditionDefinitionRecord]:
        rows = get_db().execute(
            """
            SELECT *
            FROM campaign_dm_condition_definitions
            WHERE campaign_slug = ?
            ORDER BY name COLLATE NOCASE ASC, id ASC
            """,
            (campaign_slug,),
        ).fetchall()
        return [self._map_condition_definition(row) for row in rows]

    def list_condition_names(self, campaign_slug: str) -> list[tuple[int, str]]:
        rows = get_db().execute(
            "SELECT id, name FROM campaign_dm_condition_definitions WHERE campaign_slug = ?",
            (campaign_slug,),
        ).fetchall()
        return [(int(row["id"]), str(row["name"])) for row in rows]

    def get_condition_definition(
        self,
        campaign_slug: str,
        condition_definition_id: int,
    ) -> CampaignDMConditionDefinitionRecord | None:
        row = get_db().execute(
            """
            SELECT *
            FROM campaign_dm_condition_definitions
            WHERE campaign_slug = ? AND id = ?
            """,
            (campaign_slug, condition_definition_id),
        ).fetchone()
        return self._map_condition_definition(row)

    def create_condition_definition(
        self,
        campaign_slug: str,
        *,
        name: str,
        description_markdown: str,
        created_by_user_id: int | None = None,
        commit: bool = True,
    ) -> CampaignDMConditionDefinitionRecord:
        connection = get_db()
        now = isoformat(utcnow())
        try:
            cursor = connection.execute(
                """
                INSERT INTO campaign_dm_condition_definitions (
                    campaign_slug,
                    name,
                    description_markdown,
                    created_at,
                    updated_at,
                    created_by_user_id,
                    updated_by_user_id
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    campaign_slug,
                    name,
                    description_markdown,
                    now,
                    now,
                    created_by_user_id,
                    created_by_user_id,
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise CampaignDMContentConflictError(
                f"Unable to create custom condition for {campaign_slug}/{name}."
            ) from exc
        if commit:
            connection.commit()

        condition_definition = self.get_condition_definition(campaign_slug, int(cursor.lastrowid))
        if condition_definition is None:
            raise RuntimeError("Failed to persist DM condition definition.")
        return condition_definition

    def update_condition_definition(
        self,
        campaign_slug: str,
        condition_definition_id: int,
        *,
        name: str,
        description_markdown: str,
        previous_updated_at: datetime,
        updated_by_user_id: int | None = None,
        commit: bool = True,
    ) -> CampaignDMConditionDefinitionRecord:
        connection = get_db()
        # Every accepted edit advances the saved version, even with a fixed clock.
        now = max(utcnow(), previous_updated_at + timedelta(microseconds=1)).isoformat(timespec="microseconds")
        try:
            cursor = connection.execute(
                """
                UPDATE campaign_dm_condition_definitions
                SET name = ?,
                    description_markdown = ?,
                    updated_at = ?,
                    updated_by_user_id = ?
                WHERE campaign_slug = ? AND id = ?
                """,
                (
                    name,
                    description_markdown,
                    now,
                    updated_by_user_id,
                    campaign_slug,
                    condition_definition_id,
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise CampaignDMContentConflictError(
                f"Unable to update custom condition for {campaign_slug}/{name}."
            ) from exc
        if commit:
            connection.commit()

        if cursor.rowcount == 0:
            raise CampaignDMContentConflictError(
                f"Unable to update custom condition {condition_definition_id} for {campaign_slug}."
            )
        condition_definition = self.get_condition_definition(campaign_slug, condition_definition_id)
        if condition_definition is None:
            raise RuntimeError("Failed to reload updated DM condition definition.")
        return condition_definition

    def delete_condition_definition(
        self,
        campaign_slug: str,
        condition_definition_id: int,
    ) -> CampaignDMConditionDefinitionRecord | None:
        condition_definition = self.get_condition_definition(campaign_slug, condition_definition_id)
        if condition_definition is None:
            return None

        connection = get_db()
        connection.execute(
            """
            DELETE FROM campaign_dm_condition_definitions
            WHERE campaign_slug = ? AND id = ?
            """,
            (campaign_slug, condition_definition_id),
        )
        connection.commit()
        return condition_definition

    def _map_statblock(self, row: sqlite3.Row | None) -> CampaignDMStatblockRecord | None:
        if row is None:
            return None
        created_at = parse_timestamp(row["created_at"])
        updated_at = parse_timestamp(row["updated_at"])
        if created_at is None or updated_at is None:
            raise RuntimeError("Failed to map DM statblock timestamps.")
        return CampaignDMStatblockRecord(
            id=int(row["id"]),
            campaign_slug=str(row["campaign_slug"]),
            title=str(row["title"]),
            body_markdown=str(row["body_markdown"] or ""),
            source_filename=str(row["source_filename"] or ""),
            subsection=str(row["subsection"] or ""),
            armor_class=int(row["armor_class"]) if row["armor_class"] is not None else None,
            max_hp=int(row["max_hp"] or 0),
            speed_text=str(row["speed_text"] or ""),
            movement_total=int(row["movement_total"] or 0),
            initiative_bonus=int(row["initiative_bonus"] or 0),
            created_at=created_at,
            updated_at=updated_at,
            created_by_user_id=int(row["created_by_user_id"]) if row["created_by_user_id"] is not None else None,
            updated_by_user_id=int(row["updated_by_user_id"]) if row["updated_by_user_id"] is not None else None,
        )

    def _map_condition_definition(
        self,
        row: sqlite3.Row | None,
    ) -> CampaignDMConditionDefinitionRecord | None:
        if row is None:
            return None
        created_at = parse_timestamp(row["created_at"])
        updated_at = parse_timestamp(row["updated_at"])
        if created_at is None or updated_at is None:
            raise RuntimeError("Failed to map DM condition timestamps.")
        return CampaignDMConditionDefinitionRecord(
            id=int(row["id"]),
            campaign_slug=str(row["campaign_slug"]),
            name=str(row["name"]),
            description_markdown=str(row["description_markdown"] or ""),
            created_at=created_at,
            updated_at=updated_at,
            created_by_user_id=int(row["created_by_user_id"]) if row["created_by_user_id"] is not None else None,
            updated_by_user_id=int(row["updated_by_user_id"]) if row["updated_by_user_id"] is not None else None,
        )
