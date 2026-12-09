from __future__ import annotations

from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from copy import deepcopy
from functools import wraps
import stat
import time
import sqlite3
from contextlib import contextmanager
from contextvars import ContextVar
from secrets import token_hex
from dataclasses import dataclass, field, replace
from pathlib import Path
from threading import Lock
from types import MappingProxyType

from flask import abort, current_app, g, has_request_context, request

from .campaign_page_refresh import (
    CampaignRefreshTransactionError, StaleCampaignRefreshPlan, ancestor_witnesses, discover_source_snapshot,
    observe_path, validate_witnesses,
)
from . import campaign_page_store
from .campaign_page_store import CampaignPageStore
from .db import get_db, get_db_query_metrics
from .repository import (Repository, load_campaign, load_campaign_config, resolve_campaign_links,
                         build_page_redirect_index, hydrate_campaign)
from .models import Campaign
from . import models as _models_module, repository as _repository_module, system_policy as _system_policy_module
from ._native_read_policy import (
    _capture_class_recipe, _capture_function_recipe, _class_recipe_matches, _function_recipe_matches,
)

# Only the linked Play route admits this request-local, single-campaign graph.
_play_linked_repository = ContextVar("play_linked_repository", default=None)
_MANAGER_PAGE_FIELDS = (
    "campaign_slug", "page_ref", "metadata_json", "body_markdown", "updated_at", "image_path",
    "title", "section", "subsection", "page_type", "summary", "source_ref", "display_order", "reveal_after_session",
)


def play_linked_repository_active() -> bool:
    return _play_linked_repository.get() is not None


class _DatabaseAuthoritativePageStore:
    """Delegate page reads while suppressing filesystem-to-database seeding."""

    def __init__(self, page_store) -> None:
        self._page_store = page_store

    @staticmethod
    def ensure_campaign_seeded(_campaign_slug: str, _content_dir: Path) -> None:
        return None

    def __getattr__(self, name: str):
        return getattr(self._page_store, name)


@dataclass(frozen=True, slots=True)
class CampaignAccessFacts:
    """Fresh source facts only; never a permission or page-graph result."""

    slug: str
    system: str
    systems_library_slug: str = ""
    link_fields_valid: bool = False


_campaign_facts_reader = ContextVar("campaign_facts_reader", default=None)
_PUBLIC_WIKI_READ_ENDPOINTS = frozenset({
    "campaign_view", "section_view", "page_view",
    "api.campaign_wiki_home", "api.campaign_wiki_section", "api.campaign_wiki_page",
    "campaign_global_search", "campaign_global_search_preview",
})
_PUBLIC_WIKI_QUERY_ENDPOINTS = frozenset({"campaign_view", "api.campaign_wiki_home", "campaign_global_search"})
_PUBLIC_WIKI_IMAGE_ENDPOINTS = frozenset({"page_view", "api.campaign_wiki_page"})
_native_page_list = CampaignPageStore.list_pages
_native_page_mapping = campaign_page_store._native_page_mapping
_native_access_config = load_campaign_config
_native_access_redirects = build_page_redirect_index
_CAMPAIGN_ACCESS_MEMO_LIMIT = 32


def _campaign_read_transaction_ends():
    metrics = get_db_query_metrics()
    return metrics["commit_count"], metrics["rollback_count"]


@dataclass(frozen=True, slots=True)
class _PublicWikiGraph:
    page_store: CampaignPageStore
    campaigns_dir: Path
    basis: tuple
    campaign: Campaign
    search_text: dict[str, str]


@dataclass(slots=True)
class _CampaignFactsReader:
    campaign_slug: str
    request_object: object
    store: RepositoryStore
    page_store: CampaignPageStore
    campaigns_dir: Path
    connection: object
    owner: object
    transaction_ends: tuple[int, int]
    marker: str | None = None
    facts: CampaignAccessFacts | None = None
    facts_basis: tuple | None = None
    manager_read: bool = False
    manager_repository: Repository | None = None
    manager_page_proofs: tuple | None = None
    wiki_repository: Repository | None = None
    wiki_pages: tuple = ()
    wiki_text: dict[str, str] | None = None
    wiki_graph_update: _PublicWikiGraph | None = None
    wiki_image_snapshot: tuple | None = None
    wiki_proved_image_types: dict = field(default_factory=dict)

    def current(self, store, campaign_slug):
        from .committed_publication import _read_snapshot_owner, _snapshot_owner_current

        return (
            self.store is store and self.campaign_slug == campaign_slug
            and has_request_context() and request._get_current_object() is self.request_object
            and store.page_store is self.page_store and store.campaigns_dir == self.campaigns_dir
            and type(self.page_store) is CampaignPageStore
            and _native_campaign_access_mapper(self.page_store)
            and load_campaign_config is _native_access_config
            and build_page_redirect_index is _native_access_redirects
            and get_db() is self.connection and _read_snapshot_owner.get() is self.owner
            and _snapshot_owner_current(self.owner, self.connection)
            and _campaign_read_transaction_ends() == self.transaction_ends
        )

    def can_reuse(self, store, campaign_slug):
        from .committed_publication import _page_batch_supported

        return (self.marker is not None and self.current(store, campaign_slug)
                and _page_batch_supported(campaign_slug, self.connection))

    def can_reuse_access_facts(self, store, campaign_slug):
        if request.endpoint == "campaign_session_live_state":
            from .committed_publication import _native_page_proof

            return (self.marker is not None and self.facts_basis is not None
                    and self.current(store, campaign_slug) and _stock_campaign_access_facts(store)
                    and _native_page_proof(campaign_slug))
        return self.can_reuse(store, campaign_slug)

    def fence_committed_read(self, store, campaign_slug):
        if self.marker is not None or not self.current(store, campaign_slug):
            return
        # A nested savepoint disappears on SQL-level end/restart even
        # if the connection, counters and lexical owner appear unchanged.
        marker = "session_facts_" + token_hex(12)
        self.connection.execute("SAVEPOINT " + marker)
        self.marker = marker


def _native_campaign_access_mapper(page_store):
    if type(page_store) is not CampaignPageStore:
        return False
    mapper = page_store.list_pages
    return (
        getattr(mapper, "__self__", None) is page_store
        and getattr(mapper, "__func__", None) is _native_page_list
        and campaign_page_store._native_page_mapping is _native_page_mapping
        and _native_page_mapping(page_store)
    )


@contextmanager
def reuse_committed_campaign_facts(store, campaign_slug):
    """Share positive native facts under a checked owner and transaction."""
    from .committed_publication import (
        CommittedSourceConflict, _read_snapshot_owner, _snapshot_owner_current, campaign_asset_read_request,
        document_campaign_request, manager_campaign_read_request, manager_edit_recovery_request,
        systems_api_index_campaign_request, systems_browser_campaign_request,
    )

    owner = _read_snapshot_owner.get()
    if (owner is None or type(store) is not RepositoryStore or not has_request_context()
            or (request.endpoint not in {"campaign_session_chat_state", "campaign_session_live_state",
                                         "campaign_source_health_view", "campaign_asset"}
                and request.endpoint not in _PUBLIC_WIKI_READ_ENDPOINTS
                and not campaign_asset_read_request(campaign_slug)
                and not manager_campaign_read_request(campaign_slug)
                and not (request.endpoint == "campaign_session_view" and "history" in request.args
                         and document_campaign_request(campaign_slug) and _ordinary_wiki_store(store))
                and not ((systems_browser_campaign_request(campaign_slug) or systems_api_index_campaign_request(campaign_slug))
                         and _ordinary_wiki_store(store)))
            or (request.method not in {"GET", "HEAD"} and not manager_edit_recovery_request(campaign_slug))
            or not _native_campaign_access_mapper(store.page_store)):
        yield False
        return
    connection = get_db()
    if not _snapshot_owner_current(owner, connection):
        yield False
        return

    reader = _CampaignFactsReader(
        campaign_slug, request._get_current_object(), store, store.page_store,
        store.campaigns_dir, connection, owner, _campaign_read_transaction_ends(),
    )
    state = _campaign_facts_reader.set(reader)
    try:
        yield True
    finally:
        _campaign_facts_reader.reset(state)
        if reader.marker is not None:
            if get_db() is not connection or not _snapshot_owner_current(owner, connection):
                raise CommittedSourceConflict("Campaign source proof no longer owns the read transaction.")
            try:
                connection.execute("RELEASE " + reader.marker)
            except sqlite3.Error as exc:
                raise CommittedSourceConflict("Campaign source read transaction changed.") from exc


