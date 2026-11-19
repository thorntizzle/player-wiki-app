"""Migration 21: narrow live Avatar lifecycle invalidation.

The historical migration 20 payload stays immutable. This changes only its
baseline state UPDATE trigger, retaining the raw JSON/revision/scope guards.
No source, audit, resource, grant, or other feature-state input is excluded.
"""
from __future__ import annotations

from .prepared_character_live_schema import (
    _advance, _live_only_state_update, _signature,
)


# Closed storage grammar from the native v1 lifecycle producers. This checks
# representation, not source qualification or permission. Readers additionally
# require the native classifier/invariants and qualified prepared capability.
_FIELDS = {
    'root': {
        'schema_version': 'version', 'active_form': 'active', 'forms': 'forms',
        'transition_sequence': 'nonnegative', 'action_history': 'history',
        'pending_resolution': 'cost', 'last_resolution': 'cost',
        'last_transition': 'transition', 'undo_snapshot': 'undo',
        'normalization_errors': 'empty_array', 'invalid_containers': 'empty_object',
    },
    'forms': {'avatar_of_mourning': 'mourning'},
    'mourning': {
        'schema_version': 'version', 'form_version': 'version',
        'rounds_elapsed': 'rounds', 'activation_sequence': 'nonnegative',
        'end_sequence': 'nonnegative', 'last_combat_revision': 'nonnegative',
        'cooldown_active': 'boolean', 'mourning_wave_used': 'boolean',
        'strength_of_remembrance_used': 'boolean', 'last_end_cost': 'cost',
        'processed_turn_ids': 'tokens', 'last_counted_combat_turn': 'text',
        'normalization_errors': 'empty_array', 'invalid_containers': 'empty_object',
    },
    'cost': {
        'rounds': 'rounds', 'exhaustion_gained': 'rounds',
        'exhaustion_level_before': 'exhaustion', 'exhaustion_level_after': 'exhaustion',
        'exhaustion_applied': 'exhaustion', 'radiant_damage_applied': 'nonnegative',
        'radiant_damage_dice': 'text', 'reason': 'text', 'resolution_id': 'text',
        'kind': 'cost_kind', 'status': 'cost_status', 'form_key': 'form_key',
    },
    'transition': {
        'sequence': 'nonnegative', 'action': 'action', 'form_key': 'form_key',
        'resolution_id': 'text', 'end_cost': 'cost',
        'radiant_damage_applied': 'nonnegative', 'before': 'cost', 'after': 'cost',
        'combat_revision': 'nullable_revision', 'combat_turn_token': 'text',
        'counted': 'boolean',
    },
    'undo': {
        'action': 'end_action', 'form_key': 'form_key', 'forms_state': 'root',
        'exhaustion_present': 'boolean', 'exhaustion_level': 'exhaustion',
        'exhaustion_level_after': 'exhaustion', 'resolution_id': 'text',
    },
}
_ACTIONS = (
    'activate', 'mourning_wave', 'strength_of_remembrance', 'end',
    'cooldown_complete', 'resolve_end_cost', 'correct_end_cost',
    'correct_mourning_wave', 'correct_strength_of_remembrance',
    'correct_cooldown_complete', 'undo_last_action', 'advance_turn',
)


def _quoted(values):
    return ','.join("'" + value + "'" for value in values)


