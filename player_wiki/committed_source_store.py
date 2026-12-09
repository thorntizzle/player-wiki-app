"""Committed-source validation and bounded closed-mode legacy admission.

Admission accepts caller-supplied bytes and an existing SQLite connection; it
never scans campaign files or activates authority. Activated publication owns
its separate transaction path in committed_publication. The shared publisher
appends generation, pointer, admission, journal, and outbox rows under that
existing reservation.
"""
from __future__ import annotations

import hashlib
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
import math
import marshal
import re
import sqlite3
import sys
from collections import OrderedDict
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, date, datetime, timezone
from pathlib import PurePosixPath
from threading import Lock
from typing import Any, Callable
from types import BuiltinFunctionType, ModuleType

import yaml

from . import pure_observations as _pure_history_yaml
from .campaign_page_refresh import build_page_payload, normalize_page_ref
from .character_models import character_import_identity_matches, load_character_import_sidecar
from .models import is_deprecated_wiki_identity
from .repository import parse_frontmatter
from .system_policy import DND_5E_SYSTEM_CODE, KNOWN_SYSTEM_CODES, normalize_system_code


_MAX_SOURCE_BYTES = 2 * 1024 * 1024
_CAMPAIGN_SLUG = re.compile(r"[a-z0-9-]{1,128}\Z")
_CHARACTER_SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,254}\Z")
_BLOCK_CODES = frozenset({
    "missing_primary", "missing_import", "malformed_primary", "malformed_import",
    "ownership_mismatch", "system_mismatch", "config_not_admitted",
    "page_row_missing", "page_not_published", "page_row_mismatch",
    "page_not_eligible", "page_deprecated", "page_reveal_pending",
    "pending_journal", "mirror_conflict", "existing_generation",
    "legacy_enum_invalid", "oversize_primary", "oversize_import",
    "schema_unavailable", "missing_portrait", "unexpected_portrait",
    "invalid_portrait", "portrait_ref_mismatch",
})


@dataclass(frozen=True, slots=True)
class AdmissionResult:
    status: str
    reason_code: str
    revision: int | None


@dataclass(frozen=True, slots=True)
class _ValidatedConfig:
    system_code: str
    current_session: int
    character_dir: str


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _receipt_digest(kind: str, primary: bytes, secondary: bytes | None) -> str:
    digest = hashlib.sha256()
    for value in (kind.encode("ascii"), primary, secondary or b""):
        digest.update(len(value).to_bytes(8, "big"))
        digest.update(value)
    return digest.hexdigest()


def _portrait_receipt_digest(
    primary: bytes, secondary: bytes, asset_ref: str, image: bytes,
) -> str:
    """Keep historical portrait-free receipt identities byte-for-byte stable."""
    digest = hashlib.sha256()
    for value in (
        b"character-portrait-admission-v1", primary, secondary,
        asset_ref.encode("utf-8"), image,
    ):
        digest.update(len(value).to_bytes(8, "big"))
        digest.update(value)
    return digest.hexdigest()


def _definition_portrait_ref(
    primary: bytes, character_slug: str,
) -> tuple[str | None, str | None]:
    """Return a validated exact claim, or a bounded reason, without file access."""
    from .character_assets import validate_character_portrait_asset_ref

    payload = _decode_mapping(primary)
    if payload is None:
        return "malformed_primary", None
    if payload.get("character_slug") != character_slug:
        return "ownership_mismatch", None
    profile = payload.get("profile")
    raw = profile.get("portrait_asset_ref") if isinstance(profile, dict) else None
    if raw is None or raw == "":
        return None, None
    if not isinstance(raw, str) or raw != raw.strip():
        return "invalid_portrait", None
    try:
        validate_character_portrait_asset_ref(character_slug, raw)
    except ValueError:
        return "invalid_portrait", None
    return None, raw


def _stage_portrait(
    object_kind: str, object_ref: str, primary: bytes | None,
    asset_ref: str | None, image: bytes | None,
) -> tuple[str | None, str | None, str | None, str | None]:
    """Do image decode before reserving the SQLite writer."""
    if object_kind != "character":
        return ("unexpected_portrait" if asset_ref is not None or image is not None else None,
                None, None, None)
    if type(primary) is not bytes or not primary or len(primary) > _MAX_SOURCE_BYTES:
        return None, None, None, None  # _classify owns the primary error.
    reason, claimed = _definition_portrait_ref(primary, object_ref)
    if reason is not None:
        return reason, None, None, None
    if claimed is None:
        return ("unexpected_portrait" if asset_ref is not None or image is not None else None,
                None, None, None)
    if asset_ref is None or image is None:
        return "missing_portrait", claimed, None, None
    if type(asset_ref) is not str or asset_ref != claimed:
        return "portrait_ref_mismatch", claimed, None, None
    if type(image) is not bytes or not image or len(image) > 8 * 1024 * 1024:
        return "invalid_portrait", claimed, None, None
    from .campaign_content_service import validated_campaign_asset_media_type

    media_type = validated_campaign_asset_media_type(PurePosixPath(asset_ref), data_blob=image)
    if media_type is None:
        return "invalid_portrait", claimed, None, None
    return None, claimed, _digest(image), media_type


def _portrait_storage_state(connection: sqlite3.Connection) -> str:
    """Distinguish an actual v15 database from missing newer portrait storage."""
    applied = connection.execute(
        "SELECT 1 FROM schema_migrations WHERE version = 17"
    ).fetchone() is not None
    table = connection.execute(
        """SELECT 1 FROM sqlite_master WHERE type = 'table'
           AND name = 'committed_character_portraits'"""
    ).fetchone() is not None
    if not applied and not table:
        return "legacy"
    return "ready" if applied and table else "unavailable"


def _portrait_row_proved(
    connection: sqlite3.Connection, campaign_slug: str, character_slug: str,
    revision: int, claimed_ref: str | None, image: bytes | None = None,
    image_digest: str | None = None, media_type: str | None = None,
) -> bool:
    storage = _portrait_storage_state(connection)
    if storage != "ready":
        return storage == "legacy" and claimed_ref is None
    rows = connection.execute(
        """SELECT asset_ref, sha256, image_bytes FROM committed_character_portraits
           WHERE campaign_slug = ? AND character_slug = ? AND revision = ?""",
        (campaign_slug, character_slug, revision),
    ).fetchall()
    if claimed_ref is None:
        return not rows
    if len(rows) != 1:
        return False
    stored_ref, stored_digest, stored_image = rows[0]
    if (stored_ref != claimed_ref or type(stored_image) is not bytes
            or not stored_image or len(stored_image) > 8 * 1024 * 1024
            or stored_digest != _digest(stored_image)):
        return False
    if image is not None and (stored_image != image or stored_digest != image_digest):
        return False
    if image is not None:
        return media_type is not None  # Exact stored bytes match prevalidated input.
    from .campaign_content_service import validated_campaign_asset_media_type

    stored_media = validated_campaign_asset_media_type(
        PurePosixPath(claimed_ref), data_blob=stored_image,
    )
    return stored_media is not None


_YAML_CACHE_MAX_INPUT = 256 * 1024
_YAML_CACHE_MAX_BYTES = 16 * 1024 * 1024
_YAML_CACHE_MAX_ENTRIES = 64
_YAML_CACHE_MAX_NODES = 32768
_YAML_CACHE_MAX_DEPTH = 64


