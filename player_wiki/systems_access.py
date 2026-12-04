from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from types import FunctionType, ModuleType
from typing import TYPE_CHECKING

from . import auth as auth_module
from . import systems_service as service_module
from . import systems_store as store_module
from .systems_feature_semantics import enabled_source_ids
from .systems_models import RulesReferenceEntry, SystemsEntryRecord
from .systems_service import SystemsService
from .systems_store import SystemsStore


def _provider_declarations(owner):
    return tuple(
        (name, value, value.__code__ if type(value) is FunctionType else None)
        for name, value in vars(owner).items()
        if callable(value) or type(value) in (classmethod, staticmethod, property)
    )


_SERVICE_DECLARATIONS = tuple(
    (owner, _provider_declarations(owner)) for owner in SystemsService.__mro__ if owner is not object
)
_STORE_DECLARATIONS = ((SystemsStore, _provider_declarations(SystemsStore)),)
_INDEX_PROVIDER_CLASS_NAMES = tuple(
    (owner, frozenset(vars(owner))) for owner, _ in (*_SERVICE_DECLARATIONS, *_STORE_DECLARATIONS)
)
_INDEX_PROVIDER_DECLARATIONS = (
    *_SERVICE_DECLARATIONS, *_STORE_DECLARATIONS,
    *((owner, _provider_declarations(owner)) for owner in (service_module, store_module, auth_module)),
)


if TYPE_CHECKING:
    from .models import Campaign
    from .systems_service import CampaignSourceState


def filter_accessible_systems_entries(
    campaign_slug: str,
    entries: list[object],
    *,
    can_access_campaign_systems_entry: Callable[[str, str], bool],
    limit: int | None = None,
) -> list[object]:
    accessible_entries = [
        entry
        for entry in entries
        if can_access_campaign_systems_entry(campaign_slug, str(getattr(entry, "slug", "") or ""))
    ]
    if limit is not None:
        return accessible_entries[:limit]
    return accessible_entries



SOURCE_CATEGORY_PAGE_SIZE = 200


def parse_source_category_page(value: str | None) -> int:
    if value is None:
        return 1
    if not (value.isascii() and value.isdecimal() and len(value) <= 9 and int(value) > 0):
        raise ValueError("page must be a positive integer of at most nine digits.")
    return int(value)


@dataclass(frozen=True, slots=True)
class SourceCategoryPage:
    page: int
    page_size: int
    page_count: int


@dataclass(frozen=True, slots=True)
class CampaignSourceBrowse:
    state: CampaignSourceState
    counts: dict[str, int]
    enabled_counts: dict[str, int]
    entries: list[SystemsEntryRecord]
    reference_types: frozenset[str]
    reference_results: list[RulesReferenceEntry | SystemsEntryRecord]
    campaign: Campaign | None
    can_manage: bool
    filtered_entry_count: int
    pagination: SourceCategoryPage | None


def _source_entry_visibility(systems_service, state, kind, override, defaults):
    if override:
        return systems_service.clamp_visibility_for_source(state.source, str(override))
    identity = (state.source.source_id, kind)
    if identity not in defaults:
        defaults[identity] = systems_service.default_source_entry_visibility(state, kind)
    return defaults[identity]


def _irregular_entry_visibility(campaign_slug, library_slug, slug, states, systems_service, defaults):
    # Retained whitespace aliases follow the same resolved slug and separately
    # normalized override key as the existing direct entry access path.
    store = systems_service.store
    entry = store.get_source_browse_identity_for_slug(library_slug, slug.strip())
    if entry is None:
        return None
    state = states.get(str(entry["source_id"]).strip())
    if state is None or not state.is_enabled:
        return None
    key = str(entry["entry_key"]).strip()
    enabled = store.get_campaign_entry_override(campaign_slug, key) if key else None
    if (enabled is not None and enabled.library_slug == library_slug
            and enabled.is_enabled_override is False):
        return None
    override = store.get_campaign_entry_override(campaign_slug, str(entry["entry_key"]))
    return _source_entry_visibility(
        systems_service, state, str(entry["entry_type"]), override.visibility_override if override else None, defaults,
    )


