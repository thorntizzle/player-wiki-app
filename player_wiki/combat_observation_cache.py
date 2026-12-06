"""Reuse Combat calculations and Wiki image metadata over proved SQLite snapshots."""
from __future__ import annotations

from concurrent.futures import Future, TimeoutError
from contextlib import closing
from copy import deepcopy
from functools import lru_cache
from pathlib import Path
import sqlite3
from threading import Lock

from flask import current_app
from ._native_read_policy import _capture_function_recipe, _function_recipe_matches


class CombatObservationCache:
    def __init__(self, path):
        self.path = Path(path).resolve()
        self._lock = Lock()
        self._observer = None
        self._file_identity = None
        self._version = None
        self._values = {}
        self._flights = {}
        self._play_poll_receipts = {}
        self._api_poll_receipts = {}
        self._wiki_image_media_types = {}

    def _identity(self):
        status = self.path.stat()
        return status.st_dev, status.st_ino

    def observe(self):
        """Compare data_version only on this same read-only observer handle."""
        with self._lock:
            try:
                identity = self._identity()
                if self._observer is None:
                    observer = sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True,
                                               check_same_thread=False, timeout=0.2)
                    if self._identity() != identity:
                        observer.close()
                        return None
                    self._observer = observer
                    self._file_identity = identity
                if identity != self._file_identity:
                    self._clear()
                    return None
                observed = self._observer.execute("PRAGMA main.data_version").fetchone()[0]
                if self._version is None or self._version[1] != observed:
                    self._version = (self._observer, observed)
                    self._api_poll_receipts.clear()
                    self._wiki_image_media_types.clear()
                return self._version
            except (OSError, sqlite3.Error):
                self._clear()
                return None

    def _clear(self):
        self._values.clear()
        self._play_poll_receipts.clear()
        self._api_poll_receipts.clear()
        self._wiki_image_media_types.clear()
        self._version = None
        observer, self._observer = self._observer, None
        if observer is not None:
            observer.close()

    def close(self):
        with self._lock:
            self._clear()

    def play_poll_receipt(self, version, viewer):
        with self._lock:
            if version is self._version:
                # The caller must compare the saved version or prove the
                # scoped board inputs on its current snapshot.
                return self._play_poll_receipts.get(viewer)
        return None

    def remember_play_poll(self, version, viewer, receipt):
        with self._lock:
            if version is not self._version:
                return
            if viewer not in self._play_poll_receipts and len(self._play_poll_receipts) >= 24:
                self._play_poll_receipts.pop(next(iter(self._play_poll_receipts)))
            self._play_poll_receipts[viewer] = (version, receipt)

    def api_poll_receipt(self, version, viewer):
        with self._lock:
            if version is self._version:
                return self._api_poll_receipts.get(viewer)
        return None

    def remember_api_poll(self, version, viewer, receipt):
        with self._lock:
            if version is not self._version:
                return
            if viewer not in self._api_poll_receipts and len(self._api_poll_receipts) >= 24:
                self._api_poll_receipts.pop(next(iter(self._api_poll_receipts)))
            self._api_poll_receipts[viewer] = receipt

    def wiki_image_media_type(self, version, source):
        with self._lock:
            if version is self._version:
                return self._wiki_image_media_types.get(source)
        return None

    def remember_wiki_image_media_types(self, version, observed):
        with self._lock:
            if version is not self._version:
                return
            for source, media_type in observed.items():
                if source not in self._wiki_image_media_types and len(self._wiki_image_media_types) >= 64:
                    self._wiki_image_media_types.pop(next(iter(self._wiki_image_media_types)))
                self._wiki_image_media_types[source] = media_type

    def find(self, version, key, input_version):
        """Read an existing result for a proved source basis without publishing."""
        with self._lock:
            if version[0] is not self._observer:
                return None
            saved = self._values.get(((version[0], input_version), key))
        return deepcopy(saved) if saved is not None else None

    def project(self, version, key, build, *, input_version=None):
        basis = version if input_version is None else (version[0], input_version)
        cache_key = (basis, key)
        with self._lock:
            if version[0] is not self._observer:
                return None  # The original database observer was replaced.
            saved = self._values.get(cache_key)
            flight = self._flights.get(cache_key) if saved is None else None
            owns = saved is None and flight is None
            if owns:
                flight = self._flights[cache_key] = Future()
        if saved is not None:
            return deepcopy(saved)
        if not owns:
            try:
                result = flight.result(timeout=8.0)
            except TimeoutError:
                return None
            return deepcopy(result) if result is not None else None

        detached = None
        try:
            result = build()
            if result is not None:
                try:
                    detached = deepcopy(result)
                except (TypeError, ValueError, RecursionError):
                    pass  # The ordinary projection remains usable without reuse.
            return result
        finally:
            with self._lock:
                if detached is not None and version[0] is self._observer:
                    if len(self._values) >= 24:
                        self._values.pop(next(iter(self._values)))
                    self._values[cache_key] = detached
                self._flights.pop(cache_key)
                flight.set_result(detached)


