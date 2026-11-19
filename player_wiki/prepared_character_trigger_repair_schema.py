"""Additive conflict-independent seeds for existing prepared bookkeeping.

Historical schema factories remain unchanged. Only the duplicate seed insert
is replaced; epoch advancement and OLD/NEW invalidation keep their exact SQL.
"""
from __future__ import annotations

from .prepared_character_schema import _invalidation_trigger


_TABLES = (
    "committed_source_current", "character_state", "auth_audit_log",
    "committed_character_portraits",
)


def _guard_head_seed(statement, scope, *, source_current=False):
    campaign = f"{scope}.campaign_slug"
    character = f"{scope}.object_ref" if source_current else f"{scope}.character_slug"
    condition = f"{scope}.object_kind='character'" if source_current else "1"
    valid = f"{campaign} IS NOT NULL AND {character} IS NOT NULL AND ({condition})"
    original = f"""INSERT OR IGNORE INTO prepared_character_heads(campaign_slug,character_slug)
        SELECT {campaign},{character} WHERE {valid};"""
    replacement = f"""INSERT INTO prepared_character_heads(campaign_slug,character_slug)
        SELECT {campaign},{character} WHERE {valid}
          AND NOT EXISTS(SELECT 1 FROM prepared_character_heads AS existing_head
              WHERE existing_head.campaign_slug={campaign}
                AND existing_head.character_slug={character});"""
    if statement.count(original) != 1:
        raise ValueError("Historical prepared head seed differs from migration25 input.")
    return statement.replace(original, replacement)


def schema_statements() -> tuple[str, ...]:
    """Replace exactly the thirteen owned seed triggers, without row writes."""
    statements = []
    for table in _TABLES:
        for operation in ("INSERT", "UPDATE", "DELETE"):
            scopes = ("OLD", "NEW") if operation == "UPDATE" else (
                "OLD" if operation == "DELETE" else "NEW",)
            statement = _invalidation_trigger(table, operation)
            for scope in scopes:
                statement = _guard_head_seed(
                    statement, scope, source_current=table == "committed_source_current")
            name = f"prepared_v1_{table}_{operation.lower()}"
            statements.extend((f"DROP TRIGGER IF EXISTS {name}", statement))
    statements.extend((
        "DROP TRIGGER IF EXISTS prepared_live_v1_head_insert",
        """CREATE TRIGGER IF NOT EXISTS prepared_live_v1_head_insert
        AFTER INSERT ON prepared_character_heads BEGIN
        INSERT INTO prepared_character_baseline_epochs(campaign_slug,character_slug,token)
        SELECT NEW.campaign_slug,NEW.character_slug,lower(hex(randomblob(32)))
        WHERE NOT EXISTS(SELECT 1 FROM prepared_character_baseline_epochs AS existing_epoch
            WHERE existing_epoch.campaign_slug=NEW.campaign_slug
              AND existing_epoch.character_slug=NEW.character_slug); END""",
    ))
    return tuple(statements)


PREPARED_CHARACTER_TRIGGER_REPAIR_SCHEMA_SQL = '\n\n'.join(
    statement.rstrip().removesuffix(';') + ';' for statement in schema_statements()
) + '\n'
