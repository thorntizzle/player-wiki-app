from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from .campaign_visibility import is_valid_visibility, normalize_visibility_choice
from .committed_publication import read_snapshot
from .systems_access import (
    CampaignIndexSource, CampaignSourceBrowse, filter_accessible_systems_entries, read_campaign_index_sources,
)
from .systems_custom_entry_writes import (
    index_custom_items_by_page, is_custom_campaign_source, is_selectable_campaign_source,
)
from .systems_labels import (
    SYSTEMS_ENTRY_TYPE_LABELS, SYSTEMS_SOURCE_INDEX_HIDDEN_ENTRY_TYPES,
    systems_entry_type_label, systems_entry_type_sort_key,
)
from .systems_models import (
    CampaignEntryOverrideRecord, RulesReferenceEntry, SystemsEntryRecord, SystemsImportRunRecord, SystemsSearchEntry,
)

if TYPE_CHECKING:
    from .systems_service import CampaignSourceState, SystemsService


@dataclass(frozen=True, slots=True)
class SystemsManagementCatalog:
    source_states: list[CampaignSourceState]
    custom_sources: list[tuple[CampaignSourceState, str, list[SystemsEntryRecord]]]
    source_entry_counts: dict[str, int]
    owned_entries: dict[str, SystemsEntryRecord]
    entry_overrides: list[tuple[CampaignEntryOverrideRecord, SystemsEntryRecord, str]]
    item_entries_by_page: dict[str, SystemsEntryRecord]
    import_sources: list[CampaignSourceState]
    import_runs: list[SystemsImportRunRecord]


@read_snapshot
def read_systems_management_catalog(campaign_slug: str, systems_service: SystemsService) -> SystemsManagementCatalog:
    """Prove custom ownership before exposing management rows or summaries."""
    source_states = systems_service.list_existing_campaign_source_states(campaign_slug)
    library_slug = systems_service.get_campaign_library_slug(campaign_slug)
    canonical_source_id = systems_service.get_unambiguous_campaign_custom_source_id(campaign_slug)
    owned_by_source = systems_service.store.list_owned_campaign_custom_entries(
        campaign_slug, library_slug, canonical_source_id,
    )
    sources = {state.source.source_id: state.source for state in source_states}
    selectable = []
    custom_sources = []
    source_counts = {}
    owned_entries = {}
    import_sources = []
    source_titles = {}
    for state in source_states:
        source = state.source
        source_id = source.source_id
        if is_selectable_campaign_source(source, canonical_source_id):
            selectable.append(state)
            if not is_custom_campaign_source(source):
                source_counts[source_id] = systems_service.store.count_shared_management_entries(
                    campaign_slug, library_slug, source_id,
                )
                if source_id != "RULES":
                    import_sources.append(state)
        if is_custom_campaign_source(source) and (source_id in owned_by_source or source_id == canonical_source_id):
            entries = owned_by_source.get(source_id, [])
            title = source.title if source_id == canonical_source_id else "Custom Systems"
            custom_sources.append((state, title, entries))
            source_counts[source_id] = len(entries)
            owned_entries.update((entry.entry_key, entry) for entry in entries)
            source_titles[source_id] = title

    overrides = []
    import_runs = []
    if library_slug:
        for override in systems_service.store.list_campaign_entry_overrides(campaign_slug, library_slug):
            entry = owned_entries.get(override.entry_key) or systems_service.store.get_shared_management_entry(
                library_slug, override.entry_key,
            )
            source = sources.get(entry.source_id) if entry is not None else None
            if source is None:
                continue
            title = source_titles.get(entry.source_id, source.title)
            overrides.append((override, entry, f"{title} ({entry.source_id})"))
        import_runs = systems_service.store.list_import_runs(
            library_slug=library_slug, limit=10, source_ids=[
                state.source.source_id for state in selectable if not is_custom_campaign_source(state.source)
            ],
        )
    return SystemsManagementCatalog(
        selectable, custom_sources, source_counts, owned_entries, overrides,
        index_custom_items_by_page(owned_entries.values()), import_sources, import_runs,
    )


