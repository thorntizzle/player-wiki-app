"""Migration 26: one metadata JSON walk for duplicate object-member keys.

SQLite json_tree keys are text for object members, integer for array indices,
and NULL for roots. Keep parent/key grouping and every surrounding historical
guard while removing the second full metadata walk and its parent join.
"""
from __future__ import annotations

from .prepared_character_notes_schema import schema_statements as _prior_schema_statements


_TRIGGER = "prepared_live_v1_character_state_update"
_PRIOR_PREDICATE = """JOIN json_tree(selected_model.payload) AS parent ON parent.id=n.parent
                WHERE parent.type='object' GROUP BY n.parent,n.key HAVING count(*)>1"""
_SINGLE_WALK_PREDICATE = """WHERE typeof(n.key)='text' GROUP BY n.parent,n.key HAVING count(*)>1"""


def schema_statements() -> tuple[str, ...]:
    historical = _prior_schema_statements()
    if (type(historical) is not tuple or len(historical) != 2
            or historical[0] != f"DROP TRIGGER IF EXISTS {_TRIGGER}"
            or type(historical[1]) is not str
            or not historical[1].startswith(f"CREATE TRIGGER {_TRIGGER}\n")
            or historical[1].count(_PRIOR_PREDICATE) != 2
            or _SINGLE_WALK_PREDICATE in historical[1]):
        raise ValueError("Historical metadata duplicate-key trigger differs from migration 26 input.")
    updated = historical[1].replace(_PRIOR_PREDICATE, _SINGLE_WALK_PREDICATE)
    if (updated.count(_SINGLE_WALK_PREDICATE) != 2
            or updated.replace(_SINGLE_WALK_PREDICATE, _PRIOR_PREDICATE) != historical[1]):
        raise ValueError("Metadata duplicate-key replacement changed unrelated trigger SQL.")
    return historical[0], updated


PREPARED_CHARACTER_DUPLICATE_KEY_SCHEMA_SQL = '\n\n'.join(
    statement.rstrip().removesuffix(';') + ';' for statement in schema_statements()
) + '\n'
