"""Source transaction ownership and disposal for the active application connection."""
from __future__ import annotations

from contextlib import contextmanager
import sqlite3

from flask import g, has_app_context


def source_callbacks_are_opaque(connection):
    return vars(connection).get("_source_read_callbacks", False)


def require_usable_source_connection():
    if g.get("_source_read_fatal_connection") is not None:
        raise SourceReadConnectionFatal("The Character source connection requires disposal.")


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


def current_source_guard(connection=None):
    if not has_app_context():
        return None
    guard = g.get('_rules_writer_guard')
    if guard is not None and (connection is None or guard.connection is connection):
        return guard
    return None


class _RulesWriterGuard:
    """An existing owner retains transaction control during nested source work.

    SQLite parses transaction actions, including cached/alternate SQL spellings.
    Installing/removing its authorizer invalidates SQLite's statement cache.
    Existing custom callback/opaque connections are declined before installation.
    """
    def __init__(self, connection, *, read_only=False):
        self.connection = connection
        self.failed = False
        self.permitted = None
        self.read_only = read_only

    def reject(self, message):
        self.failed = True
        from .character_store import CharacterStateConflictError
        raise CharacterStateConflictError(message)

    def authorize(self, action, operation, detail, database, trigger):
        if action in (sqlite3.SQLITE_TRANSACTION, sqlite3.SQLITE_SAVEPOINT):
            if not self.read_only and action == sqlite3.SQLITE_TRANSACTION and operation == self.permitted:
                return sqlite3.SQLITE_OK
            self.failed = True
            return sqlite3.SQLITE_DENY
        if (self.read_only and action == sqlite3.SQLITE_PRAGMA
                and operation.casefold() == "query_only" and detail is not None):
            self.failed = True
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    def check_finalization(self, operation):
        if self.permitted != operation:
            self.reject('Only the original prepared writer owner may finalize')
        if operation == 'COMMIT' and self.failed:
            self.reject('Prepared writer encountered rejected nested work')

    def close(self):
        from .db import _set_source_transaction_authorizer
        _set_source_transaction_authorizer(self.connection, None)


def install_rules_writer_guard(connection, *, read_only=False):
    if current_source_guard() is not None:
        raise RuntimeError('A prepared writer guard is already active')
    from .db import _set_source_transaction_authorizer

    guard = _RulesWriterGuard(connection, read_only=read_only)
    if not _set_source_transaction_authorizer(connection, guard.authorize):
        return False
    g._rules_writer_guard = guard
    return True


def remove_rules_writer_guard(connection):
    guard = current_source_guard(connection)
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
    guard = current_source_guard(connection)
    if guard is None:
        yield
        return
    operation = 'ROLLBACK' if rollback else 'COMMIT'
    if guard.read_only:
        guard.reject("A read-only source scope cannot finalize its transaction")
    if guard.permitted is not None:
        guard.reject('Prepared writer finalization cannot nest')
    if not rollback and guard.failed:
        guard.reject('Prepared writer encountered rejected nested work')
    guard.permitted = operation
    try:
        yield
    finally:
        guard.permitted = None


def dispose_source_connections() -> None:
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