def select_source_browse_entry_ids(campaign_slug, state, states, systems_service, visible_to, *, entry_type):
    """Select enabled identities for a source and an audience resolved by the caller."""
    from .campaign_visibility import VISIBILITY_PRIVATE

    library_slug = state.source.library_slug
    rows = systems_service.store.list_campaign_source_browse_rows(
        campaign_slug, library_slug, state.source.source_id, entry_type=entry_type,
    )
    enabled_counts = Counter()
    entry_ids = defaultdict(list)
    defaults = {}
    for row in rows:
        kind = str(row["entry_type"])
        enabled_counts[kind] += 1
        if VISIBILITY_PRIVATE not in visible_to:
            slug, key = (str(row[name]) for name in ("slug", "entry_key"))
            if not key or slug != slug.strip() or key != key.strip():
                visibility = _irregular_entry_visibility(
                    campaign_slug, library_slug, slug, states, systems_service, defaults,
                )
            else:
                if (row["override_library"] == library_slug and row["is_enabled_override"] is not None
                        and not bool(row["is_enabled_override"])):
                    continue
                visibility = _source_entry_visibility(
                    systems_service, state, kind, row["visibility_override"], defaults,
                )
            if visibility not in visible_to:
                continue
        entry_ids[kind].append(int(row["id"]))
    return entry_ids, dict(enabled_counts)


@dataclass(frozen=True, slots=True)
class CampaignIndexSource:
    state: CampaignSourceState
    visible_entry_count: int
    enabled_entry_count: int
    has_reference_entries: bool
    reference_scope: str


def _reference_aliases(state, states):
    source_id = state.source.source_id
    return (
        candidate
        for candidate in states.values()
        if candidate.is_enabled
        and (alias := candidate.source.source_id) != source_id
        and alias == alias.strip()
        and alias.upper() == source_id.upper()
    )


@dataclass(frozen=True, slots=True)
class CampaignIndexBrowse:
    sources: list[CampaignIndexSource]
    can_manage: bool
    reference_results: list[RulesReferenceEntry | SystemsEntryRecord] | None = None


def _reference_terms(query: str, normalize_lookup: Callable[[str], str]) -> list[str]:
    return [term for word in query.split() if (term := normalize_lookup(word))]


def _matching_reference_entries(
    systems_service: SystemsService,
    candidates: Iterable[RulesReferenceEntry | SystemsEntryRecord],
    terms: list[str],
) -> list[RulesReferenceEntry | SystemsEntryRecord]:
    matches = []
    for entry in candidates:
        searchable = systems_service.build_rules_reference_search_text(entry)
        if all(term in searchable for term in terms):
            matches.append(entry)
    matches.sort(key=systems_service.rules_reference_entry_sort_key)
    return matches[:100]


def _uses_native_index_providers(service):
    """The identity projection is for the unmodified local catalog providers."""
    if type(service) is not SystemsService:
        return False
    for owner, names in _INDEX_PROVIDER_CLASS_NAMES:
        current = vars(owner)
        if any(type(name) is not str for name in current) or current.keys() != names:
            return False
    if any(type(module) is not ModuleType for module in (service_module, store_module, auth_module)):
        return False
    # Inspect raw declarations so a customized provider is neither resolved nor
    # invoked while choosing which read path represents it.
    for owner, declarations in _INDEX_PROVIDER_DECLARATIONS:
        current = vars(owner)
        if any(type(name) is not str for name in current):
            return False
        if any(current.get(name) is not original or (code is not None and original.__code__ is not code)
               for name, original, code in declarations):
            return False
    service_attributes = vars(service)
    if type(service_attributes) is not dict or any(type(name) is not str for name in service_attributes):
        return False
    store = service_attributes.get("store")
    if type(store) is not SystemsStore:
        return False
    store_attributes = vars(store)
    if type(store_attributes) is not dict or any(type(name) is not str for name in store_attributes):
        return False
    for attributes, providers in ((service_attributes, _SERVICE_DECLARATIONS), (store_attributes, _STORE_DECLARATIONS)):
        if any(name in attributes for _, declarations in providers for name, _, _ in declarations):
            return False
    return True


