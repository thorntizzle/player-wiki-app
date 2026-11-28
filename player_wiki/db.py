from __future__ import annotations

import sqlite3
from pathlib import Path
from contextlib import contextmanager
import time
from typing import Callable, Sequence

from flask import Flask, current_app, g, has_app_context

from .migrations import (
    BASELINE_SCHEMA_SQL,
    CURRENT_SCHEMA_SQL,
    MIGRATIONS,
    Migration,
    MigrationHooks,
    MigrationResult,
    run_migrations,
    validate_migration_registry,
)
from .sqlite_safety import SQLiteSnapshotEvidence, snapshot_sqlite_database

SCHEMA = CURRENT_SCHEMA_SQL

_SQLITE_CURSOR_TYPE = sqlite3.Cursor
_SQLITE_CURSOR_CONNECTION = sqlite3.Cursor.connection
_UNKNOWN_CURSOR_OWNER = object()
_SOURCE_READ_FUNCTIONS = frozenset({
    ("cpw_page_lower", 1), ("cpw_page_strip_lower", 1),
    ("cpw_page_section_rank", 1), ("cpw_page_subsection_rank", 2),
    ("cpw_normalize_lookup", 1), ("cpw_visibility_choice", 1),
})
_SOURCE_READ_FUNCTION_ROWS = frozenset((name, 0, "s", "utf8", narg, 2048)
                                      for name, narg in _SOURCE_READ_FUNCTIONS)


def _cursor_connection_owner(cursor):
    """Inspect SQLite ownership without invoking a configured cursor getter."""
    kind = type(cursor)
    if type(kind) is not type:
        return _UNKNOWN_CURSOR_OWNER
    if any(base is _SQLITE_CURSOR_TYPE
           for base in type.__getattribute__(kind, "__mro__")):
        return _SQLITE_CURSOR_CONNECTION.__get__(cursor)
    return _UNKNOWN_CURSOR_OWNER


class _InstrumentedCursor:
    def __init__(self, cursor: sqlite3.Cursor) -> None:
        self._cursor = cursor

    def __getattribute__(self, name: str):
        value = object.__getattribute__(self, name)
        if name == "_cursor" and _stock_cursor(self) and has_app_context():
            owner = g.get("db_connection")
            if (_stock_connection(owner)
                    and (actual := _cursor_connection_owner(value)) is not _UNKNOWN_CURSOR_OWNER
                    and vars(owner).get("_connection") is actual):
                guard = _rules_guard(owner)
                if guard is not None:
                    guard.reject('Prepared writer cannot expose a raw cursor')
                owner._source_read_callbacks = True
        return value

    def __getattr__(self, name: str):
        if name == "connection" and _stock_cursor(self) and has_app_context():
            owner = g.get("db_connection")
            if (_stock_connection(owner)
                    and (actual := _cursor_connection_owner(_cursor_handle(self))) is not _UNKNOWN_CURSOR_OWNER
                    and vars(owner).get("_connection") is actual):
                # A public raw-handle escape can configure otherwise opaque
                # SQLite hooks. Retain delegation, but decline native reuse.
                guard = _rules_guard(owner)
                if guard is not None:
                    guard.reject('Prepared writer cannot expose a raw cursor')
                owner._source_read_callbacks = True
        return getattr(_cursor_handle(self), name)

    def execute(self, sql: str, parameters=()):
        started_at = time.perf_counter()
        try:
            _cursor_handle(self).execute(sql, parameters)
            return self
        except sqlite3.DatabaseError:
            guard = _rules_guard()
            if guard is not None and guard.failed:
                guard.reject('Prepared writer rejected nested transaction control')
            raise
        finally:
            _record_db_query(
                (time.perf_counter() - started_at) * 1000,
                is_write=_is_write_sql(sql),
            )

    def executemany(self, sql: str, seq_of_parameters):
        started_at = time.perf_counter()
        try:
            _cursor_handle(self).executemany(sql, seq_of_parameters)
            return self
        except sqlite3.DatabaseError:
            guard = _rules_guard()
            if guard is not None and guard.failed:
                guard.reject('Prepared writer rejected nested transaction control')
            raise
        finally:
            _record_db_query(
                (time.perf_counter() - started_at) * 1000,
                is_write=_is_write_sql(sql),
            )

    def executescript(self, sql_script: str):
        started_at = time.perf_counter()
        try:
            guard = _rules_guard()
            if guard is not None:
                guard.reject('Prepared writer cannot execute a transaction script')
            _cursor_handle(self).executescript(sql_script)
            return self
        finally:
            _record_db_query(
                (time.perf_counter() - started_at) * 1000,
                is_write=_is_write_sql(sql_script),
            )


