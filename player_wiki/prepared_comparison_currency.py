"""Proof for display-only Character data after an ordinary currency change."""
from __future__ import annotations

import hashlib
import sqlite3

from . import character_mechanics_projection, character_presenter, character_source_authority
from ._native_read_policy import _capture_function_recipe, _function_recipe_matches
from .character_currency import DND_CURRENCY_KEYS
from .prepared_character_schema import CAMPAIGN_INPUT_TABLES, CHARACTER_INPUT_TABLES
from .prepared_character_store import (_encode, _missing_schema, current_live_state,
                                       read_retained_currency_sections)


_OBJECT_TABLES = tuple(table for table in CAMPAIGN_INPUT_TABLES if table.startswith("committed_source_"))
_CHARACTER_TABLES = tuple(table for table in CHARACTER_INPUT_TABLES if table != "character_state") + (
    "character_operation_holds", "character_reconciliation_operations", "character_deletion_operations",
)
_MAX_ROWS = 8192
_MAX_BYTES = 32 * 1024 * 1024
_DISPLAY_RECIPES = tuple((owner, name, _capture_function_recipe(vars(owner)[name])) for owner, names in (
    (character_presenter, ("prepare_character_roster_values", "ordinary_numeric_roster_projection",
                           "present_dnd_character_section", "_present_character_detail",
                           "present_prepared_dnd_character_section")),
    (character_mechanics_projection, ("build_character_numeric_projection", "build_effective_character_values")),
) for name in names)
_BUILD_AUTHORITY = character_source_authority.build_source_authority
_BUILD_AUTHORITY_CODE = _BUILD_AUTHORITY.__code__
_BUILD_AUTHORITY_DEFAULTS = _BUILD_AUTHORITY.__defaults__
_BUILD_AUTHORITY_KEYWORDS = _BUILD_AUTHORITY.__kwdefaults__
_BUILD_AUTHORITY_VALUES = tuple((_BUILD_AUTHORITY_KEYWORDS or {}).items())


def _digest(value):
    return hashlib.sha256(_encode(value).encode("utf-8")).hexdigest()


def _state_basis(state, max_hp):
    """Keep all state except exact coin balances and the existing live vitals."""
    if type(state) is not dict:
        return None
    currency, vitals = state.get("currency"), state.get("vitals")
    if (type(currency) is not dict or type(vitals) is not dict
            or any(type(currency.get(coin)) is not int or currency[coin] < 0 for coin in DND_CURRENCY_KEYS)):
        return None
    balances = _digest([currency[coin] for coin in DND_CURRENCY_KEYS])
    masked_currency = {**currency, **dict.fromkeys(DND_CURRENCY_KEYS)}
    masked_vitals = vitals
    if type(max_hp) is int:
        hp, temp = vitals.get("current_hp"), vitals.get("temp_hp")
        if (type(hp) is not int or not 0 <= hp <= max_hp or type(temp) is not int or temp < 0):
            return None
        masked_vitals = {**vitals, "current_hp": None, "temp_hp": None}
    return _digest({**state, "currency": masked_currency, "vitals": masked_vitals}), balances


def _source_basis(connection, campaign, character):
    """Independently re-observe the nonstate rows behind the omitted epoch."""
    tables = []
    remaining_rows, remaining_bytes = _MAX_ROWS, _MAX_BYTES
    object_scope = "campaign_slug=? AND object_kind='character' AND object_ref=?"
    character_scope = "campaign_slug=? AND character_slug=?"
    for names, scope in ((_OBJECT_TABLES, object_scope), (_CHARACTER_TABLES, character_scope)):
        for table in names:
            schema = connection.execute(f"PRAGMA main.table_xinfo({table})").fetchall()
            if not schema or any(row[6] != 0 for row in schema):
                return None
            columns = [row[1] for row in schema]
            quoted = ['"' + name.replace('"', '""') + '"' for name in columns]
            size = "+".join(f"COALESCE(length(CAST({name} AS BLOB)),0)" for name in quoted)
            count, length = connection.execute(f"""SELECT count(*),COALESCE(sum(row_bytes),0)
                FROM (SELECT {size} AS row_bytes FROM main.{table} WHERE {scope} LIMIT ?)""",
                (campaign, character, remaining_rows + 1)).fetchone()
            remaining_rows -= count
            remaining_bytes -= length
            if remaining_rows < 0 or remaining_bytes < 0:
                return None
            # Archived text can contain bytes the SQLite driver cannot decode.
            # Hash its stored bytes and type, and leave numbers at full precision.
            projection = ",".join(f"typeof({name}),CASE WHEN typeof({name})='text' "
                                  f"THEN CAST({name} AS BLOB) ELSE {name} END" for name in quoted)
            cursor = connection.execute(f"SELECT {projection} FROM main.{table} WHERE {scope} LIMIT ?",
                                        (campaign, character, count + 1))
            rows = []
            while batch := cursor.fetchmany(32):
                for row in batch:
                    rows.append(_digest([[kind, hashlib.sha256(value).hexdigest()
                                          if kind in ("text", "blob") else value]
                                         for kind, value in zip(row[::2], row[1::2])]))
            if len(rows) != count:
                return None
            tables.append([table, columns, sorted(rows)])
    return _digest(tables)