def has_reusable_committed_campaign_facts(store, campaign_slug: str) -> bool:
    """Check that positive campaign facts still belong to this lexical read."""
    reader = _campaign_facts_reader.get()
    return reader is not None and reader.facts is not None and reader.can_reuse(store, campaign_slug)


def session_chat_campaign_basis(store, campaign_slug):
    """Return the page and settings identity established by this chat snapshot."""
    reader = _campaign_facts_reader.get()
    if (request.endpoint in {"campaign_session_chat_state", "campaign_session_live_state"}
            and reader is not None and reader.marker is not None and reader.current(store, campaign_slug)
            and _stock_campaign_access_facts(store)):
        if request.endpoint == "campaign_session_live_state" and not reader.can_reuse_access_facts(store, campaign_slug):
            return None
        return reader.facts_basis
    return None


def committed_session_chat_campaign(store, campaign_slug):
    """Load the visible link inputs without building a campaign backlink graph."""
    if request.endpoint != "campaign_session_live_state":
        return None
    basis = session_chat_campaign_basis(store, campaign_slug)
    if basis is None:
        return None
    reader = _campaign_facts_reader.get()
    try:
        spec = load_campaign_config(store.campaigns_dir / campaign_slug / "campaign.yaml")
        if spec.slug != campaign_slug:
            return None
        pages = campaign_page_store._copy_memoized_committed_pages(store.page_store, basis, reader.connection)
        if pages is None:
            pages = store.page_store.list_pages(campaign_slug)
        campaign = hydrate_campaign(spec.config_path, spec, pages)
    except (TypeError, ValueError):
        return None
    if any(type(target) is not str for page in campaign.visible_pages() for target in page.raw_link_targets):
        return None
    return campaign


@dataclass(slots=True)
class _CampaignAccessPages:
    """Reuse visibility/redirect validation without an alias or backlink graph."""

    slug: str
    current_session: int
    pages: dict

    is_page_visible = Campaign.is_page_visible
    visible_pages = Campaign.visible_pages


