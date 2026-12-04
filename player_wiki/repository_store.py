from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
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

from flask import current_app, g, has_request_context, request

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
from . import models as _models_module, repository as _repository_module
from ._native_read_policy import _capture_function_recipe, _function_recipe_matches

# Only the linked Play route admits this request-local, single-campaign graph.
_play_linked_repository = ContextVar("play_linked_repository", default=None)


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


_campaign_facts_reader = ContextVar("campaign_facts_reader", default=None)
_PUBLIC_WIKI_READ_ENDPOINTS = frozenset({
    "campaign_view", "section_view", "page_view",
    "api.campaign_wiki_home", "api.campaign_wiki_section", "api.campaign_wiki_page",
})
_PUBLIC_WIKI_QUERY_ENDPOINTS = frozenset({"campaign_view", "api.campaign_wiki_home"})
_PUBLIC_WIKI_IMAGE_ENDPOINTS = frozenset({"page_view", "api.campaign_wiki_page"})
_native_page_list = CampaignPageStore.list_pages
_native_page_mapping = campaign_page_store._native_page_mapping
_native_access_config = load_campaign_config
_native_access_redirects = build_page_redirect_index


def _campaign_read_transaction_ends():
    metrics = get_db_query_metrics()
    return metrics["commit_count"], metrics["rollback_count"]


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
    wiki_repository: Repository | None = None
    wiki_pages: tuple = ()
    wiki_text: dict[str, str] | None = None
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
    from .committed_publication import CommittedSourceConflict, _read_snapshot_owner, _snapshot_owner_current

    owner = _read_snapshot_owner.get()
    if (owner is None or type(store) is not RepositoryStore or not has_request_context()
            or (request.endpoint not in {"campaign_session_chat_state", "campaign_source_health_view", "campaign_asset"}
                and request.endpoint not in _PUBLIC_WIKI_READ_ENDPOINTS)
            or request.method not in {"GET", "HEAD"}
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
        self._combat_access_memo = None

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
        from .committed_publication import active, combat_page_basis, read_snapshot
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
        if reader is not None and reader.facts is not None and reader.can_reuse(self, campaign_slug):
            return reader.facts

        @read_snapshot
        def observe():
            if not active():
                return False, None
            if reader is not None:
                reader.fence_committed_read(self, campaign_slug)
            witness = None
            if (reader is None and type(self) is RepositoryStore
                    and _native_campaign_access_mapper(self.page_store)
                    and load_campaign_config is _native_access_config
                    and build_page_redirect_index is _native_access_redirects):
                witness = combat_page_basis(campaign_slug, get_db())
                if witness is not None:
                    saved = getattr(request, "_cpw_combat_access_facts", None) or self._combat_access_memo
                    if (saved is not None and saved[0] is self and saved[1] is self.page_store
                            and saved[2] == self.campaigns_dir and saved[3] == witness):
                        request._cpw_combat_access_facts = saved
                        return True, saved[4]
            exists = get_db().execute(
                "SELECT 1 FROM committed_source_current "
                "WHERE campaign_slug=? AND object_kind='config' LIMIT 1",
                (campaign_slug,),
            ).fetchone()
            if exists is None:
                return True, None
            try:
                spec = load_campaign_config(self.campaigns_dir / campaign_slug / "campaign.yaml")
                if spec.slug != campaign_slug:
                    return True, None
                pages = self.page_store.list_pages(spec.slug)
                by_route = {}
                for page in pages:
                    if page.route_slug in by_route:
                        raise ValueError("Duplicate page slug in campaign access facts")
                    by_route[page.route_slug] = page
                facts = CampaignAccessFacts(
                    spec.slug, normalize_system_code(spec.config.get("system", "")),
                    default_systems_library_slug(spec.config.get("systems_library", "")),
                )
            except ValueError:
                # Match committed repository omission for an invalid campaign.
                return True, None
            # Redirect conflicts were outside the repository's omission catch.
            build_page_redirect_index(_CampaignAccessPages(
                spec.slug, int(spec.config.get("current_session", 0)), by_route))
            if witness is not None:
                saved = (self, self.page_store, self.campaigns_dir, witness, facts)
                self._combat_access_memo = request._cpw_combat_access_facts = saved
            return True, facts

        activated, facts = observe()
        if activated and facts is not None and reader is not None and reader.can_reuse(self, campaign_slug):
            reader.facts = facts
        return facts if activated else legacy_facts()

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
    "_reload_repository", "_reload_committed_repository",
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


def _active_public_wiki_reader(store):
    from .committed_publication import CommittedSourceConflict, _native_page_proof

    reader = _campaign_facts_reader.get()
    if reader is None or reader.wiki_repository is None or reader.store is not store:
        return None
    if (not reader.current(store, reader.campaign_slug) or not _ordinary_wiki_store(store)
            or not _native_page_proof(reader.campaign_slug)):
        raise CommittedSourceConflict("The public Wiki read no longer owns its source snapshot.")
    return reader


def public_wiki_read(ordinary_repository_provider):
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
                        response = _run_public_wiki_read(store, slug, view, args, kwargs)
                    except CommittedSourceConflict:
                        return campaign_integrity_unavailable_response()
                    if response is not _WIKI_NOT_ADMITTED:
                        return response
            return view(*args, **kwargs)
        return wrapped
    return decorate


def _run_public_wiki_read(store, slug, view, args, kwargs):
    from .auth import clear_campaign_visibility_cache
    from .combat_observation_cache import before_snapshot_read, native_wiki_image_cache
    from .committed_publication import active, read_snapshot, _native_page_proof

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
            response = view(*args, **kwargs)
            _active_public_wiki_reader(store)
        # The savepoint must survive before a proof can be shared across reads.
        # Publish no metadata from an interrupted or replaced transaction.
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


def _materialize_public_wiki(reader):
    store, slug = reader.store, reader.campaign_slug
    capture_query = (request.endpoint in _PUBLIC_WIKI_QUERY_ENDPOINTS
                     and bool(request.args.get("q", "").strip()))
    text_by_route = {} if capture_query else None
    campaign = None
    if reader.connection.execute(
        "SELECT 1 FROM committed_source_current WHERE campaign_slug=? AND object_kind='config' LIMIT 1",
        (slug,),
    ).fetchone() is not None:
        try:
            spec = load_campaign_config(store.campaigns_dir / slug / "campaign.yaml")
            if spec.slug == slug:
                pages = store.page_store.list_pages(slug, _wiki_search_text=text_by_route)
                campaign = hydrate_campaign(spec.config_path, spec, pages)
        except ValueError:
            # Invalid selected campaigns are omitted by the ordinary repository.
            campaign = None
    if campaign is not None:
        resolve_campaign_links(campaign)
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


def public_wiki_read_active(store):
    return _active_public_wiki_reader(store) is not None