_PLAY_POLL_CACHE_RECIPES = tuple(
    (name, _capture_function_recipe(vars(CombatObservationCache)[name]))
    for name in ("observe", "_identity", "_clear", "project", "find", "play_poll_receipt", "remember_play_poll")
)


def native_play_poll_cache(cache):
    """Require the stock observer, numeric producers, and receipt storage."""
    cache_class = vars(CombatObservationCache)
    return (type(cache) is CombatObservationCache
            and not {"__getattribute__", "__getattr__", "path"} & cache_class.keys()
            and all(name not in vars(cache)
                    and _function_recipe_matches(recipe, cache_class.get(name))
                    for name, recipe in _PLAY_POLL_CACHE_RECIPES))


_API_POLL_CACHE_RECIPES = tuple(
    (name, _capture_function_recipe(vars(CombatObservationCache)[name]))
    for name in ("api_poll_receipt", "remember_api_poll")
)


def native_api_poll_cache(cache):
    return (native_play_poll_cache(cache)
            and all(name not in vars(cache)
                    and _function_recipe_matches(recipe, vars(CombatObservationCache).get(name))
                    for name, recipe in _API_POLL_CACHE_RECIPES))


_SNAPSHOT_OBSERVER_RECIPES = tuple(
    (name, _capture_function_recipe(vars(CombatObservationCache)[name]))
    for name in ("observe", "_identity", "_clear")
)
_WIKI_IMAGE_CACHE_RECIPES = tuple(
    (name, _capture_function_recipe(vars(CombatObservationCache)[name]))
    for name in ("wiki_image_media_type", "remember_wiki_image_media_types")
)


def native_snapshot_observer(cache):
    cache_class = vars(CombatObservationCache)
    return (type(cache) is CombatObservationCache
            and not {"__getattribute__", "__getattr__", "path"} & cache_class.keys()
            and all(name not in vars(cache)
                    and _function_recipe_matches(recipe, cache_class.get(name))
                    for name, recipe in _SNAPSHOT_OBSERVER_RECIPES))


def native_wiki_image_cache(cache):
    """Avoid invoking a configured Combat observer during Wiki reads."""
    return (native_snapshot_observer(cache)
            and all(name not in vars(cache)
                    and _function_recipe_matches(recipe, vars(CombatObservationCache).get(name))
                    for name, recipe in _WIKI_IMAGE_CACHE_RECIPES))


_SYSTEM_EPOCH_DDL = """SELECT type,name,tbl_name,sql FROM main.sqlite_schema
    WHERE tbl_name='systems_revision'
    OR (type='trigger' AND name IN ({names}))
    ORDER BY type,name"""