class _InstrumentedConnection:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def __getattribute__(self, name: str):
        if name == "_connection" and _stock_connection(self):
            guard = _rules_guard(self)
            if guard is not None:
                guard.reject('Prepared writer cannot expose its raw connection')
            object.__setattr__(self, "_source_read_callbacks", True)
        return object.__getattribute__(self, name)

    def __getattr__(self, name: str):
        if name in {
            "create_function", "create_aggregate", "create_window_function", "create_collation",
            "set_authorizer", "set_progress_handler", "set_trace_callback",
            "enable_load_extension", "load_extension",
        } and _stock_connection(self):
            # No wrapper/replay of the caller's callback. Existing native
            # connection recipes require only _connection in this facade, so
            # this conservative lifetime mark restores their original paths.
            guard = _rules_guard(self)
            if guard is not None:
                guard.reject('Prepared writer cannot replace SQLite hooks')
            object.__setattr__(self, "_source_read_callbacks", True)
        return getattr(_connection_handle(self), name)

    def __enter__(self):
        _connection_handle(self).__enter__()
        return self

    def __exit__(self, exc_type, exc, tb):
        guard = _rules_guard(self)
        if guard is not None:
            # Existing nested `with get_db()` blocks borrow the outer owner.
            # Never publish or roll it back independently; a swallowed exception
            # still prevents final publication by that owner.
            if exc_type is not None:
                guard.failed = True
            return False
        if exc_type is None:
            try:
                self.commit()
            except BaseException:
                # Match sqlite3's context cleanup, including deferred constraint
                # failures, while retaining attempted transaction metrics.
                self.rollback()
                raise
        else:
            self.rollback()
        return False

    def cursor(self, *args, **kwargs) -> _InstrumentedCursor:
        if (args or kwargs) and _stock_connection(self):
            guard = _rules_guard(self)
            if guard is not None:
                guard.reject('Prepared writer cannot use a custom cursor factory')
            # An explicit factory may expose an opaque raw handle. Mark before
            # invoking it, without probing arguments, getters or metaclasses.
            object.__setattr__(self, "_source_read_callbacks", True)
        return _InstrumentedCursor(_connection_handle(self).cursor(*args, **kwargs))

    def execute(self, sql: str, parameters=()):
        return self.cursor().execute(sql, parameters)

    def executemany(self, sql: str, seq_of_parameters):
        return self.cursor().executemany(sql, seq_of_parameters)

    def executescript(self, sql_script: str):
        return self.cursor().executescript(sql_script)

    def close(self) -> None:
        guard = _rules_guard(self)
        if guard is not None:
            guard.reject('Only the prepared writer owner may release its connection')
        _connection_handle(self).close()

    def commit(self) -> None:
        started_at = time.perf_counter()
        try:
            guard = _rules_guard(self)
            if guard is not None:
                guard.check_finalization('COMMIT')
            _connection_handle(self).commit()
        finally:
            _record_db_commit((time.perf_counter() - started_at) * 1000)

    def rollback(self) -> None:
        started_at = time.perf_counter()
        try:
            guard = _rules_guard(self)
            if guard is not None:
                guard.check_finalization('ROLLBACK')
            _connection_handle(self).rollback()
        finally:
            _record_db_rollback((time.perf_counter() - started_at) * 1000)


def _rules_guard(connection=None):
    if not has_app_context():
        return None
    guard = g.get('_rules_writer_guard')
    if guard is not None and (connection is None or guard.connection is connection):
        return guard
    return None


class _RulesWriterGuard:
    """One prepared campaign's existing outer writer owns transaction control.

    SQLite parses transaction actions, including cached/alternate SQL spellings.
    Installing/removing its authorizer invalidates SQLite's statement cache.
    Existing custom callback/opaque connections are declined before installation.
    """
    def __init__(self, connection):
        self.connection = connection
        self.failed = False
        self.permitted = None
        _connection_handle(connection).set_authorizer(self.authorize)

    def reject(self, message):
        self.failed = True
        from .character_store import CharacterStateConflictError
        raise CharacterStateConflictError(message)

    def authorize(self, action, operation, detail, database, trigger):
        if action in (sqlite3.SQLITE_TRANSACTION, sqlite3.SQLITE_SAVEPOINT):
            if action == sqlite3.SQLITE_TRANSACTION and operation == self.permitted:
                return sqlite3.SQLITE_OK
            self.failed = True
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    def check_finalization(self, operation):
        if self.permitted != operation:
            self.reject('Only the original prepared writer owner may finalize')
        if operation == 'COMMIT' and self.failed:
            self.reject('Prepared writer encountered rejected nested work')

    def close(self):
        _connection_handle(self.connection).set_authorizer(None)