@read_snapshot
def read_systems_entry_override_picker(
    campaign, systems_service: SystemsService, *, query: str, source_id: str, entry_key: str,
) -> tuple[SystemsManagementCatalog, dict[str, object]]:
    from .auth import campaign_systems_browse_access, prepare_campaign_systems_entry_access

    campaign_slug = campaign.slug
    catalog = read_systems_management_catalog(campaign_slug, systems_service)
    source_labels = {
        state.source.source_id: f"{state.source.title} ({state.source.source_id})"
        for state in catalog.source_states
    }
    query = query.strip()[:120]
    source_id = source_id.strip()
    picker = {
        "query": query,
        "source_id": source_id if source_id in source_labels else "",
        "sources": source_labels,
        "searched": bool(query or source_id),
        "results": [],
        "has_more": False,
        "selected": None,
        "selection_missing": bool(entry_key),
        "editable_saved_keys": set(),
    }
    if not (query or source_id or entry_key or catalog.entry_overrides):
        return catalog, picker

    visible_to, can_manage = campaign_systems_browse_access(campaign_slug)
    if not can_manage:
        return catalog, picker
    can_read_entry = prepare_campaign_systems_entry_access(campaign_slug, campaign)

    def choice(entry, label, *, visibility="", enabled=None):
        return {
            "key": entry.entry_key,
            "title": entry.title,
            "source_id": entry.source_id,
            "source_label": label,
            "type_label": systems_entry_type_label(entry.entry_type),
            "visibility": visibility,
            "enablement": "" if enabled is None else "enabled" if enabled else "disabled",
        }

    states = {state.source.source_id: state for state in catalog.source_states}
    states.update((state.source.source_id, state) for state, _, _ in catalog.custom_sources)
    saved = {}
    for override, entry, label in catalog.entry_overrides:
        state = states.get(entry.source_id)
        if state is None:
            continue
        visibility = override.visibility_override or systems_service.default_source_entry_visibility(
            state, entry.entry_type,
        )
        effective_visibility = systems_service.clamp_visibility_for_source(state.source, visibility)
        if effective_visibility in visible_to:
            stored_visibility = normalize_visibility_choice(override.visibility_override or "")
            if override.visibility_override and not is_valid_visibility(stored_visibility):
                stored_visibility = effective_visibility
            saved[entry.entry_key] = choice(
                entry, label, visibility=stored_visibility, enabled=override.is_enabled_override,
            )
    picker["editable_saved_keys"] = set(saved)

    if entry_key:
        selected = saved.get(entry_key)
        if selected is None:
            management = systems_service.get_management_entry_for_campaign(campaign_slug, entry_key)
            if management is not None:
                entry, state, _ = management
                if can_read_entry(entry.slug):
                    label = source_labels.get(entry.source_id, state.source.title)
                    selected = choice(entry, label)
        if selected is not None:
            picker.update(selected=selected, selection_missing=False)
            return catalog, picker

    if not picker["searched"] or source_id and source_id not in source_labels:
        return catalog, picker
    search_limit = 40
    entries = systems_service.search_entries_for_campaign(
        campaign_slug, query=query, include_source_ids=[source_id] if source_id else list(source_labels),
        limit=search_limit, visible_to=visible_to,
    )
    matches = {
        entry.entry_key: choice(entry, source_labels[entry.source_id])
        for entry in entries
        if can_read_entry(entry.slug) and systems_service.classify_management_entry(campaign_slug, entry) is not None
    }
    terms = query.casefold().split()
    for key, row in saved.items():
        if (not source_id or row["source_id"] == source_id) and all(term in row["title"].casefold() for term in terms):
            matches[key] = row
    choices = sorted(matches.values(), key=lambda row: (row["title"].casefold(), row["source_label"], row["key"]))
    display_limit = 25
    picker.update(results=choices[:display_limit], has_more=len(choices) > display_limit or len(entries) == search_limit)
    return catalog, picker


@read_snapshot
def read_systems_source_policy_rows(campaign_slug: str, systems_service: SystemsService):
    states = systems_service.list_existing_campaign_source_states(campaign_slug)
    canonical_source_id = systems_service.get_unambiguous_campaign_custom_source_id(campaign_slug)
    rows = []
    for state in states:
        if not is_selectable_campaign_source(state.source, canonical_source_id):
            continue
        count = 0
        if is_custom_campaign_source(state.source):
            count = systems_service.store.count_owned_campaign_custom_entries(
                campaign_slug, state.source.library_slug, canonical_source_id, state.source.source_id,
            )
        elif state.is_enabled:
            count = systems_service.store.count_shared_management_entries(
                campaign_slug, state.source.library_slug, state.source.source_id,
            )
        rows.append((state, count))
    return rows


def present_rules_reference_result(entry: SystemsEntryRecord | RulesReferenceEntry) -> dict[str, object]:
    metadata = dict(entry.metadata or {})
    reference_scope = ""
    if entry.entry_type == "book":
        scope_parts = [str(metadata.get("section_label") or "").strip()]
        chapter_title = str(metadata.get("chapter_title") or "").strip()
        if chapter_title and chapter_title != entry.title:
            scope_parts.append(chapter_title)
        reference_scope = " | ".join(part for part in scope_parts if part)
    elif entry.entry_type == "rule":
        facets = [
            str(value).strip()
            for value in list(metadata.get("rule_facets") or [])
            if str(value).strip()
        ]
        aliases = [
            str(value).strip()
            for value in list(metadata.get("aliases") or [])
            if str(value).strip()
        ]
        summary_values = facets or aliases
        if summary_values:
            reference_scope = ", ".join(summary_values[:3])
    return {
        "title": entry.title,
        "entry_type": entry.entry_type,
        "entry_type_label": SYSTEMS_ENTRY_TYPE_LABELS.get(
            entry.entry_type,
            entry.entry_type.replace("_", " ").title(),
        ),
        "source_id": entry.source_id,
        "slug": entry.slug,
        "reference_scope": reference_scope,
    }


