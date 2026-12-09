"""Persistent prepared DTOs with source epochs, leases and CAS publication.

Read APIs deliberately perform no reconstruction, authorization or writes.
The route must authorize the actor and apply fresh visibility/state policy.
Workers compute outside transactions and publish on a fresh connection epoch.
"""
from __future__ import annotations

import json
import hashlib
import re
import sqlite3
from typing import Any
from uuid import uuid4

from .prepared_character_schema import owned_write
from .prepared_character_signing import (producer_identity_available, recipe_identity,
                                         section_signature, verify_section)


RECIPE_VERSION = "prepared-character-v7"
MAX_SECTIONS = 16
MAX_PAYLOAD_BYTES = 4 * 1024 * 1024
WORKER_TARGET_BATCH = 256
_IDENTIFIER = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
_ERROR_CODE = re.compile(r"[a-zA-Z0-9_]{1,64}\Z")
CAMPAIGN_PREREQUISITE_ERROR = "campaign_unavailable"
COMBAT_RULES_DEFERRED = "combat_rules_deferred"
COMBAT_EQUIPMENT_SECTION = "combat_equipment"
VERSIONED_API_SECTION = "api_character_values"


def _producer_identity():
    # Storage metadata stays v7 for the live-counter SQL contract. Producer
    # semantics are a separate input, so capability changes stale old heads.
    from .prepared_counter_capability import PRODUCER_VERSION
    return recipe_identity(RECIPE_VERSION + ":" + PRODUCER_VERSION
        + ":live-player-notes-v1:closed-long-rest-v1:closed-session-equipment-v2:equipment-dependency-v1:closed-session-inventory-v1:closed-full-inventory-v1:full-inventory-neutral-quantity-v1:current-snapshot-inventory-quantity-write-v1:closed-full-equipment-current-v1:combat-facts-v2:typed-item-spell-support-v1:native-replacement-tools-v1"
        + ":request-character-display-urls-v1:imported-display-v1:combat-linked-display-v3")

# One indexed, bounded metadata join. Canonical source bytes and page bodies are
# absent. All selected source-input mutations advance durable epochs in the
# same write transaction. Missing epochs are never treated as a zero revision.
_TOKEN_SQL = """json_array(?,systems.token,
    json_array(global_epoch.token,(SELECT schema_version FROM pragma_schema_version),
        activation.activated,activation.activated_at,activation.coverage_version,activation.schema_version),
    campaign_epoch.token,
    baseline_epoch.token,source.revision)"""
_CURRENT_FROM = """
    FROM main.prepared_character_heads AS head
    JOIN main.prepared_character_baseline_epochs AS baseline_epoch
      USING(campaign_slug,character_slug)
    JOIN main.prepared_character_mechanics_epochs AS campaign_epoch USING(campaign_slug)
    JOIN main.prepared_character_global_epoch AS global_epoch ON global_epoch.singleton=1
      AND global_epoch.schema_version=1
    JOIN main.systems_revision AS systems ON systems.singleton=1
    JOIN main.committed_source_activation AS activation ON activation.singleton=1
      AND activation.activated=1 AND activation.coverage_version=1
      AND activation.schema_version=18
    JOIN main.committed_source_current AS source ON source.campaign_slug=head.campaign_slug
      AND source.object_kind='character' AND source.object_ref=head.character_slug
    JOIN main.committed_source_generations AS generation
      ON generation.campaign_slug=source.campaign_slug
      AND generation.object_kind=source.object_kind AND generation.object_ref=source.object_ref
      AND generation.revision=source.revision AND generation.tombstone=0
      AND generation.system_code='DND-5E'
    JOIN main.committed_source_admission AS admission
      ON admission.campaign_slug=source.campaign_slug AND admission.object_kind=source.object_kind
      AND admission.object_ref=source.object_ref AND admission.status='admitted'
      AND admission.revision=source.revision
    JOIN main.committed_source_current AS config ON config.campaign_slug=head.campaign_slug
      AND config.object_kind='config' AND config.object_ref=''
    JOIN main.committed_source_generations AS config_generation
      ON config_generation.campaign_slug=config.campaign_slug
      AND config_generation.object_kind=config.object_kind
      AND config_generation.object_ref=config.object_ref
      AND config_generation.revision=config.revision AND config_generation.tombstone=0
    JOIN main.committed_source_admission AS config_admission
      ON config_admission.campaign_slug=config.campaign_slug
      AND config_admission.object_kind=config.object_kind
      AND config_admission.object_ref=config.object_ref AND config_admission.status='admitted'
      AND config_admission.revision=config.revision
    JOIN main.character_state AS state ON state.campaign_slug=head.campaign_slug
      AND state.character_slug=head.character_slug
"""
_TARGET = " WHERE head.campaign_slug=? AND head.character_slug=?"
# Keep the existing head readable while its optional Combat sections are
# deferred. Only a retained disabled selection can follow an active override.
_COMBAT_REFRESH_SQL = f"""EXISTS (
    SELECT 1 FROM main.campaign_rules_selections AS rules
    JOIN main.prepared_character_sections AS deferred
      ON deferred.version_id=head.version_id AND deferred.section='{COMBAT_RULES_DEFERRED}'
    WHERE rules.campaign_slug=head.campaign_slug AND rules.enabled=0)"""