def install_rules_writer_guard(connection):
    if _rules_guard() is not None:
        raise RuntimeError('A prepared writer guard is already active')
    if (not _stock_connection(connection) or type(_connection_handle(connection)) is not sqlite3.Connection
            or vars(connection).get('_source_read_callbacks', False)):
        return False
    guard = _RulesWriterGuard(connection)
    g._rules_writer_guard = guard
    return True


def remove_rules_writer_guard(connection):
    guard = _rules_guard(connection)
    if guard is not None:
        try:
            guard.close()
        except BaseException as exc:
            guard.failed = True
            g._source_read_fatal_connection = connection
            raise SourceReadConnectionFatal('Prepared writer hook cleanup failed; connection quarantined') from exc
        finally:
            g.pop('_rules_writer_guard', None)


@contextmanager
def rules_writer_finalization(connection, *, rollback=False):
    """Private lexical permit used only by the original outer writer owner."""
    guard = _rules_guard(connection)
    if guard is None:
        yield
        return
    operation = 'ROLLBACK' if rollback else 'COMMIT'
    if guard.permitted is not None:
        guard.reject('Prepared writer finalization cannot nest')
    if not rollback and guard.failed:
        guard.reject('Prepared writer encountered rejected nested work')
    guard.permitted = operation
    try:
        yield
    finally:
        guard.permitted = None


_STOCK_CONNECTION = _InstrumentedConnection
_STOCK_CURSOR = _InstrumentedCursor
_STOCK_CONNECTION_DECLARATION = (_STOCK_CONNECTION.__bases__, tuple(vars(_STOCK_CONNECTION).items()))
_STOCK_CURSOR_DECLARATION = (_STOCK_CURSOR.__bases__, tuple(vars(_STOCK_CURSOR).items()))
_STOCK_CONNECTION_ACCESS = (vars(_STOCK_CONNECTION)["__getattribute__"], vars(_STOCK_CONNECTION)["__dict__"])
_STOCK_CURSOR_ACCESS = (vars(_STOCK_CURSOR)["__getattribute__"], vars(_STOCK_CURSOR)["__dict__"])


def _stock_declaration(kind, recipe):
    bases, expected = recipe
    current = vars(kind)
    return (kind.__bases__ == bases and len(current) == len(expected)
            and all(type(name) is str for name in current)
            and all(current.get(name) is value for name, value in expected))


def _stock_connection(connection):
    return type(connection) is _STOCK_CONNECTION and _stock_declaration(_STOCK_CONNECTION, _STOCK_CONNECTION_DECLARATION)


def _stock_cursor(cursor):
    return type(cursor) is _STOCK_CURSOR and _stock_declaration(_STOCK_CURSOR, _STOCK_CURSOR_DECLARATION)


def _stock_facade_declarations():
    return (_stock_declaration(_STOCK_CONNECTION, _STOCK_CONNECTION_DECLARATION)
            and _stock_declaration(_STOCK_CURSOR, _STOCK_CURSOR_DECLARATION))


def _stock_handle_access(value, kind, name, recipe):
    """Fresh routing checks for internal access, never native fact admission."""
    if type(value) is not kind or type(kind) is not type:
        return False
    bases = kind.__bases__
    namespace = vars(kind)
    if (len(bases) != 1 or bases[0] is not object
            or any(type(key) is not str for key in namespace)
            or namespace.get("__getattribute__") is not recipe[0]
            or namespace.get("__dict__") is not recipe[1]
            or name in namespace):
        return False
    state = recipe[1].__get__(value, kind)
    return (type(state) is dict and all(type(key) is str for key in state)
            and name in state)


def _connection_handle(connection):
    """Bypass only the known internal marker; keep native admission separate."""
    if _stock_handle_access(connection, _STOCK_CONNECTION, "_connection", _STOCK_CONNECTION_ACCESS):
        return object.__getattribute__(connection, "_connection")
    # Preserve the original malformed/custom fallback, including missing-handle
    # AttributeError rather than entering the facade's delegated __getattr__.
    if _stock_connection(connection):
        return object.__getattribute__(connection, "_connection")
    return connection._connection  # Preserve original custom attribute dispatch.