def _read_configured_index_cards(campaign_slug, service, sources, *, api_source_cards):
    from .auth import can_access_campaign_systems_entry, can_access_campaign_systems_source

    cards = []
    for provided in sources:
        source_id = provided.source.source_id
        if not provided.is_enabled or not can_access_campaign_systems_source(campaign_slug, source_id):
            continue
        if api_source_cards:
            references = filter_accessible_systems_entries(
                campaign_slug,
                service.list_rules_reference_entries_for_campaign(
                    campaign_slug, include_source_ids=[source_id], limit=None,
                ),
                can_access_campaign_systems_entry=can_access_campaign_systems_entry,
            )
            state = provided
            visible_count = 0
            enabled_count = service.count_entries_for_source(campaign_slug, source_id)
            has_reference_entries = bool(references)
        else:
            browse = read_campaign_source_browse(
                campaign_slug, source_id, systems_service=service, include_reference_types=True,
            )
            if browse is None:
                continue
            state = browse.state
            visible_count = sum(browse.counts.values())
            enabled_count = sum(browse.enabled_counts.values())
            has_reference_entries = bool(browse.reference_types)
        cards.append(CampaignIndexSource(
            state=state,
            visible_entry_count=visible_count,
            enabled_entry_count=enabled_count,
            has_reference_entries=has_reference_entries,
            reference_scope=service.get_rules_reference_search_scope_for_source(state.source),
        ))
    return cards