def _recognized_avatar(scope):
    """Closed recursive JSON grammar; unsupported raw nodes stay in the token."""
    edges = []
    for role, fields in _FIELDS.items():
        cases = ' '.join(f"WHEN '{key}' THEN '{child}'" for key, child in fields.items())
        edges.append(f"WHEN '{role}' THEN CASE n.key {cases} ELSE 'invalid' END")
    edge_sql = ' '.join(edges)
    validations = [
        "WHEN role IN ('root','forms','mourning','cost','transition','undo') THEN n.type='object'",
        "WHEN role='version' THEN n.type='integer' AND n.atom=1",
        "WHEN role='nonnegative' THEN n.type='integer' AND n.atom>=0",
        "WHEN role='nullable_revision' THEN n.type='null' OR (n.type='integer' AND n.atom>=0)",
        "WHEN role='rounds' THEN n.type='integer' AND n.atom BETWEEN 0 AND 10",
        "WHEN role='exhaustion' THEN n.type='integer' AND n.atom BETWEEN 0 AND 6",
        "WHEN role='boolean' THEN n.type IN ('true','false')",
        "WHEN role='text' THEN n.type='text'",
        "WHEN role='active' THEN n.type='text' AND n.atom IN ('','avatar_of_mourning')",
        "WHEN role='form_key' THEN n.type='text' AND n.atom='avatar_of_mourning'",
        "WHEN role='cost_kind' THEN n.type='text' AND n.atom='avatar_form_end_cost'",
        "WHEN role='cost_status' THEN n.type='text' AND n.atom IN ('pending','resolved')",
        f"WHEN role='action' THEN n.type='text' AND n.atom IN ({_quoted(_ACTIONS)})",
        "WHEN role='end_action' THEN n.type='text' AND n.atom='end'",
        "WHEN role='tokens' THEN n.type='array' AND "
        "(SELECT count(*) FROM tree AS child WHERE child.parent=n.id)<=10",
        "WHEN role='history' THEN n.type='array' AND "
        "(SELECT count(*) FROM tree AS child WHERE child.parent=n.id)<=20",
        "WHEN role='empty_array' THEN n.type='array' AND "
        "NOT EXISTS(SELECT 1 FROM tree AS child WHERE child.parent=n.id)",
        "WHEN role='empty_object' THEN n.type='object' AND "
        "NOT EXISTS(SELECT 1 FROM tree AS child WHERE child.parent=n.id)",
    ]
    valid_sql = ' '.join(validations)
    return f"""CASE
        WHEN json_type({scope}.state_json,'$.feature_states.divine_avatar_forms') IS NULL THEN 1
        WHEN json_type({scope}.state_json,'$.feature_states.divine_avatar_forms')='object'
        THEN (WITH RECURSIVE tree AS (
            SELECT * FROM json_tree(json_extract({scope}.state_json,
                '$.feature_states.divine_avatar_forms'))
        ), roles(id,role) AS (
            SELECT id,'root' FROM tree WHERE parent IS NULL
            UNION ALL SELECT n.id,CASE p.role {edge_sql}
                WHEN 'tokens' THEN 'text' WHEN 'history' THEN 'transition'
                ELSE 'invalid' END
            FROM tree AS n JOIN roles AS p ON n.parent=p.id
        ) SELECT NOT EXISTS (
            SELECT 1 FROM roles JOIN tree AS n USING(id)
            WHERE NOT COALESCE(CASE {valid_sql} ELSE 0 END,0)
                OR (role IN ('root','mourning') AND NOT EXISTS (
                    SELECT 1 FROM tree AS version WHERE version.parent=n.id
                        AND version.key='schema_version' AND version.type='integer' AND version.atom=1))
                OR (role='mourning' AND NOT EXISTS (
                    SELECT 1 FROM tree AS version WHERE version.parent=n.id
                        AND version.key='form_version' AND version.type='integer' AND version.atom=1))
        )) ELSE 0 END"""


def _avatar_view(scope):
    stripped = f"""json_remove({scope}.state_json,
        '$.feature_states.divine_avatar_forms','$.exhaustion_level')"""
    # Missing optional containers and native-created empty containers have the
    # same baseline meaning. Preserve every sibling feature and all malformed
    # present containers. Raw duplicate-key checks run before this projection.
    return f"""(CASE WHEN ({_recognized_avatar(scope)}) AND (
        json_type({scope}.state_json,'$.exhaustion_level') IS NULL OR
        (json_type({scope}.state_json,'$.exhaustion_level')='integer'
            AND json_extract({scope}.state_json,'$.exhaustion_level') BETWEEN 0 AND 6))
        THEN CASE WHEN json_type({stripped},'$.feature_states')='object'
            AND NOT EXISTS(SELECT 1 FROM json_each({stripped},'$.feature_states'))
            THEN json_remove({stripped},'$.feature_states') ELSE {stripped} END
        ELSE {scope}.state_json END)"""


def schema_statements() -> tuple[str, ...]:
    guard = _live_only_state_update()
    for scope in ('OLD', 'NEW'):
        guard = guard.replace(_signature(scope),
            _signature(scope).replace(f'{scope}.state_json', _avatar_view(scope)))
    return (
        'DROP TRIGGER IF EXISTS prepared_live_v1_character_state_update',
        f"""CREATE TRIGGER prepared_live_v1_character_state_update
            AFTER UPDATE ON character_state
            WHEN OLD.campaign_slug IS NOT NEW.campaign_slug
                OR OLD.character_slug IS NOT NEW.character_slug OR NOT ({guard})
            BEGIN {_advance('OLD')} {_advance('NEW')} END""",
    )


PREPARED_CHARACTER_AVATAR_SCHEMA_SQL = '\n\n'.join(
    statement.rstrip().removesuffix(';') + ';' for statement in schema_statements()
) + '\n'