def _yaml_mapping_cache_charge(raw: bytes, mapping: dict) -> int | None:
    """Charge only plain data; unsupported shapes retain uncached parsing."""
    pending = [(mapping, 0)]
    seen = set()
    charge = 2 * sys.getsizeof(raw) + 512
    scalars = (type(None), bool, int, float, str, bytes, date, datetime)
    while pending:
        value, depth = pending.pop()
        if depth > _YAML_CACHE_MAX_DEPTH:
            return None
        identity = id(value)
        if identity in seen:
            continue
        seen.add(identity)
        if len(seen) > _YAML_CACHE_MAX_NODES:
            return None
        kind = type(value)
        if kind not in scalars and kind not in (dict, list):
            return None
        if kind is float and not math.isfinite(value):
            return None
        if (kind is datetime and value.tzinfo is not None
                and type(value.tzinfo) is not timezone):
            return None
        # Include allocator overhead and immutable scalar backing storage.
        charge += sys.getsizeof(value) + 128
        if charge > _YAML_CACHE_MAX_BYTES:
            return None
        if kind is dict:
            for key, item in value.items():
                pending.append((key, depth + 1))
                pending.append((item, depth + 1))
        elif kind is list:
            pending.extend((item, depth + 1) for item in value)
    return charge


def _parse_yaml_bytes_uncached(value: bytes) -> Any:
    from .pure_observations import load_yaml_text
    parse = yaml.safe_load
    return load_yaml_text(value.decode("utf-8"), parse=parse)


# These process-local bytes are produced only from the immutable data graph
# below. They are never loaded from SQLite, YAML, a request, or a file.
_YAML_COMPACT = object()
_YAML_CACHE_ABSENT = object()
_YAML_MARSHAL = marshal
_YAML_DUMPS, _YAML_LOADS = marshal.dumps, marshal.loads
_YAML_NATIVE_CODEC = (
    type(marshal) is ModuleType and type(vars(marshal).get("version")) is int
    and vars(marshal)["version"] == 4
    and all(type(function) is BuiltinFunctionType
            and function.__module__ == "marshal" and function.__name__ == name
            and function.__self__ is marshal
            for name, function in (("dumps", _YAML_DUMPS), ("loads", _YAML_LOADS)))
)


def _yaml_codec_current() -> bool:
    return (_YAML_NATIVE_CODEC and marshal is _YAML_MARSHAL
            and type(marshal) is ModuleType
            and type(vars(marshal).get("version")) is int and vars(marshal)["version"] == 4
            and vars(marshal).get("dumps") is _YAML_DUMPS
            and vars(marshal).get("loads") is _YAML_LOADS)


def _yaml_atom(value: Any) -> bool:
    return (type(value) in (type(None), bool, int, str, bytes)
            or type(value) is float and math.isfinite(value))


def _compact_yaml_mapping(mapping: dict) -> bytes | None:
    """Snapshot exact plain data before marshal can invoke an audit callback.

    Indexed nodes preserve aliases/cycles without retaining any mutable input.
    Timestamp and configured values use the existing deepcopy representation.
    The existing graph/depth/byte admission runs before this stricter packing.
    """
    indices = {id(mapping): 0}
    pending = [mapping]
    nodes = []
    visits = 0

    def pack(value):
        nonlocal visits
        visits += 1
        if visits > _YAML_CACHE_MAX_NODES:
            raise ValueError("Compact graph limit")
        if type(value) in (dict, list):
            identity = id(value)
            if identity not in indices:
                indices[identity] = len(pending)
                pending.append(value)
            return ("ref", indices[identity])
        if not _yaml_atom(value):
            raise ValueError("Unsupported compact atom")
        return value

    try:
        cursor = 0
        while cursor < len(pending):
            value = pending[cursor]
            if type(value) is dict:
                pairs = []
                for key, item in value.items():
                    if not _yaml_atom(key):
                        return None
                    visits += 1
                    pairs.append((key, pack(item)))
                nodes.append(("dict", tuple(pairs)))
            else:
                nodes.append(("list", tuple(pack(item) for item in value)))
            cursor += 1
    except ValueError:
        return None
    # Audit hooks see only immutable tuples and admitted scalar data.
    return _YAML_DUMPS(("cpw-yaml-map-v1", tuple(nodes)), 4)


def _restore_compact_yaml(encoded: bytes) -> dict:
    """Decode only our private immutable snapshot; allocate fresh containers."""
    snapshot = _YAML_LOADS(encoded)
    if (type(snapshot) is not tuple or len(snapshot) != 2
            or snapshot[0] != "cpw-yaml-map-v1" or type(snapshot[1]) is not tuple
            or not 0 < len(snapshot[1]) <= _YAML_CACHE_MAX_NODES):
        raise ValueError("Invalid compact snapshot")
    nodes = snapshot[1]
    values = []
    for node in nodes:
        if (type(node) is not tuple or len(node) != 2
                or node[0] not in ("dict", "list") or type(node[1]) is not tuple):
            raise ValueError("Invalid compact node")
        values.append({} if node[0] == "dict" else [])
    if nodes[0][0] != "dict":
        raise ValueError("Invalid compact root")
    visits = 0

    def unpack(value):
        nonlocal visits
        visits += 1
        if visits > _YAML_CACHE_MAX_NODES:
            raise ValueError("Compact graph limit")
        if _yaml_atom(value):
            return value
        if (type(value) is tuple and len(value) == 2 and value[0] == "ref"
                and type(value[1]) is int and 0 <= value[1] < len(values)):
            return values[value[1]]
        raise ValueError("Invalid compact value")

    for node, result in zip(nodes, values):
        if node[0] == "dict":
            for pair in node[1]:
                if type(pair) is not tuple or len(pair) != 2 or not _yaml_atom(pair[0]):
                    raise ValueError("Invalid compact key")
                visits += 1
                result[pair[0]] = unpack(pair[1])
        else:
            result.extend(unpack(value) for value in node[1])
    return values[0]