def _missing_schema(exc):
    return isinstance(exc, sqlite3.OperationalError) and (
        "no such table" in str(exc) or "no such column" in str(exc))


def current_token(connection, campaign, character) -> str | None:
    """Read this SQLite snapshot's source identity; no positive proof is cached."""
    producer = _producer_identity()
    if producer is None:
        return None
    try:
        row = connection.execute("SELECT " + _TOKEN_SQL + _CURRENT_FROM + _TARGET,
            (producer, campaign, character)).fetchone()
    except sqlite3.OperationalError as exc:
        if _missing_schema(exc):
            return None
        raise
    return str(row[0]) if row is not None else None


def claim(connection, campaign, character, owner, lease_seconds=120, *, expected_token=None) -> str | None:
    """Coalesce one current token across processes using a short owned lease.

    The owner is a fresh attempt UUID, never a reusable process identifier.
    """
    if not isinstance(owner, str) or not 1 <= len(owner) <= 128:
        raise ValueError("Prepared worker owner must contain 1..128 characters.")
    if type(lease_seconds) is not int or not 1 <= lease_seconds <= 3600:
        raise ValueError("Prepared lease must be 1..3600 seconds.")
    if not producer_identity_available():
        return None
    with owned_write(connection):
        token = current_token(connection, campaign, character)
        if token is None or (expected_token is not None and token != expected_token):
            return None
        updated = connection.execute(f"""UPDATE main.prepared_character_heads AS head
            SET lease_owner=?,lease_token=?,lease_until=unixepoch('now')+?,
                failed_token=CASE WHEN error_code=? THEN NULL ELSE failed_token END,
                failed_at=CASE WHEN error_code=? THEN NULL ELSE failed_at END,
                error_code=NULL
            WHERE campaign_slug=? AND character_slug=?
              AND (lease_until IS NULL OR lease_until<=unixepoch('now'))
              AND (input_token IS NULL OR input_token<>? OR {_COMBAT_REFRESH_SQL})
              AND (failed_token IS NULL OR failed_token<>? OR error_code=?)""",
            (owner, token, lease_seconds, CAMPAIGN_PREREQUISITE_ERROR, CAMPAIGN_PREREQUISITE_ERROR,
             campaign, character, token, token, CAMPAIGN_PREREQUISITE_ERROR))
        return token if updated.rowcount == 1 else None


def _encode(value):
    # Reject NaN/Infinity and arbitrary objects rather than serializing reprs.
    pending = [(value, 0)]
    nodes = 0
    while pending:
        item, depth = pending.pop()
        nodes += 1
        if depth > 64 or nodes > 100_000:
            raise ValueError("Prepared JSON exceeds its structural budget.")
        if type(item) is dict:
            if any(type(key) is not str for key in item):
                raise TypeError("Prepared JSON keys must be strings.")
            pending.extend((child, depth + 1) for child in item.values())
        elif type(item) is list:
            pending.extend((child, depth + 1) for child in item)
        elif item is not None and type(item) not in (str, bool, int, float):
            raise TypeError("Prepared payload must contain JSON values only.")
    return json.dumps(value, ensure_ascii=False, allow_nan=False,
        separators=(",", ":"), sort_keys=True)


def _release_lease(connection, campaign, character, owner, token):
    return connection.execute("""UPDATE main.prepared_character_heads
        SET lease_owner=NULL,lease_token=NULL,lease_until=NULL
        WHERE campaign_slug=? AND character_slug=? AND lease_owner=? AND lease_token=?""",
        (campaign, character, owner, token))


