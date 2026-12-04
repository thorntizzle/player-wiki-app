"""Optional, additive prepared-read storage and transactional invalidation.

Installation belongs to the registered, guarded migration path.
No source bytes, authority decision or actor permission is stored here.
"""
from __future__ import annotations

from contextlib import contextmanager


SCHEMA_VERSION = 1

# These are source/availability inputs, never artifact or worker bookkeeping.
# Campaign-wide invalidation is intentionally conservative for linked sources.
CAMPAIGN_INPUT_TABLES = (
    "committed_source_generations", "committed_source_current",
    "committed_source_admission", "committed_source_admission_receipts",
    "committed_source_publications", "committed_source_mirrors",
    "committed_source_outbox", "campaign_pages",
    "character_reconciliation_operations", "character_deletion_operations",
    "player_wiki_reconciliation_operations", "player_wiki_deletion_operations",
)
CHARACTER_INPUT_TABLES = (
    "character_state", "auth_audit_log", "committed_character_portraits",
)
# The normal activation proof validates the migration ledger on each read.
# Its trusted-schema reflection excludes the separately created ledger table.
GLOBAL_INPUT_TABLES = ()
REQUIRED_TABLES = (
    *CAMPAIGN_INPUT_TABLES, *CHARACTER_INPUT_TABLES, *GLOBAL_INPUT_TABLES,
    "systems_revision", "committed_source_activation",
)


@contextmanager
def owned_write(connection):
    """Never commit caller work or upgrade a retained read snapshot."""
    if connection.in_transaction:
        raise RuntimeError("Prepared storage requires a transaction-free connection.")
    connection.execute("BEGIN IMMEDIATE")
    try:
        yield
        connection.commit()
    except BaseException:
        connection.rollback()
        raise