def read_campaign_index_sources(
    campaign_slug: str, *, systems_service: SystemsService, api_source_cards: bool,
    reference_query: str = "",
) -> CampaignIndexBrowse:
    """Build the landing source cards from one audience and catalog snapshot."""
    from .auth import campaign_systems_browse_access
    from .campaign_visibility import VISIBILITY_PRIVATE
    from .committed_publication import read_snapshot
    from .systems_service import RULES_REFERENCE_ENTRY_TYPES

    # Observe configured providers before dispatch as they can change their
    # bindings while supplying the source list.
    native_at_dispatch = _uses_native_index_providers(systems_service)
    # Provision before the read-only snapshot. Keep provider identity and order.
    provided_sources = systems_service.list_campaign_source_states(campaign_slug)
    provided_by_id = {state.source.source_id: state for state in provided_sources}
    reference_source_ids = defaultdict(list)
    for source_id in dict.fromkeys(enabled_source_ids(provided_sources)):
        reference_source_ids[source_id.upper()].append(source_id)
    native_providers = native_at_dispatch and _uses_native_index_providers(systems_service)
    reference_entry_types = frozenset(RULES_REFERENCE_ENTRY_TYPES)
    terms = _reference_terms(reference_query, service_module.normalize_lookup) if native_providers else []

    @read_snapshot
    def read():
        visible_to, can_manage = campaign_systems_browse_access(campaign_slug)
        if not visible_to:
            return CampaignIndexBrowse([], can_manage)
        if not native_providers:
            cards = _read_configured_index_cards(
                campaign_slug, systems_service, provided_sources, api_source_cards=api_source_cards,
            )
            return CampaignIndexBrowse(cards, can_manage)
        states = {
            state.source.source_id: state
            for state in systems_service.list_existing_campaign_source_states(campaign_slug)
        }
        is_admin = VISIBILITY_PRIVATE in visible_to
        selections = {}
        reference_ids = {}

        def selection(state):
            source_id = state.source.source_id
            if source_id not in selections:
                visible_ids, enabled_counts = select_source_browse_entry_ids(
                    campaign_slug, state, states, systems_service, visible_to, entry_type=None,
                )
                selections[source_id] = (
                    sum(len(ids) for ids in visible_ids.values()),
                    sum(enabled_counts.values()),
                    bool(reference_entry_types.intersection(visible_ids)),
                )
                if terms:
                    reference_ids[source_id] = [
                        entry_id for kind in RULES_REFERENCE_ENTRY_TYPES for entry_id in visible_ids.get(kind, ())
                    ]
            return selections[source_id]

        def has_api_reference_entries(source_id):
            normalized = source_id.strip().upper()
            return any(
                selection(state)[2]
                for alias in reference_source_ids.get(normalized, ())
                if (state := states.get(alias)) is not None
                and (is_admin or (state.is_enabled and alias in provided_by_id
                                   and provided_by_id[alias].is_enabled))
            )

        cards = []
        for provided in provided_sources:
            source_id = provided.source.source_id
            raw_state = states.get(source_id)
            if not provided.is_enabled or raw_state is None or not raw_state.is_enabled:
                continue
            # Persisted older IDs may include whitespace. Source access and entry
            # counts use the normalized lookup. API display retains raw provider data.
            normalized_id = source_id.strip()
            provided_state = provided_by_id.get(normalized_id)
            state = states.get(normalized_id)
            if not (api_source_cards and is_admin) and (
                state is None or not state.is_enabled or state.default_visibility not in visible_to
                or provided_state is None or not provided_state.is_enabled
                or provided_state.default_visibility not in visible_to
            ):
                continue

            if api_source_cards:
                visible_count, enabled_count, _ = (
                    selection(state) if state is not None and provided_state is not None else (0, 0, False)
                )
                has_reference_entries = has_api_reference_entries(source_id)
                card_state = provided
            else:
                visible_count, enabled_count, has_reference_entries = selection(state)
                has_reference_entries = has_reference_entries or any(
                    selection(alias)[2] for alias in _reference_aliases(state, states)
                )
                card_state = state
            cards.append(CampaignIndexSource(
                state=card_state,
                visible_entry_count=visible_count,
                enabled_entry_count=enabled_count,
                has_reference_entries=has_reference_entries,
                reference_scope=systems_service.get_rules_reference_search_scope_for_source(card_state.source),
            ))
        reference_results = None
        if terms and auth_module.get_systems_service() is systems_service:
            global_ids = {
                card.state.source.source_id.strip().upper() for card in cards
                if card.has_reference_entries and card.reference_scope == "global"
            }
            search_states = [
                states.get(source_id) for source_id in dict.fromkeys(enabled_source_ids(states.values()))
                if source_id.upper() in global_ids
            ]
            # Retained whitespace source IDs can resolve through a different
            # enabled source on the ordinary path. Keep that provider behavior.
            if all(state is not None and state.is_enabled for state in search_states):
                def search_candidates():
                    for state in search_states:
                        selection(state)
                        source = state.source
                        yield from systems_service.store.list_source_reference_entries(
                            campaign_slug, source.library_slug, source.source_id,
                            entry_ids=reference_ids[source.source_id],
                        )

                reference_results = _matching_reference_entries(systems_service, search_candidates(), terms)
        return CampaignIndexBrowse(cards, can_manage, reference_results)

    return read()