def release(connection, campaign, character, owner, token) -> bool:
    """Release only this attempt's lease without poisoning a retryable baseline."""
    with owned_write(connection):
        return _release_lease(connection, campaign, character, owner, token).rowcount == 1


_LIVE_FROM = """ FROM main.character_state AS state
    JOIN main.prepared_character_epochs AS epoch USING(campaign_slug,character_slug)
    JOIN main.prepared_character_baseline_epochs AS baseline USING(campaign_slug,character_slug)
    WHERE state.campaign_slug=? AND state.character_slug=?"""


def _reject_json_constant(value):
    raise ValueError('Non-finite live state')


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Ambiguous JSON object")
        result[key] = value
    return result


def current_live_state(connection, campaign, character, *, strict=False) -> dict | None:
    """Return detached plain state and its full epoch/revision in one observation."""
    try:
        row = connection.execute('SELECT state.state_json,state.revision,epoch.token'
            + _LIVE_FROM, (campaign, character)).fetchone()
    except sqlite3.OperationalError as exc:
        if _missing_schema(exc):
            return None
        raise
    if (row is None or type(row[0]) is not str or type(row[1]) is not int
            or row[1] < 0 or type(row[2]) is not str or len(row[2]) != 64):
        return None
    try:
        if strict and len(row[0].encode("utf-8")) > MAX_PAYLOAD_BYTES:
            return None
        state = json.loads(row[0], parse_constant=_reject_json_constant,
            object_pairs_hook=_unique_object if strict else dict)
        if strict:
            _encode(state)
    except (TypeError, ValueError, RecursionError):
        return None
    if type(state) is not dict:
        return None
    return {'state': state, 'revision': row[1], 'epoch': row[2]}


def current_live_hp(connection, campaign, character) -> tuple[int, int, int] | None:
    """Return just two canonical Character vitals and their revision."""
    try:
        row = connection.execute("""SELECT
            CASE WHEN json_type(state_json,'$.vitals.current_hp')='integer'
                 THEN json_extract(state_json,'$.vitals.current_hp') END,
            CASE WHEN json_type(state_json,'$.vitals.temp_hp')='integer'
                 THEN json_extract(state_json,'$.vitals.temp_hp') END,
            revision, token FROM (
                SELECT CASE WHEN typeof(state.state_json)='text'
                            AND length(CAST(state.state_json AS BLOB))<=?
                            AND json_valid(state.state_json) THEN state.state_json END AS state_json,
                       state.revision,epoch.token
            """ + _LIVE_FROM + ")",
            (MAX_PAYLOAD_BYTES, campaign, character)).fetchone()
    except sqlite3.OperationalError as exc:
        if _missing_schema(exc):
            return None
        raise
    if (row is None or type(row[3]) is not str or len(row[3]) != 64
            or any(type(value) is not int or value < 0 for value in row[:3])):
        return None
    return tuple(row[:3])


def current_live_observation(connection, campaign, character) -> tuple[str, int] | None:
    """Cheap closing proof: never fetch or parse a state document."""
    try:
        row = connection.execute('SELECT epoch.token,state.revision' + _LIVE_FROM,
            (campaign, character)).fetchone()
    except sqlite3.OperationalError as exc:
        if _missing_schema(exc):
            return None
        raise
    if (row is None or type(row[0]) is not str or len(row[0]) != 64
            or type(row[1]) is not int or row[1] < 0):
        return None
    return row[0], row[1]


def _insert_version(connection, campaign, character, token, encoded, issues_json):
    version = str(uuid4())
    connection.execute("""INSERT INTO main.prepared_character_versions
        (version_id,campaign_slug,character_slug,input_token,section_count,created_at,issues_json)
        VALUES(?,?,?,?,?,unixepoch('now'),?)""",
        (version, campaign, character, token, len(encoded), issues_json))
    connection.executemany("""INSERT INTO main.prepared_character_sections
        (version_id,section,payload_json,signature) VALUES(?,?,?,?)""",
        ((version, name, payload, section_signature(campaign, character, version, token, name, payload))
            for name, payload in encoded.items()))
    return version


