"""Migration 22: selected-plan resource counters, preserving migrations 19–21.

The selected metadata is only a structural invalidation hint. Signed consumers
qualify it; publication separately compares the complete live observation so
an old key/build's hint cannot publish a stale computation as current.
"""
from __future__ import annotations

from .prepared_character_live_schema import _advance, _live_only_state_update, _signature
from .prepared_character_avatar_schema import _avatar_view


def _selected_plan():
    # OLD/NEW signatures deliberately use this SAME scope/head/version. No
    # per-connection UDF, extra plan table, actor or source authority is needed.
    return """SELECT CASE WHEN json_valid(section.payload_json)
            THEN section.payload_json ELSE '{}' END AS payload
        FROM prepared_character_heads AS head
        JOIN prepared_character_versions AS version
          ON version.version_id=head.version_id
          AND version.campaign_slug=head.campaign_slug
          AND version.character_slug=head.character_slug
          AND version.input_token=head.input_token
        JOIN prepared_character_sections AS section
          ON section.version_id=version.version_id AND section.section='metadata'
        WHERE head.campaign_slug=OLD.campaign_slug
          AND head.character_slug=OLD.character_slug"""


def _resource_signature(scope):
    selected = _selected_plan()
    prefix = f"""WITH selected AS ({selected}),
        model AS (SELECT CASE WHEN json_type(payload,'$.resource_live_model')='object'
            THEN json_extract(payload,'$.resource_live_model') ELSE '{{}}' END AS value,
            payload FROM selected),
        resource_plan AS (SELECT CASE WHEN entry.type='object' THEN entry.value ELSE '{{}}' END AS value FROM model,
            json_each(CASE WHEN json_type(model.value,'$.plan')='array'
                THEN json_extract(model.value,'$.plan') ELSE '[]' END) AS entry),
        plan_ok AS (SELECT EXISTS(SELECT 1 FROM model WHERE
            json_type(payload,'$.recipe_version')='text'
            AND json_extract(payload,'$.recipe_version')='prepared-character-v7'
            AND json_extract(payload,'$.campaign_slug')=OLD.campaign_slug
            AND json_extract(payload,'$.character_slug')=OLD.character_slug
            AND json_type(value,'$.schema_version')='integer'
            AND json_extract(value,'$.schema_version')=1
            AND json_type(value,'$.plan')='array'
            AND (SELECT count(*) FROM json_each(value))=4
            AND NOT EXISTS(SELECT 1 FROM json_each(value)
                WHERE key NOT IN ('schema_version','plan','roster','sections'))
            AND json_type(value,'$.roster')='array' AND json_type(value,'$.sections')='object'
            AND NOT EXISTS(SELECT 1 FROM json_tree(payload) AS n
                JOIN json_tree(payload) AS parent ON parent.id=n.parent
                WHERE parent.type='object' GROUP BY n.parent,n.key HAVING count(*)>1))
            AND (SELECT count(*) FROM resource_plan)<=64
            AND NOT EXISTS(SELECT 1 FROM resource_plan WHERE NOT COALESCE(
                json_type(value)='object' AND (SELECT count(*) FROM json_each(value))=3
                AND NOT EXISTS(SELECT 1 FROM json_each(value) WHERE key NOT IN ('index','id','max'))
                AND json_type(value,'$.index')='integer' AND json_extract(value,'$.index')>=0
                AND json_type(value,'$.id')='text' AND length(json_extract(value,'$.id')) BETWEEN 1 AND 512
                AND trim(json_extract(value,'$.id'))=json_extract(value,'$.id')
                AND json_type(value,'$.max')='integer' AND json_extract(value,'$.max')>=0,0))
            AND NOT EXISTS(SELECT 1 FROM resource_plan GROUP BY json_extract(value,'$.index') HAVING count(*)>1)
            AND NOT EXISTS(SELECT 1 FROM resource_plan GROUP BY json_extract(value,'$.id') HAVING count(*)>1)
            AS valid), tree AS"""
    resource = """OR (n.key='current' AND p.type='object' AND g.type='array'
        AND g.key='resources' AND gg.type='object' AND gg.parent IS NULL
        AND (SELECT valid FROM plan_ok)
        AND EXISTS(SELECT 1 FROM resource_plan AS planned
            WHERE json_extract(planned.value,'$.index')=p.key
              AND n.atom<=json_extract(planned.value,'$.max')
              AND EXISTS(SELECT 1 FROM tree AS identity WHERE identity.parent=p.id
                  AND identity.key='id' AND identity.type='text'
                  AND identity.atom=json_extract(planned.value,'$.id'))
              AND EXISTS(SELECT 1 FROM tree AS maximum WHERE maximum.parent=p.id
                  AND maximum.key='max' AND maximum.type='integer'
                  AND maximum.atom=json_extract(planned.value,'$.max'))
              AND (SELECT count(*) FROM tree AS identity JOIN tree AS row ON row.id=identity.parent
                  WHERE row.parent=g.id AND identity.key='id' AND identity.type='text'
                    AND identity.atom=json_extract(planned.value,'$.id'))=1))
        OR (n.key='used'"""
    return (_signature(scope).replace("WITH tree AS", prefix)
        .replace("OR (n.key='used'", resource)
        .replace(f"{scope}.state_json", _avatar_view(scope)))


def schema_statements():
    guard = _live_only_state_update()
    for scope in ("OLD", "NEW"):
        guard = guard.replace(_signature(scope), _resource_signature(scope))
    return (
        "DROP TRIGGER IF EXISTS prepared_live_v1_character_state_update",
        f"""CREATE TRIGGER prepared_live_v1_character_state_update
            AFTER UPDATE ON character_state
            WHEN OLD.campaign_slug IS NOT NEW.campaign_slug
                OR OLD.character_slug IS NOT NEW.character_slug OR NOT ({guard})
            BEGIN {_advance('OLD')} {_advance('NEW')} END""",
    )


PREPARED_CHARACTER_RESOURCE_SCHEMA_SQL = '\n\n'.join(
    statement.rstrip().removesuffix(';') + ';' for statement in schema_statements()
) + '\n'