@dataclass(frozen=True, slots=True)
class SystemsIndexPresentation:
    cards: list[CampaignIndexSource]
    query: str
    search_results: list[SystemsSearchEntry] | list[SystemsEntryRecord]
    reference_query: str
    reference_results: list[dict[str, object]]
    has_global_reference_search: bool
    source_only_cards: list[CampaignIndexSource]
    can_manage: bool


def present_systems_index(
    campaign_slug: str, *, systems_service: SystemsService, query: str, reference_query: str,
    api_source_cards: bool = False,
) -> SystemsIndexPresentation:
    from .auth import campaign_systems_search_visibilities, can_access_campaign_systems_entry

    search_query = query.strip()
    browse = read_campaign_index_sources(
        campaign_slug, systems_service=systems_service, api_source_cards=api_source_cards,
        reference_query=reference_query, search_query=search_query,
    )
    cards = browse.sources
    general_results = browse.search_results
    if general_results is None:
        general_results = filter_accessible_systems_entries(
            campaign_slug,
            systems_service.search_entries_for_campaign(
                campaign_slug, query=search_query, limit=250,
                include_source_ids=[card.state.source.source_id for card in cards],
                visible_to=campaign_systems_search_visibilities(campaign_slug),
            ),
            can_access_campaign_systems_entry=can_access_campaign_systems_entry, limit=250,
        ) if search_query else []
    global_ids = [
        card.state.source.source_id
        for card in cards if card.has_reference_entries and card.reference_scope == "global"
    ]
    source_only_cards = [
        card for card in cards
        if card.has_reference_entries and card.reference_scope == "source_only"
    ]
    rules_query = reference_query.strip()
    rule_results = browse.reference_results
    if rule_results is None:
        rule_results = filter_accessible_systems_entries(
            campaign_slug,
            systems_service.search_rules_reference_entries_for_campaign(
                campaign_slug, query=rules_query, include_source_ids=global_ids, limit=None,
            ),
            can_access_campaign_systems_entry=can_access_campaign_systems_entry, limit=100,
        ) if rules_query else []
    return SystemsIndexPresentation(
        cards, search_query, general_results, rules_query,
        [present_rules_reference_result(entry) for entry in rule_results],
        bool(global_ids), source_only_cards, browse.can_manage,
    )


@dataclass(frozen=True, slots=True)
class SourceEntryGroups:
    visible: list[dict[str, object]]
    entry_count: int
    browsable_entry_count: int
    hidden_entry_count: int
    hidden_entry_types: list[str]


def present_source_entry_groups(counts: dict[str, int]) -> SourceEntryGroups:
    visible = []
    hidden_types = []
    hidden_count = 0
    for kind in sorted(counts, key=systems_entry_type_sort_key):
        count = counts[kind]
        if kind in SYSTEMS_SOURCE_INDEX_HIDDEN_ENTRY_TYPES:
            hidden_count += count
            hidden_types.append(kind)
        else:
            visible.append({"entry_type": kind, "label": systems_entry_type_label(kind), "count": count})
    total = sum(counts.values())
    return SourceEntryGroups(visible, total, total - hidden_count, hidden_count, hidden_types)


@dataclass(frozen=True, slots=True)
class SourceDetailPresentation:
    groups: SourceEntryGroups
    has_reference_search: bool
    reference_search_meta: str
    reference_scope_note: str
    reference_results: list[dict[str, object]]
    book_policy_note: str


_REFERENCE_META = {
    frozenset({"book", "rule"}): (
        "Searches only this source's book chapters and rules entries using curated metadata "
        "like chapter labels, section headings, aliases, formulas, and rule facets. "
        "It does not search full entry body text."
    ),
    frozenset({"book"}): (
        "Searches only this source's book chapters using curated metadata like chapter labels "
        "and section headings. It does not search full entry body text."
    ),
    frozenset({"rule"}): (
        "Searches only this source's rules entries using curated metadata like aliases, formulas, "
        "and rule facets. It does not search full entry body text."
    ),
}


def present_source_detail(
    browse: CampaignSourceBrowse, *, systems_service: SystemsService, show_book_policy: bool,
) -> SourceDetailPresentation:
    state = browse.state
    reference_scope = systems_service.get_rules_reference_search_scope_for_source(state.source)
    scope_note = (
        "This DM-heavy source keeps chapter browse and rules-reference metadata search on this "
        "source page instead of surfacing those chapter matches in the landing-page Rules "
        "Reference Search."
        if browse.reference_types and reference_scope == "source_only" else ""
    )
    return SourceDetailPresentation(
        groups=present_source_entry_groups(browse.counts),
        has_reference_search=bool(browse.reference_types),
        reference_search_meta=_REFERENCE_META.get(browse.reference_types, ""),
        reference_scope_note=scope_note,
        reference_results=[present_rules_reference_result(entry) for entry in browse.reference_results],
        book_policy_note=(
            systems_service.get_book_entry_policy_note_for_source(state.source)
            if show_book_policy else ""
        ),
    )