def publish(connection, campaign, character, owner, token,
            sections: dict[str, Any], issues: list, *, live_observation) -> bool:
    """Atomically publish an immutable complete version if source and lease match.

    Serialization finishes before the short write transaction. In particular,
    this function refuses to upgrade a worker's older computation read snapshot.
    """
    if not producer_identity_available() or type(token) is not str or not token:
        return False
    if type(sections) is not dict or not 1 <= len(sections) <= MAX_SECTIONS:
        raise ValueError("Prepared publication requires 1..16 sections.")
    if type(issues) is not list:
        raise ValueError("Prepared issues must be a list.")
    if any(not isinstance(name, str) or not _IDENTIFIER.fullmatch(name) for name in sections):
        raise ValueError("Invalid prepared section name.")
    from .character_combat_facts import ORDER_SECTION, QUICK_SECTION, has_native_rules_basis

    native_combat = any(section in sections for section in (ORDER_SECTION, QUICK_SECTION, COMBAT_EQUIPMENT_SECTION))
    combat_deferred = COMBAT_RULES_DEFERRED in sections
    encoded = {name: _encode(payload) for name, payload in sections.items()}
    issues_json = _encode(issues)
    payload_bytes = sum(len(value.encode("utf-8")) for value in (*encoded.values(), issues_json))
    # Prefer the already admitted versioned data when the additional Combat
    # workspace would exceed the existing bound.
    for optional_section in (COMBAT_EQUIPMENT_SECTION, VERSIONED_API_SECTION):
        if payload_bytes <= MAX_PAYLOAD_BYTES:
            break
        payload_bytes -= len(encoded.pop(optional_section, "").encode("utf-8"))
    if not encoded or payload_bytes > MAX_PAYLOAD_BYTES:
        raise ValueError("Prepared publication exceeds its payload budget.")
    with owned_write(connection):
        if (type(live_observation) is not tuple or len(live_observation) != 2
                or current_live_observation(connection, campaign, character) != live_observation):
            from .character_source_reads import SourceReadConflict
            raise SourceReadConflict("Prepared Character counters changed before publication.")
        if current_token(connection, campaign, character) != token:
            _release_lease(connection, campaign, character, owner, token)
            return False
        if (native_combat and combat_deferred) or (
                (native_combat or combat_deferred)
                and native_combat != has_native_rules_basis(connection, campaign)):
            _release_lease(connection, campaign, character, owner, token)
            return False
        lease = connection.execute("""SELECT 1 FROM main.prepared_character_heads
            WHERE campaign_slug=? AND character_slug=? AND lease_owner=? AND lease_token=?
              AND lease_until>unixepoch('now')""", (campaign, character, owner, token)).fetchone()
        if lease is None:
            _release_lease(connection, campaign, character, owner, token)
            return False
        version = _insert_version(connection, campaign, character, token, encoded, issues_json)
        connection.execute("""UPDATE main.prepared_character_heads
            SET version_id=?,input_token=?,published_at=unixepoch('now'),
                lease_owner=NULL,lease_token=NULL,lease_until=NULL,
                failed_token=NULL,error_code=NULL,failed_at=NULL
            WHERE campaign_slug=? AND character_slug=?""", (version, token, campaign, character))
        return True


def fail(connection, campaign, character, owner, token, error_code) -> bool:
    """Retain bounded failure metadata for this lease; a new epoch can retry."""
    if not isinstance(error_code, str) or not _ERROR_CODE.fullmatch(error_code):
        raise ValueError("Prepared errors must be bounded non-private codes.")
    if not producer_identity_available() or type(token) is not str or not token:
        return False
    with owned_write(connection):
        updated = connection.execute("""UPDATE main.prepared_character_heads
            SET failed_token=?,error_code=?,failed_at=unixepoch('now'),
                lease_owner=NULL,lease_token=NULL,lease_until=NULL
            WHERE campaign_slug=? AND character_slug=? AND lease_owner=? AND lease_token=?
              AND lease_until>unixepoch('now')""",
            (token, error_code, campaign, character, owner, token))
        return updated.rowcount == 1