def _load_committed_yaml(value: bytes, *, character_import: bool = False) -> Any:
    """Reuse pure parsing only; callers must still prove every source row."""
    from flask import has_request_context, request
    from . import pure_observations
    stock_yaml_parser_unchanged = pure_observations.stock_yaml_parser_unchanged

    parse = load_character_import_sidecar if character_import else _parse_yaml_bytes_uncached
    if (type(value) is not bytes or len(value) > _YAML_CACHE_MAX_INPUT
            or not has_request_context()):
        return parse(value)
    cache_key = ("character-import", value) if character_import else value
    policy = (yaml.safe_load, yaml.SafeLoader, _parse_yaml_bytes_uncached,
              marshal, marshal.dumps, marshal.loads,
              _compact_yaml_mapping, _compact_yaml_mapping.__code__,
              _restore_compact_yaml, _restore_compact_yaml.__code__,
              stock_yaml_parser_unchanged, stock_yaml_parser_unchanged.__code__,
              _yaml_atom, _yaml_atom.__code__, _yaml_codec_current, _yaml_codec_current.__code__,
              load_character_import_sidecar, load_character_import_sidecar.__code__)
    cache = getattr(request, "_cpw_committed_yaml_parse_cache", None)
    previous = getattr(request, "_cpw_committed_yaml_parse_policy", None)
    if (type(cache) is not dict or type(previous) is not tuple
            or len(previous) != len(policy)
            or any(old is not new for old, new in zip(previous, policy))):
        cache = request._cpw_committed_yaml_parse_cache = {}
        request._cpw_committed_yaml_parse_bytes = 0
        request._cpw_committed_yaml_parse_policy = policy
    captured_policy = request._cpw_committed_yaml_parse_policy
    expected_entry = cache.get(cache_key, _YAML_CACHE_ABSENT)

    def current(entry=None):
        return (getattr(request, "_cpw_committed_yaml_parse_cache", None) is cache
                and getattr(request, "_cpw_committed_yaml_parse_policy", None) is captured_policy
                and yaml.safe_load is policy[0] and yaml.SafeLoader is policy[1]
                and _parse_yaml_bytes_uncached is policy[2]
                and marshal is policy[3] and marshal.dumps is policy[4] and marshal.loads is policy[5]
                and _compact_yaml_mapping is policy[6] and _compact_yaml_mapping.__code__ is policy[7]
                and _restore_compact_yaml is policy[8] and _restore_compact_yaml.__code__ is policy[9]
                and pure_observations.stock_yaml_parser_unchanged is policy[10]
                and stock_yaml_parser_unchanged.__code__ is policy[11]
                and _yaml_atom is policy[12] and _yaml_atom.__code__ is policy[13]
                and _yaml_codec_current is policy[14] and _yaml_codec_current.__code__ is policy[15]
                and load_character_import_sidecar is policy[16]
                and load_character_import_sidecar.__code__ is policy[17]
                and cache.get(cache_key, _YAML_CACHE_ABSENT) is (expected_entry if entry is None else entry))

    def compact_ready():
        return (current()
                and not getattr(request, "_cpw_committed_yaml_compact_disabled", False)
                and _yaml_codec_current() and stock_yaml_parser_unchanged(policy[0])
                and current() and _yaml_codec_current())

    def remove(entry, charge):
        if current(entry):
            del cache[cache_key]
            request._cpw_committed_yaml_parse_bytes -= charge

    if cache_key in cache:
        entry = cache[cache_key]
        parsed, charge = entry
        if type(parsed) is tuple and len(parsed) == 2 and parsed[0] is _YAML_COMPACT:
            valid = False
            try:
                if type(parsed[1]) is bytes and compact_ready():
                    detached = _restore_compact_yaml(parsed[1])
                    valid = compact_ready() and current(entry)
            except MemoryError:
                raise
            except Exception:
                request._cpw_committed_yaml_compact_disabled = True
            if not valid:
                remove(entry, charge)
                # Outside the optional-codec exception boundary: one ordinary
                # parser entry, and its exceptions retain their normal meaning.
                return parse(value)
        else:
            try:
                detached = deepcopy(parsed)
            except RecursionError:
                remove(entry, charge)
                return parse(value)
        # Codec/deepcopy callbacks cannot resurrect a cache, policy or entry.
        if current(entry):
            del cache[cache_key]
            cache[cache_key] = entry
        return detached
    try:
        allow_compact = compact_ready()
    except MemoryError:
        raise
    except Exception:
        request._cpw_committed_yaml_compact_disabled = True
        allow_compact = False
    parsed = parse(value)
    if type(parsed) is not dict:
        return parsed
    charge = _yaml_mapping_cache_charge(value, parsed)
    if charge is None:
        return parsed
    legacy_charge = charge
    stored = parsed
    try:
        ready = allow_compact and compact_ready()
        encoded = _compact_yaml_mapping(parsed) if ready else None
        if encoded is not None and compact_ready() and current():
            compact_charge = 2 * sys.getsizeof(value) + 2 * sys.getsizeof(encoded) + 512
            if compact_charge <= _YAML_CACHE_MAX_BYTES:
                stored = (_YAML_COMPACT, encoded)
                charge = compact_charge
    except MemoryError:
        raise
    except Exception:
        request._cpw_committed_yaml_compact_disabled = True
    # The first output is detached too, and cannot mutate the cached snapshot.
    try:
        detached = deepcopy(parsed)
    except RecursionError:
        return parsed
    if not current():
        return detached
    if stored is not parsed:
        try:
            ready = compact_ready()
        except MemoryError:
            raise
        except Exception:
            request._cpw_committed_yaml_compact_disabled = True
            ready = False
        if not ready:
            stored, charge = parsed, legacy_charge
        if not current():
            return detached
    while cache and (len(cache) >= _YAML_CACHE_MAX_ENTRIES
                     or request._cpw_committed_yaml_parse_bytes + charge > _YAML_CACHE_MAX_BYTES):
        _old_value, old_charge = cache.pop(next(iter(cache)))
        request._cpw_committed_yaml_parse_bytes -= old_charge
    cache[cache_key] = (stored, charge)
    request._cpw_committed_yaml_parse_bytes += charge
    return detached


def _decode_mapping(value: bytes) -> dict[str, Any] | None:
    try:
        parsed = _load_committed_yaml(value)
    except (UnicodeError, yaml.YAMLError, ValueError, OverflowError, RecursionError):
        return None
    return parsed if isinstance(parsed, dict) else None


_HISTORY_YAML_BINDINGS = tuple((function, function.__code__) for function in (
    _decode_mapping, _load_committed_yaml, _parse_yaml_bytes_uncached,
    _pure_history_yaml.load_yaml_text, _pure_history_yaml.cached_stock_yaml_mappings,
    _pure_history_yaml.stock_yaml_parser_unchanged,
))


def _ordinary_history_yaml():
    current = (
        _decode_mapping, _load_committed_yaml, _parse_yaml_bytes_uncached,
        _pure_history_yaml.load_yaml_text, _pure_history_yaml.cached_stock_yaml_mappings,
        _pure_history_yaml.stock_yaml_parser_unchanged,
    )
    return all(observed is saved and observed.__code__ is code
               for observed, (saved, code) in zip(current, _HISTORY_YAML_BINDINGS, strict=True))


def cached_history_yaml_mappings(values: tuple[bytes, ...]) -> dict[bytes, dict]:
    if not _ordinary_history_yaml():
        return {}
    return _pure_history_yaml.cached_stock_yaml_mappings(values, parse=yaml.safe_load)


_HISTORY_MAPPING_COPY = deepcopy
_HISTORY_MAPPING_CHARGE = _yaml_mapping_cache_charge
_ROSTER_HISTORY_MAPPINGS = OrderedDict()
_ROSTER_HISTORY_LOCK = Lock()
_ROSTER_HISTORY_MAX_BYTES = 16 * 1024 * 1024
_roster_history_bytes = 0


