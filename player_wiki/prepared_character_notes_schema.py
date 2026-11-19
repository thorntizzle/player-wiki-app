"""Migration 24: player-owned Markdown is live text, not a mechanics input.

Preserve the complete structural/resource/Avatar signature and replace only
the existing string atom directly beneath the root notes object. Migration
19's independent full observation still detects every concurrent notes edit.
"""
from __future__ import annotations

from .prepared_character_live_schema import _advance, _live_only_state_update, _signature
from .prepared_character_resource_schema_v2 import _resource_signature


def _notes_signature(scope):
    signature = _resource_signature(scope)
    anchor = "CASE WHEN n.type='integer'"
    if signature.count(anchor) != 1:
        raise ValueError("Prepared state signature interface changed")
    return signature.replace(anchor, """CASE WHEN n.type='text'
        AND n.key='player_notes_markdown' AND p.type='object' AND p.key='notes'
        AND g.type='object' AND g.parent IS NULL THEN 0 WHEN n.type='integer'""")


def schema_statements():
    guard = _live_only_state_update()
    for scope in ("OLD", "NEW"):
        guard = guard.replace(_signature(scope), _notes_signature(scope))
    return (
        "DROP TRIGGER IF EXISTS prepared_live_v1_character_state_update",
        f"""CREATE TRIGGER prepared_live_v1_character_state_update
            AFTER UPDATE ON character_state
            WHEN OLD.campaign_slug IS NOT NEW.campaign_slug
                OR OLD.character_slug IS NOT NEW.character_slug OR NOT ({guard})
            BEGIN {_advance('OLD')} {_advance('NEW')} END""",
    )


PREPARED_CHARACTER_NOTES_SCHEMA_SQL = '\n\n'.join(
    statement.rstrip().removesuffix(';') + ';' for statement in schema_statements()
) + '\n'