def read_section(connection, campaign, character, section) -> Any | None:
    """Decode only the selected current DTO in one consistent read statement.

    None means unavailable/stale (or a stored JSON null). The caller handles
    explicit stale/failed UI; this path never schedules or performs a build.
    """
    if not isinstance(section, str) or not _IDENTIFIER.fullmatch(section):
        return None
    producer = _producer_identity()
    if producer is None:
        return None
    try:
        row = connection.execute("""SELECT selected.payload_json,selected.signature,
            version.version_id,version.input_token """ + _CURRENT_FROM + """
            JOIN main.prepared_character_versions AS version
              ON version.version_id=head.version_id AND version.campaign_slug=head.campaign_slug
              AND version.character_slug=head.character_slug AND version.input_token=head.input_token
            JOIN main.prepared_character_sections AS selected
              ON selected.version_id=version.version_id AND selected.section=?
            """ + _TARGET + " AND head.input_token=" + _TOKEN_SQL,
            (section, campaign, character, producer)).fetchone()
    except sqlite3.OperationalError as exc:
        if _missing_schema(exc):
            return None
        raise
    if row is None or type(row[0]) is not str or len(row[0].encode("utf-8")) > MAX_PAYLOAD_BYTES:
        return None
    if not verify_section(campaign, character, row[2], row[3], section, row[0], row[1]):
        return None
    return json.loads(row[0])


def versioned_api_head(connection, campaign, character, token):
    """Find a current unleased sheet with room for one optional section."""
    row = connection.execute("""SELECT version.version_id
        FROM main.prepared_character_heads AS head
        JOIN main.prepared_character_versions AS version
          ON version.version_id=head.version_id AND version.campaign_slug=head.campaign_slug
          AND version.character_slug=head.character_slug AND version.input_token=head.input_token
        WHERE head.campaign_slug=? AND head.character_slug=? AND head.input_token=?
          AND (head.lease_until IS NULL OR head.lease_until<=unixepoch('now'))
          AND (version.section_count<? OR EXISTS (
            SELECT 1 FROM main.prepared_character_sections AS optional
            WHERE optional.version_id=version.version_id AND optional.section=?))""",
        (campaign, character, token, MAX_SECTIONS, VERSIONED_API_SECTION)).fetchone()
    return row[0] if row is not None else None


def refresh_versioned_api_section(connection, campaign, character, evidence, values):
    """Replace only the optional values by publishing a new immutable version."""
    from .character_combat_facts import has_native_rules_basis
    from .committed_publication import read_snapshot
    from .prepared_character_live_schema import owned_schema_matches

    version, token, live = evidence

    @read_snapshot
    def retained_sheet(*, connection):
        if versioned_api_head(connection, campaign, character, token) != version:
            return None
        metadata = connection.execute("""SELECT section_count,issues_json
            FROM main.prepared_character_versions WHERE version_id=?""", (version,)).fetchone()
        rows = connection.execute("""SELECT section,payload_json,signature
            FROM main.prepared_character_sections WHERE version_id=? LIMIT ?""",
            (version, MAX_SECTIONS + 1)).fetchall()
        if (metadata is None or type(metadata[1]) is not str or len(rows) != metadata[0]
                or not all(type(payload) is str and verify_section(
                    campaign, character, version, token, name, payload, signature)
                    for name, payload, signature in rows if name != VERSIONED_API_SECTION)):
            return None
        return {name: payload for name, payload, _ in rows if name != VERSIONED_API_SECTION}, metadata[1]

    retained = retained_sheet(connection=connection)
    if retained is None:
        return False
    encoded, issues_json = retained
    encoded[VERSIONED_API_SECTION] = _encode(values)
    if (len(encoded) > MAX_SECTIONS
            or sum(len(payload.encode("utf-8")) for payload in (*encoded.values(), issues_json)) > MAX_PAYLOAD_BYTES):
        return True  # The current sheet could not fit this optional result.
    with owned_write(connection):
        if (current_token(connection, campaign, character) != token
                or current_live_observation(connection, campaign, character) != live
                or versioned_api_head(connection, campaign, character, token) != version
                or not owned_schema_matches(connection) or not has_native_rules_basis(connection, campaign)):
            return False
        successor = _insert_version(connection, campaign, character, token, encoded, issues_json)
        connection.execute("""UPDATE main.prepared_character_heads SET version_id=?
            WHERE campaign_slug=? AND character_slug=?""", (successor, campaign, character))
    return True