class RepositoryStore:
    def __init__(self, campaigns_dir: Path, *, page_store, reload_enabled: bool,
                 scan_interval_seconds: int) -> None:
        self.campaigns_dir = campaigns_dir
        self.page_store = page_store
        self.reload_enabled = reload_enabled
        self.scan_interval_seconds = max(scan_interval_seconds, 0)
        self._lock = Lock()
        self._repository: Repository | None = None
        self._repository_input_specs: tuple[tuple[Path, Path], ...] = ()
        self._config_inventory: tuple = ()
        self._source_tokens: dict[Path, tuple | None] = {}
        self._last_check_monotonic = 0.0
        self._last_loaded_unix = 0.0
        self._campaign_access_memo = {}
        self._manager_page_proof_memo = None
        self._public_wiki_graph_memo: _PublicWikiGraph | None = None

    @staticmethod
    def _require_refresh_admission() -> None:
        if get_db().in_transaction:
            raise CampaignRefreshTransactionError("Campaign refresh requires a connection without an active transaction.")

    def get(self) -> Repository:
        linked = _play_linked_repository.get()
        if linked is not None and linked[0] is self:
            return linked[1]
        wiki = _active_public_wiki_reader(self)
        if wiki is not None:
            return wiki.wiki_repository
        manager = _active_manager_reader(self)
        if manager is not None:
            if manager.manager_repository is None:
                manager.manager_repository = _read_selected_manager_repository(manager) or self.refresh_from_database()
            return manager.manager_repository
        from .committed_publication import active
        if active():
            return self.refresh_from_database()
        with self._lock:
            if self._repository is None:
                self._reload_repository()
            elif self.reload_enabled:
                now = time.monotonic()
                if now - self._last_check_monotonic >= self.scan_interval_seconds:
                    try:
                        paths, inventory = self._discover_configs()
                        old_specs = {spec.config_path: spec for spec in self._repository.config_specs}
                        specs = []
                        selected = set()
                        for path in paths:
                            old = old_specs.get(path)
                            witnesses = ancestor_witnesses(path)
                            if old is None or witnesses != old.witnesses:
                                self._require_refresh_admission()
                                spec = load_campaign_config(path)
                                selected.add(path)
                            else:
                                spec = replace(old, witnesses=witnesses)
                            specs.append(spec)
                        observed = {}
                        for spec in specs:
                            snapshot = discover_source_snapshot(spec.content_root)
                            token = (snapshot.witnesses, self.page_store.protection_identity(spec.slug))
                            observed[spec.config_path] = token
                            if token != self._source_tokens.get(spec.config_path):
                                selected.add(spec.config_path)
                        removed = set(old_specs) - set(paths)
                        slugs = [spec.slug for spec in specs]
                        prior_slugs = [spec.slug for spec in self._repository.config_specs]
                        ambiguous = (len(slugs) != len(set(slugs))
                                     or len(prior_slugs) != len(set(prior_slugs))
                                     or len(old_specs) != len(self._repository.config_specs))
                        if selected or removed or inventory != self._config_inventory:
                            self._reload_repository(
                                specs=tuple(specs), inventory=inventory,
                                selected=None if ambiguous else selected,
                            )
                        else:
                            self._validate_generation(tuple(specs), inventory, observed)
                            self._last_check_monotonic = now
                    except CampaignRefreshTransactionError:
                        raise
                    except Exception:
                        self._invalidate_failed_generation()
                        raise
            return self._repository

    @contextmanager
    def play_committed_character_read(self, campaign_slug: str):
        """Bind one committed graph without changing the process repository."""
        from .character_source_reads import SourceReadConflict
        from .committed_publication import active

        if (not get_db().in_transaction or _play_linked_repository.get() is not None
                or not active()):
            raise SourceReadConflict("Linked Character requires committed snapshot ownership.")
        campaigns = {}
        exists = get_db().execute(
            "SELECT 1 FROM main.committed_source_current "
            "WHERE campaign_slug=? AND object_kind='config' AND object_ref=''",
            (campaign_slug,),
        ).fetchone()
        if exists is not None:
            try:
                spec = load_campaign_config(self.campaigns_dir / campaign_slug / "campaign.yaml")
                if spec.slug != campaign_slug:
                    raise ValueError("Campaign identity differs.")
                pages = self.page_store.list_pages(campaign_slug)
                campaign = hydrate_campaign(spec.config_path, spec, pages)
            except ValueError:
                # The ordinary committed repository treats an invalid config or
                # page projection as absent when campaign access is unproved.
                campaign = None
            if campaign is not None:
                resolve_campaign_links(campaign)
                campaigns[campaign_slug] = campaign
        selected = Repository(campaigns, self.page_store)
        token = _play_linked_repository.set((self, selected))
        try:
            yield
        finally:
            _play_linked_repository.reset(token)

    def status(self) -> dict[str, object]:
        result = dict(reload_enabled=self.reload_enabled, scan_interval_seconds=self.scan_interval_seconds,
                      last_loaded_unix=self._last_loaded_unix, campaigns_dir=str(self.campaigns_dir))
        from .committed_publication import active
        if active():
            from .committed_publication import read_snapshot
            with self._lock:
                config_conflicts, page_conflicts = read_snapshot(self._observe_committed_mirrors)()
                self._config_conflicts = config_conflicts
                self.page_store.mirror_conflicts.update(page_conflicts)
                result.update(config_mirror_conflicts=config_conflicts,
                              page_mirror_conflicts=dict(self.page_store.mirror_conflicts))
        return result

    def refresh(self) -> Repository:
        with self._lock:
            self._reload_repository()
            return self._repository

    def get_campaign_access_facts(self, campaign_slug: str) -> CampaignAccessFacts | None:
        """Prove the target's settings/pages without building its link graph."""
        from .committed_publication import (
            active, character_authoring_post_request, character_state_form_request, combat_table_facts_request,
            committed_campaign_page_basis, dm_content_campaign_read_request,
            dm_content_form_read_request, observe_play_campaign_page_basis, read_snapshot,
            session_article_read_request, session_management_action_request, session_message_post_request,
        )
        from .character_reconstruction_inputs import current_input_scope
        from .system_policy import default_systems_library_slug, normalize_system_code

        if not isinstance(campaign_slug, str):
            return None
        linked = _play_linked_repository.get()
        if linked is not None and linked[0] is self:
            campaign = linked[1].get_campaign(campaign_slug)
            return CampaignAccessFacts(campaign.slug, campaign.system, campaign.systems_library_slug) if campaign is not None else None
        wiki = _active_public_wiki_reader(self)
        if wiki is not None and wiki.campaign_slug == campaign_slug:
            return wiki.facts

        def legacy_facts():
            campaign = self.get().get_campaign(campaign_slug)
            return (CampaignAccessFacts(campaign.slug, campaign.system, campaign.systems_library_slug)
                    if campaign is not None else None)

        # Reconstruction owns its complete immutable repository witness.
        if current_input_scope() is not None:
            return legacy_facts()

        reader = _campaign_facts_reader.get()
        if reader is not None and reader.facts is not None and reader.can_reuse_access_facts(self, campaign_slug):
            return reader.facts

        request_only = (dm_content_campaign_read_request(campaign_slug) or session_article_read_request(campaign_slug)
                        or dm_content_form_read_request(campaign_slug) or session_message_post_request(campaign_slug)
                        or session_management_action_request(campaign_slug)
                        or character_state_form_request(campaign_slug) or character_authoring_post_request(campaign_slug)
                        or combat_table_facts_request(campaign_slug))
        request_memo = "_cpw_request_only_access_facts" if request_only else "_cpw_campaign_access_facts"

        @read_snapshot
        def observe():
            if not active():
                return False, None, None
            if reader is not None:
                reader.fence_committed_read(self, campaign_slug)
            witness = None
            if (type(self) is RepositoryStore
                    and _native_campaign_access_mapper(self.page_store)
                    and load_campaign_config is _native_access_config
                    and build_page_redirect_index is _native_access_redirects
                    and (not request_only or _stock_campaign_access_facts(self))):
                witness = committed_campaign_page_basis(campaign_slug, get_db())
                if witness is not None:
                    saved = getattr(request, request_memo, None)
                    if not request_only and (saved is None or saved[3] != witness):
                        saved = self._campaign_access_memo.get(campaign_slug)
                    if (saved is not None and saved[0] is self and saved[1] is self.page_store
                            and saved[2] == self.campaigns_dir and saved[3] == witness):
                        setattr(request, request_memo, saved)
                        return True, saved[4], witness
            exists = get_db().execute(
                "SELECT 1 FROM committed_source_current "
                "WHERE campaign_slug=? AND object_kind='config' LIMIT 1",
                (campaign_slug,),
            ).fetchone()
            if exists is None:
                return True, None, None
            try:
                spec = load_campaign_config(self.campaigns_dir / campaign_slug / "campaign.yaml")
                if spec.slug != campaign_slug:
                    return True, None, None
                pages = self.page_store.list_pages(spec.slug)
                by_route = {}
                for page in pages:
                    if page.route_slug in by_route:
                        raise ValueError("Duplicate page slug in campaign access facts")
                    by_route[page.route_slug] = page
                system = normalize_system_code(spec.config.get("system", ""))
                library_slug = default_systems_library_slug(spec.config.get("systems_library", ""))
            except ValueError:
                # Match committed repository omission for an invalid campaign.
                return True, None, None
            # Redirect conflicts were outside the repository's omission catch.
            access_pages = _CampaignAccessPages(spec.slug, int(spec.config.get("current_session", 0)), by_route)
            build_page_redirect_index(access_pages)
            # Ordinary graph construction accepts string aliases and titles.
            # Let it own errors from other retained input shapes.
            link_fields_valid = witness is not None and all(
                type(page.title) is str and all(type(alias) is str for alias in page.aliases)
                for page in by_route.values() if access_pages.is_page_visible(page)
            )
            facts = CampaignAccessFacts(spec.slug, system, library_slug, link_fields_valid)
            if witness is not None:
                saved = (self, self.page_store, self.campaigns_dir, witness, facts)
                # These reads establish their own current redirect/visibility
                # proof. Other documents share the bounded process memo.
                if not request_only:
                    memo = self._campaign_access_memo.copy()
                    memo.pop(campaign_slug, None)
                    if len(memo) >= _CAMPAIGN_ACCESS_MEMO_LIMIT:
                        memo.pop(next(iter(memo)))
                    memo[campaign_slug] = saved
                    self._campaign_access_memo = memo
                setattr(request, request_memo, saved)
            return True, facts, witness

        with observe_play_campaign_page_basis(campaign_slug):
            activated, facts, witness = observe()
        if reader is not None and activated and facts is not None:
            from .committed_publication import manager_content_read_request, manager_edit_recovery_request

            if (manager_content_read_request(campaign_slug) or manager_edit_recovery_request(campaign_slug)) and facts.link_fields_valid:
                reader.facts_basis = witness
            if request.endpoint in {"campaign_session_chat_state", "campaign_session_live_state"} and facts.link_fields_valid:
                # A matching facts memo can prove the basis without decoding
                # config again. It does not admit the separate page batch.
                reader.facts_basis = witness
            if reader.can_reuse_access_facts(self, campaign_slug):
                reader.facts = facts
        return facts if activated else legacy_facts()

    def get_systems_browser_campaign(self, campaign_slug: str) -> Campaign | None:
        """Read the campaign shell and loading-image candidates without resolving Wiki links."""
        from .committed_publication import systems_browser_campaign_request

        if not systems_browser_campaign_request(campaign_slug, browse_only=True):
            return self.get().get_campaign(campaign_slug)
        return self._read_campaign_browser_context(campaign_slug)

    def get_character_browser_campaign(self, campaign_slug: str, *, linked: bool = True) -> Campaign | None:
        """Read the selected campaign for a Character read or its navigation."""
        from .committed_publication import (
            character_api_campaign_request, character_authoring_post_request,
            character_browser_campaign_request, character_state_form_request,
        )

        if not (character_browser_campaign_request(campaign_slug) or character_api_campaign_request(campaign_slug)
                or character_state_form_request(campaign_slug) or character_authoring_post_request(campaign_slug)):
            return self.get().get_campaign(campaign_slug)
        return self._read_campaign_browser_context(campaign_slug, character=True, linked=linked)

    def get_document_campaign(self, campaign_slug: str, *, with_pages=False, linked=False) -> Campaign | None:
        from .committed_publication import document_campaign_request

        if not document_campaign_request(campaign_slug):
            return self.get().get_campaign(campaign_slug)
        return self._read_campaign_browser_context(
            campaign_slug, document=True, with_pages=with_pages or linked, linked=linked,
        )

    def get_compact_advance_campaign(self, campaign_slug: str) -> Campaign | None:
        """Check the selected settings and redirects using an exact page memo hit."""
        from .play_combat_read import is_play_combat_board_action

        if (not has_request_context() or request.endpoint != "campaign_combat_advance_turn"
                or (request.view_args or {}).get("campaign_slug") != campaign_slug
                or not is_play_combat_board_action() or get_db().in_transaction):
            return None
        return self._read_campaign_browser_context(
            campaign_slug, document=True, with_pages=False, require_page_memo=True,
        )

    def _read_campaign_browser_context(self, campaign_slug, *, character=False, document=False,
                                       with_pages=True, linked=False, require_page_memo=False):
        from .character_reconstruction_inputs import current_input_scope
        from .committed_publication import (
            CommittedSourceConflict, _read_snapshot_owner, _snapshot_owner_current, _stock_page_rows_supported,
            active, character_authoring_request, committed_campaign_page_basis,
            observe_play_campaign_page_basis, read_snapshot,
        )

        authoring = character and character_authoring_request(campaign_slug)
        if (get_db is not _WIKI_GET_DB or not _ordinary_wiki_store(self)
                or current_input_scope() is not None or (authoring and not _stock_campaign_access_facts(self))
                or (document and (
                    not _stock_wiki_graph_providers() or not _function_recipe_matches(_DOCUMENT_CAMPAIGN_COPY, replace)
                ))):
            return None if require_page_memo else self.get().get_campaign(campaign_slug)

        borrowed = character and get_db().in_transaction

        def selected(campaign):
            if document and not with_pages:
                return replace(campaign, pages={})
            return deepcopy(campaign) if character and linked else campaign

        @read_snapshot
        def read():
            connection = get_db()
            owned = not borrowed and _snapshot_owner_current(_read_snapshot_owner.get(), connection)
            saved = None if require_page_memo else getattr(request, "_cpw_browser_campaign", None)
            # A sheet can render its loading cover inside the independent
            # Character source phase. Authoring also needs the linked graph in
            # its existing reservations. Borrowed scopes may only reuse an
            # exact matching input witness, never publish a new memo.
            if (not owned and not (character and (not linked or authoring) and saved is not None)
                    or not active(connection)):
                return None
            spec = None
            if document:
                try:
                    spec = load_campaign_config(self.campaigns_dir / campaign_slug / "campaign.yaml")
                except (CommittedSourceConflict, TypeError, ValueError):
                    return None
                if (spec.slug != campaign_slug
                        or (not require_page_memo and not _stock_page_rows_supported(campaign_slug, connection))):
                    return None
            if not character and not document:
                facts = self.get_campaign_access_facts(campaign_slug)
                if facts is None or not facts.link_fields_valid:
                    return None
            witness = committed_campaign_page_basis(campaign_slug, connection)
            if witness is None:
                return None
            key = (self, self.page_store, self.campaigns_dir, witness, character, document)
            if saved is not None and saved[0] == key and (not linked or saved[2]):
                return selected(saved[1])
            if not owned:
                return None
            if character:
                facts = self.get_campaign_access_facts(campaign_slug)
                if facts is None or not facts.link_fields_valid:
                    return None
            if spec is None:
                spec = load_campaign_config(self.campaigns_dir / campaign_slug / "campaign.yaml")
            try:
                pages = None
                if document:
                    pages = campaign_page_store._copy_memoized_committed_pages(self.page_store, witness, connection)
                if pages is None and require_page_memo:
                    return None
                if pages is None:
                    pages = self.page_store.list_pages(campaign_slug)
                campaign = hydrate_campaign(spec.config_path, spec, pages)
            except ValueError:
                if document:
                    return None
                raise
            visible = campaign.visible_pages()
            if any(type(target) is not str for page in visible for target in page.raw_link_targets):
                return None
            if document and any(type(page.title) is not str or any(type(alias) is not str for alias in page.aliases)
                                for page in visible):
                return None
            if linked:
                resolve_campaign_links(campaign)
            elif document:
                build_page_redirect_index(campaign)
            if not require_page_memo:
                request._cpw_browser_campaign = key, campaign, linked
            return selected(campaign)

        with observe_play_campaign_page_basis(campaign_slug):
            campaign = read()
        if campaign is None and not require_page_memo:
            return self.get().get_campaign(campaign_slug)
        return campaign

    def get_campaign_catalog(self) -> Repository:
        """Read campaign choices without building the Wiki link graphs."""
        from .character_reconstruction_inputs import current_input_scope
        from .committed_publication import (
            _native_page_proof, _read_snapshot_owner, _snapshot_owner_current, active,
            campaign_catalog_request, read_snapshot,
        )

        if (not campaign_catalog_request() or not _ordinary_wiki_store(self)
                or build_page_redirect_index is not _native_access_redirects
                or current_input_scope() is not None):
            return self.get()

        @read_snapshot
        def read():
            connection = get_db()
            if not _snapshot_owner_current(_read_snapshot_owner.get(), connection) or not active(connection):
                return None
            rows = connection.execute(
                "SELECT campaign_slug FROM committed_source_current WHERE object_kind='config' ORDER BY campaign_slug"
            ).fetchall()
            campaigns = {}
            for slug, in rows:
                if not _native_page_proof(slug):
                    return None
                facts = self.get_campaign_access_facts(slug)
                if facts is None:
                    continue
                if not facts.link_fields_valid:
                    return None
                spec = load_campaign_config(self.campaigns_dir / slug / "campaign.yaml")
                campaign = hydrate_campaign(spec.config_path, spec, [])
                campaigns[campaign.slug] = campaign
            return Repository(campaigns, self.page_store)

        catalog = read()
        return catalog if catalog is not None else self.get()

    def refresh_from_database(self) -> Repository:
        """Build from committed rows only; filesystem source evidence is not consumed."""
        with self._lock:
            self._reload_repository(seed_from_filesystem=False)
            return self._repository

    def _discover_configs(self) -> tuple[tuple[Path, ...], tuple]:
        witnesses = list(ancestor_witnesses(self.campaigns_dir))
        root = witnesses[-1]
        paths = []
        if root.target_identity is not None:
            if root.target_identity[2] != stat.S_IFDIR:
                raise ValueError("Campaign configuration root must be a directory.")
            for child in sorted(self.campaigns_dir.iterdir()):
                witness = observe_path(child)
                if witness.target_identity is None or witness.target_identity[2] != stat.S_IFDIR:
                    continue
                witnesses.append(witness)
                path = child / "campaign.yaml"
                config_witness = observe_path(path)
                witnesses.append(config_witness)
                if config_witness.target_identity is not None:
                    paths.append(path)
                elif config_witness.lexical_identity is not None:
                    raise ValueError("Campaign configuration target is unavailable.")
        elif root.lexical_identity is not None:
            raise ValueError("Campaign configuration root target is unavailable.")
        validate_witnesses(witnesses, reason="config")
        return tuple(sorted(paths)), tuple(witnesses)

    def _validate_generation(self, specs, inventory, tokens) -> None:
        validate_witnesses(inventory, reason="config")
        for spec in specs:
            validate_witnesses(spec.witnesses, reason="config")
            token = tokens.get(spec.config_path)
            if token is not None:
                validate_witnesses(token[0])
                if self.page_store.protection_identity(spec.slug) != token[1]:
                    raise StaleCampaignRefreshPlan("protection")

    def _invalidate_failed_generation(self) -> None:
        # Earlier campaigns may already have committed. The next call must build
        # all views anew; never acknowledge a failed or partial shared generation.
        self._repository = None
        self._repository_input_specs = ()
        self._config_inventory = ()
        self._source_tokens = {}
        self._last_check_monotonic = 0.0

    def _reload_repository(self, *, seed_from_filesystem: bool = True,
                           specs=None, inventory=None, selected=None) -> None:
        # Admission happens before source planning and outside failure cleanup;
        # rejecting a caller transaction neither rolls it back nor invalidates
        # the previously committed shared view.
        from .committed_publication import active
        if not active():
            self._require_refresh_admission()
        try:
            if active():
                from .committed_publication import read_snapshot
                read_snapshot(self._reload_committed_repository)()
                return
            if specs is None:
                paths, inventory = self._discover_configs()
                specs = tuple(load_campaign_config(path) for path in paths)
            if inventory is None:
                raise RuntimeError("Campaign refresh requires configuration evidence.")
            loading_store = self.page_store if seed_from_filesystem else _DatabaseAuthoritativePageStore(self.page_store)
            campaigns = {}
            replacements = set()
            tokens = {}
            old_repository = self._repository
            old_specs = {spec.config_path: spec for spec in old_repository.config_specs} if old_repository else {}
            for spec in specs:
                rebuild = selected is None or spec.config_path in selected or old_repository is None
                if rebuild:
                    if seed_from_filesystem:
                        pages, token = self.page_store.sync_campaign_view(spec.slug, spec.content_root)
                        campaign = load_campaign(spec.config_path, loading_store, config_spec=spec, page_snapshot=pages)
                        tokens[spec.config_path] = token
                    else:
                        campaign = load_campaign(spec.config_path, loading_store, config_spec=spec)
                        old = old_specs.get(spec.config_path)
                        tokens[spec.config_path] = (self._source_tokens.get(spec.config_path)
                                                   if old is not None and old.slug == spec.slug
                                                   and old.content_root == spec.content_root else None)
                    replacements.add(spec.slug)
                else:
                    campaign = old_repository.campaigns[spec.slug]
                    tokens[spec.config_path] = self._source_tokens.get(spec.config_path)
                campaigns[spec.slug] = campaign
            for slug, campaign in campaigns.items():
                if slug in replacements:
                    resolve_campaign_links(campaign)
            # Only filesystem-consuming builds validate/publish source evidence.
            # DB-authoritative recovery retains previous source tokens as dirty
            # evidence for a subsequent ordinary check, without scanning source.
            self._validate_generation(specs, inventory, tokens if seed_from_filesystem else {})
            repository = Repository(campaigns, self.page_store,
                                    tuple((spec.config_path, spec.content_root) for spec in specs), specs)
            self._repository = repository
            self._repository_input_specs = repository.input_specs
            self._config_inventory = inventory
            self._source_tokens = tokens
            self._last_check_monotonic = time.monotonic()
            self._last_loaded_unix = time.time()
        except Exception:
            self._invalidate_failed_generation()
            raise

    def _reload_committed_repository(self):
        rows = get_db().execute("SELECT campaign_slug FROM committed_source_current WHERE object_kind='config' ORDER BY campaign_slug").fetchall()
        campaigns, committed_specs = {}, []
        for row in rows:
            try:
                from .character_reconstruction_inputs import current_input_scope
                scope = current_input_scope()
                path = self.campaigns_dir / row[0] / "campaign.yaml"
                if scope is None:
                    spec = load_campaign_config(path)
                    campaign = load_campaign(spec.config_path, _DatabaseAuthoritativePageStore(self.page_store), config_spec=spec)
                else:
                    def observe():
                        # These APIs still prove current generation bodies,
                        # admission and every page projection on every get.
                        current_spec = load_campaign_config(path)
                        pages = self.page_store.list_pages(current_spec.slug)
                        from .committed_publication import config
                        source, _settings = config(current_spec.slug)
                        return (id(get_db()), get_db().in_transaction, get_db().total_changes,
                                current_spec, pages, source)

                    def materialize(witness):
                        current_spec = witness[3]
                        current_campaign = load_campaign(current_spec.config_path,
                            _DatabaseAuthoritativePageStore(self.page_store), config_spec=current_spec)
                        resolve_campaign_links(current_campaign)
                        return current_spec, current_campaign

                    spec, campaign = scope.resolve(("repository_campaign", id(self), row[0]), observe, materialize)
            except ValueError:
                if scope is not None:
                    # A scope refusal must not become a silently missing
                    # campaign after its immutable input witness changed.
                    raise
                continue
            committed_specs.append(spec)
            if scope is None:
                resolve_campaign_links(campaign)
            campaigns[campaign.slug] = campaign
        self._repository = Repository(campaigns, self.page_store, (), tuple(committed_specs))
        self._last_loaded_unix = time.time()
        return

    def _observe_committed_mirrors(self):
        """Observe diagnostic mirrors on demand, never to choose source authority."""
        from .committed_publication import inspect_page_mirrors, config, digest, _mirror_bytes
        rows = get_db().execute(
            "SELECT campaign_slug FROM committed_source_current "
            "WHERE object_kind='config' ORDER BY campaign_slug").fetchall()
        config_conflicts, page_conflicts = [], {}
        for row in rows:
            try:
                spec = load_campaign_config(self.campaigns_dir / row[0] / "campaign.yaml")
            except ValueError:
                continue
            source, settings = config(spec.slug)
            page_conflicts[spec.slug] = inspect_page_mirrors(
                spec.slug, spec.content_root, spec.config_path.parent / settings.get("asset_dir", "assets"))
            try:
                if digest(_mirror_bytes(spec.config_path)) != source["primary_sha256"]:
                    config_conflicts.append(spec.slug)
            except (OSError, ValueError):
                config_conflicts.append(spec.slug)
        return tuple(config_conflicts), page_conflicts