_TABLE_STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS prepared_character_global_epoch (
        singleton INTEGER PRIMARY KEY CHECK(singleton=1),
        schema_version INTEGER NOT NULL CHECK(schema_version=1),
        token TEXT NOT NULL CHECK(length(token)=64)
    )""",
    """CREATE TABLE IF NOT EXISTS prepared_character_campaign_epochs (
        campaign_slug TEXT PRIMARY KEY NOT NULL,
        token TEXT NOT NULL CHECK(length(token)=64)
    )""",
    """CREATE TABLE IF NOT EXISTS prepared_character_epochs (
        campaign_slug TEXT NOT NULL,
        character_slug TEXT NOT NULL,
        token TEXT NOT NULL CHECK(length(token)=64),
        PRIMARY KEY(campaign_slug,character_slug)
    )""",
    """CREATE TABLE IF NOT EXISTS prepared_character_versions (
        version_id TEXT PRIMARY KEY NOT NULL,
        campaign_slug TEXT NOT NULL,
        character_slug TEXT NOT NULL,
        input_token TEXT NOT NULL,
        section_count INTEGER NOT NULL CHECK(section_count BETWEEN 1 AND 16),
        created_at INTEGER NOT NULL,
        issues_json TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS prepared_character_sections (
        version_id TEXT NOT NULL,
        section TEXT NOT NULL CHECK(length(section) BETWEEN 1 AND 64),
        payload_json TEXT NOT NULL,
        signature TEXT NOT NULL CHECK(length(signature)=64),
        PRIMARY KEY(version_id,section),
        FOREIGN KEY(version_id) REFERENCES prepared_character_versions(version_id)
    )""",
    """CREATE TABLE IF NOT EXISTS prepared_character_heads (
        campaign_slug TEXT NOT NULL,
        character_slug TEXT NOT NULL,
        version_id TEXT,
        input_token TEXT,
        published_at INTEGER,
        lease_owner TEXT,
        lease_token TEXT,
        lease_until INTEGER,
        failed_token TEXT,
        error_code TEXT CHECK(error_code IS NULL OR length(error_code)<=64),
        failed_at INTEGER,
        PRIMARY KEY(campaign_slug,character_slug),
        FOREIGN KEY(version_id) REFERENCES prepared_character_versions(version_id),
        CHECK((version_id IS NULL AND input_token IS NULL)
           OR (version_id IS NOT NULL AND input_token IS NOT NULL)),
        CHECK((lease_owner IS NULL AND lease_token IS NULL AND lease_until IS NULL)
           OR (lease_owner IS NOT NULL AND lease_token IS NOT NULL AND lease_until IS NOT NULL))
    )""",
)


def _campaign_epoch(scope):
    return f"""INSERT INTO prepared_character_campaign_epochs(campaign_slug,token)
        SELECT {scope},lower(hex(randomblob(32))) WHERE {scope} IS NOT NULL
        ON CONFLICT(campaign_slug) DO UPDATE SET token=excluded.token;"""


def _character_epoch(campaign, character, *, condition="1"):
    valid = f"{campaign} IS NOT NULL AND {character} IS NOT NULL AND ({condition})"
    return f"""INSERT INTO prepared_character_epochs(campaign_slug,character_slug,token)
        SELECT {campaign},{character},lower(hex(randomblob(32))) WHERE {valid}
        ON CONFLICT(campaign_slug,character_slug) DO UPDATE SET token=excluded.token;
        INSERT OR IGNORE INTO prepared_character_heads(campaign_slug,character_slug)
        SELECT {campaign},{character} WHERE {valid};"""


def _invalidation_trigger(table, operation):
    scopes = ("OLD", "NEW") if operation == "UPDATE" else (
        "OLD" if operation == "DELETE" else "NEW",)
    if table in GLOBAL_INPUT_TABLES:
        body = """INSERT INTO prepared_character_global_epoch(singleton,schema_version,token)
            VALUES(1,1,lower(hex(randomblob(32))))
            ON CONFLICT(singleton) DO UPDATE SET token=excluded.token;"""
    elif table in CHARACTER_INPUT_TABLES:
        # Every audit row for this character can participate in historical
        # witness chain validation, including actor anonymization and deletion.
        body = "\n".join(_character_epoch(f"{scope}.campaign_slug",
            f"{scope}.character_slug") for scope in scopes)
    else:
        body = "\n".join(_campaign_epoch(f"{scope}.campaign_slug") for scope in scopes)
        if table == "committed_source_current":
            body += "\n" + "\n".join(_character_epoch(f"{scope}.campaign_slug",
                f"{scope}.object_ref", condition=f"{scope}.object_kind='character'")
                for scope in scopes)
    return f"""CREATE TRIGGER IF NOT EXISTS prepared_v1_{table}_{operation.lower()}
        AFTER {operation} ON {table} BEGIN {body} END"""


def schema_statements() -> tuple[str, ...]:
    """Deterministic single statements shared by the migration and helper API."""
    statements = list(_TABLE_STATEMENTS)
    statements.extend((
        """INSERT OR IGNORE INTO prepared_character_global_epoch
            (singleton,schema_version,token) VALUES(1,1,lower(hex(randomblob(32))))""",
        """INSERT OR IGNORE INTO prepared_character_campaign_epochs
            (campaign_slug,token) SELECT campaign_slug,lower(hex(randomblob(32)))
            FROM committed_source_current GROUP BY campaign_slug""",
        """INSERT OR IGNORE INTO prepared_character_epochs
            (campaign_slug,character_slug,token)
            SELECT campaign_slug,object_ref,lower(hex(randomblob(32)))
            FROM committed_source_current WHERE object_kind='character'""",
        """INSERT OR IGNORE INTO prepared_character_heads
            (campaign_slug,character_slug) SELECT campaign_slug,object_ref
            FROM committed_source_current WHERE object_kind='character'""",
    ))
    for table in REQUIRED_TABLES:
        if table in ("systems_revision", "committed_source_activation"):
            # Systems owns its seven-table token. Activation's exact trigger
            # family is an existing authority proof and must stay untouched;
            # its actual fields are selected into every current read token.
            continue
        for operation in ("INSERT", "UPDATE", "DELETE"):
            statements.append(_invalidation_trigger(table, operation))
    for table in ("prepared_character_versions", "prepared_character_sections"):
        for operation in ("UPDATE", "DELETE"):
            statements.append(f"""CREATE TRIGGER IF NOT EXISTS
                {table}_immutable_{operation.lower()} BEFORE {operation} ON {table}
                BEGIN SELECT RAISE(ABORT,'Prepared artifact versions are immutable'); END""")
    # Every publish fills the declared count before moving the head. A
    # completed version remains sealed even after another version replaces it.
    statements.append("""CREATE TRIGGER IF NOT EXISTS prepared_character_sections_sealed
            BEFORE INSERT ON prepared_character_sections
            WHEN NOT EXISTS(SELECT 1 FROM prepared_character_versions
                WHERE version_id=NEW.version_id)
              OR (SELECT count(*) FROM prepared_character_sections
                  WHERE version_id=NEW.version_id) >=
                 (SELECT section_count FROM prepared_character_versions
                  WHERE version_id=NEW.version_id)
            BEGIN SELECT RAISE(ABORT,'Prepared artifact version is sealed'); END""")
    return tuple(statements)


PREPARED_CHARACTER_SCHEMA_SQL = "\n\n".join(
    statement.rstrip().removesuffix(";") + ";" for statement in schema_statements()
) + "\n"


def _split_campaign_epoch_schema():
    """Keep the published migration-19 epoch for the directory and other readers."""
    statements = [
        """CREATE TABLE IF NOT EXISTS prepared_character_mechanics_epochs (
            campaign_slug TEXT PRIMARY KEY NOT NULL,
            token TEXT NOT NULL CHECK(length(token)=64)
        )""",
        """INSERT OR IGNORE INTO prepared_character_mechanics_epochs (campaign_slug,token)
            SELECT campaign_slug,token FROM prepared_character_campaign_epochs""",
    ]
    objects = tuple(table for table in CAMPAIGN_INPUT_TABLES if table.startswith("committed_source_"))
    campaign_tables = ("campaign_pages", "player_wiki_reconciliation_operations",
                       "player_wiki_deletion_operations")
    for table in (*objects, *campaign_tables, "character_operation_holds"):
        for action, scopes in (("INSERT", ("NEW",)), ("UPDATE", ("OLD", "NEW")), ("DELETE", ("OLD",))):
            body = []
            for scope in scopes:
                if table in objects or table in campaign_tables:
                    condition = f"{scope}.object_kind<>'character'" if table in objects else "true"
                    body.append(f"""INSERT INTO prepared_character_mechanics_epochs (campaign_slug,token)
                        SELECT {scope}.campaign_slug,lower(hex(randomblob(32))) WHERE {condition}
                        ON CONFLICT(campaign_slug) DO UPDATE SET token=excluded.token;""")
                if table in objects or table == "character_operation_holds":
                    character = (f"{scope}.object_ref" if table in objects else f"{scope}.character_slug")
                    condition = f"{scope}.object_kind='character'" if table in objects else "true"
                    body.append(f"""INSERT INTO prepared_character_baseline_epochs
                            (campaign_slug,character_slug,token)
                        SELECT {scope}.campaign_slug,{character},lower(hex(randomblob(32))) WHERE {condition}
                        ON CONFLICT(campaign_slug,character_slug) DO UPDATE SET token=excluded.token;""")
            statements.append(f"""CREATE TRIGGER IF NOT EXISTS prepared_mechanics_{table}_{action.lower()}
                AFTER {action} ON {table} BEGIN {chr(10).join(body)} END""")
    return ";\n\n".join(statements) + ";\n"


PREPARED_MECHANICS_EPOCH_SCHEMA_SQL = _split_campaign_epoch_schema()