def equipment_observation_basis(connection, campaign, character):
    """Bound every nonstate input otherwise represented only by baseline epoch.

    All audit columns and all portrait generations are included. Count/byte
    bounds are checked before materialization, and portrait contents are hashed
    rather than trusting a retained claimed digest. Unknown schemas decline.
    """
    specifications = (
        ("auth_audit_log", ("id", "actor_user_id", "target_user_id", "campaign_slug",
            "character_slug", "event_type", "metadata_json", "created_at"),
            "id,actor_user_id,target_user_id,campaign_slug,character_slug,event_type,metadata_json,created_at",
            8192, 8 * 1024 * 1024),
        ("committed_character_portraits", ("campaign_slug", "object_kind", "character_slug",
            "revision", "asset_ref", "sha256", "image_bytes"),
            "campaign_slug,object_kind,character_slug,revision,asset_ref,sha256", 32, 16 * 1024 * 1024),
    )
    result = {}
    try:
        for table, columns, ordering, count_limit, byte_limit in specifications:
            schema = connection.execute(f"PRAGMA main.table_xinfo({table})").fetchall()
            names = tuple(row[1] for row in schema)
            if names != columns or any(row[6] != 0 for row in schema):
                return None
            scope = " WHERE campaign_slug=? AND character_slug=?"
            size = "+".join(f"COALESCE(length(CAST({column} AS BLOB)),0)" for column in columns)
            count, length = connection.execute(f"SELECT count(*),COALESCE(sum({size}),0) FROM main.{table}"
                + scope, (campaign, character)).fetchone()
            if count > count_limit or length > byte_limit:
                return None
            values = []
            for row in connection.execute(f"SELECT * FROM main.{table}" + scope + f" ORDER BY {ordering}",
                    (campaign, character)).fetchall():
                value = list(row)
                if table == "committed_character_portraits":
                    blob = value[-1]
                    if type(blob) is not bytes or not 0 < len(blob) <= 8 * 1024 * 1024:
                        return None
                    actual = hashlib.sha256(blob).hexdigest()
                    if value[-2] != actual:
                        return None
                    value[-1] = {"bytes": len(blob), "sha256": actual}
                values.append(value)
            result[table] = hashlib.sha256(_encode([list(columns), values]).encode()).hexdigest()
        return result
    except sqlite3.OperationalError as exc:
        if _missing_schema(exc):
            return None
        raise
    except (TypeError, ValueError, RecursionError):
        return None


def _equipment_source_token(token):
    """Preserve every ordinary token component except the explicit state epoch."""
    try:
        parts = json.loads(token, object_pairs_hook=_unique_object, parse_constant=_reject_json_constant)
        if (type(parts) is not list or len(parts) != 6 or type(parts[4]) is not str
                or len(parts[4]) != 64):
            return None
        return _encode(parts[:4] + parts[5:])
    except (TypeError, ValueError, RecursionError):
        return None


def has_stale_state_baseline(connection, campaign, character, token):
    """Identify an existing version made stale by a Character state edit."""
    if token is None:
        return False
    row = connection.execute("""SELECT version.input_token
        FROM main.prepared_character_heads AS head
        JOIN main.prepared_character_versions AS version
          ON version.version_id=head.version_id AND version.campaign_slug=head.campaign_slug
          AND version.character_slug=head.character_slug AND version.input_token=head.input_token
        WHERE head.campaign_slug=? AND head.character_slug=? AND version.input_token<>?""",
        (campaign, character, token)).fetchone()
    basis = _equipment_source_token(token)
    return row is not None and basis is not None and _equipment_source_token(row[0]) == basis


def read_retained_currency_sections(connection, campaign, character, token, *, section=None):
    """Authenticate retained display sections before the caller proves a currency edit."""
    basis = _equipment_source_token(token)
    if basis is None or section not in (None, "session_overview", "quick"):
        return None
    wanted = ("metadata", section) if section is not None else ("metadata",)
    placeholders = ",".join("?" for section in wanted)
    try:
        rows = connection.execute("""SELECT selected.section,selected.payload_json,selected.signature,
            version.version_id,version.input_token """ + _CURRENT_FROM + """
            JOIN main.prepared_character_versions AS version
              ON version.version_id=head.version_id AND version.campaign_slug=head.campaign_slug
              AND version.character_slug=head.character_slug AND version.input_token=head.input_token
            JOIN main.prepared_character_sections AS selected ON selected.version_id=version.version_id
              AND selected.section IN (""" + placeholders + ")" + _TARGET,
            (*wanted, campaign, character)).fetchall()
    except sqlite3.OperationalError as exc:
        if _missing_schema(exc):
            return None
        raise
    if len(rows) != len(wanted) or {row[0] for row in rows} != set(wanted):
        return None
    version, original_token = rows[0][3:5]
    if original_token == token or _equipment_source_token(original_token) != basis:
        return None
    sections = {}
    try:
        for name, payload, signature, row_version, row_token in rows:
            if (row_version != version or row_token != original_token or type(payload) is not str
                    or len(payload.encode("utf-8")) > MAX_PAYLOAD_BYTES
                    or not verify_section(campaign, character, version, original_token, name, payload, signature)):
                return None
            sections[name] = json.loads(payload, object_pairs_hook=_unique_object,
                                        parse_constant=_reject_json_constant)
    except (TypeError, ValueError, RecursionError):
        return None
    return sections