def _cursor_handle(cursor):
    if _stock_handle_access(cursor, _STOCK_CURSOR, "_cursor", _STOCK_CURSOR_ACCESS):
        return object.__getattribute__(cursor, "_cursor")
    if _stock_cursor(cursor):
        return object.__getattribute__(cursor, "_cursor")
    return cursor._cursor


def _source_read_function_registrar(connection, name, narg, *, deterministic=False):
    """Acquire the fixed search registrar before its original call operands.

    These names are not consumed by the campaign admission/batch proof. Public
    callback acquisition, unknown names and configured facades keep their
    original delegation and conservative native-reuse disable marker.
    """
    target = connection
    if (_stock_connection(connection) and type(name) is str and type(narg) is int
            and deterministic is True
            and (name, narg) in _SOURCE_READ_FUNCTIONS):
        raw = object.__getattribute__(connection, "_connection")
        if type(raw) is sqlite3.Connection:
            target = raw
    return target.create_function


def reset_db_query_metrics() -> None:
    if not has_app_context():
        return
    g.db_query_metrics = {
        "query_count": 0,
        "query_time_ms": 0.0,
        "write_count": 0,
        "write_time_ms": 0.0,
        "commit_count": 0,
        "commit_time_ms": 0.0,
        "rollback_count": 0,
        "rollback_time_ms": 0.0,
    }


def get_db_query_metrics() -> dict[str, float | int]:
    if not has_app_context():
        return {
            "query_count": 0,
            "query_time_ms": 0.0,
            "write_count": 0,
            "write_time_ms": 0.0,
            "commit_count": 0,
            "commit_time_ms": 0.0,
            "rollback_count": 0,
            "rollback_time_ms": 0.0,
        }
    metrics = getattr(g, "db_query_metrics", None)
    if not isinstance(metrics, dict):
        reset_db_query_metrics()
        metrics = getattr(g, "db_query_metrics", {})
    return {
        "query_count": int(metrics.get("query_count", 0) or 0),
        "query_time_ms": float(metrics.get("query_time_ms", 0.0) or 0.0),
        "write_count": int(metrics.get("write_count", 0) or 0),
        "write_time_ms": float(metrics.get("write_time_ms", 0.0) or 0.0),
        "commit_count": int(metrics.get("commit_count", 0) or 0),
        "commit_time_ms": float(metrics.get("commit_time_ms", 0.0) or 0.0),
        "rollback_count": int(metrics.get("rollback_count", 0) or 0),
        "rollback_time_ms": float(metrics.get("rollback_time_ms", 0.0) or 0.0),
    }


def _record_db_query(duration_ms: float, *, is_write: bool = False) -> None:
    if not has_app_context():
        return
    metrics = get_db_query_metrics()
    metrics["query_count"] = int(metrics["query_count"]) + 1
    metrics["query_time_ms"] = float(metrics["query_time_ms"]) + max(0.0, duration_ms)
    if is_write:
        metrics["write_count"] = int(metrics["write_count"]) + 1
        metrics["write_time_ms"] = float(metrics["write_time_ms"]) + max(0.0, duration_ms)
    g.db_query_metrics = metrics


def _record_db_commit(duration_ms: float) -> None:
    if not has_app_context():
        return
    metrics = get_db_query_metrics()
    metrics["commit_count"] = int(metrics["commit_count"]) + 1
    metrics["commit_time_ms"] = float(metrics["commit_time_ms"]) + max(0.0, duration_ms)
    g.db_query_metrics = metrics


def _record_db_rollback(duration_ms: float) -> None:
    if not has_app_context():
        return
    metrics = get_db_query_metrics()
    metrics["rollback_count"] = int(metrics["rollback_count"]) + 1
    metrics["rollback_time_ms"] = float(metrics["rollback_time_ms"]) + max(0.0, duration_ms)
    g.db_query_metrics = metrics


def _is_write_sql(sql: str) -> bool:
    if not sql:
        return False
    first_token = str(sql).strip().split(None, 1)[0].lower()
    if not first_token:
        return False
    return first_token in {
        "alter",
        "attach",
        "create",
        "delete",
        "detach",
        "drop",
        "insert",
        "reindex",
        "replace",
        "truncate",
        "update",
        "vacuum",
    }


def register_db(app: Flask) -> None:
    app.teardown_appcontext(close_db)


class SourceReadConnectionFatal(RuntimeError):
    """The application must dispose its unusable connection before more work."""