def selected_history_mapping_reader(connection, *, preparation_phase=None, notes_phase=None):
    """Share only detached parsing within one selected Character observation."""
    from flask import has_request_context, request
    from .committed_character_publication import _can_reuse_verified_pair
    from .committed_publication import (
        character_browser_campaign_request, character_equipment_read_request, compact_combat_source_snapshot,
        session_passive_score_read_request, _snapshot_connection_supported,
    )

    combat_snapshot = None
    if preparation_phase is None:
        if not has_request_context():
            return None
        campaign = (request.view_args or {}).get("campaign_slug")
        selected_character = (_ordinary_notes_history_phase(notes_phase) if notes_phase is not None else
            request.method in {"GET", "HEAD"} and (
            request.endpoint in {"api.character_list", "api.character_detail", "api.content_character_detail"}
            or (request.endpoint == "campaign_play_view" and character_browser_campaign_request(campaign))
            or character_equipment_read_request(campaign)
            or session_passive_score_read_request(campaign)
        ))
        combat_snapshot = None if selected_character else compact_combat_source_snapshot(connection)
        if (not selected_character and combat_snapshot is None) or not _can_reuse_verified_pair(connection):
            return None
    elif (has_request_context() or preparation_phase.connection is not connection
            or not _snapshot_connection_supported(connection)
            or not _pure_history_yaml.stock_yaml_parser_unchanged(yaml.safe_load)):
        return None
    if (not connection.in_transaction or not _ordinary_history_yaml() or deepcopy is not _HISTORY_MAPPING_COPY
            or _yaml_mapping_cache_charge is not _HISTORY_MAPPING_CHARGE):
        return None

    mappings = {}
    charge = 0

    def decode(raw):
        nonlocal charge
        if type(raw) is not bytes or len(raw) > _YAML_CACHE_MAX_INPUT:
            return _decode_mapping(raw)
        scoped = None
        if preparation_phase is None:
            admitted = _can_reuse_verified_pair(connection)
            if notes_phase is not None:
                scoped = _current_selected_history_scope(connection)
                admitted = (admitted and scoped is not None and scoped[0] is notes_phase
                            and _ordinary_notes_history_phase(notes_phase))
        else:
            scoped = _current_selected_history_scope(connection)
            admitted = (not has_request_context() and scoped is not None and scoped[0] is preparation_phase
                        and _snapshot_connection_supported(connection)
                        and _pure_history_yaml.stock_yaml_parser_unchanged(yaml.safe_load))
        if (not admitted or not connection.in_transaction
                or not _ordinary_history_yaml() or deepcopy is not _HISTORY_MAPPING_COPY
                or _yaml_mapping_cache_charge is not _HISTORY_MAPPING_CHARGE
                or (combat_snapshot is not None and compact_combat_source_snapshot(connection) is not combat_snapshot)):
            return _decode_mapping(raw)
        if preparation_phase is None:
            scoped = _current_selected_history_scope(connection)
        if (scoped is not None and scoped[2]
                and _read_roster_history_mapping is _ROSTER_HISTORY_READER
                and _read_roster_history_mapping.__code__ is _ROSTER_HISTORY_READER_CODE
                and _pure_history_yaml.stock_yaml_parser_unchanged(yaml.safe_load)):
            return _read_roster_history_mapping(raw)
        if raw in mappings:
            return deepcopy(mappings[raw])
        mapping = _decode_mapping(raw)
        if mapping is not None and len(mappings) < _YAML_CACHE_MAX_ENTRIES:
            size = _yaml_mapping_cache_charge(raw, mapping)
            if size is not None and charge + size <= _YAML_CACHE_MAX_BYTES:
                mappings[raw] = deepcopy(mapping)
                charge += size
        return mapping

    return decode


def _read_roster_history_mapping(raw):
    """Reuse the existing compact YAML format for stock historical blobs."""
    from flask import has_request_context, request

    global _roster_history_bytes
    current_request = request._get_current_object() if has_request_context() else None
    if (not _ROSTER_HISTORY_MAX_BYTES or not _roster_history_codec_current()
            or getattr(current_request, "_cpw_committed_yaml_compact_disabled", False)):
        return _decode_mapping(raw)
    key = hashlib.sha256(raw).digest()
    with _ROSTER_HISTORY_LOCK:
        saved = _ROSTER_HISTORY_MAPPINGS.get(key)
        if saved is not None:
            _ROSTER_HISTORY_MAPPINGS.move_to_end(key)
    if saved is not None:
        try:
            mapping = _restore_compact_yaml(saved[0])
        except MemoryError:
            raise
        except Exception:
            if current_request is not None:
                current_request._cpw_committed_yaml_compact_disabled = True
            return _decode_mapping(raw)
        if _roster_history_codec_current():
            return mapping
        return _decode_mapping(raw)

    mapping = _decode_mapping(raw)
    if (mapping is None or not _roster_history_codec_current()
            or _yaml_mapping_cache_charge(raw, mapping) is None):
        return mapping
    try:
        compact = _compact_yaml_mapping(mapping)
    except MemoryError:
        raise
    except Exception:
        if current_request is not None:
            current_request._cpw_committed_yaml_compact_disabled = True
        return mapping
    if compact is None or not _roster_history_codec_current():
        return mapping
    size = sys.getsizeof(compact) + 512
    if size > _ROSTER_HISTORY_MAX_BYTES:
        return mapping
    with _ROSTER_HISTORY_LOCK:
        if key not in _ROSTER_HISTORY_MAPPINGS:
            while _ROSTER_HISTORY_MAPPINGS and (
                len(_ROSTER_HISTORY_MAPPINGS) >= _YAML_CACHE_MAX_ENTRIES
                or _roster_history_bytes + size > _ROSTER_HISTORY_MAX_BYTES
            ):
                _, (_, charge) = _ROSTER_HISTORY_MAPPINGS.popitem(last=False)
                _roster_history_bytes -= charge
            _ROSTER_HISTORY_MAPPINGS[key] = (compact, size)
            _roster_history_bytes += size
    return mapping


_SELECTED_HISTORY_MAPPING = ContextVar("selected_history_mapping", default=None)
from ._native_read_policy import _capture_function_recipe, _function_recipe_matches
_ROSTER_HISTORY_READER = _read_roster_history_mapping
_ROSTER_HISTORY_READER_CODE = _read_roster_history_mapping.__code__
_ROSTER_HISTORY_CODEC = tuple((function.__name__, _capture_function_recipe(function)) for function in (
    _yaml_atom, _yaml_codec_current, _compact_yaml_mapping, _restore_compact_yaml,
    _decode_mapping, _load_committed_yaml, _parse_yaml_bytes_uncached, _yaml_mapping_cache_charge,
))


def _roster_history_codec_current():
    return (_yaml_codec_current() and _pure_history_yaml.stock_yaml_parser_unchanged(yaml.safe_load)
            and all(_function_recipe_matches(recipe, globals().get(name))
                    for name, recipe in _ROSTER_HISTORY_CODEC))


@contextmanager
def roster_history_mappings(phase):
    """Admit pure decoding only inside the numeric roster's own source phase."""
    from flask import has_request_context, request
    from .committed_publication import character_api_campaign_request, character_browser_campaign_request
    from .systems_service import ordinary_selected_character_phase

    if phase is None or phase.purpose != "roster-card-read" or not has_request_context():
        yield
        return
    slug = phase.owner.campaign_slug
    if not (((request.endpoint == "api.character_list" and character_api_campaign_request(slug))
            or (request.endpoint == "campaign_play_view" and request.args.get("compare") == "1"
                and character_browser_campaign_request(slug)))
            and ordinary_selected_character_phase(phase.systems_view())):
        yield
        return
    with _selected_history_mappings(phase, share_roster_mappings=True):
        yield


@contextmanager
def session_score_history_mappings(phase):
    """Reuse detached parsing while one score's historical witnesses are read."""
    from flask import request
    from .committed_publication import session_passive_score_read_request
    from .systems_service import ordinary_selected_character_phase

    if not session_passive_score_read_request(phase.owner.campaign_slug):
        yield
        return
    # Adjacent Session Tools requests can prove the same generations. Keep
    # their witness validation live and reuse only the detached decoded bytes.
    share_history = (request.endpoint == "campaign_session_dm_view"
                     and ordinary_selected_character_phase(phase.systems_view()))
    with _selected_history_mappings(phase, share_roster_mappings=share_history):
        yield


