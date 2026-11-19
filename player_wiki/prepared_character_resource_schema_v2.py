"""Migration 23: correct resource-plan JSON correlations after migration 22.

The selected metadata is only a structural invalidation hint. Signed consumers
qualify it; publication separately compares the complete live observation so
an old key/build's hint cannot publish a stale computation as current.
"""
from __future__ import annotations

from .prepared_character_live_schema import _advance, _live_only_state_update, _signature
from .prepared_character_avatar_schema import _avatar_view
from .prepared_character_resource_schema import _selected_plan


def _resource_signature(scope):
    selected = _selected_plan()
    prefix = f"""WITH selected AS ({selected}),
        model AS (SELECT CASE WHEN json_type(payload,'$.resource_live_model')='object'
            THEN json_extract(payload,'$.resource_live_model') ELSE '{{}}' END AS model_json,
            payload FROM selected),
        resource_plan AS (SELECT CASE WHEN entry.type='object' THEN entry.value ELSE '{{}}' END AS entry_json
            FROM model AS selected_model,
            json_each(CASE WHEN json_type(selected_model.model_json,'$.plan')='array'
                THEN json_extract(selected_model.model_json,'$.plan') ELSE '[]' END) AS entry),
        plan_ok AS (SELECT EXISTS(SELECT 1 FROM model AS selected_model WHERE
            json_type(selected_model.payload,'$.recipe_version')='text'
            AND json_extract(selected_model.payload,'$.recipe_version')='prepared-character-v7'
            AND json_extract(selected_model.payload,'$.campaign_slug')=OLD.campaign_slug
            AND json_extract(selected_model.payload,'$.character_slug')=OLD.character_slug
            AND json_type(selected_model.model_json,'$.schema_version')='integer'
            AND json_extract(selected_model.model_json,'$.schema_version')=1
            AND json_type(selected_model.model_json,'$.plan')='array'
            AND (SELECT count(*) FROM json_each(selected_model.model_json) AS model_field)=4
            AND NOT EXISTS(SELECT 1 FROM json_each(selected_model.model_json) AS model_field
                WHERE model_field.key NOT IN ('schema_version','plan','roster','sections'))
            AND json_type(selected_model.model_json,'$.roster')='array'
            AND json_type(selected_model.model_json,'$.sections')='object'
            AND NOT EXISTS(SELECT 1 FROM json_tree(selected_model.payload) AS n
                JOIN json_tree(selected_model.payload) AS parent ON parent.id=n.parent
                WHERE parent.type='object' GROUP BY n.parent,n.key HAVING count(*)>1))
            AND (SELECT count(*) FROM resource_plan)<=64
            AND NOT EXISTS(SELECT 1 FROM resource_plan AS checked_plan WHERE NOT COALESCE(
                json_type(checked_plan.entry_json)='object'
                AND (SELECT count(*) FROM json_each(checked_plan.entry_json) AS entry_field)=3
                AND NOT EXISTS(SELECT 1 FROM json_each(checked_plan.entry_json) AS entry_field
                    WHERE entry_field.key NOT IN ('index','id','max'))
                AND json_type(checked_plan.entry_json,'$.index')='integer'
                AND json_extract(checked_plan.entry_json,'$.index')>=0
                AND json_type(checked_plan.entry_json,'$.id')='text'
                AND length(json_extract(checked_plan.entry_json,'$.id')) BETWEEN 1 AND 512
                AND trim(json_extract(checked_plan.entry_json,'$.id'))=json_extract(checked_plan.entry_json,'$.id')
                AND json_type(checked_plan.entry_json,'$.max')='integer'
                AND json_extract(checked_plan.entry_json,'$.max')>=0,0))
            AND NOT EXISTS(SELECT 1 FROM resource_plan AS unique_plan
                GROUP BY json_extract(unique_plan.entry_json,'$.index') HAVING count(*)>1)
            AND NOT EXISTS(SELECT 1 FROM resource_plan AS unique_plan
                GROUP BY json_extract(unique_plan.entry_json,'$.id') HAVING count(*)>1)
            AS valid), tree AS"""
    resource = """OR (n.key='current' AND p.type='object' AND g.type='array'
        AND g.key='resources' AND gg.type='object' AND gg.parent IS NULL
        AND (SELECT valid FROM plan_ok)
        AND EXISTS(SELECT 1 FROM resource_plan AS planned
            WHERE json_extract(planned.entry_json,'$.index')=p.key
              AND n.atom<=json_extract(planned.entry_json,'$.max')
              AND EXISTS(SELECT 1 FROM tree AS identity WHERE identity.parent=p.id
                  AND identity.key='id' AND identity.type='text'
                  AND identity.atom=json_extract(planned.entry_json,'$.id'))
              AND EXISTS(SELECT 1 FROM tree AS maximum WHERE maximum.parent=p.id
                  AND maximum.key='max' AND maximum.type='integer'
                  AND maximum.atom=json_extract(planned.entry_json,'$.max'))
              AND (SELECT count(*) FROM tree AS identity JOIN tree AS row ON row.id=identity.parent
                  WHERE row.parent=g.id AND identity.key='id' AND identity.type='text'
                    AND identity.atom=json_extract(planned.entry_json,'$.id'))=1))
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


PREPARED_CHARACTER_RESOURCE_V2_SCHEMA_SQL = '\n\n'.join(
    statement.rstrip().removesuffix(';') + ';' for statement in schema_statements()
) + '\n'