def read_campaign_source_browse(
    campaign_slug: str,
    source_id: str,
    *,
    systems_service: SystemsService,
    entry_type: str | None = None,
    query: str = "",
    include_sidebar: bool = False,
    include_books: bool = False,
    include_reference_types: bool = False,
    reference_query: str = "",
    count_only: bool = False,
    include_campaign: bool = False,
    page: int | None = None,
) -> CampaignSourceBrowse | None:
    """Select visible identities once, then load only the entries being shown."""
    from .auth import campaign_systems_browse_access
    from .committed_publication import read_snapshot
    from .repository import normalize_lookup
    from .systems_service import RULES_REFERENCE_ENTRY_TYPES

    # Preserve ordinary catalog initialization before the projection. The
    # read-only selection below re-resolves the effective library and policy.
    native_at_dispatch = (
        include_reference_types and bool(reference_query.strip()) and _uses_native_index_providers(systems_service)
    )
    initial = systems_service.get_campaign_source_state(campaign_slug, source_id)
    if initial is None or not initial.is_enabled:
        return None

    @read_snapshot
    def read():
        states = {
            state.source.source_id: state
            for state in systems_service.list_existing_campaign_source_states(campaign_slug)
        }
        state = states.get(source_id.strip())
        if state is None or not state.is_enabled:
            return None
        visible_to, can_manage = campaign_systems_browse_access(campaign_slug)
        if state.default_visibility not in visible_to:
            return None
        campaign = systems_service.repository_store.get().get_campaign(campaign_slug) if include_campaign else None
        if include_campaign and campaign is None:
            return None
        entry_ids, enabled_counts = select_source_browse_entry_ids(
            campaign_slug, state, states, systems_service, visible_to,
            entry_type=None if include_sidebar else entry_type,
        )
        counts = {kind: len(ids) for kind, ids in entry_ids.items()}
        selected_type = None if count_only else ("book" if include_books else entry_type)
        selected_ids = entry_ids.get(selected_type, [])
        pagination = None
        if page is not None:
            filtered_ids = systems_service.list_source_category_entry_ids(
                campaign_slug, state,
                entry_type=entry_type, query=query, entry_ids=selected_ids,
            )
            filtered_entry_count = len(filtered_ids)
            page_size = SOURCE_CATEGORY_PAGE_SIZE
            page_count = max(1, (filtered_entry_count + page_size - 1) // page_size)
            page_number = min(page, page_count)
            start = (page_number - 1) * page_size
            selected_ids = filtered_ids[start:start + page_size]
            pagination = SourceCategoryPage(page_number, page_size, page_count)
        entries = (
            systems_service.list_entries_for_source_state(
                campaign_slug, state, entry_type=selected_type, query=query if pagination is None else "",
                entry_ids=selected_ids,
            )
            if selected_ids else []
        )
        if pagination is None:
            filtered_entry_count = len(entries)

        reference_types = set()
        reference_results = []
        if include_reference_types:
            terms = _reference_terms(reference_query, normalize_lookup)
            reference_groups = [(state, kind, entry_ids[kind]) for kind in RULES_REFERENCE_ENTRY_TYPES
                                if kind in entry_ids]
            reference_types.update(kind for _, kind, _ in reference_groups)
            # Reference search treats case aliases as one source. Direct
            # chapter links and category counts retain the exact source ID.
            for alias in _reference_aliases(state, states):
                for kind in RULES_REFERENCE_ENTRY_TYPES:
                    if not terms and kind in reference_types:
                        continue
                    related, _ = select_source_browse_entry_ids(
                        campaign_slug, alias, states, systems_service, visible_to, entry_type=kind,
                    )
                    if related.get(kind):
                        reference_types.add(kind)
                        reference_groups.append((alias, kind, related[kind]))
            if terms:
                native_references = native_at_dispatch and _uses_native_index_providers(systems_service)

                def search_candidates():
                    for related_state, kind, ids in reference_groups:
                        if related_state is state and kind == selected_type:
                            yield from entries
                        elif native_references:
                            source = related_state.source
                            yield from systems_service.store.list_source_reference_entries(
                                campaign_slug, source.library_slug, source.source_id, entry_ids=ids,
                            )
                        else:
                            yield from systems_service.list_entries_for_source_state(
                                campaign_slug, related_state, entry_type=kind, entry_ids=ids,
                            )

                reference_results = _matching_reference_entries(systems_service, search_candidates(), terms)
        return CampaignSourceBrowse(
            state, counts, enabled_counts, entries, frozenset(reference_types), reference_results, campaign, can_manage,
            filtered_entry_count, pagination,
        )

    return read()