@contextmanager
def preparation_history_mappings(phase):
    """Detach stock YAML in the worker's compile and API-roster snapshots."""
    from flask import has_request_context
    from .character_reconstruction_authority import ordinary_reconstruction_verifier
    from .systems_service import ordinary_selected_character_phase

    if (phase is None or has_request_context()
            or phase.purpose not in {"selected-character-read", "roster-card-read"}
            or not ordinary_selected_character_phase(phase.systems_view())):
        yield
        return
    # The adjacent roster phase must prove its own current rows and witnesses.
    # Only the detached parse of the exact historical bytes can cross phases.
    with _selected_history_mappings(phase, preparation=True,
                                    share_roster_mappings=ordinary_reconstruction_verifier()):
        yield


def _ordinary_notes_history_phase(phase):
    from flask import has_request_context, request
    from .character_store import source_writer_reserved
    from .systems_service import ordinary_selected_character_phase

    if phase is None or not has_request_context() or phase.owner._phase is not phase:
        return False
    owner = phase.owner
    target = request.view_args or {}
    if (target.get("campaign_slug") != owner.campaign_slug or target.get("character_slug") != owner.character_slug
            or not ordinary_selected_character_phase(phase.systems_view())):
        return False
    if owner._reserved:
        return (phase.purpose == "ordinary-state-action" and getattr(owner, "_state_action", False)
                and source_writer_reserved(owner.connection) and request.method == "POST"
                and request.endpoint == "character_session_notes")
    return (phase.purpose == "selected-character-read" and request.method in {"GET", "HEAD"}
            and request.endpoint == "character_read_view"
            and tuple(request.args.items(multi=True)) == (("page", "notes"),))


@contextmanager
def native_notes_history_mappings(phase):
    """Share pure YAML decoding while the stock Notes authority proves its history."""
    with _selected_history_mappings(phase, share_roster_mappings=True, notes=True):
        yield


@contextmanager
def _selected_history_mappings(phase, *, share_roster_mappings=False, preparation=False, notes=False):
    from .character_reconstruction_authority import ordinary_reconstruction_verifier
    from .character_source_reads import SourceReadConflict

    if notes and not _ordinary_notes_history_phase(phase):
        yield
        return
    owner = phase.owner
    if ((owner._reserved and not notes) or owner._phase is not phase
            or not _function_recipe_matches(_SELECTED_HISTORY_READER_RECIPE, selected_history_mapping_reader)
            or (not preparation and not ordinary_reconstruction_verifier())):
        yield
        return
    reader = selected_history_mapping_reader(phase.connection, preparation_phase=phase if preparation else None,
                                             notes_phase=phase if notes else None)
    if reader is None:
        yield
        return
    token = _SELECTED_HISTORY_MAPPING.set((phase, reader, share_roster_mappings, notes))
    try:
        yield
        if share_roster_mappings and (not ordinary_reconstruction_verifier() or not _ordinary_history_yaml()):
            raise SourceReadConflict("Character history providers changed during the roster read.")
    finally:
        _SELECTED_HISTORY_MAPPING.reset(token)


def _current_selected_history_scope(connection):
    scoped = _SELECTED_HISTORY_MAPPING.get()
    if scoped is None:
        return None
    phase = scoped[0]
    owner = phase.owner
    if (owner._phase is phase and owner.connection is connection
            and connection.total_changes == phase._initial_changes):
        phase.require_open()
        return scoped
    return None


def current_selected_history_mapping(connection, campaign, character):
    scoped = _current_selected_history_scope(connection)
    if scoped is not None:
        owner = scoped[0].owner
        if owner.campaign_slug == campaign and owner.character_slug == character:
            return scoped[1]
    return None


def notes_reconstruction_mapping(connection, campaign, character):
    """The live Notes decoder can support a fenced reconstruction proof."""
    from .committed_character_publication import _can_reuse_verified_pair

    scoped = _current_selected_history_scope(connection)
    if scoped is not None and scoped[3]:
        phase, reader, _, _ = scoped
        if (phase.owner.campaign_slug == campaign and phase.owner.character_slug == character
                and _ordinary_notes_history_phase(phase) and _can_reuse_verified_pair(connection)
                and _ordinary_history_yaml() and _read_roster_history_mapping is _ROSTER_HISTORY_READER
                and _read_roster_history_mapping.__code__ is _ROSTER_HISTORY_READER_CODE
                and _roster_history_codec_current()):
            return reader
    return None


_SELECTED_HISTORY_READER_RECIPE = _capture_function_recipe(selected_history_mapping_reader)


def _legacy_enum_values_valid(connection: sqlite3.Connection) -> bool:
    # Historical ALTER TABLE variants lack these three baseline CHECK predicates.
    checks = (
        ("user_preferences", "session_chat_order", ("newest_first", "oldest_first")),
        ("user_preferences", "frontend_mode", ("flask", "gen2")),
        ("campaign_combatants", "source_kind",
         ("character", "manual_npc", "dm_statblock", "systems_monster")),
    )
    try:
        for table, column, allowed in checks:
            placeholders = ",".join("?" for _ in allowed)
            row = connection.execute(
                f"SELECT 1 FROM {table} WHERE {column} IS NULL "
                f"OR {column} NOT IN ({placeholders}) LIMIT 1", allowed
            ).fetchone()
            if row is not None:
                return False
    except sqlite3.Error:
        return False
    return True


def _validated_character_dir(value: object) -> str | None:
    """Check the Character mirror's relative root without consulting the filesystem."""
    if not isinstance(value, str) or not value or "\\" in value or ":" in value or "\x00" in value:
        return None
    path = PurePosixPath(value)
    if (path.is_absolute() or path.as_posix() != value or path.as_posix() == "."
            or ".." in path.parts):
        return None
    return value


def _validate_config_payload(
    payload: dict[str, Any] | None, campaign_slug: str,
) -> tuple[str | None, _ValidatedConfig | None]:
    if payload is None:
        return "malformed_primary", None
    if payload.get("slug") != campaign_slug:
        return "ownership_mismatch", None
    title = payload.get("title")
    if not isinstance(title, str) or not title.strip():
        return "malformed_primary", None
    system = payload.get("system")
    if not isinstance(system, str):
        return "system_mismatch", None
    system_code = normalize_system_code(system)
    if system_code not in KNOWN_SYSTEM_CODES:
        return "system_mismatch", None
    raw_session = payload.get("current_session", 0)
    if type(raw_session) is int:
        current_session = raw_session
    elif isinstance(raw_session, str) and re.fullmatch(r"(?:0|[1-9][0-9]*)", raw_session.strip()):
        try:
            current_session = int(raw_session.strip())
        except ValueError:
            return "malformed_primary", None
    else:
        return "malformed_primary", None
    if current_session < 0:
        return "malformed_primary", None
    for key in ("summary", "source_wiki_root", "systems_library", "player_content_dir", "asset_dir"):
        if key in payload and not isinstance(payload[key], str):
            return "malformed_primary", None
    character_dir = _validated_character_dir(payload.get("character_dir", "characters"))
    if character_dir is None or not isinstance(payload.get("character_source_root", ""), str):
        return "malformed_primary", None
    if "systems_sources" in payload and not isinstance(payload["systems_sources"], list):
        return "malformed_primary", None
    if ("allow_artificer_infusion_deactivation" in payload
            and type(payload["allow_artificer_infusion_deactivation"]) is not bool):
        return "malformed_primary", None
    return None, _ValidatedConfig(system_code, current_session, character_dir)