def read_equipment_dependency_pair(connection, campaign, character):
    """Verify a retained same-version pair under a fresh explicit source basis.

    This does not make its old head current or admit any other section. The
    caller must prove the state delta before consuming a single display byte.
    """
    token = current_token(connection, campaign, character)
    basis = _equipment_source_token(token)
    if basis is None:
        return None
    try:
        rows = connection.execute("""SELECT selected.section,selected.payload_json,selected.signature,
            version.version_id,version.input_token """ + _CURRENT_FROM + """
            JOIN main.prepared_character_versions AS version
              ON version.version_id=head.version_id AND version.campaign_slug=head.campaign_slug
              AND version.character_slug=head.character_slug AND version.input_token=head.input_token
            JOIN main.prepared_character_sections AS selected ON selected.version_id=version.version_id
              AND selected.section IN ('metadata','equipment')""" + _TARGET,
            (campaign, character)).fetchall()
    except sqlite3.OperationalError as exc:
        if _missing_schema(exc):
            return None
        raise
    if len(rows) != 2 or {row[0] for row in rows} != {"metadata", "equipment"}:
        return None
    result, version_identity = {}, None
    try:
        for name, payload, signature, version, original_token in rows:
            if (type(payload) is not str or len(payload.encode("utf-8")) > MAX_PAYLOAD_BYTES
                    or original_token == token or _equipment_source_token(original_token) != basis
                    or not verify_section(campaign, character, version, original_token, name, payload, signature)):
                return None
            if version_identity is not None and version_identity != (version, original_token):
                return None
            version_identity = version, original_token
            result[name] = json.loads(payload, object_pairs_hook=_unique_object,
                parse_constant=_reject_json_constant)
        return result["metadata"], result["equipment"], token
    except (TypeError, ValueError, RecursionError):
        return None


def read_inventory_dependency_pair(connection, campaign, character):
    """Read one signed full-Inventory pair, never make its old head current.

    Only the explicit state epoch may differ. The consumer must still prove
    the complete quantity/state delta and nonstate baseline observations.
    """
    token = current_token(connection, campaign, character)
    basis = _equipment_source_token(token)
    if basis is None:
        return None
    try:
        rows = connection.execute("""SELECT selected.section,selected.payload_json,selected.signature,
            version.version_id,version.input_token """ + _CURRENT_FROM + """
            JOIN main.prepared_character_versions AS version
              ON version.version_id=head.version_id AND version.campaign_slug=head.campaign_slug
              AND version.character_slug=head.character_slug AND version.input_token=head.input_token
            JOIN main.prepared_character_sections AS selected ON selected.version_id=version.version_id
              AND selected.section IN ('metadata','inventory_full')""" + _TARGET,
            (campaign, character)).fetchall()
    except sqlite3.OperationalError as exc:
        if _missing_schema(exc):
            return None
        raise
    if len(rows) != 2 or {row[0] for row in rows} != {"metadata", "inventory_full"}:
        return None
    result, version_identity = {}, None
    try:
        for name, payload, signature, version, original_token in rows:
            if (type(payload) is not str or len(payload.encode("utf-8")) > MAX_PAYLOAD_BYTES
                    or original_token == token or _equipment_source_token(original_token) != basis
                    or not verify_section(campaign, character, version, original_token, name, payload, signature)):
                return None
            if version_identity is not None and version_identity != (version, original_token):
                return None
            version_identity = version, original_token
            result[name] = json.loads(payload, object_pairs_hook=_unique_object,
                parse_constant=_reject_json_constant)
        return result["metadata"], result["inventory_full"], token
    except (TypeError, ValueError, RecursionError):
        return None



_HEAD_COLUMNS = """head.campaign_slug AS campaign_slug,head.character_slug AS character_slug,
    head.input_token AS published_token,head.failed_token AS failed_token,
    head.error_code AS error_code,head.lease_until AS lease_until,head.published_at AS published_at,
    """ + _COMBAT_REFRESH_SQL + " AS combat_refresh," + _TOKEN_SQL + " AS token "
