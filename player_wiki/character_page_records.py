from __future__ import annotations

from collections.abc import Callable, Iterable
from copy import deepcopy
from typing import Any

from ._native_read_policy import (
    _capture_class_recipe, _capture_function_recipe, _class_recipe_matches, _function_recipe_matches,
)
from .campaign_page_store import CampaignPageRecord, _native_page_record_mapping, _stock_page_memo_providers
from .repository import normalize_lookup


_COPY_COMBAT_PAGE_RECORDS = deepcopy
_COMBAT_PAGE_RECORD = _capture_class_recipe(
    CampaignPageRecord, functions=("__init__",), slots=True,
    inherited=("__new__", "__getattribute__", "__setattr__", "__getstate__", "__reduce__", "__reduce_ex__"),
    absent=("__getattr__", "__deepcopy__", "__getnewargs__", "__getnewargs_ex__", "__dict__", "__setstate__"),
)


def _normalized_sections(sections: Iterable[str] | None) -> frozenset[str]:
    return frozenset(str(section or "").strip() for section in sections or () if str(section or "").strip())


def _committed_visible_records(
    page_store: Any, campaign_slug: str, *, include_body: bool, builder_sections=None,
) -> list[Any]:
    """Select config, page proofs, and projections in one short SQLite read view."""
    from .character_source_reads import phase_of
    phase = phase_of(page_store)
    if phase is not None:
        if campaign_slug != phase.owner.campaign_slug:
            from .character_source_reads import SourceReadConflict
            raise SourceReadConflict("Cross-campaign Character page selection.")
        return phase.page_records(include_body=include_body, sections=builder_sections)
    from . import committed_publication as publication
    from .committed_publication import (
        CommittedSourceConflict, committed_campaign_page_basis, compact_combat_source_snapshot, _MAPPER_STAMP_PROVIDERS,
        _page_batch_supported, _page_row_facts, _stock_page_rows_supported,
        character_authoring_request,
        config, current, page_rows, read_snapshot,
    )
    from flask import request
    from .character_reconstruction_inputs import current_input_scope
    from .db import get_db
    from .models import page_sort_key
    from .repository_store import _stock_wiki_graph_providers

    mapper = getattr(page_store, "_map_record", None)
    if not callable(mapper):
        mapper = getattr(getattr(page_store, "page_store", None), "_map_record", None)
    if not callable(mapper):
        raise CommittedSourceConflict("Committed Character page projection is unavailable.")

    @read_snapshot
    def select() -> list[Any]:
        connection = get_db()

        def stock_reusable_pages():
            return (current_input_scope() is None
                    and deepcopy is _COPY_COMBAT_PAGE_RECORDS and _native_page_record_mapping(page_store)
                    and _class_recipe_matches(_COMBAT_PAGE_RECORD)
                    and _stock_page_memo_providers(page_store) and _stock_page_rows_supported(campaign_slug, connection)
                    and _stock_wiki_graph_providers()
                    and all(vars(publication).get(name) is provider for name, provider in _MAPPER_STAMP_PROVIDERS))

        def reusable_snapshot():
            proof = compact_combat_source_snapshot(connection) if include_body and builder_sections is None else None
            return proof if proof is not None and stock_reusable_pages() else None

        settings_source, settings = config(campaign_slug)
        proof = reusable_snapshot()
        if proof is not None and proof.character_pages is not None:
            saved_store, saved_slug, records = proof.character_pages
            if saved_store is page_store and saved_slug == campaign_slug:
                return deepcopy(records)
        authoring = character_authoring_request(campaign_slug)
        authoring_basis = None
        if authoring and include_body and builder_sections is None and stock_reusable_pages():
            # The snapshot proves the same committed sources even when the next
            # read runs inside a publication reservation. No authority is kept.
            authoring_basis = committed_campaign_page_basis(campaign_slug, connection)
            saved = getattr(request, "_cpw_authoring_character_pages", None)
            if (authoring_basis is not None and saved is not None and saved[0] is page_store
                    and saved[1] == authoring_basis):
                return deepcopy(saved[2])
        sections = (builder_sections if builder_sections is not None
                    and _native_page_record_mapping(page_store)
                    and _stock_page_rows_supported(campaign_slug, connection) else None)
        batched = (authoring and _native_page_record_mapping(page_store)
                   and _page_batch_supported(campaign_slug, connection)
                   and _stock_page_rows_supported(campaign_slug, connection))
        facts = _page_row_facts(campaign_slug, connection=connection) if batched else (
            (row, None) for row in page_rows(campaign_slug)
        )
        records = []
        for row, source in facts:
            # Stock committed projections already prove the mapped section.
            if sections is not None and str(row["section"] or "").strip() not in sections:
                continue
            record = mapper(row, include_body=include_body)
            page = getattr(record, "page", None)
            if (page is None or not page.published or page.is_deprecated_wiki_overview
                    or page.reveal_after_session > int(settings.get("current_session", 0))):
                continue
            if not batched:
                source = current(campaign_slug, "page", record.page_ref)
            if source is None:
                continue
            page.committed_revision = int(source["revision"])
            page.committed_config_revision = int(settings_source["revision"])
            records.append(record)
        records.sort(key=lambda record: (*page_sort_key(record.page), record.page_ref))
        if ((proof is not None or authoring_basis is not None) and len(records) <= 512
                and sum(len(record.body_markdown or "") for record in records) <= 4 * 1024 * 1024):
            if proof is not None and reusable_snapshot() is proof:
                proof.character_pages = page_store, campaign_slug, deepcopy(records)
            if authoring_basis is not None and stock_reusable_pages():
                request._cpw_authoring_character_pages = page_store, authoring_basis, deepcopy(records)
        return records

    return select()


