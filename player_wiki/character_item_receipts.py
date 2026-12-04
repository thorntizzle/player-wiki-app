"""Indexed candidates for item custody. The original audit row remains the proof."""
from __future__ import annotations

import json
import re
import sqlite3

SPELL_EVENT = "character_item_spell_action_applied"
AMMUNITION_EVENT = "character_prepared_item_action_applied"
ITEM_EVENTS = (SPELL_EVENT, AMMUNITION_EVENT)
MIGRATION_NAME = "0037_item_action_receipt_locators"

# The locator is disposable. Unclassified inserts and edits restore the old
# interpretation for that whole family and Character until classified.
ITEM_ACTION_RECEIPTS_V37_SQL = f"""
CREATE TABLE IF NOT EXISTS character_item_receipt_locators (
    audit_id INTEGER PRIMARY KEY,
    campaign_slug TEXT,
    character_slug TEXT,
    event_type TEXT NOT NULL,
    disposition TEXT NOT NULL DEFAULT 'legacy' CHECK (disposition IN ('legacy', 'cast', 'witness')),
    physical_id TEXT,
    CHECK ((disposition = 'witness') = (physical_id IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS idx_item_receipt_witness
    ON character_item_receipt_locators (campaign_slug, character_slug, event_type, physical_id, audit_id DESC)
    WHERE disposition = 'witness';
CREATE INDEX IF NOT EXISTS idx_item_receipt_legacy
    ON character_item_receipt_locators (campaign_slug, character_slug, event_type)
    WHERE disposition = 'legacy';
CREATE INDEX IF NOT EXISTS idx_item_receipt_audit_scope
    ON auth_audit_log (campaign_slug, character_slug, event_type, id DESC)
    WHERE character_slug IS NOT NULL;
CREATE TRIGGER IF NOT EXISTS character_item_receipt_insert
    AFTER INSERT ON auth_audit_log
    WHEN NEW.event_type IN {ITEM_EVENTS}
      OR EXISTS (SELECT 1 FROM character_item_receipt_locators WHERE audit_id = NEW.id)
BEGIN
    DELETE FROM character_item_receipt_locators WHERE audit_id = NEW.id;
    INSERT INTO character_item_receipt_locators (audit_id, campaign_slug, character_slug, event_type)
    SELECT NEW.id, NEW.campaign_slug, NEW.character_slug, NEW.event_type
    WHERE NEW.event_type IN {ITEM_EVENTS};
END;
CREATE TRIGGER IF NOT EXISTS character_item_receipt_update
    AFTER UPDATE ON auth_audit_log
    WHEN (OLD.id IS NOT NEW.id OR OLD.campaign_slug IS NOT NEW.campaign_slug
          OR OLD.character_slug IS NOT NEW.character_slug OR OLD.event_type IS NOT NEW.event_type
          OR OLD.metadata_json IS NOT NEW.metadata_json OR OLD.actor_user_id IS NOT NEW.actor_user_id)
      AND (OLD.event_type IN {ITEM_EVENTS} OR NEW.event_type IN {ITEM_EVENTS}
           OR EXISTS (SELECT 1 FROM character_item_receipt_locators WHERE audit_id = NEW.id))
BEGIN
    DELETE FROM character_item_receipt_locators WHERE audit_id IN (OLD.id, NEW.id);
    INSERT INTO character_item_receipt_locators (audit_id, campaign_slug, character_slug, event_type)
    SELECT NEW.id, NEW.campaign_slug, NEW.character_slug, NEW.event_type
    WHERE NEW.event_type IN {ITEM_EVENTS};
END;
CREATE TRIGGER IF NOT EXISTS character_item_receipt_delete
    AFTER DELETE ON auth_audit_log
    WHEN OLD.event_type IN {ITEM_EVENTS}
BEGIN
    DELETE FROM character_item_receipt_locators WHERE audit_id = OLD.id;
END;
"""

def _locator_schema_contract(schema_sql):
    # SQLite stores these canonical definitions without IF NOT EXISTS and the
    # final statement delimiter. Internal line breaks remain in sqlite_schema.
    objects = {}
    for statement in filter(str.strip, re.split(r"(?m)(?=^CREATE )", schema_sql)):
        command, definition = statement.strip().removesuffix(";").split(" IF NOT EXISTS ", 1)
        objects[definition.split(maxsplit=1)[0]] = command + " " + definition
    return objects


_LOCATOR_SCHEMA = _locator_schema_contract(ITEM_ACTION_RECEIPTS_V37_SQL)
_AUDIT_FIELDS = "id, campaign_slug, character_slug, event_type, actor_user_id, metadata_json"
_OWN_LOCATOR = """
    INSERT INTO main.character_item_receipt_locators
        (audit_id, campaign_slug, character_slug, event_type, disposition, physical_id)
    VALUES (?, ?, ?, ?, ?, ?)
    ON CONFLICT(audit_id) DO UPDATE SET campaign_slug = excluded.campaign_slug,
        character_slug = excluded.character_slug, event_type = excluded.event_type,
        disposition = excluded.disposition, physical_id = excluded.physical_id
"""

