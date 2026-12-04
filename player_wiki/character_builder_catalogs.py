from __future__ import annotations

import hashlib
import json
import re
from collections import (
    defaultdict,
    OrderedDict,
)
from copy import deepcopy
from flask import (
    g,
    has_request_context,
)
from functools import lru_cache
from threading import (
    Event,
    RLock,
)
from types import MappingProxyType
from typing import Any, Callable, TypeVar

from .auth_store import isoformat
from .character_builder_constants import (
    ABILITY_KEYS,
    BUILDER_PROGRESS_CACHE_MAX_ENTRIES,
    BUILDER_PROGRESS_ENTRY_TYPES,
    BUILDER_STATIC_CACHE_MAX_ENTRIES,
    BUILDER_STATIC_ENTRY_TYPES,
    CAMPAIGN_ITEMS_SECTION,
    CAMPAIGN_MECHANICS_SECTION,
    CAMPAIGN_MIXED_SOURCE_SUBSECTIONS_BY_KIND,
    CAMPAIGN_SESSIONS_SECTION,
)
from .character_builder_derivation import _build_campaign_option_entry
from .character_builder_equipment import (
    _load_phb_armor_profiles,
    _load_phb_weapon_profiles,
    _merge_name_candidates,
)
from .character_builder_foundation import (
    _class_supports_shared_slot_multiclass,
    _entry_page_ref,
    _entry_selection_value,
    _extract_campaign_page_ref,
    _subclass_supports_shared_slot_multiclass,
    _supports_native_class_entry,
    _supports_native_subclass_entry,
)
from .character_builder_spell_rules import _load_phb_level_one_spell_lists
from .character_campaign_options import build_campaign_page_character_option
from .repository import normalize_lookup
from .systems_models import SystemsEntryRecord

__all__ = [
    "_builder_request_cache",
    "_builder_cache_get",
    "_clear_builder_static_bundle_cache",
    "_builder_static_cache_get",
    "_builder_progress_cache_get",
    "_builder_revision_part",
    "_extract_campaign_page_updated_at",
    "_builder_request_page_key",
    "_builder_normalization_page_key",
    "_builder_service_cache_identity",
    "_builder_static_revision_key",
    "_sort_entries_for_builder",
    "_class_progression_for_builder",
    "_subclass_progression_for_builder",
    "_list_supported_class_entries",
    "_list_shared_slot_multiclass_class_entries",
    "_list_shared_slot_multiclass_subclass_options",
    "_list_campaign_enabled_entries",
    "_list_subclass_options",
    "_build_mixed_character_options",
    "_build_campaign_page_entries",
    "_build_campaign_page_entry",
    "_campaign_page_option_allowed_for_mixed_source",
    "_load_phb_level_one_spell_lists",
    "_build_item_catalog",
    "_build_scoped_item_catalog",
    "_build_scoped_spell_catalog",
    "_build_targeted_item_support_catalog",
    "_attach_campaign_item_page_support",
    "_build_campaign_item_page_support",
    "_build_campaign_item_support_metadata",
    "_campaign_item_page_support_metadata",
    "_campaign_item_special_effect_metadata",
    "_merge_campaign_item_support_metadata",
    "_resolve_campaign_item_weapon_title",
    "_build_spell_catalog",
    "_build_feat_catalog",
    "_build_entry_slug_catalog",
]


_BUILDER_STATIC_BUNDLE_CACHE: OrderedDict[tuple[Any, ...], dict[str, Any]] = OrderedDict()
_BUILDER_PROGRESS_CACHE: OrderedDict[tuple[Any, ...], list[dict[str, Any]]] = OrderedDict()
_BUILDER_STATIC_BUNDLE_FLIGHTS: dict[tuple[Any, ...], "_BuilderCacheFlight"] = {}
_BUILDER_PROGRESS_FLIGHTS: dict[tuple[Any, ...], "_BuilderCacheFlight"] = {}
_BUILDER_STATIC_BUNDLE_CACHE_LOCK = RLock()
_BUILDER_CACHE_GENERATION = 0
_BuilderCacheValue = TypeVar("_BuilderCacheValue")


class _BuilderCacheFlight:
    def __init__(self, generation: int) -> None:
        self.generation = generation
        self.event = Event()
        self.value: Any = None
        self.error: BaseException | None = None


def _freeze_builtin_profile_value(value: Any) -> Any:
    if isinstance(value, dict):
        return MappingProxyType(
            {
                str(key): _freeze_builtin_profile_value(item)
                for key, item in value.items()
            }
        )
    if isinstance(value, list):
        return tuple(_freeze_builtin_profile_value(item) for item in value)
    if isinstance(value, set):
        return frozenset(_freeze_builtin_profile_value(item) for item in value)
    if isinstance(value, tuple):
        return tuple(_freeze_builtin_profile_value(item) for item in value)
    return value


def _materialize_builtin_profile_value(value: Any) -> Any:
    if isinstance(value, MappingProxyType):
        return {
            str(key): _materialize_builtin_profile_value(item)
            for key, item in value.items()
        }
    if isinstance(value, tuple):
        return [_materialize_builtin_profile_value(item) for item in value]
    if isinstance(value, frozenset):
        return {
            _materialize_builtin_profile_value(item)
            for item in value
        }
    return value


@lru_cache(maxsize=4)
def _immutable_normalized_phb_item_profiles(
    loader_identity: tuple[int, int],
) -> tuple[MappingProxyType, MappingProxyType]:
    # The identity makes test/reload replacement of either shipped-data loader
    # select a fresh immutable snapshot without hashing full public datasets on
    # every Character read. Callers may also clear this bounded cache directly.
    del loader_identity
    weapon_profiles = MappingProxyType(
        {
            normalize_lookup(str(title)): _freeze_builtin_profile_value(profile)
            for title, profile in _load_phb_weapon_profiles().items()
            if normalize_lookup(str(title))
        }
    )
    armor_profiles = MappingProxyType(
        {
            normalize_lookup(str(title)): _freeze_builtin_profile_value(profile)
            for title, profile in _load_phb_armor_profiles().items()
            if normalize_lookup(str(title))
        }
    )
    return weapon_profiles, armor_profiles


def _builtin_phb_item_profile_snapshots() -> tuple[MappingProxyType, MappingProxyType]:
    return _immutable_normalized_phb_item_profiles(
        (id(_load_phb_weapon_profiles), id(_load_phb_armor_profiles))
    )


def _builder_request_cache() -> dict[tuple[Any, ...], Any] | None:
    if not has_request_context():
        return None
    cache = getattr(g, "_character_builder_request_cache", None)
    if isinstance(cache, dict):
        return cache
    cache = {}
    g._character_builder_request_cache = cache
    return cache


class _RevisionBoundCacheKey(tuple):
    """An ordinary comparable key with a non-identity publication check."""
    def __new__(cls, values, is_current):
        key = super().__new__(cls, values)
        key.is_current = is_current
        return key


def _cache_key_is_current(cache_key) -> bool:
    check = getattr(cache_key, "is_current", None)
    return check() if check is not None else True


