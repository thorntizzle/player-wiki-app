from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

from .auth_store import isoformat, parse_timestamp, utcnow
from .character_models import CharacterDefinition, CharacterStateRecord
from .character_service import validate_state
from .db import get_db


class CharacterStateConflictError(RuntimeError):
    pass


class CharacterStateUnavailableError(CharacterStateConflictError):
    """The target was missing or protected at the refused mutation boundary."""


_source_writer_connection: ContextVar[sqlite3.Connection | None] = ContextVar(
    "character_source_writer_connection", default=None,
)


@contextmanager
def source_write_transaction(*, campaign_slug=None):
    """Keep activated source proof and its dependent CAS in one writer view."""
    connection = get_db()
    if connection.in_transaction:
        if _source_writer_connection.get() is not connection:
            raise CharacterStateConflictError("Character source writer reservation is unavailable.")
        yield connection
        return
    try:
        connection.execute("BEGIN IMMEDIATE")
    except sqlite3.OperationalError as exc:
        if any(word in str(exc).lower() for word in ("locked", "busy")):
            raise CharacterStateConflictError(
                "Character source is busy. Refresh and retry the action."
            ) from exc
        raise
    token = _source_writer_connection.set(connection)
    from .campaign_rules_settings import writer_started, writer_ended
    from .db import rules_writer_finalization
    try:
        writer_started(connection, campaign_slug)
        yield connection
        from .campaign_rules_settings import before_commit
        before_commit(connection)
        with rules_writer_finalization(connection):
            connection.commit()
    except BaseException:
        if connection.in_transaction:
            with rules_writer_finalization(connection, rollback=True):
                connection.rollback()
        raise
    finally:
        try:
            writer_ended(connection)
        finally:
            _source_writer_connection.reset(token)


@contextmanager
def publication_source_write_transaction():
    """Bind a committed-publication reservation to dependent state writes."""
    from .committed_publication import _reserve

    connection = get_db()
    _reserve(connection)
    token = _source_writer_connection.set(connection)
    from .campaign_rules_settings import writer_started, writer_ended
    try:
        writer_started(connection)
        yield connection
        from .campaign_rules_settings import before_commit
        before_commit(connection)
        connection.commit()
    except BaseException:
        if connection.in_transaction:
            connection.rollback()
        raise
    finally:
        try:
            writer_ended(connection)
        finally:
            _source_writer_connection.reset(token)


def source_writer_owned(connection: sqlite3.Connection) -> bool:
    return _source_writer_connection.get() is connection


def source_writer_reserved(connection: sqlite3.Connection) -> bool:
    return connection.in_transaction and _source_writer_connection.get() is connection


_UNPROTECTED_STATE_WRITE = """
    NOT EXISTS (
        SELECT 1 FROM character_reconciliation_operations
        WHERE campaign_slug = ? AND character_slug = ?
          AND state IN ('prepared', 'repository_pending', 'conflict')
    )
    AND NOT EXISTS (
        SELECT 1 FROM character_deletion_operations
        WHERE campaign_slug = ? AND character_slug = ?
          AND state IN ('prepared', 'repository_pending', 'conflict')
    )
"""


@dataclass(slots=True)
class CharacterStateWriteResult:
    record: CharacterStateRecord
    created: bool


@dataclass(frozen=True, slots=True)
class PreparedCharacterState:
    validated_state: dict[str, Any]
    state_json: str


@dataclass(frozen=True, slots=True)
class ExactCharacterState:
    revision: int
    state_json: str
    state_digest: str
    updated_at: str
    updated_by_user_id: int | None
    state: dict[str, Any]