_WIKI_STORE_METHODS = tuple((name, getattr(RepositoryStore, name)) for name in (
    "get", "get_campaign_access_facts", "refresh_from_database",
    "_reload_repository", "_reload_committed_repository", "get_compact_advance_campaign",
    "_read_campaign_browser_context",
))
_WIKI_REPOSITORY_METHODS = tuple((name, getattr(Repository, name)) for name in (
    "get_campaign", "search_pages", "visible_pages",
))
_WIKI_CAMPAIGN_METHODS = tuple((name, _capture_function_recipe(vars(Campaign)[name]))
    for name in ("visible_pages", "is_page_visible"))
_WIKI_PAGE_ORDER = _models_module.page_sort_key
_WIKI_SOURCE_FUNCTIONS = tuple((name, _capture_function_recipe(vars(_repository_module)[name]))
    for name in ("load_campaign_config", "load_campaign", "hydrate_campaign", "resolve_campaign_links",
                 "build_page_redirect_index", "build_alias_index", "resolve_link_targets"))
_WIKI_GRAPH_FUNCTIONS = tuple((module, name, _capture_function_recipe(vars(module)[name]))
    for module, names in (
        (_repository_module, ("resolve_link_target", "normalize_lookup", "slugify",
                              "extract_obsidian_targets", "_classify_obsidian_targets")),
        (_models_module, ("page_sort_key", "section_sort_key", "subsection_sort_key", "is_deprecated_wiki_identity")),
        (campaign_page_store, ("_copy_memoized_committed_pages", "_copy_page", "_stock_wiki_page_order")),
    ) for name in names)
