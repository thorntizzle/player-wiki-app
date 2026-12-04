"""Baseline invalidation independent of explicitly supported live counters.

Migration 19 remains immutable: its full epochs still observe every mutation.
These SQLite triggers work for every writer, without a connection-local UDF.
"""
from __future__ import annotations

import sqlite3
from contextlib import closing
from functools import lru_cache


_TABLE = """CREATE TABLE IF NOT EXISTS prepared_character_baseline_epochs (
    campaign_slug TEXT NOT NULL,
    character_slug TEXT NOT NULL,
    token TEXT NOT NULL CHECK(length(token)=64),
    PRIMARY KEY(campaign_slug,character_slug)
)"""


def _advance(scope):
    return f"""INSERT INTO prepared_character_baseline_epochs
        (campaign_slug,character_slug,token)
        SELECT {scope}.campaign_slug,{scope}.character_slug,lower(hex(randomblob(32)))
        WHERE {scope}.campaign_slug IS NOT NULL AND {scope}.character_slug IS NOT NULL
        ON CONFLICT(campaign_slug,character_slug) DO UPDATE SET token=excluded.token;"""


def _signature(scope):
    # Join ancestry by node identity, not textual paths. SQLite quotes keys
    # containing underscores in fullkey. Only atoms are replaced: key presence,
    # types, containers, array positions and every other value remain visible.
    return f"""(WITH tree AS (SELECT * FROM json_tree({scope}.state_json))
        SELECT json_group_array(json_array(fullkey,type,masked)) FROM (
            SELECT n.fullkey,n.type,CASE WHEN n.type='integer' AND n.atom>=0 AND (
                (n.key IN ('current_hp','temp_hp') AND p.type='object'
                    AND p.key='vitals' AND g.type='object' AND g.parent IS NULL)
                OR (n.key='used' AND p.type='object' AND g.type='array' AND (
                    (g.key='spell_slots' AND gg.type='object' AND gg.parent IS NULL)
                    OR (g.key='slots' AND gg.type='object' AND ggg.type='array'
                        AND ggg.key='spell_slot_grants' AND gggg.type='object'
                        AND gggg.parent IS NULL))
                    AND NOT EXISTS (SELECT 1 FROM tree AS maximum
                        WHERE maximum.parent=p.id AND maximum.key='max'
                          AND maximum.type='integer' AND maximum.atom>=0
                          AND n.atom>maximum.atom))
                ) THEN 0 ELSE n.atom END AS masked
            FROM tree AS n
            LEFT JOIN tree AS p ON p.id=n.parent
            LEFT JOIN tree AS g ON g.id=p.parent
            LEFT JOIN tree AS gg ON gg.id=g.parent
            LEFT JOIN tree AS ggg ON ggg.id=gg.parent
            LEFT JOIN tree AS gggg ON gggg.id=ggg.parent
            ORDER BY n.fullkey,n.type,n.atom
        ))"""


def _duplicate_object_keys(scope):
    # json.loads retains the last duplicate key. Such ambiguous input must
    # never acquire a live-only exemption through sorted tree collisions.
    return f"""EXISTS (WITH tree AS (SELECT * FROM json_tree({scope}.state_json))
        SELECT n.parent,n.key FROM tree AS n JOIN tree AS p ON p.id=n.parent
        WHERE p.type='object' GROUP BY n.parent,n.key HAVING count(*)>1)"""


def _live_only_state_update():
    # CASE prevents malformed JSON from reaching json_tree. Malformed/nonobject
    # states always invalidate, even if their bytes were retained unchanged.
    return f"""CASE WHEN typeof(OLD.revision)='integer' AND typeof(NEW.revision)='integer'
        AND OLD.revision>=0 AND NEW.revision BETWEEN OLD.revision AND OLD.revision+1
        AND json_valid(OLD.state_json) AND json_valid(NEW.state_json)
        THEN CASE WHEN json_type(OLD.state_json)='object'
                       AND json_type(NEW.state_json)='object'
                       AND NOT ({_duplicate_object_keys('OLD')})
                       AND NOT ({_duplicate_object_keys('NEW')})
            THEN {_signature('OLD')} IS {_signature('NEW')} ELSE 0 END
        ELSE 0 END"""


def _live_spend_insert():
    # This event is not a source proof. Exempt only the append-only producer's
    # exact spend shape; unknown fields might be future authority dependencies.
    checks = [
        "json_type(NEW.metadata_json)='object'",
        "(SELECT count(*) FROM json_each(NEW.metadata_json))=9",
        "NOT EXISTS (SELECT 1 FROM json_each(NEW.metadata_json) WHERE key NOT IN "
        "('source','kind','pool_id','level','count','prior_state_revision',"
        "'state_revision','prior_state_digest','state_digest'))",
        "json_extract(NEW.metadata_json,'$.source')='spell_slot_contributions_v1'",
        "json_extract(NEW.metadata_json,'$.kind')='spend'",
        "json_type(NEW.metadata_json,'$.pool_id')='text'",
        "length(json_extract(NEW.metadata_json,'$.pool_id')) BETWEEN 1 AND 512",
        "json_type(NEW.metadata_json,'$.level')='integer'",
        "json_extract(NEW.metadata_json,'$.level') BETWEEN 1 AND 9",
        "json_type(NEW.metadata_json,'$.count')='integer'",
        "json_extract(NEW.metadata_json,'$.count')>0",
        "json_type(NEW.metadata_json,'$.prior_state_revision')='integer'",
        "json_extract(NEW.metadata_json,'$.prior_state_revision')>=0",
        "json_type(NEW.metadata_json,'$.state_revision')='integer'",
        "json_extract(NEW.metadata_json,'$.state_revision')="
        "json_extract(NEW.metadata_json,'$.prior_state_revision')+1",
        "NEW.id>0",
        "NOT EXISTS (SELECT 1 FROM auth_audit_log AS later "
        "WHERE later.campaign_slug=NEW.campaign_slug "
        "AND later.character_slug=NEW.character_slug AND later.id>NEW.id)",
    ]
    for key in ('prior_state_digest', 'state_digest'):
        checks.extend((f"json_type(NEW.metadata_json,'$.{key}')='text'",
            f"length(json_extract(NEW.metadata_json,'$.{key}'))=64",
            f"json_extract(NEW.metadata_json,'$.{key}') NOT GLOB '*[^0-9a-f]*'"))
    return """CASE WHEN NEW.event_type='character_spell_slot_contribution_applied'
        AND json_valid(NEW.metadata_json) THEN COALESCE((""" + " AND ".join(checks) + "),0) ELSE 0 END"