def _bind_revision_key(cache_key, revision_key):
    return _RevisionBoundCacheKey(cache_key, lambda: _cache_key_is_current(revision_key))


def _builder_cache_context(systems_service, campaign_slug, *, entry_types=None):
    context_loader = getattr(systems_service, "get_cache_context", None)
    return context_loader(campaign_slug, entry_types=entry_types) if callable(context_loader) and campaign_slug is not None else None


def _builder_cache_get(cache_key: tuple[Any, ...], build_value, *, systems_service=None, campaign_slug=None):
    loader = getattr(systems_service, "get_durable_revision", None)
    if systems_service is not None and not callable(loader):
        return build_value()
    revision = loader() if callable(loader) else None
    context = _builder_cache_context(systems_service, campaign_slug)
    if callable(loader) and revision is None:
        return build_value()
    cache = _builder_request_cache()
    if cache is None or not _cache_key_is_current(cache_key):
        return build_value()
    if callable(loader) and cache.get(("revision", id(systems_service))) != revision:
        cache.clear()
        cache[("revision", id(systems_service))] = revision
    key = (context, revision, cache_key)
    if key in cache:
        return cache[key]
    value = build_value()
    if (not callable(loader) or loader() == revision) and _cache_key_is_current(cache_key) and _builder_cache_context(systems_service, campaign_slug) == context:
        cache[key] = value
    return value


def _clear_builder_static_bundle_cache() -> None:
    global _BUILDER_CACHE_GENERATION
    with _BUILDER_STATIC_BUNDLE_CACHE_LOCK:
        _BUILDER_CACHE_GENERATION += 1
        _BUILDER_STATIC_BUNDLE_CACHE.clear()
        _BUILDER_PROGRESS_CACHE.clear()
        # Existing builders still wake their existing waiters, but cannot
        # repopulate a cache after this clear. New callers start fresh flights.
        _BUILDER_STATIC_BUNDLE_FLIGHTS.clear()
        _BUILDER_PROGRESS_FLIGHTS.clear()


def _builder_process_cache_get(
    cache: OrderedDict[tuple[Any, ...], _BuilderCacheValue],
    flights: dict[tuple[Any, ...], _BuilderCacheFlight],
    cache_key: tuple[Any, ...],
    build_value: Callable[[], _BuilderCacheValue],
    *,
    max_entries: int,
    revision_checked: bool = False,
) -> _BuilderCacheValue:
    if not revision_checked and not _cache_key_is_current(cache_key):
        return build_value()
    with _BUILDER_STATIC_BUNDLE_CACHE_LOCK:
        if cache_key in cache:
            cache.move_to_end(cache_key)
            return cache[cache_key]
        flight = flights.get(cache_key)
        is_builder = flight is None
        if flight is None:
            flight = _BuilderCacheFlight(_BUILDER_CACHE_GENERATION)
            flights[cache_key] = flight

    if not is_builder:
        flight.event.wait()
        if flight.error is not None:
            raise flight.error
        return flight.value if _cache_key_is_current(cache_key) else build_value()

    try:
        value = build_value()
        current = _cache_key_is_current(cache_key)
    except BaseException as exc:
        with _BUILDER_STATIC_BUNDLE_CACHE_LOCK:
            flight.error = exc
            if flights.get(cache_key) is flight:
                flights.pop(cache_key, None)
            flight.event.set()
        raise

    with _BUILDER_STATIC_BUNDLE_CACHE_LOCK:
        flight.value = value
        if (
            flights.get(cache_key) is flight
            and flight.generation == _BUILDER_CACHE_GENERATION
            and current
        ):
            cache[cache_key] = value
            cache.move_to_end(cache_key)
            while len(cache) > max_entries:
                cache.popitem(last=False)
        if flights.get(cache_key) is flight:
            flights.pop(cache_key, None)
        flight.event.set()
    return value


def _builder_static_cache_get(
    cache_key: tuple[Any, ...],
    build_value: Callable[[], dict[str, Any]],
) -> dict[str, Any]:
    return _builder_process_cache_get(
        _BUILDER_STATIC_BUNDLE_CACHE,
        _BUILDER_STATIC_BUNDLE_FLIGHTS,
        cache_key,
        build_value,
        max_entries=BUILDER_STATIC_CACHE_MAX_ENTRIES,
    )