_WIKI_GRAPH_PAGE_PROVIDERS = tuple((name, _capture_function_recipe(vars(CampaignPageStore)[name]))
    for name in ("list_pages", "_map_page", "_map_page_from_decoded_metadata"))
_WIKI_GRAPH_TYPES = tuple(_capture_class_recipe(
    kind, functions=methods, slots=True,
    inherited=("__new__", "__getattribute__", "__reduce__", "__reduce_ex__") + inherited,
    absent=("__getattr__", "__deepcopy__", "__getnewargs__", "__getnewargs_ex__", "__dict__") + absent,
) for kind, methods, inherited, absent in (
    (Campaign, ("__init__",), ("__setattr__", "__getstate__"), ("__setstate__",)),
    (_models_module.Page, ("__init__",), ("__setattr__", "__getstate__"), ("__setstate__",)),
    (_models_module.WikiLinkIndex, ("__init__", "__getstate__", "__setstate__"), (), ()),
))
_WIKI_GRAPH_DEPRECATION = vars(_models_module.Page)["is_deprecated_wiki_overview"]
_WIKI_GRAPH_DEPRECATION_RECIPE = _capture_function_recipe(_WIKI_GRAPH_DEPRECATION.fget)
_WIKI_GRAPH_DEPRECATION_VALUES = tuple((name, frozenset(vars(_models_module)[name]))
    for name in ("DEPRECATED_WIKI_SECTIONS", "DEPRECATED_WIKI_PAGE_TYPES"))
_WIKI_GRAPH_COPY = deepcopy
_WIKI_GRAPH_COPY_CODE = deepcopy.__code__
_WIKI_GRAPH_COPY_DEFAULTS = deepcopy.__defaults__
_DOCUMENT_CAMPAIGN_COPY = _capture_function_recipe(replace)
_WIKI_GET_DB = get_db
_WIKI_NOT_ADMITTED = object()


def _ordinary_wiki_store(store):
    if type(store) is not RepositoryStore:
        return False
    store_class = vars(RepositoryStore)
    settings = object.__getattribute__(store, "__dict__")
    return (store_class.get("__getattribute__", object.__getattribute__) is object.__getattribute__
            and "page_store" not in store_class and not any(name in settings for name, _ in _WIKI_STORE_METHODS)
            and all(store_class.get(name) is implementation for name, implementation in _WIKI_STORE_METHODS)
            and all(vars(Repository).get(name) is implementation for name, implementation in _WIKI_REPOSITORY_METHODS)
            and _models_module.Campaign is Campaign
            and all(_function_recipe_matches(recipe, vars(Campaign).get(name))
                    for name, recipe in _WIKI_CAMPAIGN_METHODS)
            and _models_module.page_sort_key is _repository_module.page_sort_key is _WIKI_PAGE_ORDER
            and _native_campaign_access_mapper(settings.get("page_store"))
            and load_campaign is _repository_module.load_campaign
            and load_campaign_config is _repository_module.load_campaign_config
            and hydrate_campaign is _repository_module.hydrate_campaign
            and resolve_campaign_links is _repository_module.resolve_campaign_links
            and all(_function_recipe_matches(recipe, vars(_repository_module).get(name))
                    for name, recipe in _WIKI_SOURCE_FUNCTIONS))