def _current_config(connection: sqlite3.Connection, campaign_slug: str) -> _ValidatedConfig | None:
    # Admission and readiness already checked legacy enums in this snapshot.
    current = _read_current_committed_bytes(
        connection, campaign_slug=campaign_slug, object_kind="config", check_legacy_enums=False,
    )
    if current is None:
        return None
    payload = _decode_mapping(current[1])
    _, validated = _validate_config_payload(payload, campaign_slug)
    return validated


def _pending_journal(connection: sqlite3.Connection, campaign_slug: str,
                     kind: str, ref: str) -> bool:
    if kind == "character":
        from .character_operation_holds import has_character_operation_hold
        if has_character_operation_hold(connection, campaign_slug, ref):
            return True
    if kind == "page":
        for table in ("player_wiki_reconciliation_operations", "player_wiki_deletion_operations"):
            if connection.execute(
                f"SELECT 1 FROM {table} WHERE campaign_slug = ? AND page_ref = ? "
                "AND state IN ('prepared', 'repository_pending', 'conflict') LIMIT 1",
                (campaign_slug, ref),
            ).fetchone():
                return True
    return connection.execute(
        """SELECT 1 FROM committed_source_publications
           WHERE campaign_slug = ? AND object_kind = ? AND object_ref = ?
             AND state IN ('prepared', 'conflict') LIMIT 1""",
        (campaign_slug, kind, ref),
    ).fetchone() is not None


def _mirror_blocked(connection: sqlite3.Connection, campaign_slug: str,
                    kind: str, ref: str) -> bool:
    if connection.execute(
        """SELECT 1 FROM committed_source_mirrors
           WHERE campaign_slug = ? AND object_kind = ? AND object_ref = ?
             AND state IN ('conflict', 'missing', 'unknown') LIMIT 1""",
        (campaign_slug, kind, ref),
    ).fetchone():
        return True
    return connection.execute(
        """SELECT 1 FROM committed_source_outbox
           WHERE campaign_slug = ? AND object_kind = ? AND object_ref = ?
             AND state = 'conflict' LIMIT 1""",
        (campaign_slug, kind, ref),
    ).fetchone() is not None


def _page_parity(connection: sqlite3.Connection, campaign_slug: str,
                 page_ref: str, source: bytes, current_session: int) -> str | None:
    row = connection.execute(
        "SELECT * FROM campaign_pages WHERE campaign_slug = ? AND page_ref = ?",
        (campaign_slug, page_ref),
    ).fetchone()
    if row is None:
        return "page_row_missing"
    actual = dict(zip((column[0] for column in connection.execute(
        "SELECT * FROM campaign_pages LIMIT 0").description), row))
    if is_deprecated_wiki_identity(actual["section"], actual["page_type"]):
        return "page_deprecated"
    if actual["published"] not in (0, 1) or type(actual["reveal_after_session"]) is not int or actual["reveal_after_session"] < 0:
        return "malformed_primary"
    try:
        metadata, body = parse_frontmatter(source.decode("utf-8"))
        if not isinstance(metadata, dict) or not metadata:
            return "malformed_primary"
        projected = build_page_payload(
            campaign_slug, page_ref, metadata=metadata, body_markdown=body,
            updated_at=actual["updated_at"],
        )
    except (UnicodeError, ValueError, TypeError, yaml.YAMLError, OverflowError, RecursionError):
        return "malformed_primary"
    for key, value in projected.items():
        if key == "updated_at":
            continue
        if actual.get(key) != value:
            return "page_row_mismatch"
    return None


def _character_system_code(payload: dict[str, Any]) -> str:
    """Read the established omitted-system default without rewriting bytes.

    Only absence of both keys receives the historical DND-5E default. An
    explicit null, invalid value or system_code-only alias retains its former
    strict rejection; an explicit system continues to use existing aliases.
    """
    if "system" not in payload and "system_code" not in payload:
        return DND_5E_SYSTEM_CODE
    system = payload.get("system")
    return normalize_system_code(system) if isinstance(system, str) else ""


def _classify(connection: sqlite3.Connection, campaign_slug: str, kind: str,
              ref: str, primary: bytes | None, secondary: bytes | None) -> str | None:
    """Classify an object after the caller has proved enum compatibility in its snapshot."""
    if not connection.in_transaction:
        raise ValueError("Source classification requires a pinned SQLite snapshot.")
    if primary is None:
        return "missing_primary"
    if not isinstance(primary, bytes) or not primary or len(primary) > _MAX_SOURCE_BYTES:
        return "oversize_primary"
    if kind == "character":
        if secondary is None:
            return "missing_import"
        if not isinstance(secondary, bytes) or not secondary or len(secondary) > _MAX_SOURCE_BYTES:
            return "oversize_import"
    elif secondary is not None:
        return "malformed_import"
    if kind == "page":
        config = _current_config(connection, campaign_slug)
        if config is None:
            return "config_not_admitted"
        return _page_parity(connection, campaign_slug, ref, primary, config.current_session)
    payload = _decode_mapping(primary)
    if payload is None:
        return "malformed_primary"
    if kind == "config":
        reason, _ = _validate_config_payload(payload, campaign_slug)
        return reason
    if payload.get("campaign_slug") != campaign_slug or payload.get("character_slug") != ref:
        return "ownership_mismatch"
    if not isinstance(payload.get("name"), str) or not payload["name"].strip():
        return "malformed_primary"
    if not isinstance(payload.get("status"), str) or not payload["status"].strip():
        return "malformed_primary"
    config = _current_config(connection, campaign_slug)
    if config is None:
        return "config_not_admitted"
    if _character_system_code(payload) != config.system_code:
        return "system_mismatch"
    imported = load_character_import_sidecar(secondary)
    if imported is None:
        return "malformed_import"
    if not character_import_identity_matches(imported, campaign_slug, ref):
        return "ownership_mismatch"
    if not all(isinstance(imported.get(key), str) for key in
               ("source_path", "imported_at_utc", "parser_version", "import_status")):
        return "malformed_import"
    if not isinstance(imported.get("warnings"), list) or not all(
        isinstance(warning, str) for warning in imported["warnings"]
    ):
        return "malformed_import"
    return None


def _record_status(connection: sqlite3.Connection, campaign_slug: str, kind: str,
                   ref: str, status: str, code: str, revision: int | None) -> None:
    connection.execute(
        """INSERT INTO committed_source_admission
           (campaign_slug, object_kind, object_ref, status, reason_code, revision, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(campaign_slug, object_kind, object_ref) DO UPDATE SET
           status = excluded.status, reason_code = excluded.reason_code,
           revision = excluded.revision, updated_at = excluded.updated_at""",
        (campaign_slug, kind, ref, status, code, revision, _now()),
    )