_CHECKPOINT_ROWS = f"""
    WITH scope(campaign_slug, character_slug, event_type) AS (VALUES (?, ?, ?)),
    usable AS (
        SELECT EXISTS (
            SELECT 1 FROM main.schema_migrations WHERE version = 37 AND name = '{MIGRATION_NAME}'
        ) AND NOT EXISTS (
            SELECT 1 FROM scope JOIN main.character_item_receipt_locators AS legacy
            WHERE legacy.campaign_slug = scope.campaign_slug AND legacy.character_slug = scope.character_slug
              AND legacy.event_type = scope.event_type AND legacy.disposition = 'legacy'
        ) AND (
            SELECT count(*) FROM main.sqlite_schema
            WHERE name IN {tuple(_LOCATOR_SCHEMA)}
              AND sql = json_extract(?, '$.' || name)
        ) = {len(_LOCATOR_SCHEMA)} AS ready
    ),
    requested(physical_id) AS (
        SELECT value FROM json_each(?) WHERE (SELECT ready FROM usable)
        UNION ALL
        SELECT DISTINCT witness.physical_id
        FROM scope CROSS JOIN main.character_item_receipt_locators AS witness
        WHERE witness.campaign_slug = scope.campaign_slug AND witness.character_slug = scope.character_slug
          AND witness.event_type = scope.event_type AND witness.disposition = 'witness'
          AND ? AND (SELECT ready FROM usable)
    )
    SELECT NULL AS id, NULL AS actor_user_id, NULL AS metadata_json
    WHERE NOT (SELECT ready FROM usable)
    UNION ALL
    SELECT audit.id, audit.actor_user_id, audit.metadata_json
    FROM scope CROSS JOIN requested
    CROSS JOIN main.auth_audit_log AS audit ON audit.id = (
        SELECT witness.audit_id FROM main.character_item_receipt_locators AS witness
        WHERE witness.campaign_slug = scope.campaign_slug AND witness.character_slug = scope.character_slug
          AND witness.event_type = scope.event_type AND witness.physical_id = requested.physical_id
          AND witness.disposition = 'witness'
        ORDER BY witness.audit_id DESC LIMIT 1
    )
      AND audit.campaign_slug = scope.campaign_slug AND audit.character_slug = scope.character_slug
      AND audit.event_type = scope.event_type
"""


def checkpoint_rows(connection, definition, event_type, physical_ids, *,
                    _sql=_CHECKPOINT_ROWS, _schema=json.dumps(_LOCATOR_SCHEMA)):
    from .character_item_capabilities import item_action_audit_rows

    keys = sorted(set(physical_ids)) if physical_ids is not None else []
    try:
        rows = connection.execute(_sql, (
            definition.campaign_slug, definition.character_slug, event_type,
            _schema, json.dumps(keys), physical_ids is None,
        )).fetchall()
    except sqlite3.OperationalError as error:
        missing_sidecar = str(error) in ("no such table: main.character_item_receipt_locators",
                                         "no such table: main.schema_migrations")
        missing_sidecar_column = str(error).startswith(("no such column: witness.", "no such column: legacy."))
        if not missing_sidecar and not missing_sidecar_column:
            raise
    else:
        if not rows or rows[0]["id"] is not None:
            return rows
    return item_action_audit_rows(connection, definition, event_type)


def _locator_from_row(row):
    aid, campaign, character, event, actor, raw = tuple(row)
    receipt = {"id": aid, "actor_user_id": actor, "metadata_json": raw}
    if event == SPELL_EVENT:
        from .character_item_storage import classify_receipt
    else:
        from .character_item_prepared import classify_receipt
    try:
        disposition, owner = classify_receipt(receipt)
    except (TypeError, ValueError, AttributeError, RecursionError):
        disposition, owner = "legacy", None
    return aid, campaign, character, event, disposition, owner


def classify_inserted_receipt(connection, audit_id):
    """Update the pending locator inside the audit insert's transaction."""
    row = connection.execute(f"SELECT {_AUDIT_FIELDS} FROM main.auth_audit_log WHERE id = ?", (audit_id,)).fetchone()
    try:
        connection.execute(_OWN_LOCATOR, _locator_from_row(row))
    except sqlite3.OperationalError as error:
        if str(error) != "no such table: main.character_item_receipt_locators":
            raise


def backfill_item_receipt_locators_v37(context):
    """Populate the first locator set in the migration's write transaction."""
    cursor = context.execute(f"""
        SELECT {_AUDIT_FIELDS} FROM main.auth_audit_log
        WHERE event_type IN (?, ?) ORDER BY id
    """, ITEM_EVENTS)
    for row in iter(cursor.fetchone, None):
        context.execute(_OWN_LOCATOR, _locator_from_row(row))