def combat_table_campaign_facts(store, campaign_slug):
    from .committed_publication import combat_table_facts_request

    return checked_campaign_facts(store, campaign_slug) if combat_table_facts_request(campaign_slug) else None


def _stock_checked_campaign_repository(store):
    return (_stock_campaign_access_facts(store)
            and all(_function_recipe_matches(recipe, vars(owner).get(name))
                    for owner, name, recipe in _CHECKED_CAMPAIGN_REPOSITORY_RECIPES))


def checked_campaign_facts(store, campaign_slug):
    if _stock_checked_campaign_repository(store):
        facts = store.get_campaign_access_facts(campaign_slug)
        if facts is not None and facts.link_fields_valid:
            return facts
    return None


def _read_selected_manager_repository(reader):
    from .committed_publication import (
        manager_content_read_request, manager_edit_recovery_request, session_closeout_read_request, systems_document_request,
    )

    store, slug = reader.store, reader.campaign_slug
    recovery = manager_edit_recovery_request(slug)
    settings_only = recovery or manager_content_read_request(slug, api_only=True)
    if not ((recovery or session_closeout_read_request(slug)
             or systems_document_request(slug) or manager_content_read_request(slug))
            and _stock_checked_campaign_repository(store)):
        return None
    try:
        spec = load_campaign_config(store.campaigns_dir / slug / "campaign.yaml")
        if spec.slug != slug:
            return None
        campaign = (hydrate_campaign(spec.config_path, spec, []) if settings_only else
                    load_campaign(spec.config_path, _DatabaseAuthoritativePageStore(store.page_store), config_spec=spec))
    except ValueError:
        return None
    if not settings_only and request.endpoint != "campaign_systems_entry_detail":
        resolve_campaign_links(campaign)
    return Repository({slug: campaign}, store.page_store, (), (spec,))


def owns_systems_entry_document(store, campaign_slug):
    from .committed_publication import systems_document_request

    return (systems_document_request(campaign_slug) and request.endpoint == "campaign_systems_entry_detail"
            and _active_manager_reader(store) is not None
            and has_reusable_committed_campaign_facts(store, campaign_slug))


def owns_manager_content_document(store, campaign_slug):
    from .committed_publication import manager_content_read_request, WIKI_EDIT_RECOVERY_ENDPOINTS

    return ((manager_content_read_request(campaign_slug) and _active_manager_reader(store) is not None
             and has_reusable_committed_campaign_facts(store, campaign_slug))
            or (has_request_context() and request.endpoint in WIKI_EDIT_RECOVERY_ENDPOINTS
                and owns_manager_edit_recovery(store, campaign_slug)))


def owns_manager_edit_recovery(store, campaign_slug):
    from .committed_publication import manager_edit_recovery_request

    return (manager_edit_recovery_request(campaign_slug) and _active_manager_reader(store) is not None
            and has_reusable_committed_campaign_facts(store, campaign_slug))


def manager_content_page_proofs(store, campaign_slug):
    from .committed_publication import _mapper_row_charge, _page_row_facts, _stock_page_rows_supported

    if not owns_manager_content_document(store, campaign_slug):
        return None
    reader = _campaign_facts_reader.get()
    if reader.manager_page_proofs is None:
        witness = reader.facts_basis
        native = witness is not None and _stock_page_rows_supported(campaign_slug, reader.connection)
        key = (store.page_store, store.campaigns_dir, witness)
        saved = store._manager_page_proof_memo
        if native and type(saved) is tuple and len(saved) == 2 and saved[0] == key:
            reader.manager_page_proofs = saved[1]
        else:
            observed = _page_row_facts(campaign_slug, connection=reader.connection)
            rows = tuple(({name: row[name] for name in _MANAGER_PAGE_FIELDS}, source["revision"])
                         for row, source in observed)
            reader.manager_page_proofs = tuple((MappingProxyType(row), number) for row, number in rows)
            if (native and all(type(row) is sqlite3.Row for row, _source in observed)
                    and sum(_mapper_row_charge(row) or 8 * 1024 * 1024 + 1
                            for row, _revision in rows) <= 8 * 1024 * 1024):
                # Retain the selected projection fields, without duplicate
                # search text. Reuse requires the exact current page/settings witness.
                store._manager_page_proof_memo = key, reader.manager_page_proofs
    return reader.manager_page_proofs


def manager_content_page_rows(store, campaign_slug):
    proofs = manager_content_page_proofs(store, campaign_slug)
    return tuple(row for row, _revision in proofs) if proofs is not None else None


def link_systems_overlay_campaign(campaign):
    """Add the ordinary link index only after a visible Mechanics overlay hits."""
    linked = replace(campaign, pages={slug: replace(page) for slug, page in campaign.pages.items()})
    resolve_campaign_links(linked)
    return linked


def committed_asset_campaign(store, campaign_slug):
    """Read the asset root within the caller's owned campaign observation."""
    from .committed_publication import CommittedSourceConflict, campaign_asset_read_request

    if not campaign_asset_read_request(campaign_slug) or not _ordinary_wiki_store(store):
        return None
    try:
        config_path = store.campaigns_dir / campaign_slug / "campaign.yaml"
        spec = load_campaign_config(config_path)
        if spec.slug != campaign_slug:
            return None
        facts = store.get_campaign_access_facts(campaign_slug)
        if (facts is None or not facts.link_fields_valid
                or not has_reusable_committed_campaign_facts(store, campaign_slug)):
            return None
        return hydrate_campaign(config_path, spec, [])
    except (CommittedSourceConflict, TypeError, ValueError):
        # The ordinary path owns errors and unsupported provider behavior.
        return None


def _active_public_wiki_reader(store):
    from .committed_publication import CommittedSourceConflict, _native_page_proof

    reader = _campaign_facts_reader.get()
    if reader is None or reader.wiki_repository is None or reader.store is not store:
        return None
    if (not reader.current(store, reader.campaign_slug) or not _ordinary_wiki_store(store)
            or not _native_page_proof(reader.campaign_slug)):
        raise CommittedSourceConflict("The public Wiki read no longer owns its source snapshot.")
    return reader


def _active_manager_reader(store):
    from .committed_publication import CommittedSourceConflict, _native_page_proof

    reader = _campaign_facts_reader.get()
    if reader is None or not reader.manager_read or reader.store is not store:
        return None
    if (not reader.current(store, reader.campaign_slug) or not _ordinary_wiki_store(store)
            or not _native_page_proof(reader.campaign_slug)):
        raise CommittedSourceConflict("The manager read no longer owns its source snapshot.")
    return reader