def list_builder_campaign_page_records(
    page_store: Any,
    campaign_slug: str,
    campaign: Any,
    *,
    relevant_sections: Iterable[str],
) -> list[object]:
    from .committed_publication import active, character_authoring_request

    allowed_sections = _normalized_sections(relevant_sections)
    from .character_source_reads import phase_of
    phase = phase_of(page_store)
    if phase is not None or active():
        narrow = phase is not None or character_authoring_request(campaign_slug)
        return [record for record in _committed_visible_records(
                    page_store, campaign_slug, include_body=False,
                    builder_sections=allowed_sections if narrow else None,
                )
                if str(record.page.section or "").strip() in allowed_sections]
    return [
        page_record
        for page_record in page_store.list_page_records(campaign_slug)
        if campaign.is_page_visible(page_record.page)
        and str(page_record.page.section or "").strip() in allowed_sections
    ]


def list_visible_character_page_records(
    page_store: Any,
    campaign_slug: str,
    campaign: Any,
    *,
    include_body: bool = True,
    excluded_sections: Iterable[str] | None = None,
) -> list[object]:
    from .committed_publication import active

    ignored_sections = _normalized_sections(excluded_sections)
    from .character_source_reads import phase_of
    phase = phase_of(page_store)
    if phase is not None or active():
        return [record for record in _committed_visible_records(page_store, campaign_slug, include_body=include_body)
                if str(record.page.section or "").strip() not in ignored_sections]
    return [
        page_record
        for page_record in page_store.list_page_records(campaign_slug, include_body=include_body)
        if getattr(page_record, "page", None) is not None
        and campaign.is_page_visible(page_record.page)
        and str(page_record.page.section or "").strip() not in ignored_sections
    ]


def list_character_source_page_records(
    page_store: Any,
    campaign_slug: str,
    campaign: Any,
    *,
    visible_page_reader: Callable[..., list[object]],
) -> list[object]:
    """Apply the Character source policy using the transport's visible page reader."""
    return visible_page_reader(
        page_store,
        campaign_slug,
        campaign,
        include_body=True,
        excluded_sections={"Sessions"},
    )


_STOCK_CHARACTER_PAGE_READERS = tuple(
    (name, _capture_function_recipe(globals()[name]))
    for name in ("list_character_source_page_records", "list_visible_character_page_records",
                 "_committed_visible_records")
)


def native_character_page_source_reader(page_store, *, source_reader, visible_reader):
    """Recognize the actual provider before reusing completed detail work."""
    return (
        _native_page_record_mapping(page_store)
        and source_reader is list_character_source_page_records
        and visible_reader is list_visible_character_page_records
        and all(_function_recipe_matches(recipe, globals().get(name))
                for name, recipe in _STOCK_CHARACTER_PAGE_READERS)
    )


_ACTIVE_ITEM_BODY_SECTIONS = frozenset(
    {
        "shell",
        "overview",
        "spellcasting",
        "resources",
        "features",
        "abilities_skills",
    }
)
_ALL_CARRIED_ITEM_BODY_SECTIONS = frozenset(
    {"quick", "equipment", "inventory"}
)


def _page_ref(value: Any) -> str:
    if isinstance(value, dict):
        return str(
            value.get("page_ref")
            or value.get("slug")
            or value.get("page_slug")
            or ""
        ).strip()
    return str(value or "").strip()


def _normalized_page_ref(value: Any) -> str:
    normalized = _page_ref(value).replace("\\", "/").strip().strip("/")
    if normalized.lower().endswith(".md"):
        normalized = normalized[:-3]
    return normalized.casefold()


def _record_ref_aliases(record: Any) -> frozenset[str]:
    page = getattr(record, "page", None)
    return frozenset(
        ref
        for raw_ref in (
            getattr(record, "page_ref", ""),
            getattr(page, "route_slug", ""),
        )
        if (ref := _normalized_page_ref(raw_ref))
    )


