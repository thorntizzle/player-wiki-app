from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
import stat
import time
import sqlite3
from contextlib import contextmanager
from contextvars import ContextVar
from secrets import token_hex
from dataclasses import replace
from pathlib import Path
from dataclasses import dataclass
from threading import Lock

from flask import has_request_context, request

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


_campaign_facts_reader = ContextVar("campaign_facts_reader", default=None)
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
    return (
        type(page_store) is CampaignPageStore
        and getattr(page_store.list_pages, "__func__", None) is _native_page_list
        and campaign_page_store._native_page_mapping is _native_page_mapping
        and _native_page_mapping(page_store)
    )


@contextmanager
def reuse_committed_campaign_facts(store, campaign_slug):
    """Share positive native facts under a checked owner and transaction."""
    from .committed_publication import CommittedSourceConflict, _read_snapshot_owner, _snapshot_owner_current

    owner = _read_snapshot_owner.get()
    if (owner is None or type(store) is not RepositoryStore or not has_request_context()
            or request.endpoint != "campaign_session_chat_state" or request.method not in {"GET", "HEAD"}
            or not _native_campaign_access_mapper(store.page_store)):
        yield
        return
    connection = get_db()
    if not _snapshot_owner_current(owner, connection):
        yield
        return

    reader = _CampaignFactsReader(
        campaign_slug, request._get_current_object(), store, store.page_store,
        store.campaigns_dir, connection, owner, _campaign_read_transaction_ends(),
    )
    state = _campaign_facts_reader.set(reader)
    try:
        yield
    finally:
        _campaign_facts_reader.reset(state)
        if reader.marker is not None:
            if get_db() is not connection or not _snapshot_owner_current(owner, connection):
                raise CommittedSourceConflict("Session source proof no longer owns the read transaction.")
            try:
                connection.execute("RELEASE " + reader.marker)
            except sqlite3.Error as exc:
                raise CommittedSourceConflict("Session source read transaction changed.") from exc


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

    @staticmethod
    def _require_refresh_admission() -> None:
        if get_db().in_transaction:
            raise CampaignRefreshTransactionError("Campaign refresh requires a connection without an active transaction.")

    def get(self) -> Repository:
        linked = _play_linked_repository.get()
        if linked is not None and linked[0] is self:
            return linked[1]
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
        from .committed_publication import active, read_snapshot
        from .character_reconstruction_inputs import current_input_scope
        from .system_policy import normalize_system_code

        if not isinstance(campaign_slug, str):
            return None
        linked = _play_linked_repository.get()
        if linked is not None and linked[0] is self:
            campaign = linked[1].get_campaign(campaign_slug)
            return CampaignAccessFacts(campaign.slug, campaign.system) if campaign is not None else None

        def legacy_facts():
            campaign = self.get().get_campaign(campaign_slug)
            return (CampaignAccessFacts(campaign.slug, campaign.system)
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
                facts = CampaignAccessFacts(spec.slug, normalize_system_code(spec.config.get("system", "")))
            except ValueError:
                # Match committed repository omission for an invalid campaign.
                return True, None
            # Redirect conflicts were outside the repository's omission catch.
            build_page_redirect_index(_CampaignAccessPages(
                spec.slug, int(spec.config.get("current_session", 0)), by_route))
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