def manager_campaign_read(view, *, qualified=None, identity_denied=None):
    """Let manager documents share a committed repository during one read."""
    not_admitted = object()

    @wraps(view)
    def wrapped(*args, **kwargs):
        from .auth import can_manage_campaign_systems, clear_campaign_visibility_cache, has_current_request_read_identity
        from .committed_publication import (
            CommittedSourceConflict, _native_page_proof, _snapshot_connection_supported, _stock_page_rows_supported, active,
            manager_campaign_read_request, manager_content_read_request, manager_edit_recovery_request,
            read_snapshot, systems_document_request, WIKI_EDIT_RECOVERY_ENDPOINTS,
        )
        from .systems_access import (
            native_systems_management_request, systems_management_catalog_prepared,
            systems_management_scope_allowed, systems_management_visibility,
        )

        slug = kwargs.get("campaign_slug")
        store = current_app.extensions.get("repository_store")
        if (not manager_campaign_read_request(slug) or get_db is not _WIKI_GET_DB
                or not _ordinary_wiki_store(store) or (qualified is not None and not qualified())):
            return view(*args, **kwargs)
        connection = get_db()
        if connection.in_transaction or not _snapshot_connection_supported(connection):
            return view(*args, **kwargs)
        systems_management = native_systems_management_request(slug)
        systems_document = systems_document_request(slug)
        manager_content = manager_content_read_request(slug)
        edit_recovery = manager_edit_recovery_request(slug)
        read_only = systems_management or systems_document or manager_content or edit_recovery
        review_store = (current_app.extensions["systems_service"].store
                        if systems_document and request.endpoint != "campaign_systems_entry_detail" else None)
        review_revision = None

        @read_snapshot
        def render():
            nonlocal review_revision
            try:
                activated = active()
            except CommittedSourceConflict:
                # The view has not run. Its ordinary guard owns the integrity response.
                return not_admitted
            if not activated or not _native_page_proof(slug):
                return not_admitted
            with reuse_committed_campaign_facts(store, slug) as admitted:
                if not admitted:
                    return not_admitted
                reader = _campaign_facts_reader.get()
                reader.fence_committed_read(store, slug)
                if not has_current_request_read_identity():
                    if identity_denied is not None:
                        return identity_denied()
                    abort(403)
                with systems_management_visibility() if read_only else nullcontext():
                    if systems_management and (not systems_management_scope_allowed(slug)
                                               or not systems_management_catalog_prepared(slug, connection)):
                        return not_admitted
                    reader.manager_read = True
                    if systems_document and (not _stock_wiki_graph_providers()
                                             or checked_campaign_facts(store, slug) is None
                                             or not systems_management_catalog_prepared(slug, connection)):
                        return not_admitted
                    if manager_content or edit_recovery:
                        if not _stock_wiki_graph_providers():
                            return not_admitted
                        reader.manager_repository = _read_selected_manager_repository(reader)
                        if (reader.manager_repository is None or not _stock_page_rows_supported(slug, connection)
                                or checked_campaign_facts(store, slug) is None):
                            return not_admitted
                    if (((manager_content and request.endpoint in {"api.dm_content_state",
                            "campaign_dm_content_subpage_view", "campaign_dm_content_edit_player_wiki_page"})
                         or (edit_recovery and request.endpoint in WIKI_EDIT_RECOVERY_ENDPOINTS))
                            and can_manage_campaign_systems(slug) and not systems_management_catalog_prepared(slug, connection)):
                        return not_admitted
                    if not read_only:
                        clear_campaign_visibility_cache(slug)
                    if review_store is not None:
                        review_revision = review_store.get_durable_revision()
                    response = view(*args, **kwargs)
                    _active_manager_reader(store)
                if read_only and connection.execute("PRAGMA query_only").fetchone()[0] != 1:
                    raise CommittedSourceConflict("Manager document lost its read-only snapshot.")
                return response

        if read_only:
            was_query_only = connection.execute("PRAGMA query_only").fetchone()[0] == 1
            try:
                if not was_query_only:
                    connection.execute("PRAGMA query_only=ON")
                result = render()
            finally:
                if not was_query_only:
                    connection.execute("PRAGMA query_only=OFF")
        else:
            result = render()
        if (review_revision is not None and result is not not_admitted and result.status_code == 200
                and review_store.get_durable_revision() != review_revision):
            # The kernel's closing reads are pinned inside the owned snapshot.
            # Preserve its fresh check before releasing the rendered review.
            from .systems_routes import render_changed_mechanics_review

            if not has_current_request_read_identity():
                abort(403)
            clear_campaign_visibility_cache(slug)
            return render_changed_mechanics_review(slug)
        return view(*args, **kwargs) if result is not_admitted else result

    return wrapped


