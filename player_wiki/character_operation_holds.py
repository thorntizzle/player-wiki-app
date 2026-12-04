"""Current Character protections backed by retained legacy journal evidence."""
from __future__ import annotations

import sqlite3
from contextlib import closing
from functools import lru_cache

from .prepared_character_schema import _invalidation_trigger


TABLE = "character_operation_holds"
SCHEMA_VERSION = 30
_LEGACY_JOURNALS = (
    ("reconciliation", "character_reconciliation_operations"),
    ("deletion", "character_deletion_operations"),
)
_FIELDS = "operation_id, campaign_slug, character_slug, state, updated_at"
_PENDING = "('prepared', 'repository_pending', 'conflict')"
_OWNED_SCHEMA = "name GLOB 'character_operation_hold_*' OR tbl_name='character_operation_holds'"


def _pending_journal_expression():
    return " UNION ALL ".join(
        f"SELECT '{kind}' AS kind, {_FIELDS} FROM {table} WHERE state IN {_PENDING}"
        for kind, table in _LEGACY_JOURNALS
    )


def _journal_projection_trigger(kind, table, action):
    statements = []
    if action != "INSERT":
        statements.append(f"DELETE FROM {TABLE} WHERE kind='{kind}' AND operation_id=OLD.operation_id;")
    if action != "DELETE":
        # SQLite REPLACE can remove an existing row without firing its DELETE
        # trigger. Clear both possible keys before publishing the new hold.
        statements.append(f"""DELETE FROM {TABLE} WHERE kind='{kind}' AND (
            operation_id=NEW.operation_id OR
            (campaign_slug=NEW.campaign_slug AND character_slug=NEW.character_slug)
        );""")
        statements.append(f"""INSERT INTO {TABLE} (kind, {_FIELDS})
            SELECT '{kind}', NEW.operation_id, NEW.campaign_slug, NEW.character_slug, NEW.state, NEW.updated_at
            WHERE NEW.state IN {_PENDING};""")
    body = "\n".join(statements)
    return f"""CREATE TRIGGER IF NOT EXISTS character_operation_hold_{kind}_{action.lower()}
        AFTER {action} ON {table} BEGIN {body} END"""


def _schema():
    statements = [
        f"""CREATE TABLE IF NOT EXISTS {TABLE} (
            kind TEXT NOT NULL CHECK(kind IN ('reconciliation','deletion')),
            operation_id TEXT NOT NULL,
            campaign_slug TEXT NOT NULL,
            character_slug TEXT NOT NULL,
            state TEXT NOT NULL CHECK(state IN {_PENDING}),
            updated_at TEXT NOT NULL,
            PRIMARY KEY(kind, operation_id),
            UNIQUE(campaign_slug, character_slug, kind)
        )""",
    ]
    for kind, table in _LEGACY_JOURNALS:
        for action in ("INSERT", "UPDATE", "DELETE"):
            statements.append(_journal_projection_trigger(kind, table, action))
            statements.append(f"DROP TRIGGER IF EXISTS prepared_v1_{table}_{action.lower()}")
    for action in ("INSERT", "UPDATE", "DELETE"):
        statements.append(_invalidation_trigger(TABLE, action))
    statements.append(
        f"INSERT OR IGNORE INTO {TABLE} (kind, {_FIELDS}) " + _pending_journal_expression()
    )
    return ";\n\n".join(statements) + ";\n"


CHARACTER_OPERATION_HOLDS_SCHEMA_SQL = _schema()


def has_character_operation_hold(
    connection: sqlite3.Connection, campaign_slug: str, character_slug: str,
) -> bool:
    return connection.execute(
        "SELECT 1 FROM character_operation_holds WHERE campaign_slug=? AND character_slug=? LIMIT 1",
        (campaign_slug, character_slug),
    ).fetchone() is not None


@lru_cache(maxsize=8)
def _expected_hold_schema(schema_version):
    from .migrations import MIGRATIONS
    from .prepared_character_live_schema import _expected_owned_schema

    if schema_version is None or schema_version == MIGRATIONS[-1].version:
        return tuple(
            row for row in _expected_owned_schema()
            if row[1].startswith("character_operation_hold_") or row[2] == TABLE
        )
    migration = next((row for row in MIGRATIONS if row.version == schema_version), None)
    if migration is None:
        return ()
    with closing(sqlite3.connect(":memory:")) as reference:
        reference.executescript(migration.payload.schema_sql)
        return tuple(reference.execute(
            f"SELECT type,name,tbl_name,sql FROM main.sqlite_schema WHERE {_OWNED_SCHEMA} ORDER BY type,name"
        ))


def matches_legacy_journals(connection: sqlite3.Connection, *, schema_version=None) -> bool:
    """Prove the hold index against the retained evidence at setup and restore."""
    schema = connection.execute(
        f"SELECT type,name,tbl_name,sql FROM main.sqlite_schema WHERE {_OWNED_SCHEMA} ORDER BY type,name"
    )
    if tuple(tuple(row) for row in schema.fetchall()) != _expected_hold_schema(schema_version):
        return False
    if connection.execute(
        f"SELECT 1 FROM sqlite_temp_schema WHERE {_OWNED_SCHEMA} LIMIT 1"
    ).fetchone():
        return False
    source = _pending_journal_expression()
    projected = f"SELECT kind, {_FIELDS} FROM {TABLE}"
    return connection.execute(
        f"""WITH journals AS ({source}), holds AS ({projected})
        SELECT NOT EXISTS (SELECT * FROM journals EXCEPT SELECT * FROM holds)
           AND NOT EXISTS (SELECT * FROM holds EXCEPT SELECT * FROM journals)"""
    ).fetchone()[0] == 1