def _definition_page_refs(values: Iterable[Any]) -> set[str]:
    return {
        normalized
        for value in values
        if isinstance(value, dict)
        and (normalized := _normalized_page_ref(value.get("page_ref")))
    }


def _inventory_ref(value: dict[str, Any]) -> str:
    return str(value.get("catalog_ref") or value.get("id") or "").strip()


def _effective_inventory_items(definition: Any, state: dict[str, Any]) -> list[dict[str, Any]]:
    state_items = [
        dict(value)
        for value in list(dict(state or {}).get("inventory") or [])
        if isinstance(value, dict)
    ]
    state_by_ref = {
        item_ref: item
        for item in state_items
        if (item_ref := _inventory_ref(item))
    }
    effective: list[dict[str, Any]] = []
    matched_state_refs: set[str] = set()
    for raw_item in list(getattr(definition, "equipment_catalog", None) or []):
        item = dict(raw_item or {}) if isinstance(raw_item, dict) else {}
        item_ref = _inventory_ref(item)
        state_item = dict(state_by_ref.get(item_ref) or {}) if item_ref else {}
        if item_ref and state_item:
            matched_state_refs.add(item_ref)
        merged = {**item, **state_item}
        if not merged.get("name"):
            merged["name"] = item.get("name")
        if not merged.get("page_ref"):
            merged["page_ref"] = item.get("page_ref")
        if not merged.get("systems_ref"):
            merged["systems_ref"] = item.get("systems_ref")
        if "quantity" not in merged:
            merged["quantity"] = item.get("default_quantity", 0)
        effective.append(merged)

    for state_item in state_items:
        item_ref = _inventory_ref(state_item)
        if item_ref and item_ref in matched_state_refs:
            continue
        effective.append(dict(state_item))
    return effective


def _item_is_carried(item: dict[str, Any]) -> bool:
    try:
        return int(item.get("quantity") or item.get("default_quantity") or 0) > 0
    except (TypeError, ValueError):
        return False


def _item_is_active(item: dict[str, Any]) -> bool:
    return _item_is_carried(item) and bool(
        item.get("is_equipped") or str(item.get("weapon_wield_mode") or "").strip()
    )


def _matching_ref_indexes(
    campaign_page_records: list[Any],
    normalized_ref: str,
) -> list[int]:
    return [
        index
        for index, record in enumerate(campaign_page_records)
        if normalized_ref in _record_ref_aliases(record)
    ]


def _matching_item_title_indexes(
    campaign_page_records: list[Any],
    normalized_title: str,
) -> list[int]:
    return [
        index
        for index, record in enumerate(campaign_page_records)
        if str(getattr(getattr(record, "page", None), "section", "") or "").strip()
        == "Items"
        and normalize_lookup(
            str(getattr(getattr(record, "page", None), "title", "") or "").strip()
        )
        == normalized_title
    ]


def _item_title_candidates(item: dict[str, Any]) -> tuple[str, ...]:
    systems_ref = (
        dict(item.get("systems_ref") or {})
        if isinstance(item.get("systems_ref"), dict)
        else {}
    )
    candidates: list[str] = []
    for title in (item.get("name"), systems_ref.get("title")):
        normalized_title = normalize_lookup(str(title or "").strip())
        if normalized_title and normalized_title not in candidates:
            candidates.append(normalized_title)
    return tuple(candidates)


def _resolve_item_body_candidate_index(
    item: dict[str, Any],
    campaign_page_records: list[Any],
) -> int | None:
    normalized_ref = _normalized_page_ref(item.get("page_ref"))
    if normalized_ref:
        direct_candidates = _matching_ref_indexes(
            campaign_page_records,
            normalized_ref,
        )
        if len(direct_candidates) == 1:
            return direct_candidates[0]

    for normalized_title in _item_title_candidates(item):
        title_candidates = _matching_item_title_indexes(
            campaign_page_records,
            normalized_title,
        )
        if len(title_candidates) == 1:
            return title_candidates[0]
    return None


