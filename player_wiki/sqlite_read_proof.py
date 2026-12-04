"""Stock SQLite transport facts used by protected read producers."""
from __future__ import annotations

import sqlite3
import sys
from types import ModuleType

from . import db as _db, source_transaction as _source_transaction
from .db import _InstrumentedConnection, _InstrumentedCursor
from ._native_read_policy import _capture_class_recipe, _capture_function_recipe, _class_recipe_matches, _function_recipe_matches


_STOCK_FACADE_DECLARATIONS = _db._stock_facade_declarations
_STOCK_FACADE_RECIPE = _capture_function_recipe(_STOCK_FACADE_DECLARATIONS)

_MAPPER_CONNECTION_TYPE = _InstrumentedConnection
_MAPPER_CURSOR_TYPE = _InstrumentedCursor
_MAPPER_CONNECTION_RECIPE = _capture_class_recipe(
    _InstrumentedConnection, functions=("__init__", "execute", "cursor", "__getattr__", "__getattribute__"),
    inherited=("__new__", "__setattr__"),
    absent=("_connection", "in_transaction", "total_changes"), getsets=("__dict__",),
)
_MAPPER_CURSOR_RECIPE = _capture_class_recipe(
    _InstrumentedCursor, functions=("__init__", "execute", "__getattr__", "__getattribute__"),
    inherited=("__new__", "__setattr__"),
    absent=("_cursor", "fetchone", "fetchall"), getsets=("__dict__",),
)
_PAGE_BATCH_CONNECTION_PROVIDERS = tuple((name, getattr(_InstrumentedConnection, name))
                                        for name in ("execute", "cursor", "__getattr__", "__getattribute__"))
_PAGE_BATCH_SQLITE_ADAPTERS = tuple(sqlite3.adapters.items())
_PAGE_BATCH_SQLITE_CONVERTERS = tuple(sqlite3.converters.items())


def batch_connection_supported(connection, facade_type):
    if type(_db) is not ModuleType or type(sqlite3) is not ModuleType:
        return False
    if type(connection) is facade_type:
        if (vars(_db).get("_stock_facade_declarations") is not _STOCK_FACADE_DECLARATIONS
                or not _function_recipe_matches(_STOCK_FACADE_RECIPE, _STOCK_FACADE_DECLARATIONS)
                or not _STOCK_FACADE_DECLARATIONS()):
            return False
        state = object.__getattribute__(connection, "__dict__")
        if (type(state) is not dict or len(state) != 1
                or any(type(name) is not str for name in state)
                or "_connection" not in state
                or any(getattr(facade_type, name) is not provider
                       for name, provider in _PAGE_BATCH_CONNECTION_PROVIDERS)):
            return False
        raw = object.__getattribute__(connection, "_connection")
    else:
        raw = connection
    return (type(raw) is sqlite3.Connection and raw.row_factory is sqlite3.Row
            and raw.text_factory is str)


def snapshot_facade_supported(connection, facade_type, cursor_type):
    if type(_db) is not ModuleType or type(sqlite3) is not ModuleType:
        return False
    # Check original types and the factory actually reached by cursor() before
    # inspecting any class attributes. Unknown constructors retain point reads.
    if (facade_type is not _MAPPER_CONNECTION_TYPE
            or cursor_type is not _MAPPER_CURSOR_TYPE
            or _db._InstrumentedConnection is not _MAPPER_CONNECTION_TYPE
            or _db._InstrumentedCursor is not _MAPPER_CURSOR_TYPE):
        return False
    if (not _class_recipe_matches(_MAPPER_CONNECTION_RECIPE)
            or not _class_recipe_matches(_MAPPER_CURSOR_RECIPE)):
        return False
    if type(connection) is _MAPPER_CONNECTION_TYPE:
        state = object.__getattribute__(connection, "__dict__")
        if (type(state) is not dict or len(state) != 1
                or any(type(name) is not str for name in state)
                or "_connection" not in state):
            return False
    if (type(sqlite3.adapters) is not dict or len(sqlite3.adapters) != len(_PAGE_BATCH_SQLITE_ADAPTERS)
            or any(key is not old_key or value is not old_value
                   for (key, value), (old_key, old_value)
                   in zip(sqlite3.adapters.items(), _PAGE_BATCH_SQLITE_ADAPTERS))):
        return False
    if (type(sqlite3.converters) is not dict or len(sqlite3.converters) != len(_PAGE_BATCH_SQLITE_CONVERTERS)
            or any(key is not old_key or value is not old_value
                   for (key, value), (old_key, old_value)
                   in zip(sqlite3.converters.items(), _PAGE_BATCH_SQLITE_CONVERTERS))):
        return False
    return True


BATCH_CONNECTION_RECIPE = _capture_function_recipe(batch_connection_supported)
SNAPSHOT_FACADE_RECIPE = _capture_function_recipe(snapshot_facade_supported)


# The source producer binds these identities before extensions can supply hooks.
PROVIDER_BINDINGS = tuple(
    (module, name, getattr(module, name))
    for module, names in (
        (_db, (
            "_connection_handle", "_cursor_handle", "_cursor_connection_owner",
            "_stock_connection", "_stock_cursor", "_stock_declaration", "_stock_facade_declarations",
            "_source_read_function_registrar", "_SOURCE_READ_FUNCTIONS", "_SOURCE_READ_FUNCTION_ROWS",
            "_stock_handle_access", "_STOCK_CONNECTION_ACCESS", "_STOCK_CURSOR_ACCESS",
            "require_usable_source_connection",
        )),
        (_source_transaction, ("require_usable_source_connection",)),
        (sys.modules[__name__], (
            "batch_connection_supported", "snapshot_facade_supported",
            "BATCH_CONNECTION_RECIPE", "SNAPSHOT_FACADE_RECIPE",
        )),
    )
    for name in names
)