def quarantine_source_read_connection(connection) -> None:
    """Latch only this application owner's exact handle; teardown alone closes."""
    current = g.get("db_connection")
    quarantined = g.get("_source_read_fatal_connection")
    if current is not connection and quarantined is not connection:
        raise SourceReadConnectionFatal("Source cleanup cannot quarantine an unowned connection.")
    g._source_read_fatal_connection = connection
    raise SourceReadConnectionFatal("The Character source connection requires disposal.")


def rollback_source_read_connection(connection, *, primary=None) -> None:
    """End known application-owned work once, or quarantine without fallback.

    Callers establish the transaction boundary before entering this cleanup.
    A fatal latch is checked before touching the handle, including when an
    outer publication handler receives an already-fatal inner failure.
    """
    if g.get("_source_read_fatal_connection") is not None:
        raise SourceReadConnectionFatal("Source cleanup already failed; no rollback retry.") from primary
    if g.get("db_connection") is not connection:
        raise SourceReadConnectionFatal("Source cleanup cannot end an unowned connection.") from primary
    try:
        connection.rollback()
        if connection.in_transaction:
            raise SourceReadConnectionFatal("Source rollback left an open transaction.")
    except BaseException as cleanup:
        failures = ([primary] if primary is not None else []) + [cleanup]
        try:
            quarantine_source_read_connection(connection)
        except SourceReadConnectionFatal as fatal:
            raise fatal from BaseExceptionGroup("Source primary and rollback failures", failures)
        except BaseException as quarantine_error:
            failures.append(quarantine_error)
        # A failed quarantine notification must not turn cleanup into success.
        raise SourceReadConnectionFatal("Source connection requires disposal.") from BaseExceptionGroup(
            "Source cleanup and quarantine failures", failures)


def get_db() -> sqlite3.Connection | _InstrumentedConnection:
    if g.get("_source_read_fatal_connection") is not None:
        raise SourceReadConnectionFatal("The Character source connection requires disposal.")
    if "db_connection" not in g:
        db_path = Path(current_app.config["DB_PATH"])
        db_path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(db_path, timeout=30.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 30000")
        connection.execute("PRAGMA journal_mode = WAL")
        connection.execute("PRAGMA synchronous = NORMAL")
        connection.execute("PRAGMA foreign_keys = ON")
        g.db_connection = _InstrumentedConnection(connection)

    return g.db_connection


def close_db(_: object | None = None) -> None:
    connection = g.pop("db_connection", None)
    fatal = g.get("_source_read_fatal_connection")
    # Quarantine is not permission to reconnect if another caller popped the
    # ordinary binding. The original application owner still disposes its handle.
    handles = []
    for handle in (connection, fatal):
        if handle is not None and all(handle is not prior for prior in handles):
            handles.append(handle)
    attempted = g.get("_source_read_disposal_attempted", set())
    errors = []
    for owned in handles:
        if id(owned) in attempted:
            errors.append(SourceReadConnectionFatal("Source connection disposal already failed; no retry."))
            continue
        attempted.add(id(owned))
        g._source_read_disposal_attempted = attempted
        try:
            owned.close()
        except BaseException as exc:
            g._source_read_fatal_connection = owned
            errors.append(exc)
    if errors:
        if len(errors) == 1:
            raise errors[0]
        raise BaseExceptionGroup("Application source connection cleanup failed.", errors)
    g.pop("_source_read_fatal_connection", None)
    g.pop("_source_read_disposal_attempted", None)


def init_database(
    path: Path | None = None,
    *,
    registry: Sequence[Migration] = MIGRATIONS,
    hooks: MigrationHooks | None = None,
    snapshotter: Callable[..., SQLiteSnapshotEvidence] = snapshot_sqlite_database,
) -> MigrationResult:
    """Initialize or migrate a database and return non-secret execution evidence."""

    validate_migration_registry(registry, schema_sql=SCHEMA)
    owns_connection = path is not None
    if path is None:
        database_path = Path(current_app.config["DB_PATH"])
        connection = get_db()
    else:
        database_path = Path(path)
        database_path.parent.mkdir(parents=True, exist_ok=True)
        raw_connection = sqlite3.connect(database_path, timeout=30.0)
        raw_connection.row_factory = sqlite3.Row
        raw_connection.execute("PRAGMA busy_timeout = 30000")
        raw_connection.execute("PRAGMA foreign_keys = ON")
        connection = raw_connection

    try:
        return run_migrations(
            connection,
            database_path=database_path,
            schema_sql=SCHEMA,
            registry=registry,
            hooks=hooks,
            snapshotter=snapshotter,
        )
    finally:
        if owns_connection:
            connection.close()

# Numbered schema evolution is owned by player_wiki.migrations.