def schema_statements() -> tuple[str, ...]:
    statements = [_TABLE, """INSERT OR IGNORE INTO prepared_character_baseline_epochs
        (campaign_slug,character_slug,token)
        SELECT campaign_slug,character_slug,lower(hex(randomblob(32)))
        FROM prepared_character_heads"""]
    for table in ('character_state', 'auth_audit_log', 'committed_character_portraits'):
        for operation in ('INSERT', 'UPDATE', 'DELETE'):
            scopes = ('OLD', 'NEW') if operation == 'UPDATE' else (
                'OLD' if operation == 'DELETE' else 'NEW',)
            condition = ''
            if table == 'character_state' and operation == 'UPDATE':
                condition = f"""WHEN OLD.campaign_slug IS NOT NEW.campaign_slug
                    OR OLD.character_slug IS NOT NEW.character_slug
                    OR NOT ({_live_only_state_update()})"""
            elif table == 'auth_audit_log' and operation == 'INSERT':
                condition = f"WHEN NOT ({_live_spend_insert()})"
            body = '\n'.join(_advance(scope) for scope in scopes)
            statements.append(f"""CREATE TRIGGER IF NOT EXISTS
                prepared_live_v1_{table}_{operation.lower()}
                AFTER {operation} ON {table} {condition} BEGIN {body} END""")
    # New committed character heads can predate their first state row.
    statements.append("""CREATE TRIGGER IF NOT EXISTS prepared_live_v1_head_insert
        AFTER INSERT ON prepared_character_heads BEGIN
        INSERT OR IGNORE INTO prepared_character_baseline_epochs
            (campaign_slug,character_slug,token)
        VALUES(NEW.campaign_slug,NEW.character_slug,lower(hex(randomblob(32)))); END""")
    # REPLACE's implicit delete need not fire DELETE triggers when the writer
    # has recursive_triggers off. Observe a colliding audit ID before it can
    # disappear, including replacement across character scopes. It must never
    # acquire the append-only spend exemption merely by retaining the max ID.
    for operation in ('INSERT', 'UPDATE'):
        condition = 'NEW.id IS NOT OLD.id AND ' if operation == 'UPDATE' else ''
        statements.append(f"""CREATE TRIGGER IF NOT EXISTS
            prepared_live_v1_audit_replace_{operation.lower()}
            BEFORE {operation} ON auth_audit_log
            WHEN {condition}EXISTS(SELECT 1 FROM auth_audit_log WHERE id=NEW.id)
            BEGIN {_advance('NEW')}
                INSERT INTO prepared_character_baseline_epochs
                    (campaign_slug,character_slug,token)
                SELECT campaign_slug,character_slug,lower(hex(randomblob(32)))
                FROM auth_audit_log WHERE id=NEW.id
                    AND campaign_slug IS NOT NULL AND character_slug IS NOT NULL
                ON CONFLICT(campaign_slug,character_slug) DO UPDATE SET token=excluded.token;
            END""")
    return tuple(statements)


PREPARED_CHARACTER_LIVE_SCHEMA_SQL = '\n\n'.join(
    statement.rstrip().removesuffix(';') + ';' for statement in schema_statements()
) + '\n'


_OWNED_DDL = """SELECT type,name,tbl_name,sql FROM main.sqlite_schema
    WHERE name GLOB 'prepared_*' OR tbl_name GLOB 'prepared_*'
       OR name GLOB 'character_operation_hold_*' OR tbl_name='character_operation_holds'
    ORDER BY type,name"""


@lru_cache(maxsize=1)
def _expected_owned_schema():
    from .migrations import CURRENT_SCHEMA_SQL

    with closing(sqlite3.connect(':memory:')) as reference:
        reference.executescript(CURRENT_SCHEMA_SQL)
        return tuple(tuple(row) for row in reference.execute(_OWNED_DDL))


def owned_schema_matches(connection) -> bool:
    """Compiler admission only: reflect every owned table, index and trigger.

    The expected DDL is cached, never a target's positive health verdict.
    Display reads retain their normal metadata/schema-cookie checks.
    """
    expected = _expected_owned_schema()
    return (any(row[1] == 'prepared_character_baseline_epochs' for row in expected)
        and tuple(tuple(row) for row in connection.execute(_OWNED_DDL).fetchall()) == expected)