class CharacterStateStore:
    @staticmethod
    def prepare_initial_state(
        definition: CharacterDefinition,
        state: dict[str, Any],
        *, source_authority: Any | None = None,
        previous_state: dict[str, Any] | None = None,
    ) -> PreparedCharacterState:
        from .character_spell_slots import require_slot_grants_preserved
        from .character_item_casting import require_storage_preserved
        require_slot_grants_preserved(previous_state, state)
        require_storage_preserved(previous_state, state)
        from .character_item_prepared import require_preserved
        require_preserved(previous_state, state)
        from .character_artificer_assignments import require_preserved as preserve_assignments
        preserve_assignments(previous_state, state)
        validated = validate_state(
            definition, state, source_authority=source_authority,
            previous_state=previous_state,
        )
        return PreparedCharacterState(
            validated_state=validated,
            state_json=json.dumps(
                validated,
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
            ),
        )

    @staticmethod
    def insert_initial_state_in_transaction(
        connection: sqlite3.Connection,
        definition: CharacterDefinition,
        prepared: PreparedCharacterState,
        *,
        updated_at: str,
        updated_by_user_id: int | None = None,
    ) -> None:
        connection.execute(
            """
            INSERT INTO character_state (
                campaign_slug,
                character_slug,
                revision,
                state_json,
                updated_at,
                updated_by_user_id
            )
            VALUES (?, ?, 1, ?, ?, ?)
            """,
            (
                definition.campaign_slug,
                definition.character_slug,
                prepared.state_json,
                updated_at,
                updated_by_user_id,
            ),
        )

    def get_state(self, campaign_slug: str, character_slug: str) -> CharacterStateRecord | None:
        row = get_db().execute(
            """
            SELECT campaign_slug, character_slug, revision, state_json, updated_at, updated_by_user_id
            FROM character_state
            WHERE campaign_slug = ? AND character_slug = ?
            """,
            (campaign_slug, character_slug),
        ).fetchone()
        return self._map_state(row)

    def get_exact_state(
        self,
        campaign_slug: str,
        character_slug: str,
    ) -> ExactCharacterState | None:
        """Load the exact durable state tuple without normalizing or initializing it."""

        row = get_db().execute(
            """
            SELECT revision, state_json, updated_at, updated_by_user_id
            FROM character_state
            WHERE campaign_slug = ? AND character_slug = ?
            """,
            (campaign_slug, character_slug),
        ).fetchone()
        if row is None:
            return None
        state_json = str(row["state_json"])
        state = json.loads(state_json)
        if not isinstance(state, dict):
            raise ValueError("Character state must be a mapping.")
        return ExactCharacterState(
            revision=int(row["revision"]),
            state_json=state_json,
            state_digest=hashlib.sha256(state_json.encode("utf-8")).hexdigest(),
            updated_at=str(row["updated_at"]),
            updated_by_user_id=(
                int(row["updated_by_user_id"])
                if row["updated_by_user_id"] is not None
                else None
            ),
            state=state,
        )

    def list_states(
        self,
        campaign_slug: str,
        character_slugs: tuple[str, ...],
    ) -> dict[str, CharacterStateRecord]:
        """Read a bounded exact campaign subset in one query without initialization."""

        unique_slugs = tuple(dict.fromkeys(character_slugs))
        if len(unique_slugs) > 50:
            raise ValueError("Character state batch is capped at 50 refs.")
        if not unique_slugs:
            return {}
        placeholders = ", ".join("?" for _ in unique_slugs)
        rows = get_db().execute(
            f"""
            SELECT campaign_slug, character_slug, revision, state_json,
                   updated_at, updated_by_user_id
            FROM character_state
            WHERE campaign_slug = ?
              AND character_slug IN ({placeholders})
            ORDER BY character_slug ASC
            """,
            (campaign_slug, *unique_slugs),
        ).fetchall()
        records = [self._map_state(row) for row in rows]
        return {
            record.character_slug: record
            for record in records
            if record is not None
        }

    def list_reconciliation_protected_slugs(
        self,
        campaign_slug: str,
        character_slugs: tuple[str, ...],
    ) -> set[str]:
        """Read bounded active reconciliation/deletion protection in one query."""

        unique_slugs = tuple(dict.fromkeys(character_slugs))
        if len(unique_slugs) > 50:
            raise ValueError("Character protection batch is capped at 50 refs.")
        if not unique_slugs:
            return set()
        placeholders = ", ".join("?" for _ in unique_slugs)
        parameters = (campaign_slug, *unique_slugs)
        try:
            rows = get_db().execute(
                f"""
                SELECT DISTINCT character_slug FROM (
                    SELECT campaign_slug, character_slug, state
                    FROM character_reconciliation_operations
                    UNION ALL
                    SELECT campaign_slug, character_slug, state
                    FROM character_deletion_operations
                ) AS active_character_operations
                WHERE campaign_slug = ?
                  AND character_slug IN ({placeholders})
                  AND state IN ('prepared', 'repository_pending', 'conflict')
                ORDER BY character_slug ASC
                """,
                parameters,
            ).fetchall()
        except sqlite3.OperationalError as exc:
            if "no such table: character_deletion_operations" not in str(exc).lower():
                raise
            rows = get_db().execute(
                f"""
                SELECT DISTINCT character_slug
                FROM character_reconciliation_operations
                WHERE campaign_slug = ?
                  AND character_slug IN ({placeholders})
                  AND state IN ('prepared', 'repository_pending', 'conflict')
                ORDER BY character_slug ASC
                """,
                parameters,
            ).fetchall()
        return {str(row["character_slug"]) for row in rows}

    def initialize_state_if_missing(
        self,
        definition: CharacterDefinition,
        state: dict[str, Any],
        *,
        updated_by_user_id: int | None = None,
    ) -> CharacterStateWriteResult:
        from .committed_publication import active
        if active():
            raise CharacterStateUnavailableError(
                "Committed Character state can only be created with its definition publication."
            )
        existing = self.get_state(definition.campaign_slug, definition.character_slug)
        if existing is not None:
            return CharacterStateWriteResult(record=existing, created=False)

        prepared = self.prepare_initial_state(definition, state)
        connection = get_db()
        # A definition loaded before deletion/publication is not permission to
        # recreate mutable state. The owner coordinator uses its separate insert
        # primitive while journaling; this is the ordinary initialization path.
        cursor = connection.execute(
            f"""
            INSERT INTO character_state (
                campaign_slug, character_slug, revision, state_json,
                updated_at, updated_by_user_id
            )
            SELECT ?, ?, 1, ?, ?, ? WHERE {_UNPROTECTED_STATE_WRITE}
            """,
            (
                definition.campaign_slug, definition.character_slug,
                prepared.state_json, isoformat(utcnow()), updated_by_user_id,
                definition.campaign_slug, definition.character_slug,
                definition.campaign_slug, definition.character_slug,
            ),
        )
        if cursor.rowcount != 1:
            connection.rollback()
            raise CharacterStateUnavailableError("Character state initialization conflict.")
        connection.commit()
        created = self.get_state(definition.campaign_slug, definition.character_slug)
        if created is None:
            raise RuntimeError("Failed to initialize character state")
        return CharacterStateWriteResult(record=created, created=True)

    def require_writable_state(
        self,
        definition: CharacterDefinition,
        *,
        expected_revision: int,
    ) -> CharacterStateRecord:
        """Linearize a mutation no-op without writing or changing transaction ownership."""

        from .committed_publication import active
        if active() and not source_writer_reserved(get_db()):
            raise CharacterStateConflictError("Character source writer reservation is unavailable.")

        row = get_db().execute(
            f"""
            SELECT campaign_slug, character_slug, revision, state_json,
                   updated_at, updated_by_user_id,
                   ({_UNPROTECTED_STATE_WRITE}) AS state_writable
            FROM character_state
            WHERE campaign_slug = ? AND character_slug = ?
            """,
            (
                definition.campaign_slug, definition.character_slug,
                definition.campaign_slug, definition.character_slug,
                definition.campaign_slug, definition.character_slug,
            ),
        ).fetchone()
        if row is None or not row["state_writable"]:
            raise CharacterStateUnavailableError("Character is unavailable for updates.")
        record = self._map_state(row)
        if record is None or record.revision != expected_revision:
            raise CharacterStateConflictError("Character state changed before the requested action.")
        return record

    def replace_state(
        self,
        definition: CharacterDefinition,
        state: dict[str, Any],
        *,
        expected_revision: int,
        updated_by_user_id: int | None = None,
        commit: bool = True,
        source_authority: Any | None = None,
        previous_state: dict[str, Any] | None = None,
        initial_item_charge_id: str | None = None,
        slot_grant_intent: Any | None = None,
        item_spell_intent: Any | None = None,
        item_action_intent: Any | None = None,
        prepared_item_intent: Any | None = None,
        assignment_intent: Any | None = None,
    ) -> CharacterStateRecord:
        from .committed_publication import active
        if active() and not source_writer_reserved(get_db()):
            raise CharacterStateConflictError("Character source writer reservation is unavailable.")
        # Activation callers may omit previous_state. The durable preimage,
        # never a caller-supplied copy, owns contribution preservation.
        from .character_spell_slots import validate_slot_grant_transition
        current = get_db().execute("""SELECT revision,state_json FROM character_state
            WHERE campaign_slug=? AND character_slug=?""",
            (definition.campaign_slug, definition.character_slug)).fetchone()
        if current is None or current["revision"] != expected_revision:
            raise CharacterStateConflictError("Character state changed before the slot action.")
        prior = json.loads(current["state_json"])
        from .character_artificer_assignments import validate_transition as validate_assignments
        if assignment_intent is not None and (not active()
                or type(updated_by_user_id) is not int or updated_by_user_id < 1
                or assignment_intent.actor_id != updated_by_user_id
                or any(value is not None for value in (item_spell_intent, slot_grant_intent,
                    initial_item_charge_id, item_action_intent, prepared_item_intent))):
            raise ValueError("Assignment custody needs its authenticated actor and exclusive transaction.")
        validate_assignments(prior, state, definition, source_authority, assignment_intent)
        from .character_item_actions import validate_transition as validate_item_action
        if item_action_intent is not None and (not active()
                or type(updated_by_user_id) is not int or updated_by_user_id < 1):
            raise ValueError("A noncasting item action requires an authenticated actor and committed source state.")
        if item_action_intent is not None and any(value is not None for value in (
                item_spell_intent, slot_grant_intent, initial_item_charge_id, prepared_item_intent)):
            raise ValueError("A noncasting item use owns one exact counter transition.")
        if prepared_item_intent is not None and (not active()
                or type(updated_by_user_id) is not int or updated_by_user_id < 1
                or any(value is not None for value in (item_spell_intent, slot_grant_intent, initial_item_charge_id, item_action_intent))):
            raise ValueError("Prepared ammunition requires its authenticated actor and exclusive transaction.")
        from .character_item_prepared import validate_transition as validate_prepared
        validate_prepared(prior, state, definition, source_authority, prepared_item_intent)
        validate_item_action(prior, state, definition, source_authority, item_action_intent)
        from .character_item_casting import validate_transition
        validate_transition(prior, state, definition, source_authority, item_spell_intent)
        if item_spell_intent is None and prepared_item_intent is None:
            validate_slot_grant_transition(prior, state, definition, source_authority, slot_grant_intent)
        elif slot_grant_intent is not None:
            raise ValueError("An item spell action owns its exact combined slot/storage transition.")
        validated = validate_state(
            definition, state, source_authority=source_authority,
            previous_state=previous_state,
            initial_item_charge_id=initial_item_charge_id,
        )
        validate_item_action(prior, validated, definition, source_authority, item_action_intent)
        validate_prepared(prior, validated, definition, source_authority, prepared_item_intent)
        validate_assignments(prior, validated, definition, source_authority, assignment_intent)
        connection = get_db()
        updated_at = isoformat(utcnow())
        from .campaign_rules_settings import before_dml
        before_dml(connection, definition.campaign_slug)
        cursor = connection.execute(
            f"""
            UPDATE character_state
            SET revision = revision + 1,
                state_json = ?,
                updated_at = ?,
                updated_by_user_id = ?
            WHERE campaign_slug = ? AND character_slug = ? AND revision = ?
              AND {_UNPROTECTED_STATE_WRITE}
            """,
            (
                json.dumps(validated, sort_keys=True),
                updated_at,
                updated_by_user_id,
                definition.campaign_slug,
                definition.character_slug,
                expected_revision,
                definition.campaign_slug,
                definition.character_slug,
                definition.campaign_slug,
                definition.character_slug,
            ),
        )
        if cursor.rowcount != 1:
            # The refused UPDATE still owns the writer reservation. Capture why
            # recovery is needed before rollback lets a deletion remove its journal.
            available = connection.execute(
                f"""SELECT EXISTS (
                    SELECT 1 FROM character_state
                    WHERE campaign_slug = ? AND character_slug = ?
                ) AND ({_UNPROTECTED_STATE_WRITE})""",
                (definition.campaign_slug, definition.character_slug,
                 definition.campaign_slug, definition.character_slug,
                 definition.campaign_slug, definition.character_slug),
            ).fetchone()[0]
            if commit:
                connection.rollback()
            error_type = CharacterStateConflictError if available else CharacterStateUnavailableError
            raise error_type(
                f"State update conflict for {definition.campaign_slug}/{definition.character_slug}"
            )
        if commit:
            connection.commit()
        row = connection.execute(
            """
            SELECT campaign_slug, character_slug, revision, state_json, updated_at, updated_by_user_id
            FROM character_state
            WHERE campaign_slug = ? AND character_slug = ?
            """,
            (definition.campaign_slug, definition.character_slug),
        ).fetchone()
        record = self._map_state(row)
        if record is None:
            raise RuntimeError("Character state disappeared after update")
        return record

    def delete_state(self, campaign_slug: str, character_slug: str) -> CharacterStateRecord | None:
        from .committed_publication import active
        if active():
            raise CharacterStateUnavailableError(
                "Committed Character state can only be deleted with its definition publication."
            )
        existing = self.get_state(campaign_slug, character_slug)
        if existing is None:
            return None

        connection = get_db()
        connection.execute(
            """
            DELETE FROM character_state
            WHERE campaign_slug = ? AND character_slug = ?
            """,
            (campaign_slug, character_slug),
        )
        connection.commit()
        return existing

    def _map_state(self, row: sqlite3.Row | None) -> CharacterStateRecord | None:
        if row is None:
            return None
        return CharacterStateRecord(
            campaign_slug=str(row["campaign_slug"]),
            character_slug=str(row["character_slug"]),
            revision=int(row["revision"]),
            state=json.loads(row["state_json"]),
            updated_at=parse_timestamp(row["updated_at"]) or utcnow(),
            updated_by_user_id=int(row["updated_by_user_id"]) if row["updated_by_user_id"] is not None else None,
        )