def materialize_dnd_character_read_page_records(
    page_store: Any,
    campaign_slug: str,
    campaign_page_records: list[Any],
    definition: Any,
    state: dict[str, Any] | None = None,
    *,
    section: str,
    campaign: Any | None = None,
) -> list[object]:
    """Load only bodies that the selected DND sheet section can consume.

    Direct refs and item-title fallbacks must resolve to exactly one metadata
    record. Ambiguous candidates retain metadata-only records instead of
    selecting an arbitrary campaign body.
    """

    from .committed_publication import active, config, current, page_row, read_snapshot

    from .character_source_reads import phase_of
    phase = phase_of(page_store)
    if phase is not None:
        actual = phase.page_records(include_body=False)
        from .character_source_reads import SourceReadConflict
        basis = {record.page_ref: record for record in actual}
        for record in campaign_page_records:
            current_record = basis.get(record.page_ref)
            if current_record is None:
                raise SourceReadConflict("Supplied Character pages differ from the source view.")
            phase.bind_page_record(record)
        return _materialize_dnd_character_read_page_records(
            page_store, campaign_slug, campaign_page_records, definition, state,
            section=section, campaign=None, committed=True)
    if active():
        @read_snapshot
        def materialize_committed() -> list[object]:
            settings_source, settings = config(campaign_slug)
            for record in campaign_page_records:
                page = getattr(record, "page", None)
                if (page is None or page.committed_config_revision != settings_source["revision"]
                        or not page.committed_revision or not page.published
                        or page.is_deprecated_wiki_overview
                        or page.reveal_after_session > int(settings.get("current_session", 0))):
                    return []
                proved = page_row(campaign_slug, record.page_ref)
                source = current(campaign_slug, "page", record.page_ref)
                if (proved is None or source is None or source["revision"] != page.committed_revision):
                    return []
            return _materialize_dnd_character_read_page_records(
                page_store, campaign_slug, campaign_page_records, definition, state,
                section=section, campaign=None, committed=True,
            )

        return materialize_committed()
    return _materialize_dnd_character_read_page_records(
        page_store, campaign_slug, campaign_page_records, definition, state,
        section=section, campaign=campaign, committed=False,
    )


def _materialize_dnd_character_read_page_records(
    page_store: Any, campaign_slug: str, campaign_page_records: list[Any],
    definition: Any, state: dict[str, Any] | None, *, section: str,
    campaign: Any | None, committed: bool,
) -> list[object]:
    from .committed_publication import current

    normalized_section = str(section or "").strip().lower()
    refs: set[str] = set()
    selected_items: list[dict[str, Any]] = []

    if normalized_section == "features":
        refs.update(_definition_page_refs(list(definition.features or [])))
    if normalized_section in {"spells", "spellcasting"}:
        spellcasting = dict(definition.spellcasting or {})
        refs.update(_definition_page_refs(list(spellcasting.get("spells") or [])))
    if normalized_section in _ACTIVE_ITEM_BODY_SECTIONS:
        effective_items = _effective_inventory_items(definition, dict(state or {}))
        selected_items = [item for item in effective_items if _item_is_active(item)]
    elif normalized_section in _ALL_CARRIED_ITEM_BODY_SECTIONS:
        effective_items = _effective_inventory_items(definition, dict(state or {}))
        selected_items = [item for item in effective_items if _item_is_carried(item)]

    matched_indexes: set[int] = set()
    for normalized_ref in refs:
        candidates = _matching_ref_indexes(campaign_page_records, normalized_ref)
        if len(candidates) == 1:
            matched_indexes.add(candidates[0])

    for item in selected_items:
        candidate_index = _resolve_item_body_candidate_index(
            item,
            campaign_page_records,
        )
        if candidate_index is not None:
            matched_indexes.add(candidate_index)

    materialized_by_index: dict[int, Any] = {}
    for index in sorted(matched_indexes):
        metadata_record = campaign_page_records[index]
        metadata_page = getattr(metadata_record, "page", None)
        if bool(getattr(metadata_page, "content_loaded", False)):
            continue
        canonical_ref = str(getattr(metadata_record, "page_ref", "") or "").strip()
        if not canonical_ref:
            continue
        full_record = page_store.get_page_record(
            campaign_slug,
            canonical_ref,
            include_body=True,
        )
        from .character_source_reads import phase_of
        phase = phase_of(page_store)
        full_source = (phase.page_source(canonical_ref) if phase is not None else
                       current(campaign_slug, "page", canonical_ref) if committed else None)
        if (
            full_record is not None
            and _normalized_page_ref(getattr(full_record, "page_ref", ""))
            == _normalized_page_ref(canonical_ref)
            and str(getattr(full_record, "updated_at", "") or "").strip()
            == str(getattr(metadata_record, "updated_at", "") or "").strip()
            and (not committed or (
                full_source is not None
                and full_source["revision"] == getattr(metadata_page, "committed_revision", None)
            ))
            and (
                campaign is None
                or (
                    getattr(full_record, "page", None) is not None
                    and campaign.is_page_visible(full_record.page)
                )
            )
        ):
            if committed:
                full_record.page.committed_revision = metadata_page.committed_revision
                full_record.page.committed_config_revision = metadata_page.committed_config_revision
            materialized_by_index[index] = full_record

    return [
        materialized_by_index.get(index, record)
        for index, record in enumerate(campaign_page_records)
    ]