def _system_epoch_ddl(connection):
    from .migrations import SYSTEMS_REVISION_TABLES

    names = tuple(
        f"{table}_revision_{operation}"
        for table in SYSTEMS_REVISION_TABLES
        for operation in ("insert", "update", "delete")
    )
    return tuple(tuple(row) for row in connection.execute(
        _SYSTEM_EPOCH_DDL.format(names=",".join("?" for _ in names)), names,
    ).fetchall())


@lru_cache(maxsize=1)
def _expected_system_epoch_ddl():
    from .migrations import SYSTEMS_REVISION_TABLES, _SYSTEMS_REVISION_SCHEMA_SQL

    with closing(sqlite3.connect(":memory:")) as reference:
        for table in SYSTEMS_REVISION_TABLES:
            reference.execute(f"CREATE TABLE {table} (id INTEGER)")
        reference.executescript(_SYSTEMS_REVISION_SCHEMA_SQL)
        return _system_epoch_ddl(reference)


def combat_character_input_version(connection, campaign_slug, character_slug):
    """Use existing full source epochs only with the exact invalidation schema."""
    from .prepared_character_live_schema import owned_schema_matches

    if not owned_schema_matches(connection) or _system_epoch_ddl(connection) != _expected_system_epoch_ddl():
        return None
    # The baseline epoch catches replacement of an audit row owned by another
    # Character. Activation metadata is read by numeric transition witnesses.
    row = connection.execute("""SELECT campaign.token, character.token, baseline.token,
            systems.token, global_epoch.token, (SELECT schema_version FROM pragma_schema_version),
            activation.activated, activation.activated_at,
            activation.coverage_version, activation.schema_version
        FROM main.prepared_character_epochs AS character
        JOIN main.prepared_character_baseline_epochs AS baseline USING(campaign_slug,character_slug)
        JOIN main.prepared_character_campaign_epochs AS campaign USING(campaign_slug)
        JOIN main.prepared_character_global_epoch AS global_epoch
            ON global_epoch.singleton=1 AND global_epoch.schema_version=1
        JOIN main.systems_revision AS systems ON systems.singleton=1
        JOIN main.committed_source_activation AS activation ON activation.singleton=1
        WHERE character.campaign_slug=? AND character.character_slug=?""",
        (campaign_slug, character_slug),
    ).fetchone()
    if row is None or any(type(token) is not str or len(token) != 64 for token in row[:5]):
        return None
    return tuple(row)

def before_snapshot_read(connection, *, wiki_images=False, api_poll=False, compatibility=False,
                         campaign_pages=False):
    """Observe before BEGIN; callers must confirm the version after pinning."""
    from .committed_publication import _snapshot_connection_supported
    from .db import _InstrumentedConnection

    if (type(connection) is not _InstrumentedConnection
            or not _snapshot_connection_supported(connection)
            or "runtime_state_lease" not in current_app.extensions):
        return None
    databases = connection.execute("PRAGMA database_list").fetchall()
    if any(row[1] not in {"main", "temp"} for row in databases):
        return None
    if connection.execute("SELECT 1 FROM sqlite_temp_schema LIMIT 1").fetchone() is not None:
        return None
    main = next((row[2] for row in databases if row[1] == "main"), "")
    if not main:
        return None
    try:
        path = Path(main).resolve()
        if path != Path(current_app.config["DB_PATH"]).resolve():
            return None
    except OSError:
        return None
    extensions = current_app.extensions
    cache = extensions.get("combat_observation_cache")
    if cache is None:
        cache = extensions.setdefault("combat_observation_cache", CombatObservationCache(path))
    if wiki_images and not native_wiki_image_cache(cache):
        return None
    if api_poll and not native_api_poll_cache(cache):
        return None
    if compatibility and not native_play_poll_cache(cache):
        return None
    if campaign_pages and not native_snapshot_observer(cache):
        return None
    if cache.path != path:
        return None
    version = cache.observe()
    return (cache, version) if version is not None else None


before_combat_read = before_snapshot_read