def _ordinary_observation(connection):
    from .committed_publication import _snapshot_connection_supported

    return (connection.in_transaction and _snapshot_connection_supported(connection)
            and all(_function_recipe_matches(recipe, vars(owner).get(name)) for owner, name, recipe in _DISPLAY_RECIPES)
            and character_presenter.ordinary_numeric_roster_projection()
            and character_source_authority.build_source_authority is _BUILD_AUTHORITY
            and _BUILD_AUTHORITY.__code__ is _BUILD_AUTHORITY_CODE
            and _BUILD_AUTHORITY.__defaults__ is _BUILD_AUTHORITY_DEFAULTS
            and _BUILD_AUTHORITY.__kwdefaults__ is _BUILD_AUTHORITY_KEYWORDS
            and len(_BUILD_AUTHORITY_KEYWORDS or {}) == len(_BUILD_AUTHORITY_VALUES)
            and all(key is old and value is expected for (key, value), (old, expected)
                    in zip((_BUILD_AUTHORITY_KEYWORDS or {}).items(), _BUILD_AUTHORITY_VALUES)))


def _comparison_basis(metadata, live):
    try:
        return _state_basis(live["state"], metadata["roster"]["max_hp"])
    except (KeyError, TypeError, ValueError, RecursionError):
        return None


def _observed_source_basis(connection, campaign, character):
    try:
        return _source_basis(connection, campaign, character)
    except (TypeError, ValueError, RecursionError):
        return None
    except sqlite3.OperationalError as exc:
        if _missing_schema(exc):
            return None
        raise


def build_dependency(connection, campaign, character, metadata, live):
    """Capture a display dependency beside the worker's qualified roster."""
    basis = _comparison_basis(metadata, live) if _ordinary_observation(connection) else None
    if basis is None:
        return None
    source = _observed_source_basis(connection, campaign, character)
    if source is None:
        return None
    return {"schema_version": 1, "state": basis[0], "balances": basis[1], "source": source}


def read_dependency(connection, campaign, character, token, *, section=None, live=None):
    """Admit retained display output only against a current proved observation."""
    if token is None or not _ordinary_observation(connection):
        return None
    sections = read_retained_currency_sections(connection, campaign, character, token, section=section)
    if sections is None:
        return None
    metadata = sections["metadata"]
    if type(metadata) is not dict or type(metadata.get("state_revision")) is not int:
        return None
    expected = metadata.get("comparison_currency_dependency")
    if (type(expected) is not dict or set(expected) != {"schema_version", "state", "balances", "source"}
            or type(expected["schema_version"]) is not int or expected["schema_version"] != 1):
        return None
    if live is None:
        live = current_live_state(connection, campaign, character, strict=True)
    if live is None or live["revision"] <= metadata["state_revision"]:
        return None
    # Decline unrelated state changes before reading the larger source rows.
    basis = _comparison_basis(metadata, live)
    if basis is None or basis[0] != expected["state"] or basis[1] == expected["balances"]:
        return None
    current = _observed_source_basis(connection, campaign, character)
    if current is None or current != expected["source"]:
        return None
    return (metadata, token, live), sections.get(section)