def append_publication_rows(
    connection: sqlite3.Connection, *, campaign_slug: str, kind: str, ref: str,
    previous: sqlite3.Row | None, system: str, primary: bytes | None,
    secondary: bytes | None = None, actor: int | None = None,
    timestamp: str, operation_id: Callable[[], str],
    after_generation: Callable[[int], None] | None = None,
) -> int:
    """Append an authorized revision within its caller's publication reservation."""
    if not connection.in_transaction:
        raise RuntimeError("Committed source row append requires an active publication transaction.")
    paired = kind == "character"
    expected = int(previous["revision"]) if previous is not None else None
    number = (expected or 0) + 1
    previous_primary = previous["primary_sha256"] if previous is not None else None
    previous_secondary = previous["secondary_sha256"] if paired and previous is not None else None
    primary_digest = _digest(primary) if primary is not None else None
    secondary_digest = _digest(secondary) if secondary is not None else None
    connection.execute(
        """INSERT INTO committed_source_generations
        (campaign_slug,object_kind,object_ref,revision,system_code,primary_bytes,secondary_bytes,
         primary_sha256,secondary_sha256,tombstone,actor_user_id,reason,committed_at)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (campaign_slug, kind, ref, number, system, primary, secondary, primary_digest, secondary_digest,
         int(primary is None), actor, "deletion" if primary is None else "publication", timestamp),
    )
    if after_generation is not None:
        after_generation(number)
    connection.execute(
        "INSERT INTO committed_source_current VALUES (?,?,?,?) "
        "ON CONFLICT(campaign_slug,object_kind,object_ref) DO UPDATE SET revision=excluded.revision",
        (campaign_slug, kind, ref, number),
    )
    _record_status(connection, campaign_slug, kind, ref, "admitted", "publication", number)
    connection.execute(
        """INSERT INTO committed_source_publications
        (operation_id,campaign_slug,object_kind,object_ref,state,expected_revision,
         expected_primary_sha256,expected_secondary_sha256,desired_primary_bytes,desired_secondary_bytes,
         desired_primary_sha256,desired_secondary_sha256,committed_revision,actor_user_id,created_at,updated_at)
        VALUES (?,?,?,?,'committed',?,?,?,?,?,?,?,?,?,?,?)""",
        (operation_id(), campaign_slug, kind, ref, expected, previous_primary, previous_secondary, primary, secondary,
         primary_digest, secondary_digest, number, actor, timestamp, timestamp),
    )
    pending = connection.execute(
        "SELECT expected_primary_sha256,expected_secondary_sha256 FROM committed_source_outbox "
        "WHERE campaign_slug=? AND object_kind=? AND object_ref=? AND state IN ('pending','retry') "
        "ORDER BY revision LIMIT 1",
        (campaign_slug, kind, ref),
    ).fetchone()
    basis_primary = pending[0] if pending is not None else previous_primary
    basis_secondary = pending[1] if paired and pending is not None else previous_secondary
    connection.execute(
        """INSERT INTO committed_source_outbox
        (campaign_slug,object_kind,object_ref,revision,expected_primary_sha256,expected_secondary_sha256,
         state,created_at,updated_at) VALUES (?,?,?,?,?,?,'pending',?,?)""",
        (campaign_slug, kind, ref, number, basis_primary, basis_secondary, timestamp, timestamp),
    )
    return number


@contextmanager
def _runtime_corpus_admission(connection: sqlite3.Connection):
    """Reuse compatibility proof only within the stopped preparation reservation."""
    if not connection.in_transaction:
        raise ValueError("Runtime preparation needs a reserved SQLite transaction.")
    open_scope = True
    enums_valid = None

    def check_enums() -> bool:
        nonlocal enums_valid
        # Corpus admission writes source, Systems and Character projections.
        # It does not change preferences or Combat combatants.
        if enums_valid is None:
            enums_valid = _legacy_enum_values_valid(connection)
        return enums_valid

    def admit(**source) -> AdmissionResult:
        if not open_scope or not connection.in_transaction:
            raise ValueError("Runtime preparation needs a reserved SQLite transaction.")
        return admit_legacy_object(connection, _runtime_enum_check=check_enums, **source)

    try:
        yield admit
    finally:
        open_scope = False


def admit_legacy_object(
    connection: sqlite3.Connection, *, campaign_slug: str, object_kind: str,
    object_ref: str = "", primary_bytes: bytes | None,
    secondary_bytes: bytes | None = None, pending_journal: bool = False,
    mirror_conflict: bool = False, actor_user_id: int | None = None,
    portrait_asset_ref: str | None = None, portrait_bytes: bytes | None = None,
    _runtime_enum_check: Callable[[], bool] | None = None,
) -> AdmissionResult:
    """Admit a legacy object from exact bytes without file or route access.

    The operator runtime preparation path owns its complete corpus transaction.
    Standalone callers continue to own one admission at a time through this function.
    """
    if not isinstance(campaign_slug, str) or not _CAMPAIGN_SLUG.fullmatch(campaign_slug):
        raise ValueError("Invalid campaign slug.")
    if object_kind not in {"config", "character", "page"}:
        raise ValueError("Invalid source kind.")
    if object_kind == "config":
        if object_ref != "":
            raise ValueError("Config reference must be empty.")
    elif object_kind == "character":
        if not isinstance(object_ref, str) or not _CHARACTER_SLUG.fullmatch(object_ref):
            raise ValueError("Invalid character reference.")
    elif not isinstance(object_ref, str) or len(object_ref.encode("utf-8")) > 512 or normalize_page_ref(object_ref) != object_ref:
        raise ValueError("Invalid page reference.")
    if type(pending_journal) is not bool or type(mirror_conflict) is not bool:
        raise ValueError("Journal and conflict flags must be boolean.")
    if actor_user_id is not None and (type(actor_user_id) is not int or actor_user_id < 1):
        raise ValueError("Invalid actor.")
    in_corpus = _runtime_enum_check is not None
    if connection.in_transaction != in_corpus:
        if in_corpus:
            raise ValueError("Runtime preparation needs a reserved SQLite transaction.")
        raise ValueError("Admission needs its own SQLite transaction.")
    portrait_reason, claimed_portrait_ref, portrait_digest, portrait_media = _stage_portrait(
        object_kind, object_ref, primary_bytes, portrait_asset_ref, portrait_bytes,
    )
    primary_digest = _digest(primary_bytes) if type(primary_bytes) is bytes else None
    secondary_digest = _digest(secondary_bytes) if type(secondary_bytes) is bytes else None
    if not in_corpus:
        connection.execute("BEGIN IMMEDIATE")
    with nullcontext() if in_corpus else connection:
        marker = connection.execute(
            "SELECT activated, schema_version FROM committed_source_activation WHERE singleton = 1"
        ).fetchone()
        from .committed_publication import active
        if marker is None or tuple(marker) not in ((0, 15), (0, 18)) or active(connection):
            raise ValueError("Committed-source admission requires trusted closed authority.")
        if object_kind == "page":
            from .legacy_page_exclusion import is_exclusion_claim
            existing_admission = connection.execute(
                "SELECT reason_code FROM committed_source_admission WHERE campaign_slug=? "
                "AND object_kind='page' AND object_ref=?", (campaign_slug, object_ref),
            ).fetchone()
            if existing_admission is not None and is_exclusion_claim(existing_admission[0]):
                return AdmissionResult("blocked", "page_deprecated", None)
        reason = None
        enums_valid = (_legacy_enum_values_valid(connection) if _runtime_enum_check is None else _runtime_enum_check())
        if not enums_valid:
            reason = "legacy_enum_invalid"
        elif pending_journal or _pending_journal(connection, campaign_slug, object_kind, object_ref):
            reason = "pending_journal"
        elif mirror_conflict or _mirror_blocked(
            connection, campaign_slug, object_kind, object_ref,
        ):
            reason = "mirror_conflict"
        else:
            reason = _classify(connection, campaign_slug, object_kind, object_ref,
                               primary_bytes, secondary_bytes)
        if reason is None:
            reason = portrait_reason
        if reason is None and object_kind == "character":
            # The definition and exact caller input remain the ones validated outside
            # the writer reservation; no portrait from another revision can qualify.
            locked_reason, locked_ref = _definition_portrait_ref(primary_bytes, object_ref)
            if (locked_reason is not None or locked_ref != claimed_portrait_ref
                    or _digest(primary_bytes) != primary_digest
                    or _digest(secondary_bytes) != secondary_digest
                    or (claimed_portrait_ref is not None
                        and _digest(portrait_bytes) != portrait_digest)):
                reason = "invalid_portrait"
        if reason is None and object_kind == "character":
            portrait_storage = _portrait_storage_state(connection)
            if (portrait_storage == "unavailable"
                    or (portrait_storage == "legacy" and claimed_portrait_ref is not None)):
                reason = "schema_unavailable"
        current = connection.execute(
            """SELECT revision FROM committed_source_current
               WHERE campaign_slug = ? AND object_kind = ? AND object_ref = ?""",
            (campaign_slug, object_kind, object_ref),
        ).fetchone()
        receipt = None
        if reason is None:
            receipt = (
                _portrait_receipt_digest(
                    primary_bytes, secondary_bytes, claimed_portrait_ref, portrait_bytes,
                ) if claimed_portrait_ref is not None
                else _receipt_digest(object_kind, primary_bytes, secondary_bytes)
            )
            prior = connection.execute(
                """SELECT revision FROM committed_source_admission_receipts
                   WHERE campaign_slug = ? AND object_kind = ? AND object_ref = ?
                     AND receipt_sha256 = ?""",
                (campaign_slug, object_kind, object_ref, receipt),
            ).fetchone()
            if prior is not None and current is not None and int(current[0]) == int(prior[0]):
                stored = connection.execute(
                    """SELECT primary_bytes, secondary_bytes, primary_sha256, secondary_sha256
                       FROM committed_source_generations WHERE campaign_slug = ?
                         AND object_kind = ? AND object_ref = ? AND revision = ?""",
                    (campaign_slug, object_kind, object_ref, int(prior[0])),
                ).fetchone()
                if (stored is not None and bytes(stored[0]) == primary_bytes
                        and (bytes(stored[1]) if stored[1] is not None else None) == secondary_bytes
                        and stored[2] == _digest(primary_bytes)
                        and stored[3] == (_digest(secondary_bytes) if secondary_bytes is not None else None)
                        and (object_kind != "character" or _portrait_row_proved(
                            connection, campaign_slug, object_ref, int(prior[0]),
                            claimed_portrait_ref, portrait_bytes, portrait_digest, portrait_media,
                        ))):
                    result = AdmissionResult("admitted", "already_admitted", int(prior[0]))
                    _record_status(connection, campaign_slug, object_kind, object_ref,
                                   result.status, result.reason_code, result.revision)
                    return result
            if current is not None or prior is not None:
                reason = "existing_generation"
        if reason is not None:
            assert reason in _BLOCK_CODES
            _record_status(connection, campaign_slug, object_kind, object_ref,
                           "blocked", reason, None)
            return AdmissionResult("blocked", reason, None)
        system = (
            normalize_system_code(_decode_mapping(primary_bytes)["system"])
            if object_kind == "config"
            else _current_config(connection, campaign_slug).system_code
        )
        timestamp = _now()
        connection.execute(
            """INSERT INTO committed_source_generations
               (campaign_slug, object_kind, object_ref, revision, system_code,
                primary_bytes, secondary_bytes, primary_sha256, secondary_sha256,
                tombstone, actor_user_id, reason, committed_at)
               VALUES (?, ?, ?, 1, ?, ?, ?, ?, ?, 0, ?, 'legacy_admission', ?)""",
            (campaign_slug, object_kind, object_ref, system, primary_bytes,
             secondary_bytes, _digest(primary_bytes),
             _digest(secondary_bytes) if secondary_bytes is not None else None,
             actor_user_id, timestamp),
        )
        if claimed_portrait_ref is not None:
            connection.execute(
                """INSERT INTO committed_character_portraits
                   (campaign_slug, object_kind, character_slug, revision, asset_ref, sha256, image_bytes)
                   VALUES (?, 'character', ?, 1, ?, ?, ?)""",
                (campaign_slug, object_ref, claimed_portrait_ref, portrait_digest, portrait_bytes),
            )
        if object_kind == "config":
            from .campaign_rules_settings import stamp
            stamp(connection, campaign_slug, 1, primary_bytes)
        connection.execute(
            """INSERT INTO committed_source_current
               (campaign_slug, object_kind, object_ref, revision) VALUES (?, ?, ?, 1)""",
            (campaign_slug, object_kind, object_ref),
        )
        connection.execute(
            """INSERT INTO committed_source_admission_receipts
               (campaign_slug, object_kind, object_ref, receipt_sha256, revision, admitted_at)
               VALUES (?, ?, ?, ?, 1, ?)""",
            (campaign_slug, object_kind, object_ref, receipt, timestamp),
        )
        _record_status(connection, campaign_slug, object_kind, object_ref,
                       "admitted", "admitted", 1)
        return AdmissionResult("admitted", "admitted", 1)


def read_current_committed_bytes(
    connection: sqlite3.Connection, *, campaign_slug: str,
    object_kind: str, object_ref: str = "",
) -> tuple[int, bytes, bytes | None] | None:
    """Read exact bytes only while the marker is closed and source proof is healthy."""
    return _read_current_committed_bytes(
        connection, campaign_slug=campaign_slug, object_kind=object_kind,
        object_ref=object_ref, check_legacy_enums=True,
    )


def _read_current_committed_bytes(
    connection: sqlite3.Connection, *, campaign_slug: str, object_kind: str,
    object_ref: str = "", check_legacy_enums: bool,
) -> tuple[int, bytes, bytes | None] | None:
    marker = connection.execute(
        "SELECT activated, schema_version FROM committed_source_activation WHERE singleton = 1"
    ).fetchone()
    from .committed_publication import active
    if (marker is None or tuple(marker) not in ((0, 15), (0, 18)) or active(connection)
            or (check_legacy_enums and not _legacy_enum_values_valid(connection))):
        return None
    if _pending_journal(connection, campaign_slug, object_kind, object_ref):
        return None
    if _mirror_blocked(connection, campaign_slug, object_kind, object_ref):
        return None
    row = connection.execute(
        """SELECT g.revision, g.primary_bytes, g.secondary_bytes, g.primary_sha256,
                  g.secondary_sha256, g.tombstone, a.status, a.revision
           FROM committed_source_current AS c
           JOIN committed_source_generations AS g
             ON (g.campaign_slug, g.object_kind, g.object_ref, g.revision)
              = (c.campaign_slug, c.object_kind, c.object_ref, c.revision)
           JOIN committed_source_admission AS a
             ON (a.campaign_slug, a.object_kind, a.object_ref)
              = (c.campaign_slug, c.object_kind, c.object_ref)
           WHERE c.campaign_slug = ? AND c.object_kind = ? AND c.object_ref = ?""",
        (campaign_slug, object_kind, object_ref),
    ).fetchone()
    if (row is None or row[5] or row[6] != "admitted"
            or row[7] != row[0] or row[1] is None):
        return None
    primary = bytes(row[1]); secondary = bytes(row[2]) if row[2] is not None else None
    if _digest(primary) != row[3] or (secondary is None) != (row[4] is None):
        return None
    if secondary is not None and _digest(secondary) != row[4]:
        return None
    if object_kind == "character":
        claim_reason, claimed_ref = _definition_portrait_ref(primary, object_ref)
        if claim_reason is not None or not _portrait_row_proved(
            connection, campaign_slug, object_ref, int(row[0]), claimed_ref,
        ):
            return None
    return int(row[0]), primary, secondary