def _builder_progress_cache_get(
    cache_key: tuple[Any, ...],
    build_value: Callable[[], list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    return _builder_process_cache_get(
        _BUILDER_PROGRESS_CACHE,
        _BUILDER_PROGRESS_FLIGHTS,
        cache_key,
        lambda: list(build_value() or []),
        max_entries=BUILDER_PROGRESS_CACHE_MAX_ENTRIES,
    )


def _builder_revision_part(value: Any) -> str:
    if value is None:
        return ""
    try:
        if hasattr(value, "astimezone"):
            return isoformat(value)
    except (TypeError, ValueError, AttributeError):
        pass
    return str(value or "").strip()


def _extract_campaign_page_updated_at(payload: Any) -> str:
    if isinstance(payload, dict):
        return _builder_revision_part(
            payload.get("updated_at")
            or payload.get("page_updated_at")
            or payload.get("last_modified")
        )
    page = getattr(payload, "page", None)
    return _builder_revision_part(
        getattr(payload, "updated_at", "")
        or getattr(page, "updated_at", "")
    )


def _builder_request_page_key(campaign_page_records: list[Any] | None) -> tuple[tuple[str, str], ...]:
    return tuple(
        sorted(
            {
                (
                    page_ref,
                    _extract_campaign_page_updated_at(record),
                )
                for record in list(campaign_page_records or [])
                for page_ref in [_extract_campaign_page_ref(record)]
                if page_ref
            }
        )
    )


def _builder_normalization_page_key(
    campaign_page_records: list[Any] | None,
) -> tuple[tuple[str, str, int, str, str], ...]:
    """Return the exact materialization identity consumed by normalization.

    Builder selection/progression caches only need ref/update identity. Read-time
    normalization additionally consumes page metadata and, for selectively
    materialized records, body text. Keep those digests on the normalization
    cache rather than broadening unrelated builder cache keys.
    """

    materialization: list[tuple[str, str, int, str, str]] = []
    for record in list(campaign_page_records or []):
        if isinstance(record, dict):
            page = record.get("page")
            page_payload = dict(page or {}) if isinstance(page, dict) else {}
            metadata = dict(record.get("metadata") or page_payload.get("metadata") or {})
            page_ref = str(
                record.get("page_ref")
                or page_payload.get("page_ref")
                or page_payload.get("route_slug")
                or ""
            ).strip()
            content_loaded = bool(
                record.get("content_loaded", page_payload.get("content_loaded", False))
            )
            body_markdown = str(
                record.get("body_markdown")
                or page_payload.get("body_markdown")
                or ""
            )
            page_identity = {
                "route_slug": str(page_payload.get("route_slug") or "").strip(),
                "title": str(record.get("title") or page_payload.get("title") or "").strip(),
                "section": str(record.get("section") or page_payload.get("section") or "").strip(),
                "subsection": str(
                    record.get("subsection") or page_payload.get("subsection") or ""
                ).strip(),
                "summary": str(
                    record.get("summary") or page_payload.get("summary") or ""
                ).strip(),
                "page_type": str(page_payload.get("page_type") or page_payload.get("type") or "").strip(),
                "published": bool(page_payload.get("published", False)),
                "reveal_after_session": int(page_payload.get("reveal_after_session") or 0),
                "metadata": metadata,
            }
        else:
            page = getattr(record, "page", None)
            metadata = dict(getattr(record, "metadata", {}) or {})
            page_ref = str(
                getattr(record, "page_ref", "")
                or getattr(page, "route_slug", "")
                or ""
            ).strip()
            content_loaded = bool(getattr(page, "content_loaded", False))
            body_markdown = str(
                getattr(record, "body_markdown", "")
                or getattr(page, "body_markdown", "")
                or ""
            )
            page_identity = {
                "route_slug": str(getattr(page, "route_slug", "") or "").strip(),
                "title": str(getattr(page, "title", "") or "").strip(),
                "section": str(getattr(page, "section", "") or "").strip(),
                "subsection": str(getattr(page, "subsection", "") or "").strip(),
                "summary": str(getattr(page, "summary", "") or "").strip(),
                "page_type": str(getattr(page, "page_type", "") or "").strip(),
                "published": bool(getattr(page, "published", False)),
                "reveal_after_session": int(
                    getattr(page, "reveal_after_session", 0) or 0
                ),
                "metadata": metadata,
            }
        metadata_json = json.dumps(
            page_identity,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
            default=str,
        )
        body_digest = (
            hashlib.sha256(body_markdown.encode("utf-8")).hexdigest()
            if content_loaded
            else ""
        )
        materialization.append(
            (
                page_ref,
                _extract_campaign_page_updated_at(record),
                int(content_loaded),
                hashlib.sha256(metadata_json.encode("utf-8")).hexdigest(),
                body_digest,
            )
        )
    return tuple(materialization)


def _builder_service_cache_identity(systems_service: Any) -> tuple[Any, ...]:
    try:
        hash(systems_service)
    except TypeError:
        return (
            "service-id",
            type(systems_service).__module__,
            type(systems_service).__qualname__,
            id(systems_service),
        )
    return ("service-object", systems_service)


def _builder_static_revision_key(
    systems_service: Any,
    campaign_slug: str,
    *,
    entry_types: tuple[str, ...] = BUILDER_STATIC_ENTRY_TYPES,
    context_entry_types: tuple[str, ...] | None = None,
) -> tuple[Any, ...] | None:
    normalized_entry_types = tuple(sorted(str(entry_type or "").strip() for entry_type in entry_types))

    def _load_revision_key() -> tuple[Any, ...] | None:
        revision_loader = getattr(systems_service, "get_builder_static_revision", None)
        if not callable(revision_loader):
            return None
        revision = revision_loader(campaign_slug, entry_types=normalized_entry_types)
        if revision is None:
            return None
        if isinstance(revision, tuple):
            return revision
        if isinstance(revision, list):
            return tuple(revision)
        return (revision,)

    # This read must remain outside both request caches. Otherwise a raw/store
    # write later in the same request can keep selecting the previous revision.
    context_types = normalized_entry_types if context_entry_types is None else context_entry_types
    revision = _load_revision_key()
    context = _builder_cache_context(systems_service, campaign_slug, entry_types=context_types)
    if revision is None:
        return None
    durable_loader = getattr(systems_service, "get_durable_revision", None)
    if callable(durable_loader):
        return _RevisionBoundCacheKey((*revision, context), lambda: durable_loader() == revision[-1]
            and _builder_cache_context(systems_service, campaign_slug, entry_types=context_types) == context)
    return _RevisionBoundCacheKey(revision, lambda: _load_revision_key() == revision)


def _first_entries_by_builder_key(entries, entry_key):
    deduped_entries = []
    seen_entry_keys: set[str] = set()
    for entry in entries or ():
        key = str(entry_key(entry) or "").strip()
        if key and key in seen_entry_keys:
            continue
        if key:
            seen_entry_keys.add(key)
        deduped_entries.append(entry)
    return deduped_entries


def _sort_entries_for_builder(entries: list[SystemsEntryRecord], *, field=getattr) -> list[SystemsEntryRecord]:
    return sorted(
        _first_entries_by_builder_key(entries, lambda entry: field(entry, "entry_key")),
        key=lambda entry: (
            normalize_lookup(field(entry, "title")),
            str(field(entry, "source_id") or "").strip().upper(),
            str(field(entry, "slug") or "").strip(),
        ),
    )


def _class_progression_for_builder(
    systems_service: Any,
    campaign_slug: str,
    selected_class: SystemsEntryRecord | None,
    *,
    campaign_page_records: list[Any] | None = None,
) -> list[dict[str, Any]]:
    if selected_class is None:
        return []
    service_key = _builder_service_cache_identity(systems_service)
    revision_key = _builder_static_revision_key(
        systems_service,
        campaign_slug,
        entry_types=BUILDER_PROGRESS_ENTRY_TYPES,
    )
    page_key = _builder_request_page_key(campaign_page_records)
    entry_key = str(selected_class.entry_key or "").strip()

    def _load_progression() -> list[dict[str, Any]]:
        entry = selected_class
        if callable(getattr(systems_service, "get_durable_revision", None)):
            entry = systems_service.get_entry_for_campaign(campaign_slug, entry_key)
        if entry is None:
            return []
        return list(
            systems_service.build_class_feature_progression_for_class_entry(
                campaign_slug,
                entry,
            )
            or []
        )

    def _load_or_cache_progression() -> list[dict[str, Any]]:
        if revision_key is None or campaign_page_records is None:
            return _load_progression()
        return _builder_progress_cache_get(
            _bind_revision_key((
                "class-progression",
                service_key,
                campaign_slug,
                revision_key,
                page_key,
                entry_key,
            ), revision_key),
            _load_progression,
        )

    return list(
        _builder_cache_get(
            _bind_revision_key((
                "class-progression",
                service_key,
                campaign_slug,
                revision_key,
                page_key,
                entry_key,
            ), revision_key),
            _load_or_cache_progression,
            systems_service=systems_service,
            campaign_slug=campaign_slug,
        )
        or []
    )


def _subclass_progression_for_builder(
    systems_service: Any,
    campaign_slug: str,
    selected_subclass: SystemsEntryRecord | None,
    *,
    campaign_page_records: list[Any] | None = None,
) -> list[dict[str, Any]]:
    if selected_subclass is None:
        return []
    service_key = _builder_service_cache_identity(systems_service)
    revision_key = _builder_static_revision_key(
        systems_service,
        campaign_slug,
        entry_types=BUILDER_PROGRESS_ENTRY_TYPES,
    )
    page_key = _builder_request_page_key(campaign_page_records)
    entry_key = str(selected_subclass.entry_key or "").strip()

    def _load_progression() -> list[dict[str, Any]]:
        entry = selected_subclass
        if callable(getattr(systems_service, "get_durable_revision", None)):
            entry = systems_service.get_entry_for_campaign(campaign_slug, entry_key)
        if entry is None:
            return []
        return list(
            systems_service.build_subclass_feature_progression_for_subclass_entry(
                campaign_slug,
                entry,
            )
            or []
        )

    def _load_or_cache_progression() -> list[dict[str, Any]]:
        if revision_key is None or campaign_page_records is None:
            return _load_progression()
        return _builder_progress_cache_get(
            _bind_revision_key((
                "subclass-progression",
                service_key,
                campaign_slug,
                revision_key,
                page_key,
                entry_key,
            ), revision_key),
            _load_progression,
        )

    return list(
        _builder_cache_get(
            _bind_revision_key((
                "subclass-progression",
                service_key,
                campaign_slug,
                revision_key,
                page_key,
                entry_key,
            ), revision_key),
            _load_or_cache_progression,
            systems_service=systems_service,
            campaign_slug=campaign_slug,
        )
        or []
    )


def _list_supported_class_entries(
    systems_service: Any,
    campaign_slug: str,
) -> list[SystemsEntryRecord]:
    class_entries = _list_campaign_enabled_entries(systems_service, campaign_slug, "class")
    return [entry for entry in class_entries if _supports_native_class_entry(entry)]


def _list_shared_slot_multiclass_class_entries(
    systems_service: Any,
    campaign_slug: str,
    *,
    campaign_page_records: list[Any] | None = None,
    supported_entries: list[SystemsEntryRecord] | None = None,
) -> list[SystemsEntryRecord]:
    entries = (_list_supported_class_entries(systems_service, campaign_slug)
               if supported_entries is None else supported_entries)
    return [
        entry
        for entry in entries
        if _class_supports_shared_slot_multiclass(
            systems_service,
            campaign_slug,
            entry,
            campaign_page_records=campaign_page_records,
        )
    ]


def _list_shared_slot_multiclass_subclass_options(
    systems_service: Any,
    campaign_slug: str,
    selected_class: SystemsEntryRecord | None,
    *,
    subclass_entries: list[SystemsEntryRecord] | None = None,
    campaign_page_records: list[Any] | None = None,
) -> list[SystemsEntryRecord]:
    return [
        entry
        for entry in _list_subclass_options(
            systems_service,
            campaign_slug,
            selected_class,
            subclass_entries=subclass_entries,
        )
        if _subclass_supports_shared_slot_multiclass(
            systems_service,
            campaign_slug,
            entry,
            selected_class=selected_class,
            campaign_page_records=campaign_page_records,
        )
    ]


def _cached_builder_entry_records(cache_key, systems_service, campaign_slug, build_entries, *, entry_types=(), capture_generation=None):
    """Share detached Systems lookups through the existing bounded static cache."""
    revision_loader = getattr(systems_service, "get_durable_revision", None)
    library_loader = getattr(systems_service, "get_campaign_library_slug", None)
    library_slug = library_loader(campaign_slug) if callable(library_loader) else None
    revision = revision_loader() if callable(revision_loader) else None
    context = _builder_cache_context(systems_service, campaign_slug, entry_types=entry_types)
    if revision is None or not callable(library_loader):
        return list(_builder_cache_get(
            cache_key, build_entries, systems_service=systems_service,
            campaign_slug=campaign_slug,
        ) or [])
    key = _RevisionBoundCacheKey(
        ("builder-entry-records", cache_key, library_slug, context, revision),
        lambda: revision_loader() == revision and _builder_cache_context(systems_service, campaign_slug, entry_types=entry_types) == context,
    )
    # The token above is the pre-lookup validation. No user callback runs between
    # that read and this lookup; publication and waiting still revalidate.
    value = _builder_process_cache_get(
        _BUILDER_STATIC_BUNDLE_CACHE, _BUILDER_STATIC_BUNDLE_FLIGHTS, key,
        lambda: {"entries": deepcopy(list(build_entries() or []))},
        max_entries=BUILDER_STATIC_CACHE_MAX_ENTRIES, revision_checked=True,
    )
    if capture_generation is not None:
        # Carry the pre-lookup generation, even if publication was rejected.
        # Installation/consumption can then expire a load-to-install race.
        capture_generation((revision, context))
    return deepcopy(value["entries"])


def _list_campaign_enabled_entries(
    systems_service: Any,
    campaign_slug: str,
    entry_type: str,
) -> list[SystemsEntryRecord]:
    def _load_entries() -> list[SystemsEntryRecord]:
        list_enabled_entries = getattr(systems_service, "list_enabled_entries_for_campaign", None)
        if callable(list_enabled_entries):
            return _sort_entries_for_builder(
                list_enabled_entries(
                    campaign_slug,
                    entry_type=entry_type,
                    limit=None,
                )
            )

        library = systems_service.get_campaign_library(campaign_slug)
        if library is None:
            return []
        enabled_source_ids = [
            str(row.source.source_id or "").strip()
            for row in list(systems_service.list_campaign_source_states(campaign_slug) or [])
            if getattr(row, "is_enabled", False) and str(getattr(row.source, "source_id", "") or "").strip()
        ]
        if not enabled_source_ids:
            return []

        entries: list[SystemsEntryRecord] = []
        for source_id in enabled_source_ids:
            entries.extend(
                systems_service.list_entries_for_campaign_source(
                    campaign_slug,
                    source_id,
                    entry_type=entry_type,
                    limit=None,
                )
            )
        is_entry_enabled = getattr(systems_service, "is_entry_enabled_for_campaign", None)
        if callable(is_entry_enabled):
            entries = [
                entry
                for entry in entries
                if is_entry_enabled(campaign_slug, entry)
            ]
        return _sort_entries_for_builder(entries)

    return list(
        _cached_builder_entry_records(
            (
                "enabled-entries",
                _builder_service_cache_identity(systems_service),
                campaign_slug,
                entry_type,
            ),
            systems_service,
            campaign_slug,
            _load_entries,
            entry_types=(entry_type,),
        )
        or []
    )


def _list_subclass_options(
    systems_service: Any,
    campaign_slug: str,
    selected_class: SystemsEntryRecord | None,
    *,
    subclass_entries: list[SystemsEntryRecord] | None = None,
) -> list[SystemsEntryRecord]:
    if selected_class is None:
        return []
    options = list(
        subclass_entries
        if subclass_entries is not None
        else _list_campaign_enabled_entries(systems_service, campaign_slug, "subclass")
    )
    return [
        entry
        for entry in options
        if str(entry.metadata.get("class_name") or "").strip() == selected_class.title
        and str(entry.metadata.get("class_source") or "").strip().upper() == selected_class.source_id
        and _supports_native_subclass_entry(entry, selected_class=selected_class)
    ]


def _build_mixed_character_options(
    systems_entries: list[SystemsEntryRecord],
    campaign_page_records: list[Any],
    *,
    kind: str,
) -> list[SystemsEntryRecord]:
    options = list(systems_entries or [])
    options.extend(_build_campaign_page_entries(campaign_page_records, kind=kind))
    return options


def _build_campaign_page_entries(
    campaign_page_records: list[Any],
    *,
    kind: str,
) -> list[SystemsEntryRecord]:
    entries: list[SystemsEntryRecord] = []
    seen_page_refs: set[str] = set()
    for record in list(campaign_page_records or []):
        entry = _build_campaign_page_entry(record, kind=kind)
        if entry is None:
            continue
        page_ref = _entry_page_ref(entry)
        if page_ref in seen_page_refs:
            continue
        seen_page_refs.add(page_ref)
        entries.append(entry)
    return sorted(entries, key=lambda entry: (normalize_lookup(entry.title), _entry_page_ref(entry)))


def _build_campaign_page_entry(
    record: Any,
    *,
    kind: str,
) -> SystemsEntryRecord | None:
    page_ref = _extract_campaign_page_ref(record)
    page = getattr(record, "page", None)
    if not page_ref or page is None:
        return None
    section = str(getattr(page, "section", "") or "").strip()
    if section == CAMPAIGN_SESSIONS_SECTION:
        return None

    campaign_option = build_campaign_page_character_option(
        record,
        default_kind="item" if section == CAMPAIGN_ITEMS_SECTION else "feature",
    )
    if not _campaign_page_option_allowed_for_mixed_source(
        record,
        kind=kind,
    ):
        return None

    return _build_campaign_option_entry(
        campaign_option=campaign_option,
        page_ref=page_ref,
        title=str(getattr(page, "title", "") or ""),
        summary=str(getattr(page, "summary", "") or ""),
        section=section,
        subsection=str(getattr(page, "subsection", "") or ""),
        kind=kind,
    )


def _campaign_page_option_allowed_for_mixed_source(
    record: Any,
    *,
    kind: str,
) -> bool:
    if kind not in CAMPAIGN_MIXED_SOURCE_SUBSECTIONS_BY_KIND:
        return True
    page = getattr(record, "page", None)
    if page is None:
        return False
    section = str(getattr(page, "section", "") or "").strip()
    if section != CAMPAIGN_MECHANICS_SECTION:
        return False
    subsection = normalize_lookup(str(getattr(page, "subsection", "") or "").strip())
    if not subsection:
        return True
    return subsection in CAMPAIGN_MIXED_SOURCE_SUBSECTIONS_BY_KIND.get(kind, set())


def _item_catalog_groups(item_entries, field=getattr):
    entries_by_key: dict[str, list[SystemsEntryRecord]] = {}
    entries_by_slug: dict[str, list[SystemsEntryRecord]] = {}
    entries_by_title: dict[str, list[SystemsEntryRecord]] = {}
    for entry in item_entries:
        entry_key = str(field(entry, "entry_key") or "").strip()
        if entry_key:
            entries_by_key.setdefault(entry_key, []).append(entry)
        normalized_title = normalize_lookup(field(entry, "title"))
        if normalized_title:
            entries_by_title.setdefault(normalized_title, []).append(entry)
        slug = str(field(entry, "slug") or "").strip()
        if slug:
            entries_by_slug.setdefault(slug, []).append(entry)
    return entries_by_key, entries_by_slug, entries_by_title


def _item_catalog_indices(groups):
    by_key, by_slug, by_title = groups
    return {
        "by_entry_key": {key: rows[0] for key, rows in by_key.items() if len(rows) == 1},
        "by_slug": {key: rows[0] for key, rows in by_slug.items() if len(rows) == 1},
        "by_title": {key: rows[0] for key, rows in by_title.items() if len(rows) == 1},
    }


def _item_catalog_auxiliary():
    immutable_weapon_profiles, immutable_armor_profiles = _builtin_phb_item_profile_snapshots()
    weapon_profiles = _materialize_builtin_profile_value(immutable_weapon_profiles)
    armor_profiles = _materialize_builtin_profile_value(immutable_armor_profiles)
    return {
        "phb_weapon_profiles": weapon_profiles,
        "phb_armor_profiles": armor_profiles,
        "phb_weapon_profiles_normalized": immutable_weapon_profiles,
        "phb_armor_profiles_normalized": immutable_armor_profiles,
        "campaign_item_support_by_page_ref": {},
        "campaign_item_support_by_title": {},
    }


def _build_item_catalog(item_entries: list[SystemsEntryRecord]) -> dict[str, Any]:
    groups = _item_catalog_groups(item_entries)
    auxiliary = _item_catalog_auxiliary()
    return {"entries": list(item_entries), **_item_catalog_indices(groups), **auxiliary}


def _build_scoped_item_catalog(
    systems_service: Any | None,
    campaign_slug: str,
    *,
    campaign_page_records: list[Any] | None = None,
) -> dict[str, Any]:
    """Build only the item catalog needed by a scoped read."""
    return _attach_campaign_item_page_support(
        _build_item_catalog(
            _list_campaign_enabled_entries(systems_service, campaign_slug, "item")
            if systems_service is not None
            else []
        ),
        campaign_page_records,
    )


def _build_authoring_equipment_catalog(definition, systems_service, campaign_page_records):
    """Keep the stock exact-key and unique-slug indices for projected equipment."""
    select_entries = getattr(systems_service, "select_enabled_entries_for_campaign", None)
    if not callable(select_entries):
        return _build_scoped_item_catalog(
            systems_service, definition.campaign_slug,
            campaign_page_records=campaign_page_records,
        )

    keys, slugs = set(), set()
    for item in definition.equipment_catalog:
        if not isinstance(item, dict) or item.get("mechanics_suppressed"):
            continue
        try:
            ref = dict(item.get("systems_ref") or {})
        except (TypeError, ValueError):
            # The derivation and authority owners still validate retained links.
            continue
        key = str(ref.get("entry_key") or "").strip()
        slug = str(ref.get("slug") or "").strip()
        if key:
            keys.add(key)
        elif slug:
            slugs.add(slug)

    def select_item_ids(identities):
        # The rows are in the same source order as the full builder input.
        # Deduplicate keys first, including rows that miss all requested slugs.
        return {
            entry_id for entry_id, key, _, slug in
            _first_entries_by_builder_key(identities, lambda row: row[1])
            if key.strip() in keys or slug.strip() in slugs
        }

    entries = []
    if keys or slugs:
        campaign_slug = definition.campaign_slug
        entries = _cached_builder_entry_records(
            ("authoring-equipment", _builder_service_cache_identity(systems_service),
             campaign_slug, tuple(sorted(keys)), tuple(sorted(slugs))),
            systems_service, campaign_slug,
            lambda: _sort_entries_for_builder(select_entries(
                campaign_slug, entry_type="item", select_entry_ids=select_item_ids, include_slug=True,
            )),
            entry_types=("item",),
        )
    return _attach_campaign_item_page_support(_build_item_catalog(entries), campaign_page_records)


def _build_scoped_spell_catalog(
    systems_service: Any | None,
    campaign_slug: str,
) -> dict[str, Any]:
    """Build only the spell catalog needed by a scoped read."""
    return dict(
        _builder_cache_get(
            (
                "scoped-spell-catalog",
                _builder_service_cache_identity(systems_service),
                campaign_slug,
            ),
            lambda: _build_spell_catalog(
                _list_campaign_enabled_entries(systems_service, campaign_slug, "spell")
                if systems_service is not None
                else []
            ),
            systems_service=systems_service,
            campaign_slug=campaign_slug,
        )
        or {}
    )


_TARGETED_ITEM_ENTRY_SEARCH_LIMIT = 8


def _targeted_item_entry(
    systems_service: Any,
    campaign_slug: str,
    item: dict[str, Any],
) -> SystemsEntryRecord | None:
    def enabled_item_candidate(value: Any) -> SystemsEntryRecord | None:
        if not isinstance(value, SystemsEntryRecord):
            return None
        if str(value.entry_type or "").strip() != "item":
            return None
        is_enabled = getattr(
            systems_service,
            "is_entry_enabled_for_campaign",
            None,
        )
        if callable(is_enabled) and not is_enabled(campaign_slug, value):
            return None
        return value

    systems_ref = dict(item.get("systems_ref") or {})
    entry: SystemsEntryRecord | None = None
    entry_key = str(systems_ref.get("entry_key") or "").strip()
    get_entry = getattr(systems_service, "get_entry_for_campaign", None)
    if entry_key and callable(get_entry):
        entry = enabled_item_candidate(get_entry(campaign_slug, entry_key))

    entry_slug = str(systems_ref.get("slug") or "").strip()
    get_entry_by_slug = getattr(systems_service, "get_entry_by_slug_for_campaign", None)
    if entry is None and entry_slug and callable(get_entry_by_slug):
        entry = enabled_item_candidate(
            get_entry_by_slug(campaign_slug, entry_slug)
        )

    if entry is None:
        title = str(systems_ref.get("title") or item.get("name") or "").strip()
        search_entries = getattr(systems_service, "search_entries_for_campaign", None)
        if title and callable(search_entries):
            search_results = list(
                search_entries(
                    campaign_slug,
                    query=title,
                    entry_type="item",
                    limit=_TARGETED_ITEM_ENTRY_SEARCH_LIMIT,
                )
                or []
            )
            if len(search_results) >= _TARGETED_ITEM_ENTRY_SEARCH_LIMIT:
                return None
            matches = [
                enabled_candidate
                for candidate in search_results
                if (
                    enabled_candidate := enabled_item_candidate(candidate)
                ) is not None
                and normalize_lookup(enabled_candidate.title)
                == normalize_lookup(title)
            ]
            unique_matches = {
                str(candidate.entry_key or "").strip(): candidate
                for candidate in matches
                if str(candidate.entry_key or "").strip()
            }
            if len(unique_matches) == 1:
                entry = next(iter(unique_matches.values()))

    if entry is None or str(entry.entry_type or "").strip() != "item":
        return None
    return entry


def _campaign_page_record_parts(
    record: Any,
) -> tuple[str, str, str, dict[str, Any]]:
    if isinstance(record, dict):
        page = record.get("page")
        page_payload = dict(page or {}) if isinstance(page, dict) else {}
        page_ref = str(record.get("page_ref") or page_payload.get("page_ref") or "").strip()
        section = str(record.get("section") or page_payload.get("section") or "").strip()
        title = str(record.get("title") or page_payload.get("title") or "").strip()
        metadata = dict(record.get("metadata") or page_payload.get("metadata") or {})
        return page_ref, section, title, metadata
    page = getattr(record, "page", None)
    return (
        str(getattr(record, "page_ref", "") or "").strip(),
        str(getattr(page, "section", "") or "").strip(),
        str(getattr(page, "title", "") or "").strip(),
        dict(getattr(record, "metadata", {}) or {}),
    )


def _build_targeted_item_support_catalog(
    equipment_catalog: list[dict[str, Any]] | None,
    *,
    campaign_slug: str,
    systems_service: Any | None = None,
    campaign_page_records: list[Any] | None = None,
    include_inactive: bool = False,
) -> dict[str, Any]:
    """Resolve selected carried-item support from one policy-scoped identity batch.

    Only exact carried page references or titles may consult a campaign item page;
    unrelated page bodies remain outside the scoped projection. Inactive items are
    included only for projections such as attack visibility that must present rows
    hidden until equipped; item-effect callers retain the equipped-only default.
    """
    identity_items = [
        dict(raw_item or {})
        for raw_item in list(equipment_catalog or [])
        if isinstance(raw_item, dict) and not raw_item.get("mechanics_suppressed")
    ]
    support_items = [
        item
        for item in identity_items
        if include_inactive or bool(item.get("is_equipped"))
    ]
    enabled_entries: list[SystemsEntryRecord] = []
    source_generation = None
    def capture_generation(generation):
        nonlocal source_generation
        source_generation = generation
    if systems_service is not None:
        entry_keys = []
        entry_slugs = []
        exact_titles = []
        for item in identity_items:
            systems_ref = dict(item.get("systems_ref") or {})
            entry_key = str(systems_ref.get("entry_key") or "").strip()
            entry_slug = str(systems_ref.get("slug") or "").strip()
            exact_title = str(
                systems_ref.get("title") or item.get("name") or ""
            ).strip()
            if entry_key:
                entry_keys.append(entry_key)
            if entry_slug:
                entry_slugs.append(entry_slug)
            if exact_title:
                exact_titles.append(exact_title)

        batch_resolver = getattr(
            systems_service,
            "list_enabled_entries_by_identity_for_campaign",
            None,
        )
        if callable(batch_resolver):
            enabled_entries = list(
                _cached_builder_entry_records(
                    (
                        "targeted-item-identity-entries",
                        _builder_service_cache_identity(systems_service),
                        campaign_slug,
                        tuple(sorted(set(entry_keys))),
                        tuple(sorted(set(entry_slugs))),
                        tuple(sorted({normalize_lookup(title) for title in exact_titles})),
                    ),
                    systems_service,
                    campaign_slug,
                    lambda: batch_resolver(
                        campaign_slug,
                        entry_type="item",
                        entry_keys=entry_keys,
                        entry_slugs=entry_slugs,
                        exact_titles=exact_titles,
                    ),
                    capture_generation=capture_generation,
                )
                or []
            )
        else:
            enabled_entries = [
                entry
                for item in identity_items
                if (
                    entry := _targeted_item_entry(
                        systems_service,
                        campaign_slug,
                        item,
                    )
                )
                is not None
            ]
    targeted_catalog = _build_item_catalog(
        _sort_entries_for_builder(enabled_entries)
    )
    active_page_refs = {
        page_ref
        for item in support_items
        if (page_ref := _extract_campaign_page_ref(item.get("page_ref")))
    }
    active_titles = {
        normalize_lookup(title)
        for item in support_items
        for title in (
            str(item.get("name") or "").strip(),
            str(dict(item.get("systems_ref") or {}).get("title") or "").strip(),
        )
        if normalize_lookup(title)
    }
    by_page_ref: dict[str, dict[str, Any]] = {}
    by_title: dict[str, dict[str, Any]] = {}
    for record in list(campaign_page_records or []):
        page_ref, section, title, metadata = _campaign_page_record_parts(record)
        title_key = normalize_lookup(title)
        if section != CAMPAIGN_ITEMS_SECTION:
            continue
        if page_ref not in active_page_refs and title_key not in active_titles:
            continue
        support = (
            _build_campaign_item_page_support(
                record,
                weapon_profiles=dict(targeted_catalog.get("phb_weapon_profiles") or {}),
            )
            if not isinstance(record, dict)
            else None
        )
        if support is None:
            support_metadata = {
                key: deepcopy(value)
                for key, value in metadata.items()
                if key in _CAMPAIGN_ITEM_PAGE_SUPPORT_METADATA_KEYS
                and value not in (None, "", [], {})
            }
            support = (
                {
                    "page_ref": page_ref,
                    "title": title,
                    "metadata": support_metadata,
                }
                if support_metadata
                else None
            )
        if support is None:
            continue
        if page_ref and page_ref not in by_page_ref:
            by_page_ref[page_ref] = support
        if title_key and title_key not in by_title:
            by_title[title_key] = support
    targeted_catalog["systems_source_generation"] = source_generation
    targeted_catalog["campaign_item_support_by_page_ref"] = by_page_ref
    targeted_catalog["campaign_item_support_by_title"] = by_title
    return targeted_catalog


_CAMPAIGN_ITEM_CLASSIFICATION_RARITY_PATTERN = re.compile(
    r"\b(very rare|legendary|artifact|uncommon|common|rare)\b",
    re.IGNORECASE,
)
_CAMPAIGN_ITEM_CLASSIFICATION_WEAPON_PATTERN = re.compile(
    r"\bweapon(?:\s*\(([^)]+)\)|\s*,\s*([^,]+))",
    re.IGNORECASE,
)
_CAMPAIGN_ITEM_BODY_WEAPON_PATTERNS = (
    re.compile(r"\bcan be wielded as (?:an? )?(?:\+\d+\s+)?magic ([a-z][a-z' -]+?)(?: that| which| with|[.,])", re.IGNORECASE),
    re.compile(r"\bcan be used as (?:an? )?(?:\+\d+\s+)?magic ([a-z][a-z' -]+?)(?: that| which| with|[.,])", re.IGNORECASE),
    re.compile(r"\bfunctions as (?:an? )?(?:\+\d+\s+)?magic ([a-z][a-z' -]+?)(?: that| which| with|[.,])", re.IGNORECASE),
)
_CAMPAIGN_ITEM_SHARED_WEAPON_BONUS_PATTERNS = (
    re.compile(r"\+(\d+)\s+bonus to attack and damage rolls", re.IGNORECASE),
    re.compile(r"\+(\d+)\s+bonus to attack rolls and damage rolls", re.IGNORECASE),
)
_CAMPAIGN_ITEM_ATTACK_BONUS_PATTERN = re.compile(r"\+(\d+)\s+bonus to attack rolls", re.IGNORECASE)
_CAMPAIGN_ITEM_DAMAGE_BONUS_PATTERN = re.compile(r"\+(\d+)\s+bonus to damage rolls", re.IGNORECASE)
_CAMPAIGN_ITEM_PAGE_SUPPORT_METADATA_KEYS = (
    "ability_score_minimums",
    "attack_reminder_rules",
    "attunement",
    "base_item",
    "bonus_weapon",
    "bonus_weapon_attack",
    "bonus_weapon_damage",
    "defensive_rules",
    "item_use_actions",
    "rarity",
    "resource_template_bonuses",
    "spell_support",
    "spellcasting_modifiers",
    "spell_property_modifiers",
    "weapon_extra_damage",
)


def _attach_campaign_item_page_support(
    item_catalog: dict[str, Any] | None,
    campaign_page_records: list[Any] | None,
) -> dict[str, Any]:
    resolved_catalog = dict(item_catalog or _build_item_catalog([]))
    by_page_ref = dict(resolved_catalog.get("campaign_item_support_by_page_ref") or {})
    by_title = dict(resolved_catalog.get("campaign_item_support_by_title") or {})
    weapon_profiles = dict(resolved_catalog.get("phb_weapon_profiles") or _load_phb_weapon_profiles())
    for page_record in list(campaign_page_records or []):
        support = _build_campaign_item_page_support(page_record, weapon_profiles=weapon_profiles)
        if support is None:
            continue
        page_ref = str(support.get("page_ref") or "").strip()
        title_key = normalize_lookup(str(support.get("title") or "").strip())
        if page_ref and page_ref not in by_page_ref:
            by_page_ref[page_ref] = support
        if title_key and title_key not in by_title:
            by_title[title_key] = support
    resolved_catalog["campaign_item_support_by_page_ref"] = by_page_ref
    resolved_catalog["campaign_item_support_by_title"] = by_title
    return resolved_catalog


def _build_campaign_item_page_support(
    page_record: Any,
    *,
    weapon_profiles: dict[str, dict[str, Any]],
) -> dict[str, Any] | None:
    page = getattr(page_record, "page", None)
    page_ref = str(getattr(page_record, "page_ref", "") or "").strip()
    title = str(getattr(page, "title", "") or "").strip()
    section = str(getattr(page, "section", "") or "").strip()
    if not page_ref or not title or section != CAMPAIGN_ITEMS_SECTION:
        return None
    metadata = _build_campaign_item_support_metadata(
        title,
        str(getattr(page_record, "body_markdown", "") or ""),
        weapon_profiles=weapon_profiles,
    )
    page_support_metadata = _campaign_item_page_support_metadata(page_record)
    if page_support_metadata:
        metadata = _merge_campaign_item_support_metadata(metadata, page_support_metadata)
    if not metadata:
        return None
    return {
        "page_ref": page_ref,
        "title": title,
        "metadata": metadata,
    }


def _build_campaign_item_support_metadata(
    title: str,
    body_markdown: str,
    *,
    weapon_profiles: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    lines = [str(line or "").strip() for line in str(body_markdown or "").splitlines() if str(line or "").strip()]
    classification_line = ""
    for line in lines:
        if line.startswith("*") and line.endswith("*"):
            classification_line = line.strip("*").strip()
            break
    if not classification_line and lines:
        classification_line = lines[0]

    metadata: dict[str, Any] = {}
    if classification_line:
        rarity_match = _CAMPAIGN_ITEM_CLASSIFICATION_RARITY_PATTERN.search(classification_line)
        if rarity_match is not None:
            metadata["rarity"] = rarity_match.group(1).strip().lower()
        if "requires attunement" in classification_line.lower():
            metadata["attunement"] = classification_line
        weapon_match = _CAMPAIGN_ITEM_CLASSIFICATION_WEAPON_PATTERN.search(classification_line)
        if weapon_match is not None:
            base_weapon = _resolve_campaign_item_weapon_title(
                weapon_match.group(1) or weapon_match.group(2) or "",
                weapon_profiles=weapon_profiles,
            )
            if base_weapon:
                metadata["base_item"] = base_weapon

    body_text = " ".join(lines)
    if "attunement" not in metadata and "requires attunement" in body_text.lower():
        metadata["attunement"] = "requires attunement"
    if "base_item" not in metadata:
        for pattern in _CAMPAIGN_ITEM_BODY_WEAPON_PATTERNS:
            match = pattern.search(body_text)
            if match is None:
                continue
            base_weapon = _resolve_campaign_item_weapon_title(match.group(1) or "", weapon_profiles=weapon_profiles)
            if base_weapon:
                metadata["base_item"] = base_weapon
                break

    shared_bonus_match = None
    for pattern in _CAMPAIGN_ITEM_SHARED_WEAPON_BONUS_PATTERNS:
        shared_bonus_match = pattern.search(body_text)
        if shared_bonus_match is not None:
            break
    if shared_bonus_match is not None:
        metadata["bonus_weapon"] = int(shared_bonus_match.group(1) or 0)
        return metadata

    attack_bonus_match = _CAMPAIGN_ITEM_ATTACK_BONUS_PATTERN.search(body_text)
    if attack_bonus_match is not None:
        metadata["bonus_weapon_attack"] = int(attack_bonus_match.group(1) or 0)
    damage_bonus_match = _CAMPAIGN_ITEM_DAMAGE_BONUS_PATTERN.search(body_text)
    if damage_bonus_match is not None:
        metadata["bonus_weapon_damage"] = int(damage_bonus_match.group(1) or 0)
    return metadata


def _campaign_item_page_support_metadata(page_record: Any) -> dict[str, Any]:
    metadata = dict(getattr(page_record, "metadata", {}) or {})
    support_metadata: dict[str, Any] = {}
    for key in _CAMPAIGN_ITEM_PAGE_SUPPORT_METADATA_KEYS:
        value = metadata.get(key)
        if value is None or value == "" or value == [] or value == {}:
            continue
        support_metadata[key] = deepcopy(value)
    return support_metadata


def _campaign_item_special_effect_metadata(title: str) -> dict[str, Any]:
    return {}


def _merge_campaign_item_support_metadata(
    base_metadata: dict[str, Any],
    extra_metadata: dict[str, Any] | None,
) -> dict[str, Any]:
    merged = dict(base_metadata or {})
    for key, value in dict(extra_metadata or {}).items():
        if value is None or value == "" or value == [] or value == {}:
            continue
        if key in {
            "spell_support",
            "defensive_rules",
            "resource_template_bonuses",
            "attack_reminder_rules",
            "item_use_actions",
        }:
            merged[key] = [
                dict(item or {}) if isinstance(item, dict) else item
                for item in list(merged.get(key) or [])
            ] + [
                dict(item or {}) if isinstance(item, dict) else item
                for item in list(value or [])
            ]
            continue
        if key == "ability_score_minimums":
            merged[key] = {
                **{
                    normalize_lookup(ability_key): int(minimum)
                    for ability_key, minimum in dict(merged.get(key) or {}).items()
                    if normalize_lookup(ability_key) in ABILITY_KEYS
                },
                **{
                    normalize_lookup(ability_key): int(minimum)
                    for ability_key, minimum in dict(value or {}).items()
                    if normalize_lookup(ability_key) in ABILITY_KEYS
                },
            }
            continue
        merged[key] = deepcopy(value)
    return merged


def _resolve_campaign_item_weapon_title(
    raw_value: Any,
    *,
    weapon_profiles: dict[str, dict[str, Any]],
) -> str:
    profiles_by_norm = {
        normalize_lookup(title): str(title or "").strip()
        for title in list(weapon_profiles.keys())
        if str(title or "").strip()
    }
    for candidate_key in _merge_name_candidates(raw_value):
        title = profiles_by_norm.get(candidate_key)
        if title:
            return title
    return ""


def _spell_catalog_indices(spell_entries, field=getattr):
    def unique_index(key_builder):
        candidates = defaultdict(list)
        for entry in spell_entries:
            key = str(key_builder(entry) or "").strip()
            if key:
                candidates[key].append(entry)
        return {key: rows[0] for key, rows in candidates.items() if len(rows) == 1}
    by_key = unique_index(lambda entry: field(entry, "entry_key"))
    by_slug = unique_index(lambda entry: field(entry, "slug"))
    by_title = unique_index(lambda entry: normalize_lookup(field(entry, "title")))
    return {"by_entry_key": by_key, "by_title": by_title, "by_slug": by_slug}


def _spell_catalog_auxiliary():
    return {"phb_level_one_lists": _load_phb_level_one_spell_lists()}


def _build_spell_catalog(spell_entries: list[SystemsEntryRecord]) -> dict[str, Any]:
    indices = _spell_catalog_indices(spell_entries)
    return {"entries": list(spell_entries), **indices, **_spell_catalog_auxiliary()}


def _build_feat_catalog(feat_entries: list[SystemsEntryRecord]) -> dict[str, Any]:
    by_slug: dict[str, SystemsEntryRecord] = {}
    by_value: dict[str, SystemsEntryRecord] = {}
    for entry in feat_entries:
        slug = str(entry.slug or "").strip()
        if slug and slug not in by_slug:
            by_slug[slug] = entry
        for candidate in (_entry_selection_value(entry), _entry_page_ref(entry), slug):
            clean_candidate = str(candidate or "").strip()
            if clean_candidate and clean_candidate not in by_value:
                by_value[clean_candidate] = entry
    return {
        "entries": list(feat_entries),
        "by_slug": by_slug,
        "by_value": by_value,
    }


def _build_entry_slug_catalog(entries: list[SystemsEntryRecord]) -> dict[str, SystemsEntryRecord]:
    by_slug: dict[str, SystemsEntryRecord] = {}
    for entry in list(entries or []):
        slug = str(entry.slug or "").strip()
        if slug and slug not in by_slug:
            by_slug[slug] = entry
    return by_slug


# Default interpretation/construction recipe for the closed private read path.
# Unknown custom factories keep the ordinary APIs before new source dispatch.
_NATIVE_CATALOG_RECIPE = tuple((name, globals()[name]) for name in (
    "_build_item_catalog", "_build_spell_catalog", "_item_catalog_groups",
    "_item_catalog_indices", "_item_catalog_auxiliary", "_spell_catalog_indices",
    "_spell_catalog_auxiliary", "_attach_campaign_item_page_support",
    "_build_campaign_item_page_support", "_build_campaign_item_support_metadata",
    "_builtin_phb_item_profile_snapshots", "_freeze_builtin_profile_value",
    "_materialize_builtin_profile_value", "_load_phb_weapon_profiles",
    "_load_phb_armor_profiles", "_load_phb_level_one_spell_lists",
    "_list_campaign_enabled_entries", "_first_entries_by_builder_key",
    "_sort_entries_for_builder", "normalize_lookup",
    "_cached_builder_entry_records", "_builder_cache_get", "_builder_cache_context",
    "_builder_service_cache_identity", "_builder_static_revision_key", "_bind_revision_key",
))