def public_wiki_read(ordinary_repository_provider, *, prepare=None):
    """Scope stock Wiki authorization and response construction to one read."""
    from . import auth

    store_provider = auth.get_repository_store
    access_facts_provider = auth.get_campaign_access_facts

    def decorate(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            from .auth import campaign_integrity_unavailable_response
            from .committed_publication import CommittedSourceConflict, _snapshot_connection_supported

            slug = kwargs.get("campaign_slug")
            store = current_app.extensions.get("repository_store")
            if (request.endpoint in _PUBLIC_WIKI_READ_ENDPOINTS and request.method in {"GET", "HEAD"}
                    and type(slug) is str and get_db is _WIKI_GET_DB and ordinary_repository_provider()
                    and auth.get_repository_store is store_provider
                    and auth.get_campaign_access_facts is access_facts_provider
                    and _ordinary_wiki_store(store)):
                connection = get_db()
                if not connection.in_transaction and _snapshot_connection_supported(connection):
                    try:
                        if prepare is None:
                            response = _run_public_wiki_read(store, slug, view, args, kwargs)
                        else:
                            from .systems_access import systems_management_visibility

                            was_query_only = connection.execute("PRAGMA query_only").fetchone()[0] == 1
                            try:
                                if not was_query_only:
                                    connection.execute("PRAGMA query_only=ON")
                                with systems_management_visibility():
                                    response = _run_public_wiki_read(store, slug, view, args, kwargs, prepare=prepare)
                            finally:
                                if not was_query_only:
                                    connection.execute("PRAGMA query_only=OFF")
                    except CommittedSourceConflict:
                        return campaign_integrity_unavailable_response()
                    if response is not _WIKI_NOT_ADMITTED:
                        return response
            return view(*args, **kwargs)
        return wrapped
    return decorate


def _run_public_wiki_read(store, slug, view, args, kwargs, *, prepare=None):
    from .auth import clear_campaign_visibility_cache
    from .combat_observation_cache import before_snapshot_read, native_wiki_image_cache
    from .committed_publication import CommittedSourceConflict, _native_page_proof, active, read_snapshot

    observation = (before_snapshot_read(get_db(), wiki_images=True)
                   if request.endpoint in _PUBLIC_WIKI_IMAGE_ENDPOINTS else None)

    @read_snapshot
    def render():
        if not active() or not _native_page_proof(slug):
            return _WIKI_NOT_ADMITTED
        with reuse_committed_campaign_facts(store, slug) as admitted:
            if not admitted:
                return _WIKI_NOT_ADMITTED
            reader = _campaign_facts_reader.get()
            reader.fence_committed_read(store, slug)
            # Activation has pinned the database snapshot. Confirm that it was
            # opened under the same observer version sampled before BEGIN.
            if observation is not None and reader.marker is not None:
                cache, version = observation
                if native_wiki_image_cache(cache) and cache.observe() is version:
                    reader.wiki_image_snapshot = observation
            g.committed_public_wiki_attempt = True
            _materialize_public_wiki(reader)
            clear_campaign_visibility_cache(slug)
            if prepare is not None and (reader.facts_basis is None or not prepare(slug, reader.connection)):
                return _WIKI_NOT_ADMITTED
            response = view(*args, **kwargs)
            _active_public_wiki_reader(store)
            if prepare is not None and reader.connection.execute("PRAGMA query_only").fetchone()[0] != 1:
                raise CommittedSourceConflict("Wiki search lost its read-only snapshot.")
        # The savepoint must survive before a proof can be shared across reads.
        # Publish no metadata from an interrupted or replaced transaction.
        if reader.wiki_graph_update is not None and _stock_wiki_graph_policy():
            store._public_wiki_graph_memo = reader.wiki_graph_update
        if reader.wiki_image_snapshot is not None and reader.wiki_proved_image_types:
            cache, version = reader.wiki_image_snapshot
            if native_wiki_image_cache(cache):
                cache.remember_wiki_image_media_types(version, reader.wiki_proved_image_types)
        return response
    return render()


def reuse_public_wiki_image_media_type(campaign_slug, page_ref, revision, asset_ref, decoder_basis, prove):
    from .combat_observation_cache import native_wiki_image_cache
    from .committed_publication import _native_page_image_decoder_basis

    reader = _campaign_facts_reader.get()
    if (reader is None or reader.wiki_image_snapshot is None
            or reader.campaign_slug != campaign_slug or not _active_public_wiki_reader(reader.store)):
        return prove()
    cache, version = reader.wiki_image_snapshot
    if not native_wiki_image_cache(cache):
        return prove()
    source = campaign_slug, page_ref, revision, asset_ref, decoder_basis
    media_type = cache.wiki_image_media_type(version, source)
    if media_type is None:
        media_type = prove()
        if _native_page_image_decoder_basis() == decoder_basis:
            reader.wiki_proved_image_types[source] = media_type
    return media_type


def _stock_wiki_graph_policy():
    for name, expected in _WIKI_GRAPH_DEPRECATION_VALUES:
        current = vars(_models_module).get(name)
        if type(current) is not set:
            return False
        current = current.copy()
        if not all(type(value) is str for value in current) or current != expected:
            return False
    return campaign_page_store._stock_wiki_page_order()


def _stock_wiki_graph_providers():
    return (all(_function_recipe_matches(recipe, vars(CampaignPageStore).get(name))
                for name, recipe in _WIKI_GRAPH_PAGE_PROVIDERS)
            and _repository_module.WikiLinkIndex is _models_module.WikiLinkIndex
            and vars(_models_module.Page).get("is_deprecated_wiki_overview") is _WIKI_GRAPH_DEPRECATION
            and _function_recipe_matches(_WIKI_GRAPH_DEPRECATION_RECIPE, _WIKI_GRAPH_DEPRECATION.fget)
            and _stock_wiki_graph_policy()
            and deepcopy is _WIKI_GRAPH_COPY and deepcopy.__code__ is _WIKI_GRAPH_COPY_CODE
            and deepcopy.__defaults__ is _WIKI_GRAPH_COPY_DEFAULTS
            and all(_class_recipe_matches(recipe) for recipe in _WIKI_GRAPH_TYPES)
            and all(_function_recipe_matches(recipe, vars(module).get(name))
                    for module, name, recipe in _WIKI_GRAPH_FUNCTIONS))


_DM_CONTENT_SYSTEM_READS = tuple(
    (name, _capture_function_recipe(vars(_system_policy_module)[name]))
    for name in ("normalize_system_code", "_normalize_system_key", "system_policy_for_code", "default_systems_library_slug")
)
_DM_CONTENT_SYSTEM_CODES = _system_policy_module._SYSTEM_CODE_BY_KEY.copy()
_DM_CONTENT_SYSTEM_LIBRARIES = tuple(
    (code, policy, policy.default_systems_library_slug)
    for code, policy in _system_policy_module._SYSTEM_POLICIES.items()
)


def _stock_campaign_access_facts(store):
    policies = _system_policy_module._SYSTEM_POLICIES
    return (_ordinary_wiki_store(store) and _stock_wiki_graph_providers()
            and all(_function_recipe_matches(recipe, vars(_system_policy_module).get(name))
                    for name, recipe in _DM_CONTENT_SYSTEM_READS)
            and type(_system_policy_module._SYSTEM_CODE_BY_KEY) is dict
            and _system_policy_module._SYSTEM_CODE_BY_KEY == _DM_CONTENT_SYSTEM_CODES
            and type(policies) is dict and len(policies) == len(_DM_CONTENT_SYSTEM_LIBRARIES)
            and all(policies.get(code) is policy and policy.default_systems_library_slug == library
                    for code, policy, library in _DM_CONTENT_SYSTEM_LIBRARIES))


def _public_wiki_graph_basis(reader):
    from .committed_publication import _committed_campaign_page_basis, _stock_page_rows_supported

    if (request.endpoint not in _PUBLIC_WIKI_READ_ENDPOINTS
            or (request.view_args or {}).get("campaign_slug") != reader.campaign_slug
            or (request.method == "HEAD" and (request.content_length or request.environ.get("wsgi.input_terminated")))
            or not reader.can_reuse(reader.store, reader.campaign_slug)
            or not _stock_page_rows_supported(reader.campaign_slug, reader.connection)
            or not _stock_wiki_graph_providers()):
        return None
    return _committed_campaign_page_basis(reader.campaign_slug, reader.connection)


def _materialize_public_wiki(reader):
    store, slug = reader.store, reader.campaign_slug
    capture_query = (request.endpoint in _PUBLIC_WIKI_QUERY_ENDPOINTS
                     and bool(request.args.get("q", "").strip()))
    text_by_route = {} if capture_query else None
    campaign = None
    basis = None
    reused = False
    collected = text_by_route
    if reader.connection.execute(
        "SELECT 1 FROM committed_source_current WHERE campaign_slug=? AND object_kind='config' LIMIT 1",
        (slug,),
    ).fetchone() is not None:
        try:
            spec = load_campaign_config(store.campaigns_dir / slug / "campaign.yaml")
            if spec.slug == slug:
                basis = _public_wiki_graph_basis(reader)
                saved = store._public_wiki_graph_memo
                if (basis is not None and type(saved) is _PublicWikiGraph and saved.page_store is reader.page_store
                        and saved.campaigns_dir == reader.campaigns_dir and saved.basis == basis):
                    # The selected article can populate body and rendered HTML on its page.
                    campaign = _WIKI_GRAPH_COPY(saved.campaign)
                    if capture_query:
                        text_by_route = saved.search_text.copy()
                    reused = True
                else:
                    collected = {} if basis is not None else text_by_route
                    pages = store.page_store.list_pages(slug, _wiki_search_text=collected)
                    campaign = hydrate_campaign(spec.config_path, spec, pages)
                    if capture_query:
                        text_by_route = collected
        except ValueError:
            # Invalid selected campaigns are omitted by the ordinary repository.
            campaign = None
    if campaign is not None:
        if not reused:
            resolve_campaign_links(campaign)
            if basis is not None and collected.keys() == campaign.pages.keys():
                # Keep this private copy body-free and detached from request rendering.
                reader.wiki_graph_update = _PublicWikiGraph(
                    reader.page_store, reader.campaigns_dir, basis, _WIKI_GRAPH_COPY(campaign), collected.copy(),
                )
        if reused or reader.wiki_graph_update is not None:
            reader.facts_basis = basis
        reader.facts = CampaignAccessFacts(campaign.slug, campaign.system, campaign.systems_library_slug)
        reader.wiki_pages = tuple(campaign.visible_pages())
    reader.wiki_repository = Repository({slug: campaign} if campaign is not None else {}, store.page_store)
    reader.wiki_text = text_by_route


def public_wiki_pages(repository, campaign_slug, query):
    reader = _campaign_facts_reader.get()
    if reader is not None and reader.wiki_repository is repository and reader.campaign_slug == campaign_slug:
        _active_public_wiki_reader(reader.store)
        normalized = query.strip().lower()
        if not normalized:
            return list(reader.wiki_pages)
        if reader.wiki_text is not None:
            return [page for page in reader.wiki_pages if normalized in reader.wiki_text[page.route_slug]]
    return repository.search_pages(campaign_slug, query)


def public_wiki_search_matches(campaign, query, *, limit):
    """Return references from the ordered, currently verified Wiki graph."""
    reader = _campaign_facts_reader.get()
    if (reader is None or request.endpoint != "campaign_global_search" or reader.wiki_text is None
            or reader.facts_basis is None or reader.campaign_slug != campaign.slug
            or not _active_public_wiki_reader(reader.store)
            or reader.wiki_repository.get_campaign(campaign.slug) is not campaign):
        return None
    prefix = f"db://{campaign.slug}/"
    normalized = query.strip().lower()
    matches = []
    for page in reader.wiki_pages:
        if normalized not in reader.wiki_text[page.route_slug]:
            continue
        if not page.source_path.startswith(prefix):
            return None
        matches.append((page.source_path[len(prefix):], page))
        if len(matches) >= limit:
            break
    return matches


def public_wiki_read_active(store):
    return _active_public_wiki_reader(store) is not None


# Capture after the repository readers are defined so late-bound dependencies
# are present in their original module namespaces.
_CHECKED_CAMPAIGN_REPOSITORY_RECIPES = tuple(
    (owner, name, _capture_function_recipe(vars(owner)[name]))
    for owner, names in (
        (RepositoryStore, ("get", "refresh_from_database", "_reload_committed_repository", "get_campaign_access_facts")),
        (Repository, ("get_campaign",)),
    )
    for name in names
)