_PENDING_HEAD_SQL = """(published_token IS NULL OR published_token<>token OR combat_refresh)
    AND (failed_token IS NULL OR failed_token<>token OR error_code=?)
    AND (lease_until IS NULL OR lease_until<=unixepoch('now'))"""


def worker_targets(connection, *, after=None):
    """Find a bounded page of exact committed DND-5E Character pairs."""
    scope = " WHERE config_generation.system_code='DND-5E'"
    parameters = ()
    if after is not None:
        scope += " AND (head.campaign_slug,head.character_slug)>(?,?)"
        parameters = after
    try:
        rows = connection.execute(
            "SELECT head.campaign_slug,head.character_slug" + _CURRENT_FROM + scope
            + " ORDER BY head.campaign_slug,head.character_slug LIMIT ?",
            (*parameters, WORKER_TARGET_BATCH),
        ).fetchall()
    except sqlite3.OperationalError as exc:
        if _missing_schema(exc):
            return ()
        raise
    return tuple((row[0], row[1]) for row in rows)


def observe_worker_heads(connection, targets):
    """Observe configured tokens and pending work together without claiming."""
    if not targets:
        return {}
    if len(targets) > WORKER_TARGET_BATCH:
        raise ValueError("Prepared worker scope exceeds 256 target pairs.")
    producer = _producer_identity()
    if producer is None:
        return {}
    pairs = ",".join("(?,?)" for _ in targets)
    parameters = [producer, *(part for target in targets for part in target), CAMPAIGN_PREREQUISITE_ERROR]
    try:
        rows = connection.execute(
            "WITH candidates AS MATERIALIZED (SELECT " + _HEAD_COLUMNS + _CURRENT_FROM
            + " WHERE (head.campaign_slug,head.character_slug) IN (VALUES " + pairs + "))"
            + " SELECT campaign_slug,character_slug,token,(" + _PENDING_HEAD_SQL + ") FROM candidates",
            parameters,
        ).fetchall()
    except sqlite3.OperationalError as exc:
        if _missing_schema(exc):
            return {}
        raise
    return {(row[0], row[1]): (row[2], bool(row[3])) for row in rows}


def pending_heads(connection, limit=32, *, campaign_slug=None, character_slugs=(),
                  deferred_campaigns=(), after_campaign=None) -> list[dict[str, str]]:
    """Return bounded stale/missing work, including interrupted prerequisite recovery."""
    if type(limit) is not int or not 1 <= limit <= 256:
        raise ValueError("Prepared pending limit must be 1..256.")
    if campaign_slug is not None and (type(campaign_slug) is not str or not campaign_slug):
        raise ValueError("Prepared campaign filter must be a nonempty slug.")
    if type(character_slugs) not in (tuple, list) or any(type(slug) is not str or not slug for slug in character_slugs):
        raise ValueError("Prepared character filters must be nonempty slugs.")
    producer = _producer_identity()
    if producer is None:
        return []
    scope, parameters = "", [producer]
    if campaign_slug is not None:
        scope += " AND head.campaign_slug=?"
        parameters.append(campaign_slug)
    if character_slugs:
        scope += " AND head.character_slug IN (" + ",".join("?" for _ in character_slugs) + ")"
        parameters.extend(character_slugs)
    if deferred_campaigns:
        scope += " AND head.campaign_slug NOT IN (" + ",".join("?" for _ in deferred_campaigns) + ")"
        parameters.extend(deferred_campaigns)
    parameters.append(CAMPAIGN_PREREQUISITE_ERROR)
    order = "COALESCE(published_at,0),campaign_slug,character_slug"
    if after_campaign is not None:
        order = "CASE WHEN campaign_slug>? THEN 0 ELSE 1 END,campaign_slug,COALESCE(published_at,0),character_slug"
        parameters.append(after_campaign)
    parameters.append(limit)
    try:
        rows = connection.execute(
            "WITH candidates AS (SELECT " + _HEAD_COLUMNS + _CURRENT_FROM + scope
            + ") SELECT campaign_slug,character_slug,token FROM candidates WHERE " + _PENDING_HEAD_SQL
            + " ORDER BY " + order + " LIMIT ?",
            parameters).fetchall()
    except sqlite3.OperationalError as exc:
        if _missing_schema(exc):
            return []
        raise
    return [{"campaign_slug": str(row[0]), "character_slug": str(row[1]), "token": str(row[2])}
        for row in rows]
