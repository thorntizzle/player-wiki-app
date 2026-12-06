# Flask Architecture And Ownership

Last updated: 2026-09-27

## Owns

- The current Flask application boundary, composition model, domain ownership,
  persistence and presentation split, and the external contracts that later
  rewrite slices must preserve.
- The final Phase 3B transport ownership and route-count statements remain
  part of the shipped Flask boundary. Phase 4 persistence and data-change
  safety is the historical Fly release `224` boundary at exact clean runtime
  commit `b80af7c7b441bb2fcecc763bf6ea4a73f9d85365`.
- Phase 5 presentation behavior is integrated on pushed `main` and was deployed
  as historical Fly release `225` from exact clean commit
  `8766292816f2f91f10085f09f2e372651545eced`, tree
  `292d130a3e76b5208061dd7f58b477305461530b`. The deployment performed no
  explicit database/content sync or private-data write.
- Phase 6 live-workspace, shared async-read, and character-load behavior is
  independently accepted, integrated on pushed `main`, and deployed in
  historical program release `v229` from exact clean commit
  `2c6774b269995320c149dd81e59d842304e740a8`, tree
  `c297efdfaa67e6aa98bef3d52194100fc47948f0`, with runtime subtree
  `8df5d77456ec84877fcb43caf0b26761630bceb1` and test subtree
  `0ea591db4faf8ee86d582958e6506da1c1760ef9`. Its CPython 3.12.12
  canonical suite passed 4,789 tests, skipped 25, and failed 0. Later pushed-main
  workflow, test, and documentation commits were not part of that release; the
  `v229` artifact's runtime subtree remains exact. The release implies no live
  content/database write or incident causality. Separately, user-supplied
  production provenance on 2026-07-28 reports hotfix commit `24f65346` as
  currently deployed; this documentation gate did not query Fly or perform new
  live validation.
- The earlier documented pushed-`main` checkpoint was
  `fac4ac04a10820666b3345cb0fb203e1b3d60638`,
  tree `146aad70a39b85b8559e5f6024b11f1d8ea47148`. Its `player_wiki/`
  subtree is byte-identical to release `225` at
  `85c21039268947c46345fcd4988d6bf1d000a8b3`. The accepted Phase 6 program
  base `ead93a8da1ec4b7a10edf76fc9c40af54b3aa9af` retained that exact runtime
  subtree; the intervening commits hardened workflow, validation, and
  Publisher tooling rather than changing application behavior.

## Native class and subclass semantic read family

The native phase service shares class/subclass progression, unique reference
resolution, unconditional bundles and attained-grant traversal with the public
Systems service through `systems_feature_semantics.py`. The private adapter in
`systems_feature_read_model.py` consumes the complete enabled feature catalog
as one phase-owned immutable observation. The ordinary store and native reader
share the same eager field interpretation, including rich-text sanitation and
timestamps. Native capture avoids constructing an intermediate full mutable
record catalog; it uses the existing frozen record signature and original
public store read identity. Closing guards still re-read and compare the full
mapped catalog, not merely selected records or revision tokens.

Only selected progression/grant outputs and existing embedded-card decorators
receive ordinary detached records. Public full catalogs and mutable record
contracts are unchanged. Current-owner full equality remains required for the
attained collector; the progression APIs retain their supplied-owner semantics.
Campaign-page candidates, complete ambiguity checks, both grant passes and the
exact selected Armor Model rules remain in the shared algorithm. Custom stores
or unsupported providers use the original path before native capture. Nonplain
interpreted catalog values fall through the original facade using the already
captured ordinary store cache; parsing and SQL are not replayed. Facts
and indices are cleared with the phase; no authority verdict or graph is reused
across phases or requests. This is the first semantic family, not a complete
Character read-model migration or a latency guarantee.

Native record eligibility permits Python's optional ordinary `__slotnames__`
cache only as an exact list of the original 17 slot-name strings in order.
Its lazy initialization during copying does not change the record recipe.
Every other original class binding, field, descriptor, constructor and provider
check remains required; malformed or custom cache/layout values use the legacy
path. Eligibility is rechecked rather than cached as a positive verdict.


## Phase 6 Boundary And Evidence

- CLOSED AND SHIPPED: Slices 6.1 through 6.5, route/access/browser contracts,
  the migration ledger, supported local commands, and character-load runtime
  protection. The accepted and deployed runtime candidate and its exact
  runtime/test subtree identities are recorded above.
- INTENTIONALLY DEFERRED: broader first-viewport/live-route mutation adoption
  and durable write-outcome/private-journal presentation. The latter has no
  phase assignment; the Phase 7 planning baseline is limited to conservative
  unknown-outcome refresh/search-before-repeat guidance unless separately
  approved product and authority expand it.
- Phase 6 production acceptance used reduced HTTP-only live checks by explicit
  operator acceptance. Accepted local real-browser evidence remains the
  interaction proof; authenticated production browser interaction was not run.
  No further deploy occurred within the Phase 6 closeout after release `v229`;
  the later user-supplied hotfix provenance is recorded separately above.

## Phase 8 Local Candidate Boundary

- Frozen local release base
  `0f144e51a6a00dd74b005cbf7a19af5acd720be9`, tree and index
  `f989201a91e46bd0c75ed829b5957d5fd88d4294`, has runtime subtree
  `aec65a79385049ebf7f201fb2461ca20e6b1361f`, test subtree
  `c2d983699b6e62d48ab8373e61c03d03921600a2`, and workflow subtree
  `3569ceda3e1ab22ed6bd9932aa2cd6d1ac018cda`. P8.1 composite parity is
  closed. Its independent exact-candidate suite was accepted with 5,039
  collected, 5,007 passed, 32 skipped, and zero failures or errors in one
  invocation.
- The final exact-candidate comparison gate is
  `WAIVED_BY_OPERATOR_RUNNER_FAILURE`, with program credit `NONE` and
  operator-accepted residual unmeasured-regression risk. The retained
  zero-sample runner receipts establish no product or performance result. The
  accepted Phase 4 versus `af3f122e` comparison, maximum ratio
  `1.1444007858546168` within the `1.15` ceiling, is historical support only
  and not exact-`0f144e51` credit. Evidence hashes are recorded in
  [Ops And Fly Deployment](ops-deploy.md#phase-8-local-candidate-and-release-boundary).
- This boundary is local only. Read-only local `main` and the `origin/main`
  tracking ref are both
  `b18bc6e9b85946844487b060309f4a834b10c2ea`, tree
  `4441c13a395830d59b9e2f3418e0c6e85cc29f75`; that commit is the merge base
  with and an ancestor of `0f144e51`. The legacy Player Wiki route delta is
  therefore present in Phase 8. Do not treat `0f144e51` as `main`, pushed,
  deployed, or observed live.
- Phase 8 Combat live metadata performs the player-character snapshot
  synchronization once per live request in nonblocking mode before the
  revision/view-token short circuit. The source token combines the tracked
  Combat snapshot fields and character-state revision/protection evidence with
  validated campaign configuration plus per-character `definition.yaml` and
  `import.yaml` file signatures. An unchanged token skips Character
  materialization, Combat snapshot writes, and the tracker-revision bump;
  actual snapshot differences update the existing rows and bump the tracker
  revision once in the existing transaction.
- A changed Combat response reuses request-local work instead of repeating it:
  the already loaded owned-character set (empty for managers) feeds live-token
  and player-context construction; the second context build disables snapshot
  synchronization; player presentation scopes condition, resource-counter,
  and resource-note reads to its already loaded combatant IDs; and DM Status
  payload rendering reuses its prepared context.
- The Phase 8 candidate introduced no schema or migration, route/API/method or payload-schema,
  authorization/access/View As/CSRF, storage, or polling
  cadence/retry/timeout/token/header contract. Its then-current migration
  registry remained version 9, and its unchanged route manifest remained 299 Flask rules and 308
  method/path contracts: 171 browser, 136 API, and one framework entry. Its
  snapshot synchronization preserves the existing persistence rule that
  writes and the tracker-revision bump occur only for an actual snapshot
  difference.

## Entrypoints And Application Composition

- Flask is the only browser application. `run.py` is the local development
  entrypoint and `wsgi.py` is the WSGI entrypoint; both import the application
  factory exported by `player_wiki/__init__.py`.
- `player_wiki/app.py` defines `create_app()`. The factory loads configuration,
  registers the rich-text template filter, creates the current stores,
  repositories, and services, and publishes those shared objects through
  `app.extensions`.
- `player_wiki/character_routes.py` places the authenticated/access-checked
  Character read behind `CharacterReadAdmission` from
  `character_read_admission.py`. Admission is nonblocking and capped at two
  expensive renders, so saturation returns a generic no-store `503` with
  `Retry-After: 2` while normal navigation and health work retain worker access.
- The extension composition includes the repository and campaign-page stores;
  auth, character-state, Session, Combat, DM Content, and Systems stores; the
  `CharacterRepository`; and the character-state, Session, Combat, DM Content,
  and Systems services. It also publishes the `PlayerWikiReconciler` used by
  browser and API Player Wiki mutation paths and ordinary-request recovery.
- `create_app()` composes the read-only `MechanicsImpactKernel` at
  `app.extensions["mechanics_impact_kernel"]` and its allowlist-only
  `MechanicsImpactPresenter` at
  `app.extensions["mechanics_impact_presenter"]`. The kernel owns bounded queue,
  exact-row, owner-consumer, and existing-interpreter preview orchestration;
  the presenter owns strict browser query parsing, signed continuation,
  selection, return, owner-page, and preview state, safe destinations, and
  sanitized view models. Neither owns persistence, mutation, approval, cache,
  schema, migration, or a generic mechanics interpreter.
- `create_app()` also composes one request-independent `SourceHealthService`
  in `app.extensions["source_health_service"]`. Its stable inventory roster is
  Character definitions, published Mechanics metadata, Combat source
  references, and Encounter Presets; it reuses the existing Systems,
  campaign-page, DM-statblock, and exact Character resolvers. Its dedicated
  cursor key is derived from the existing application secret by HMAC domain
  separation, with no new setting, secret, durable storage, schema, or mutation
  boundary. This original bounded kernel and its Session Readiness consumer
  remain unchanged.
- `player_wiki/source_health_snapshots.py` owns the separate app-lifetime
  `app.extensions["source_health_snapshot_service"]` for the dedicated browser
  GET. It collects only successful complete original kernel continuations,
  freezes allowlisted browser projections as immutable serialized 50-row page
  chunks, and decodes only the requested page on a retained-report read. It
  stores no definitions, Character state, bodies/HTML, raw source metadata,
  fingerprints, audits, or old kernel continuation chain. A purpose-separated
  key from the existing app secret signs opaque random report/page/expiry
  handles; keyed context and quota identities retain no raw actor or campaign
  identifiers. Fresh real/effective actor, View As, membership, manager,
  visibility, campaign/system/library, access-context, and durable Systems
  revision binding precede parsing/lookup and are rechecked before publication.
  The stock committed path collects inventory and targets in one read-only
  SQLite snapshot. It classifies each result window once and serves its
  internal pages from that window within the same read. After the snapshot
  closes, a current credential, matching authorization policy and unchanged
  database observation are required before the browser report is published.
  Retained links replay the completed report as it appeared at generation.
- Snapshot retention is process memory only: a fixed 600-second publication
  TTL (monotonic expiry plus signed expiry), at most 16 completed reports,
  two per real/effective actor plus View As identity, four per campaign, and
  16 MiB total serialized content with 1 MiB per report. Reads never renew TTL.
  Nonblocking admission permits at most two concurrent builds globally, one
  per actor identity and campaign; reservations always release on failure.
  Short locks protect bookkeeping only. Lazy expiry and oldest-completed
  eviction at successful publication enforce quotas; rejected builds preserve
  existing reports. Generation has finite call/check/JSON/query/time limits
  described in [Flask Browser](flask-browser.md). No durable storage, background
  service, telemetry, schema, configuration, or secret is added. On the shipped
  one-worker threaded topology, concurrent requests share this owner; a restart
  or request to another process makes retained state unavailable. This is a
  storage limitation, not a deployment change or live-validation claim.
- `player_wiki/manager_tools_routes.py` owns two private, GET-only app-shell
  registrations at `/campaigns/<campaign_slug>/manager-tools` and
  `/campaigns/<campaign_slug>/manager-tools/session-readiness`.
  `create_app()` injects existing effective-actor access helpers, campaign
  system capabilities, and a bounded authorization-first Encounter Preset
  counter. The registrar authorizes the hub before composing exactly the
  Character Updates, Session Readiness, Encounter Presets, and Source Health
  cards, then leaves each linked domain in control of its own access and
  mutation boundary. The hub performs no Character scan, Session aggregation,
  or Source Health report build. The dedicated readiness GET authorizes
  Campaign Content plus Session management before composing one bounded
  advisory projection from Session, Character, Auth, Source Health, and Combat
  owners. Auth owns the campaign-confined active-player membership and
  Character-assignment intersection. `session_readiness_presenter.py` owns its
  five-state row projection;
  the existing services and repositories retain their data and policy
  ownership. Neither route adds an API, schema, migration, JavaScript,
  polling, background-work, persistence, startup, or cache owner.
- `player_wiki/app.py` owns the remaining direct campaign/browser route
  registration and calls the other registration owners.
  `player_wiki/publishing_routes.py` owns the Blueprint/controller boundary
  for protected Wiki assets, section reads, and page reads; it explicitly
  preserves the supported bare endpoint identifiers `campaign_asset`,
  `section_view`, and `page_view` with exactly one rule per path.
  The same module owns the Player Wiki management routes, including the saved
  preview GET. DM Content
  remains their product-surface and route-policy/manifest domain while the
  publishing module owns their browser transport. `player_wiki/dm_content_routes.py`
  owns the Blueprint/controller boundary for the six statblock and custom-condition
  upload/create, update, and delete mutations. It preserves their supported bare
  endpoint identifiers through explicit compatibility registrations, with exactly
  one registered rule per method/path; DM Content remains their product and policy
  owner. `player_wiki/systems_routes.py` owns one Systems Blueprint/controller
  boundary for the five Systems index, search, source, source-category, and entry
  reads; the source-policy and entry-override browser mutations; and the five custom-entry
  create, edit, update, archive, and restore controllers. It also owns the
  app-admin shared/core permission mutation and the shared-entry edit GET and
  update POST controllers, plus the app-admin browser DND-5E import POST and the
  private mechanics-impact queue and selected-detail GETs. Eighteen explicit
  app-level compatibility registrations preserve those routes' supported bare
  endpoint identifiers and exactly one rule per method/path. `app.py` retains the
  four Systems read-context builders, the Systems control-panel and DM Content
  context builders supplied to that transport module, the injected custom-entry
  DOM-ID helper, `build_systems_import_form()`, and the remaining Systems
  control-panel view. The shared-entry
  form/JSON, resolver, and editor-rendering helpers used only by those
  controllers live with them in `systems_routes.py`. `systems_mutations.py`
  owns original-source identity, changed-field calculation, and the selected
  shared-entry business/provenance/auth-audit transaction.
  The mechanics-impact GETs admit the effective actor before parsing signed
  state, preserve independent authorization for the Characters/equipment,
  published Mechanics, Combat, and preset owner lanes, and render through
  `systems_mechanics_impact_queue.html` and
  `systems_mechanics_impact_detail.html` without page JavaScript.
  `player_wiki/session_routes.py` owns the Session Blueprint/controller boundary
  for 19 live-session browser handlers and rules: nine GET and ten POST rules.
  Its compatibility registrar preserves the supported bare Flask endpoint
  identifiers and one-rule-per-method/path behavior. `app.py` retains Session's
  shared context, rendering, serialization, composition, and dependency wiring.
  Browser and API Session recipient choices use `player_choices.py`. Effective
  player Character ownership is resolved by `auth.py`.
  `character_page_records.py` applies the Character source selection rules through
  each transport's visible-page reader. That selection loads bodies and excludes
  the Sessions section. Wiki and Session resolve existing file assets through
  `asset_delivery.py`. Each transport owns its presentation and provider bindings.
  The Character registrar family owns all 86 Character rules and 93
  method/path contracts across 65 registrar modules, with transport parity
  covered by 68 dedicated transport test modules. `character_routes.py`
  coordinates the browser Character registrations, while the Character API
  registrar modules attach to the existing API Blueprint. Character service,
  repository, state, presenter, and persistence ownership remains unchanged.
  Twelve Auth registrar modules own all 13 Auth rules and 15 method/path
  contracts. `auth.py` owns identity loading, shared auth/access helpers,
  account route dependency wiring, and one direct route decorator.
  `admin.py` retains 14 browser rules, `admin_api_routes.py` owns 12 Admin API rules, and
  `campaign_visibility_routes.py` owns four campaign-visibility rules, for a
  singular 30-rule/30-contract Admin boundary.
  `player_wiki/request_lifecycle.py` registers the global request, response,
  teardown, and error handlers. Request admission runs the capture gate,
  diagnostics, request body checks, identity loading, publication recovery,
  and any opted-in prepared Character admission in that order. Flask runs
  response and teardown callbacks in reverse registration order. Database,
  identity, CSRF, security headers, and prepared Character behavior remain
  owned by their existing modules. `static_assets.py` owns the per-app
  version cache used by template URLs and static response caching.
  `player_wiki/api_errors.py` owns the API v1 prefix and JSON error envelope.
  The global 404 handler uses that envelope for unmatched API v1 URLs and for
  endpoint failures that reach it. Browser 404s use the HTML recovery page.
  The global 413 handler also uses the envelope for paths below `/api/v1/`.
  `player_wiki/api.py` creates and registers the `/api/v1` Blueprint. It retains
  the shared API serializers, authorization, repository and
  service and importer/store composition, request helpers and decorators, the
  remaining nonmoved Systems JSON routes, and cross-domain JSON handlers.
  `combat_routes.py` owns browser Combat command and Combat Character routes.
  Its wiring receives the browser's bound service and presentation callbacks.
  `combat_character.py` owns Combat Character target checks, state actions,
  equipment publication, and the Character views used by Combat and Play.
  `combat_api.py` assembles Combat reads and commands on the existing API
  Blueprint. `dm_content_routes.py` owns DM Content browser pages, their view
  context, and staged-article commands. `dm_content_api.py` owns the DM Content
  JSON reads, statblock commands, and condition commands. Combat and DM Content
  API handlers resolve the active service through the Flask extension binding
  at request time. The existing endpoint names and methods apply to each route.
  `player_wiki/session_api_routes.py` owns 13 live-session JSON handlers and
  explicit registrations on that existing API Blueprint. `api.py` retains the
  Session serializers, shared request/auth/error helpers, service composition,
  and registrar dependency wiring. Character, Auth, and Admin API registrar
  families also attach their extracted handlers to this existing Blueprint;
  they do not create alternate public API roots.
  `player_wiki/systems_api_routes.py` owns 16 Systems handlers and registers
  their 17 rules on that existing Blueprint: eight read handlers across nine
  GET rules plus eight mutation handlers for source policy, entry overrides,
  custom-entry create/update/archive/restore, campaign item-mechanics import,
  and app-admin DND-5E ingest. Systems Control is a Systems-manager read for
  the custom-entry receipt link. The two import reads are the app-admin-only,
  read-only import-run list and detail transports. The two landing/search rules intentionally share
  the supported `api.systems_index` endpoint; the other registrations preserve their existing
  `api.systems_import_run_list`, `api.systems_import_run_detail`,
  `api.systems_source_list`, `api.systems_source_update`,
  `api.systems_entry_override_update`, `api.systems_custom_entry_create`,
  `api.systems_custom_entry_update`, `api.systems_custom_entry_archive`,
  `api.systems_custom_entry_restore`, `api.systems_item_mechanics_import`,
  `api.systems_import_dnd5e`,
  `api.systems_source_detail`,
  `api.systems_source_category_detail`, and `api.systems_entry_detail`
  identifiers.

## Domain Orchestration Owners

Local Foundation Slice A source adds independently invocable
`character_session_admission.py`/`character_session_mutations.py` admission and
mutation orchestration, and `session_projection.py` selected reads/presentation.
App composition injects access and active-Session policy, concrete request and
issuance identity, services and presenters; it owns Flask responses and wiring.
Loaded context reuse grants no edit authority. Rest/item routes reuse their one
initializing load, while spell slots retain noninitializing admission. DM live
projection retains omitted player-chat materialization and unchanged-poll
short-circuiting. These ownership changes are integrated into `main` but have not
been deployed, and make no constant-work or latency claim.

The integrated source extends app-owned return construction for exactly
nine ordinary `run_session_mutation` entries with neither incoming admission nor
loaded context: vitals, resource, inventory quantity, currency, Xianxia active
state, and Xianxia inventory add/update/remove/equipped. This return reuse is
integrated into `main` and has not been deployed. `app.py` carries its one issued admission in
a separate response-only channel through inactive handling and normal/Session
returns. Each actual URL consumer validates existing issuance, concrete request,
current effective actor and every target identity with `consume=False`; competing
response and established context channels refuse with 403. Ordinary normal
Controls still invokes its late permission predicate. Admission/domain helpers,
route modules and the established rest/item/spell paths retain their ownership
and behavior.

Reuse preserves the full first initializing load and access ordering, one
consumed action attempt, Session eligibility/active timing, ended flash before
inactive URL validation, and private protected/unavailable 409 before new return
validation. Action classification, revision and protection checks, feedback,
and unexpected errors stay in their existing sequence without an automatic
retry. Vitals refresh revisions commit with the Character save.
Only campaign/definition navigation facts
are extracted; page aliases/fallbacks, mode, anchors, Session character query and
optional return values retain their normalization. Source/visibility/protection,
campaign/system/spellcasting and missing-state observations formerly made by the
second full load move to the destination GET's existing read/access/normalization
boundary. A POST can redirect where its old return load failed or choose an
earlier supported page before GET normalization; it does not render stale state,
recover/initialize at return time or promise atomic freshness. The bound is at
most one full target Character load in those POSTs, excluding the destination
GET and protected409's permitted campaign-only read; no latency or broader
Foundation completion claim follows.

- Campaign content and publishing: `campaign_content_service.py` owns guarded
  campaign config, page, asset, and character-file operations;
  `campaign_page_store.py`, `repository.py`, and `repository_store.py` own the
  published-page read model; `session_article_publisher.py` prepares and guards
  one-shot Session article conversion, including stable source provenance and
  optional image preparation; `player_wiki_reconciliation.py` performs durable
  page/image/database publication and forward completion for that conversion,
  browser page create/update/unpublish, and API page upsert; and `publisher.py`
  owns the remaining publication workflows.
- Session: `CampaignSessionService` and `CampaignSessionStore` own lifecycle,
  messages, staged/revealed articles, images, and logs. `session_routes.py`
  owns the access-first five-key DM route and fragment selection;
  `player_wiki/static/session-shell.js` owns the one nested DM subview navigation
  controller, History, lazy-retained panes, stale-on-activation refresh, safe
  GET fallback, and retained workflow state. One separate Session DM polling
  controller in `player_wiki/static/session-live.js` owns live updates for the
  single enclosing `data-session-live-root`. Ordinary Session and all non-Tools
  DM views skip
  passive-score construction; DM Tools uses the lightweight
  `character_mechanics_projection.py` path instead of complete Character
  presentation.
- Combat: `CampaignCombatService` and `CampaignCombatStore` own tracker and
  combatant orchestration and persistence. `combat_routes.py` owns the
  authorization-first GET/HEAD `302` redirects from retired Encounter Status
  URLs to Play. It retains the legacy Status poll and mutation fragments and
  the Encounter Setup page at `/combat/dm?view=controls`. Player access through
  `/combat/character` retains its compatibility behavior. `combat-live.js`
  is loaded by Encounter Setup. Play uses its separate compact board controller.
- Character mechanics normalization uses revision-aware process caches with
  single-flight cold builds and detached results in
  `character_mechanics_projection.py`. The selected Character section builds
  only its required managers/catalogs from one reused campaign-page scan.
  Repeated Systems rendering and lookups use the request-local cache in
  `systems_service.py`; owning Systems mutations clear that cache. Durable
  Systems identity and policy context are checked across cache hits, builds,
  and publication; absent revision declines reuse. Character foundations bind
  service identity and campaign-page evidence as well. Prepared Combat detail
  values bind active request lifetime, connection identity/changes, Repository
  and page-store identity, cache generation, and durable revision. Refresh or
  drift invalidates earlier captures. See the [Systems revision contract](systems.md#durable-systems-revision-and-custody).
- DM Content: `CampaignDMContentService` and `CampaignDMContentStore` own
  SQLite-backed statblock bodies and parsed fields plus campaign condition
  definitions; statblock uploads are not retained or mirrored to Markdown. The
  Player Wiki, Systems, and Staged Articles lanes delegate to their owning
  content, Systems, and Session components.
- Characters: `CharacterRepository` hydrates file-backed definitions together
  with `CharacterStateStore` state; `CharacterStateService` owns
  revision-checked mutable-state operations. `character_service.py` owns
  definition/state normalization and merging, while
  `character_mechanics_projection.py` owns mechanics projections.
  `CharacterPublicationCoordinator` owns durable absent-target publication for
  browser native create, Xianxia manual import, first-time Markdown/PDF import,
  and first-time content API create, plus interactive existing-character
  definition/import/state updates across their browser, API, Session, and
  Combat adapters. It also owns portrait set, replacement, and removal as the
  `portrait_upsert` and `portrait_remove` operation kinds.
  `character_update_preview_routes.py` owns the manager-only, server-rendered
  compose/review/apply transport. `character_update_apply.py` owns bounded
  actor/target-bound review tokens, authoritative recomputation and drift
  refusal, the single coordinator crossing, result classification, and
  definition/import/state/audit/semantic readback.
- Systems: `SystemsService` owns shared-library and campaign policy operations,
  entries, overrides, and Systems-linked mechanics; `SystemsStore` owns their
  SQLite persistence, including custom campaign entries, source-policy records,
  entry overrides, and import-run records. `Dnd5eSystemsImporter` in
  `systems_importer.py` executes DND-5E imports, with archive extraction and
  ingest boundaries in `systems_ingest.py`; `systems_routes.py` owns the browser
  invocation, `systems_api_routes.py` owns the JSON transport, and `api.py`
  supplies the JSON transport's importer/store/service composition.

## Persistence Ownership

- `player_wiki/db.py` owns the shared SQLite connection lifecycle and schema
  initialization, delegating ordered schema evolution to `migrations.py`.
  Domain stores own SQL access for auth, page records, character state,
  Session, Combat, DM Content, and Systems data.
- `player_wiki/source_transaction.py` owns the active source transaction guard,
  lexical prepared Rules finalization, and failed-source connection disposal.
  The shared SQLite facade records execution and transaction metrics and
  enforces the active guard through a private authorizer setter.
- `player_wiki/sqlite_read_proof.py` owns the stock SQLite transport and
  adapter identities for committed read producers. Page snapshot ownership,
  Character pair validation, and live-read fallback remain with the source
  producers. A configured or opaque connection uses the ordinary read path.
- `CharacterRepository` combines the committed SQLite definition and import
  metadata with mutable SQLite state from `CharacterStateStore`. The committed
  publisher owns browser mutations and the mirror queue owns file convergence.
  Character updates qualify portrait changes, persist the state CAS, and
  append reviewed page-feature witnesses through bounded operations in the
  original publication reservation. Deferred mirror replay follows commit.
- The retained pre-activation Character compatibility coordinator in
  `character_reconciliation.py` commits either revision-1 new-character state
  or an interactive update's next expected state revision together with a
  `prepared` recovery row in one `BEGIN IMMEDIATE` transaction before atomic
  `definition.yaml` then `import.yaml` publication. Interactive updates retain
  previous and desired YAML/state digests so recovery accepts desired bytes,
  advances only exact prior bytes, and treats missing or third-party bytes as a
  retained `conflict` without reconstruction or overwrite. Active `prepared`,
  `repository_pending`, and `conflict` rows hide and protect that character
  from normal reads, update, delete, and automatic state initialization while
  unrelated characters continue normally; successful refresh and final
  authority validation delete the journal row.
- Guided Character apply uses the same coordinator with the
  `character_update_apply` operation kind. Exact definition/import and SQLite
  state evidence, the desired YAML pair, optional reconciled state, and bounded
  audit metadata are committed as one private recovery record before forward
  file publication. The state revision remains exact for `preserve_exact`; for
  `reconcile_required` it advances once and only reviewed new resource or
  inventory rows may be appended. The `character_update_applied` audit is
  inserted exactly once in the transaction that moves the journal to
  `repository_pending`, before refresh and final journal deletion. Actor user
  deletion sets the retained journal actor foreign key to null without erasing
  the event or metadata, so prepared recovery remains truthful and
  repository-pending recovery cannot duplicate the audit.
- A portrait operation prepares its next SQLite state revision and private
  recovery row together, then proceeds forward in this order: publish the
  desired portrait asset when applicable; publish `definition.yaml`; publish
  `import.yaml`; validate the desired state; durably unlink a superseded
  portrait; commit the `repository_pending` transition; refresh the repository;
  and authoritatively delete the journal. Only after that deletion commits does
  best-effort empty-directory pruning run. If the superseded asset is already
  absent while the journal remains active, recovery durably syncs the retained
  parent directory before advancing so another restart can retry that boundary.
- Active portrait operations inherit the character read-hiding boundary.
  Recovery accepts already-desired evidence, advances only exact prior
  evidence, and retains unexpected, unsafe, or third-party asset evidence as a
  conflict without overwrite. This is forward reconciliation across SQLite
  and campaign files, not a cross-store atomic transaction.
- `CharacterDeletionCoordinator` uses the separate private
  `character_deletion_operations` journal. Its first keyed-lock,
  runtime-lease, `BEGIN IMMEDIATE` transaction is the sole behavioral commit
  point: it revalidates exact prior evidence and both character journals,
  inserts `prepared`, deletes any matching state and assignment, and writes the
  one Controls audit when applicable before any filesystem mutation. Raw
  content deletion writes no audit.
- After that commit, recovery moves only the exact captured definition, import,
  and one exact managed portrait to deterministic private same-parent
  tombstones, transitions to `repository_pending`, proves the repository
  absent, durably removes the tombstones, and deletes the journal under final
  owner, state, database, cross-journal, and file-authority guards. Active rows
  hide and protect the key while unrelated characters and files continue
  normally. Unexpected, unsafe, symlink, special, or third-state authority for
  an exact captured owned resource is retained as a conflict. Multiple exact
  managed portrait candidates cause precommit refusal with no effects.
  Unrelated unmanaged files and siblings are ignored and preserved without
  recursive cleanup. Partial raw targets remain supported, while Combat
  snapshot and string references are preserved.
- `RepositoryStore` and `Repository` provide the campaign and published-content
  repository view. `CampaignPageStore` owns the SQLite published-page read
  model. Player Wiki reconciliation treats mirrored Markdown as authoritative,
  keeps its SQLite page row as a derived read model, and protects pages with an
  active prepared, repository-pending, or conflict publication or deletion
  journal row from filesystem reload upsert or deletion while unrelated pages
  continue to synchronize.
- Filesystem page synchronization parses and validates every unprotected page,
  then skips the page-row upsert when all normalized persisted content fields
  already match. Unchanged rows keep their creation and update timestamps;
  sync-state bookkeeping still runs. Inserts, content changes, missing-page
  deletion and direct-save timestamp behavior retain their existing semantics.
- `committed_source_store.append_publication_rows` writes the matching generation,
  current pointer, admission, journal, and outbox under the config/page or Character
  publication reservation. Config installs its Rules Settings stamp before the pointer
  advances, and Character installs its portrait proof at the same point. The journal
  retains desired bytes and digests alongside the immutable generation for recovery
  and snapshot verification. Character publications retain the primary and import pair.
- Activated committed-source campaign settings reuse pure YAML decoding within
  one HTTP request for at most eight exact byte payloads of at most 64 KiB each.
  Every read still resolves the current admitted generation, verifies its digest
  and validates the settings. Callers receive independent copies of parsed
  values; larger payloads and calls outside a request use ordinary decoding.
  This does not cache authorization, activation, revisions or source proofs.
- Activated page proofs reuse only the pure expected projection inside a
  request, keyed by campaign, page reference, exact generation bytes and the
  selected projection timestamp. The cache is bounded to 512 entries and
  16 MiB of charged content; inputs over 128 KiB use ordinary construction.
  Each call still reads current config/page admission and digests, checks the
  system, selects the projection and compares every expected field. Returned
  projections are detached; rows, permissions and proof verdicts are not cached.
- Committed repository construction leaves filesystem mirror observations to
  explicit diagnostics. An activated `RepositoryStore.status()` call observes
  admitted config, content and asset paths in a read snapshot. Public `/healthz`
  returns status, version, and build ID directly from application metadata.
  The matched `/api/v1/app` endpoint and the health probes skip request recovery.
  Explicit page-sync observations, manager page-repair checks and publication
  and recovery file checks retain their independent paths.
- Builtin Systems library preparation uses the existing request cache only
  under a fresh durable revision and selected library identity. Selection and
  entry/source policy remain current; preparation that changes the revision
  is not cached. Callers receive independent library values.
- The shared Systems request cache initializes each service facade's revision
  marker independently. First use does not evict another facade's valid values;
  a changed known revision still clears all entries. Value keys retain service,
  current policy context, revision and operation identity, with fresh prehit
  and postbuild probes and all owning-write invalidations unchanged.
- Pure HTML sanitation also has a process-local LRU for HTTP calls, keyed by
  exact input and sanitizer policy/function identity. It holds at most 8192
  entries and 16 MiB of charged string/container storage, bypassing inputs or
  outputs over 128 Ki characters. It stores only strings, retaining the same
  allowlists and request Cleaner lifecycle. Source records, authorization,
  security permissions, parsers and mutable Systems entries are never reused
  through this text cache. Calls outside HTTP retain ordinary sanitation.
- The integrated Foundation Slice B implementation separates refresh into
  `campaign_page_refresh.py` source observations, pure payload normalization and
  diff planning, and `CampaignPageStore` authoritative apply. Discovery, reads,
  Markdown/YAML parsing and collision simulation precede the refresh-owned
  `BEGIN IMMEDIATE`. Apply rechecks complete campaign rows, sync-state identity,
  both journals' non-payload active identities, and captured file, directory,
  root and ancestor witnesses before page writes. It performs bounded witness
  checks without walking directories or parsing source inside that transaction.
  Changed upserts retain sorted source visitation before missing-row deletions;
  page changes and sync bookkeeping commit together. Invalid or stale plans
  refuse without an in-call retry. Unchanged page rows receive no upsert.
- Automatic repository reload retains config-path, slug and content-root
  ownership and selects affected campaigns, including shared, overlapping and
  external roots and protection release. Unselected configs and Campaign objects
  are reused without parsing, seeding or link resolution. Replacements resolve
  their whole link graph, and success installs a new Repository object plus its
  specs and consumed tokens together. First load and explicit refresh build all
  views; ambiguous or current/prior duplicate-slug ownership takes one full
  fallback with sorted visitation and the existing last-config-wins behavior.
  Removed configs remove views without deleting old-campaign rows.
- Explicit or required synchronization, first repository load and full refresh
  refuse an active caller transaction before source planning; refusal neither
  commits nor rolls back caller work. Warm reads requiring no refresh remain
  usable. Database-authoritative recovery refresh builds from committed rows,
  suppresses filesystem seeding and retains prior source-consumed evidence or
  marks it unknown, so later ordinary discovery can reconcile source changes
  and journal release.
- Freshness acknowledges captured, validated consumed metadata rather than a
  post-build scan. Stable missing roots retain empty-import behavior while
  protected rows remain; unreadable, non-directory or changing roots refuse.
  Directory metadata conservatively detects nested additions/removals; ancestor
  resolution/object identity detects retargeting without treating unrelated
  sibling metadata churn as a content change. An in-place edit preserving file
  identity, size and mtime can remain undetected. Filesystem changes after the
  final observation remain an external race; no filesystem/database atomicity
  or cross-request snapshot isolation is claimed.
- Refresh is atomic per campaign. An earlier campaign commit may survive a
  later campaign or link-view failure; no partial shared generation or success
  time is published. Failure invalidates shared eligibility so the next call
  performs a full rebuild. This Slice B implementation is accepted and
  integrated into main; acceptance is recorded in program evidence. It has not
  been deployed. It makes no latency or whole-Foundation completion claim.
- `player_wiki_reconciliation.py` stores exact sanitized desired Markdown as a
  private transient recovery payload only while forward completion may need it;
  the payload is nonempty, bounded to 96 MiB, and excluded from normal reads,
  APIs, logs, and audit metadata. It stores no image BLOB. A changed image is
  primary, while identical-image and no-image mutations are Markdown-primary.
  Prepared operations precede the file commit; authoritative Markdown precedes
  a transaction containing page-row, optional browser-audit, and
  `repository_pending` writes. Refresh reads finalized SQLite without
  filesystem resynchronization, final desired authority is revalidated, and
  successful cleanup deletes the journal row. Conflicts retain the recovery
  payload and block that page; repository-pending retries refresh and cleanup.
- The same coordinator uses the separate
  `player_wiki_deletion_operations` journal for browser checked-delete and API
  page delete. The commit is an atomic no-replace move of a nonempty regular
  Markdown file, bounded to 96 MiB, to a short private same-directory non-`.md`
  tombstone. It rejects unsafe paths, symlinks/reparse points, and destination
  races. Page-row deletion, optional browser audit, and
  `repository_pending` transition are one transaction; repository refresh is
  database-authoritative, and durable tombstone cleanup precedes journal
  deletion. Recovery is state-checked and idempotent, conflicts retain the
  journal and any private tombstone evidence, API deletion writes no browser
  audit, and page assets are never deleted by this workflow.

## Presentation Ownership

- `player_wiki/templates/` owns server-rendered page structure and the shared
  Flask shell. `player_wiki/static/` owns shared CSS and browser JavaScript.
- Presenter modules such as `character_presenter.py`, `combat_presenter.py`,
  `session_presenter.py`, `live_presenter.py`, `loading_presenter.py`, and
  `mechanics_impact_presenter.py` build
  reusable view data outside templates.
- `player_wiki/templates/_live_ui_helper.html` owns the shared root-scoped
  async-read policy: one in-flight safe read, 30-second timeout, exponential
  error backoff capped at 30 seconds, pause/resume, unchanged/update settling,
  retry guidance, and mutation-state bookkeeping. `live_presenter.py` owns the
  surface-specific active/idle intervals and 30-second idle threshold;
  `app.py` owns live metadata/diagnostic response headers and route-composed
  payloads. `session-live.js` owns Session polling and mutation transport,
  `session-shell.js` owns Session History/lazy-pane navigation and stale-pane
  activation, and `combat-live.js` owns Encounter Setup polling and mutation
  transport. These ownership seams do not broaden the route,
  access, CSRF, no-JavaScript, or durable write-outcome contracts.
- Flask route handlers in `app.py` may return rendered HTML or JSON for
  browser/live endpoints. The Session Blueprint owns its 19 live-session browser
  transports, while the Session API registrar owns its 13 JSON transports on the
  existing API Blueprint. The publishing Blueprint returns rendered HTML or
  protected campaign asset files. The DM Content Blueprint owns HTML form
  mutation transport for statblocks and custom condition definitions while the
  shared DM Content page/context builder remains in `app.py`. The Systems
  Blueprint owns HTML transport for seven browser reads total: the five Systems
  index, search, source, source-category, and entry reads plus the private
  mechanics-impact queue and selected-detail GETs. It also owns two policy/
  override mutations, five custom-entry lifecycle controllers, the shared/core
  permission mutation, the shared-entry edit GET and update POST controllers,
  and the browser DND-5E import POST;
  Systems product and persistence ownership remains with `SystemsService` and
  `SystemsStore`, while
  DM Content remains the presentation
  lane for the embedded Systems management panel and the Systems control panel
  remains the second custom-entry presentation surface. `api.py` owns shared
  JSON serialization and the `/api/v1` Blueprint; `systems_api_routes.py` owns
  transport for seven Systems read handlers, including the two import-run
  reads, and the eight source-policy, entry-override, custom-entry,
  campaign item-mechanics, and app-admin DND-5E ingest mutation handlers,
  while their service, store, authorization, policy, audit, persistence,
  request-helper, serializer, and full DM Content Systems-payload dependencies
  keep their existing owners. The DND-5E API transport writes one app-global
  success audit after the full import and before run refetch or serialization;
  the existing browser import remains a separate campaign-attributed audited lane.
  The authoritative API surface and payload details are
  documented in [API v1](../api-v1.md).
- Integrated main `a6286f3885c478f825bb7130b109e73ab4fa9546` has 319
  Flask rules, 318 non-static rules, and 329 method/path contracts: 192 browser,
  136 API, and one framework static entry. Ownership is app shell 16/16, Auth
  13/15, Admin 30/30, Publishing 20/20, DM Content 25/25, Systems 35/35, Live
  Session 39/39, Combat 52/52, Characters 88/96, and framework 1/1. Mechanics
  Browser 10B contributes exactly two additive Systems browser GET
  rules/contracts over its parent (317/327 total, 190 browser, Systems 33/33);
  API accounting is unchanged.
- Mechanics Browser 10B implementation commit
  `46b30ec6abfa08706764387e787f19bcae6e31b9`, tree
  `a002fd0ac82387fe2a4a75b52ac2487453b6c671`, was independently accepted with
  848 focused tests plus one expected skip, Chromium 23/23, Linux 6,668 passed,
  and Windows 55 passed. Its integration documents shipped source only: no
  deployment, live verification, live/private-data access, or database/content
  sync is claimed.

## Cross-Cutting Policy

- `auth.py` and `auth_store.py` own authentication, memberships, roles, and
  access helpers. `campaign_visibility.py` owns campaign/scope visibility and
  privacy floors.
- `system_policy.py` owns canonical campaign-system capabilities and route-lane
  policy.
- `rich_text.py` owns the allowlist sanitizer, and `create_app()` registers its
  `safe_rich_html` Jinja filter. The shipped sanitizer contract is documented
  in [Rich-Text Security](rich-text-security.md).
- `csrf.py` owns browser-mutation CSRF enforcement, `security_headers.py` owns
  CSP nonces and response security/cache/privacy headers, and `input_limits.py`
  owns the bounded request and upload envelope.
- `migrations.py` owns ordered, numbered schema evolution and recorded
  migration state. Startup applies those migrations before the production
  server begins accepting requests. Migration
  `0002_player_wiki_reconciliation_operations` owns the publication journal
  schema, while `0003_player_wiki_deletion_reconciliation_operations` carries
  the distinct deletion journal. Migration
  `0004_character_reconciliation_operations` carries the private new-character
  publication journal. Migration `0005_character_reconciliation_updates`
  extends that journal with interactive-update revision evidence and
  constraints; `0006_character_reimport_reconciliation` adds existing-target
  Markdown/PDF reimport kinds; `0007_character_content_api_update_reconciliation`
  adds complete existing-target raw content API updates;
  `0008_character_portrait_reconciliation` carries schema version 8 and adds
  bounded portrait asset evidence; and
  `0009_character_deletion_reconciliation` carries historical schema version 9
  and adds the separate private character deletion journal;
  `0010_campaign_encounter_presets` carries historical schema version 10 and
  adds campaign-owned preset aggregates, ordered entries, actor metadata,
  cascade behavior, a source lookup index, and store-facing constraints without
  altering tracker tables; and `0011_character_update_apply` carries historical
  schema version 11. Migration 11
  admits the journaled apply operation, its exact-or-single-reconciliation
  state invariant, and audit event/metadata columns with nullable actor/target
  foreign keys. It rebuilds existing active character journal rows losslessly.
  `0012_npc_recharge_metadata` owns historical schema version 12. It rebuilds
  `campaign_combatant_resource_counters` with `reset_kind` constrained to
  `source`, `daily`, or `recharge_d6` and a `recharge_threshold` that is
  required from 2 through 6 only for `recharge_d6`. It preserves existing
  counter rows and the combatant lookup index, and backfills case-insensitive exact `Per day`
  labels as `daily` with all other existing rows as `source`; both backfills
  retain a null threshold. `0013_campaign_session_closeouts` owns historical
  schema version 13 and adds the campaign-confined closed-Session aggregate,
  six-item checklist, revision and actor evidence without lifecycle backfill.
  `0014_systems_revision` owns current integrated schema version 14. Its
  singleton opaque 64-character token and 21 INSERT/UPDATE/DELETE triggers on
  the seven covered Systems tables bind identity to the business transaction;
  rollback restores prior identity and other processes read committed identity.
  `SystemsStore` reads it uncached and captures character-read library/revision
  in one snapshot. The version-1 through version-13 migration payloads and
  checksums remain immutable. Integration does not prove live migration or
  deployment.
- `runtime_lease.py` owns the cross-process single-writer lease and startup
  refusal when restore recovery is pending. `backup_archive.py` owns WAL-aware
  verified archives, `restore_transaction.py` owns journaled atomic
  publication/recovery, and `operations.py` exposes the backup, restore,
  status, resume, rollback, and disposable rehearsal command boundary used by
  `ops.py` and `local.ps1`.
- `manage.py` remains the supported local boundary for database initialization,
  auth/membership/assignment/API-token administration, and Systems import or
  metadata-repair commands. `ops.py` remains the supported backup, inspect,
  restore, recovery, rehearsal, artifact, Fly-transfer, and Player Wiki
  reconciliation boundary. `local.ps1` remains the wrapper for environment,
  focused/complete/contract/path-boundary validation, runtime checks, backup/
  restore/reconciliation actions, and explicitly named Fly actions. These
  command surfaces are unchanged; using a Fly or database command still needs
  its separately authorized operator lane.
- `player_wiki_reconciliation_inspection.py` owns the read-only, pre-application
  inspection boundary for active Player Wiki publication and deletion journals.
  `ops.py` and `local.ps1` expose it as the reconciliation dry-run command; it
  does not share the mutation or recovery authority of the coordinators.
  The retained inspection and reconciliation paths use the same pure digest
  comparison. Prepared-runtime Wiki publication and mirror recovery use
  committed-source generations and the outbox, outside the legacy page lock map.
- `player_wiki_reconciliation_operations.py` owns the separate CLI-only,
  backup-gated execution boundary for one exact Player Wiki journal operation.
  This retained operation is scoped to schema 14. It takes the runtime
  lease and requires stable schema-14 inspection before and after its verified
  v2 safety backup. It delegates the selected action to the publication or
  deletion coordinator and verifies terminal journal deletion.
  It adds no UI, API, live, bulk, policy, schema, or character-journal surface.

## Runtime And Recovery Boundary

- The supported production topology is one application process with one
  Gunicorn worker against the SQLite volume. The runtime lease serializes
  state-changing operational workflows; it is not a substitute for a
  multi-writer database architecture.
- Restore publishes through a durable journal. An existing database, including
  a schema-only one, requires a transaction-correlated safety backup before
  publication. A genuinely absent target has no database, SQLite sidecars, or
  campaign files and can be restored without that backup. Rehearsal uses a
  matching synthetic database and exercises the verified v3 safety backup.
  An interrupted transaction blocks startup pending inspection and recovery
  through the restore CLI.
- Liveness is dependency-free; readiness reports database, migration, storage,
  and campaign availability without self-healing or initializing storage. The
  `/healthz`, `/livez`, and `/readyz` paths bypass Player Wiki, character
  publication, and character deletion recovery before any recovery database or
  repository access. Eligible application requests retain all three bounded
  internal recovery triggers. These operational modules are shipped ownership
  seams, not the Blueprint/use-case extraction planned for Phase 3.
- Backup and restore preserve active Player Wiki publication/deletion rows and
  active character publication/update/reimport/content-API/portrait/deletion
  rows. Direct restore and rehearsal require verified v3. A self-consistent
  older v3 archive can restore to a genuinely absent target and report pending
  migrations. Use the checks and preparation steps in the
  [recovery contract](ops-deploy.md#backup-migration-and-recovery-contract)
  before serving the restored installation.
  The revision table travels with the database snapshot; a restored opaque
  token describes restored data, not monotonic progression. Campaign cutover
  seals that table for runtime custody and requires all 21 exact revision
  triggers from trusted application SQL, refusing missing, altered, or extra
  triggers rather than allowing arbitrary executable source schema.
  Current-version portrait rows retain their private desired image bytes
  through verified v3 backup and restore and resume forward recovery.
  Current-version deletion rows retain exact metadata-only recovery evidence
  and resume forward recovery; captured file bytes remain only in their
  private same-parent tombstones.
  Tampered, future, and internally inconsistent producer evidence remains
  rejected.
- Runtime lease ownership, keyed process locks, partial unique active-page and
  active-character indexes, and `BEGIN IMMEDIATE` transactions guard app-owned
  Player Wiki, new-character publication, and interactive existing-character
  updates. An out-of-band external file mutation after the relevant final
  authority check is treated as a new external authority event rather than part
  of the completed app-owned operation.
- Automatic committed-mirror recovery and pre-activation Wiki recovery skip the
  matched Flask `static` endpoint, exact probe/favicon
  paths and the existing mechanics-impact endpoints. Campaign assets, Session
  article images and Character portraits remain eligible because they use
  application state and access controls. Static-looking dynamic paths and
  unmatched routes remain eligible when earlier request guards allow them.
  Recovery is request-driven: app construction does not drain these journals,
  skipped static requests leave pending work unchanged, and the next eligible
  application request attempts bounded recovery. There is no idle-drain promise.
- Pre-activation Character operations stay outside request recovery.
  `character_operation_holds` retains only the keys and statuses needed for
  committed protection and manager repair. Backup and restore preserve the
  original Character journal rows, including the evidence an operator needs to
  review a held operation. The Player Wiki reconciliation CLI covers Wiki
  journals only.
- The reconciliation dry run inspects only active journal-owned work. It checks
  the complete versioned migration/table/index inventory before filters, reads
  SQLite in `mode=ro` and query-only mode with committed-WAL awareness, and
  requires two stable scans of database and relevant filesystem evidence. It
  emits redacted deterministic JSON and fails closed for active restore,
  malformed, unsafe, tampered, future, inconsistent, busy, or changing
  evidence. It does not initialize the app, acquire the runtime lease, create
  storage or temporary files, refresh repositories, invoke recovery, or apply
  a repair.
- The reconciliation apply command accepts only publication or deletion, one
  exact 32-hex operation ID, one of `abandon-precommit`, `resume-forward`, or
  `retry-refresh-cleanup`, and explicit confirmation. It refuses active restore
  recovery and manual-conflict or manual-attention evidence. Failures are
  redacted; success can retain and report bounded verified-backup evidence.
  Repeating a terminal request returns `no_active_operation` rather than
  replaying the coordinator action.
- The Player Wiki dry run accepts a verified applied version-2 ledger for its
  publication journal and verified applied version-3 through version-14 ledgers
  for the publication and deletion journals under the current version-14
  registry. It remains Player-Wiki-only: it neither inspects the character
  publication or deletion journals nor emits their private recovery evidence.

## Storage Split

- SQLite stores auth and membership data, visibility, the published-page read
  model, mutable character state, Session and Combat state, DM Content records,
  and Systems libraries and policy.
- Campaign configuration and character definitions are file-backed under
  `campaigns/<campaign-slug>/`. Published campaign content and assets are
  mirrored as Markdown and files under each campaign directory.
- In production, application code is baked into the image while SQLite and
  campaign content live on the mounted `/data` volume.

## Preserved External Boundaries

- Rewrite slices preserve public URLs, supported endpoint identifiers used by
  `url_for()`, manifests, policy keys, and API links, JSON API shapes, role and
  visibility
  behavior, existing SQLite data, mirrored-content contracts, and Flask browser
  delivery unless an explicitly approved slice changes a named contract.
- API readers should use [API v1](../api-v1.md). The explicit access-policy
  source and deterministic route/API/role/visibility manifest live under
  `docs/contracts/`. These retained static contracts
  are descriptive parity evidence; runtime authorization remains enforced by
  the application rather than by the manifest.

## Transitional Boundary

- `player_wiki/app.py` and `player_wiki/api.py` still contain substantial
  transport, orchestration, serialization, and presentation logic. The current
  services, stores, repositories, presenters, and policy modules provide real
  ownership seams. Publishing read and Player Wiki management routes now have a
  Blueprint/controller boundary, with framework-light presenters and mutation
  orchestration where applicable. The six DM Content statblock/condition
  mutation controllers have their own Blueprint/controller boundary; the mixed
  DM Content shell and subpage context builder remain in `app.py`. The Systems
  Blueprint now owns its seven browser read controllers, including the private
  mechanics-impact queue and selected detail, the source-policy and
  entry-override mutation controllers, and the five custom-entry lifecycle
  controllers plus the shared/core permission and shared-entry editor
  controllers plus the browser DND-5E import controller through eighteen
  compatibility registrations; the Systems context builders, import-form
  builder, templates, importer, service, store, and remaining control-panel view
  keep their existing owners. Fifteen Systems API handlers live in
  `systems_api_routes.py` and contribute 16 explicit rules to the existing
  API Blueprint. Session browser transport now lives in `session_routes.py` as
  19 handlers/rules, and Session JSON transport now lives in
  `session_api_routes.py` as 13 handlers/explicit registrations on the existing
  API Blueprint. Character transport now owns 86 rules/93 method contracts
  across 65 registrar modules; Auth owns 13/15 across 12 registrar modules;
  and Admin owns 30/30 across the 14 `admin.py` browser rules, 12
  `admin_api_routes.py` API rules, and four `campaign_visibility_routes.py`
  rules. The final qualified Phase 3B inventory leaves 26 direct route
  decorators in `app.py`, 35 in `api.py`, one in `auth.py`, and 14 in
  `admin.py`; those modules retain shared helpers, serializers, composition,
  dependency wiring, request hooks, and nonmoved routes.
  Character `/session/character` and character-session routes remain owned by
  Characters, and the low-level content APIs remain owned by Publishing rather
  than Session. App-admin DND-5E ingest
  and the import-run list and detail GET transports now live in
  `systems_api_routes.py`. Phase 3B transport ownership is fully assigned,
  Phase 4 persistence is shipped in historical release `224`, Phase 5 shared
  presentation is shipped in historical release `225`, and the Phase 6 Session
  workspace, shared async-read policy, Combat compatibility redirect, and
  Character read-load boundary shipped in historical program release `v229`
  from the exact accepted candidate identified above. The later user-supplied
  production hotfix provenance remains a separate observed-live boundary.

## Related Current-State Docs

- [Flask Browser App](flask-browser.md)
- [Admin, Auth, And Visibility](admin-auth.md)
- [Published Wiki And Publishing](published-wiki.md)
- [Live Session](live-session.md)
- [Combat](combat.md)
- [DM Content](dm-content.md)
- [Characters Overview](characters-overview.md)
- [Systems Wiki](systems.md)
- [Ops And Fly Deployment](ops-deploy.md)

## Native Source Content Copies

Class/subclass feature lookup can select an exact source bucket before repeated
detachment. Open source phases cache only that unfiltered bucket under the
original operation, campaign, source-policy/subset context and tuple identity.
The complete original map producer and underlying readset still run; fresh
closing guards, all caller filters and independently detached returned values
remain. Default whole-map and unphased lookup behavior are preserved.

Native derivation foundations take ownership of already-detached local item
and spell catalogs. Supplied, static and fallback catalogs receive their input
isolation copy, including fallback cached built-in spell lists/profile
wrappers. The public reusable-foundation normalizer detaches catalogs before
each use. The direct normalizer creates an unexposed foundation and consumes
its owned catalogs once through a private core; its definition, resolved-entry,
page and transient copies and identity checks remain unchanged.
Global memoization, cross-index alias merging and authority/witness caching
are not introduced.

Exact-ref phase page reads use the existing frozen page index and detach only
the requested row. They retain open-phase/campaign checks and the same mapper,
projection/config revision proof and full fresh closing guard. List and
route-slug lookups retain their original ordering and ambiguity behavior.

Reconstruction proficiency bases can prepare category-owner content lazily
within one invocation bound to the concrete open phase service. Per-target
selection, current-source/status rules and digest construction remain; other
providers retain their per-target producer. This content does not escape into
a shared authority or witness cache. Source-state and override point reads
use separately namespaced optional-record projections over the same full map
producers/readsets and policy context. Returned records remain detached;
missing None and an explicitly disabled override False retain their meanings.
Default whole-map and unphased map.get behavior, enabled predicates and fresh
closing guards remain.

Activated native DND Features GET/HEAD producers use separate owned source
phases for shell and selected-section presentation. The shell materializes
only its original visible manifest/body recipe; the selected phase rebuilds
the shell-then-Features body union in its own snapshot. Each returns a detached
DTO only after its fresh guard; phase Page/authority objects are not carried
as trusted inputs between producers. Their distinct component recipes and
activated shell cache-key None remain. Existing pre-dispatch declines use the
original unphased inputs once; entered failures propagate without replay.
Eligibility excludes other sections, POST/protected conflicts and ambient
transactions, with transaction/activation rechecks at each producer. Auth,
header/readiness, rest previews, managers and templates stay outside; their
write/reservation contracts are unchanged.

Ordinary committed page-list mapping captures one connection for its existing
read snapshot. Each canonical row retains its complete page/config/current,
admission, digest, system and projection proof plus current revision stamps.
The private lexical mapper establishes activation after the first pure Page
construction, then reuses that boolean only within the batch snapshot. Empty
batches add no probe; activation failures propagate. JSON decoding, fresh Page
allocation, sorting and owned/ambient cleanup remain; legacy, point, phase and
custom-store mapping paths keep their original behavior. This is no request
admission cache or raw-row authorization shortcut.

For the ordinary default mapper, an explicit lexical owner from the existing
`read_snapshot` transaction can retain the exact proved page/config generation
rows until mapping completes. Nested reads on that same connection may borrow
the owner; an unrelated ambient transaction does not establish ownership.
The mapper repeats digest/tombstone validation at the original post-constructor
revision-stamp positions, without fetching those same rows again. Each access
check still opens its own fresh health observation; no health or permission
success is reused between observations. Full configuration, admission, system,
projection and closing character-source checks remain.
Retention is private, limited to an aggregate conservative 8 MiB scalar-row
charge, and discarded at call end. An unsupported or oversized retention uses
the already-proved projection list with original point revision reads, without
replaying page proofs. Custom providers/constructors/JSON state, nondefault
connections and unknown ambient/write contexts retain ordinary behavior.
Entered ownership or mapper drift refuses instead of replaying callbacks.
Public page lists and phase row/generation APIs keep their existing return
types, omission rules, error ordering and detached mutable Page objects.

Play entry, NPC navigation, Play's Session fragment, browser and versioned
Session polls, and global search and result previews can reuse committed
campaign facts and page projections after a fresh exact observation of the
current page and configuration inputs.
The versioned campaign summary can use the same observation. It serializes
the campaign loaded by its scope gate and evaluates the current viewer's
capabilities before returning the response.
The observation checks the mapped SQLite rows, committed generations, and
admission records. It supplies data to the existing permission checks, which
still run for the current viewer and scope. Reads that need Wiki search text
still collect it from the verified page rows. Other reads retain their owning
path when the observation is unavailable. Compact Combat keeps its own
transaction and roster receipt rules.

On Play, selected Character, and Session fragment reads, later short reads in
the same request can reuse a large campaign's exact page/configuration witness.
Each eligible read checks the original connection and native providers and
matches the SQLite observer version before and after pinning its snapshot.
Small catalogs, borrowed transactions, and changed observations use the
ordinary proof. Activation, membership, scope, visibility, and Character
assignment checks retain their own read paths.

The campaign picker, home redirect, versioned campaign list, and Admin
dashboard and member editor read verified campaign choices without building
alias or backlink graphs. The metadata read validates the committed catalog,
including duplicate page routes and visible redirects, before consuming
settings in the same snapshot. Unsupported readers and input shapes retain
the ordinary repository path. Current membership, visibility, and View As
still determine which choices each viewer can see.

Manager Tools, Session Readiness, Visibility, Rules Settings, and saved draft
Wiki previews can reuse the ordinary campaign graph during one checked SQLite
read. The same observation supplies campaign facts to permission checks and the graph to
the document shell and its loading-media selection. The read rechecks the
credential and effective actor and memberships before evaluating the route's
scopes. Visibility saves and Rules Settings
mutations continue through their own authority and revision checks.

The management page-list API calculates each row's visibility from the
campaign loaded for the list when the row has no committed visibility value.
The list still includes current removal guidance and source repair results.

Canonical point page reads use a private system-only config projection. Its
shared validation core freshly reads current config and runs the existing
complete schema validator before reading the page generation.
Only bounded copy-compatible private parsed content can avoid a full settings
copy; eligibility is plain-content metadata, not a validation result. The
projection returns an immutable normalized system string. Public config reads
still return detached mutable mappings, and deep/unsupported/oversized or
non-request inputs retain the original decode/copy/fresh-parse behavior.
Config/page omission, errors, ownership, digests and transaction/guard rules
are unchanged; no admission or schema success is memoized across snapshots.
Ordinary GET/HEAD page lists can share the config proof within their existing
owned read snapshot, validating config once per batch and retaining every
per-row digest, system and full payload check.
Generation and projection point reads stay in original reference order so an
eager later corrupt SQLite row cannot mask an earlier payload exception.
Empty lists do not inspect config; unhealthy pages remain individually omitted.
Only generations passing admission, tombstone, digest and system checks have
their projections fetched. Original reference order and SQLite row types remain.
Unknown providers, connection wrappers and row/text factories retain singular
reads, as do nonrequest/write callers. Character source phases consume the
proved row/generation pairs without an immediate duplicate generation lookup;
each fresh closing snapshot repeats all batch proofs and complete basis/readset
comparisons. No batch facts or positive proof result crosses snapshots/cards.
Coalescing also requires an existing bounded ordinary request config-content
cache. Its flag alone is insufficient: an identity-only built-in graph check
precedes sizing checks. Absent, custom, malformed or ineligible cached content
retains singular reads before any config evaluation; no cache is primed by the
eligibility check. Cold calls can therefore keep their original cost.

Numeric-status classification can prepare one private input frame within a
single native DND pass. It reuses the pass's exact target values and lazily
captures a read-only payload only for ordinary built-in data and supported
witness wrappers. Every per-target owner hash and authorization decision still
runs. Public owner-digest callers continue to derive fresh inputs. Historical
requalification schemas 3-6 can rebuild their private expected source with one
owned authorization replay, preserving linear replacement and append order,
whole-payload detachment and final digest checks. Unsupported protocols,
cyclic/deep/oversized graphs and nonnative inputs retain the original paths.
These are content-preparation boundaries, not authority or witness caches.

## Pure Committed YAML Parsing

HTTP requests may reuse successful plain YAML mapping parses keyed by exact
immutable input bytes and the current parser/loader identity. Every cached
return, including the first, is deeply detached; aliases retain their normal
within-value relationships. The request-local cache admits inputs up to
256 KiB, at most 64 entries, 32,768 unique nodes and depth 64, with a conservative
16 MiB retained-charge limit. Oversized, deep, unsupported, nonfinite or
nonmapping values and copy-recursion failures retain uncached behavior.
Parser exceptions stay on the ordinary parser path. This general retention
lives on the current request.

Eligible HTTP configuration reads look up exact bytes in their own request-local
mapping cache. A miss delegates through the mapping reader to the general
committed-YAML loader. A miss in the general ordinary YAML cache enters the
parser path, where eligible stock inputs can reuse the process-wide pool of
frozen content by exact text. The pool thaws content for the caller. Every
source generation, admission, and visibility proof retains its own scope.
[Operational cache bounds](ops-deploy.md)

The strict reader preserves original YAML values and exceptions. The existing
mapping reader retains its dict-or-None conversion and original failure tuple.
Character pair, portrait and record-load readers share only this pure parse;
their journal, current-row, admission, digest, owner, system and state checks
remain independent and fresh. Historical actor/revision/source verification,
post-snapshot guards, transaction ownership and publication/CAS checks are
unchanged. No source row, verified batch, canonical digest or positive
admission is cached. Other direct write-operation parse sites are unchanged.

## Campaign Access Facts

Access helpers requiring only campaign presence or system use a fresh narrow
lookup. Activated lookups prove current configuration and target page
projections in one read snapshot, preserving omitted unhealthy pages,
duplicate route refusals and conflicting visible redirects. They reuse page
visibility and redirect validation without constructing aliases or backlinks.
Returned slug/system facts are immutable and are not permission verdicts.
User, membership, role, visibility and own-character checks remain unchanged.
Inactive campaigns and reconstruction input scopes retain full repository
lookup; context and loading-media consumers still load actual page graphs.

## Guarded Character Read Construction

Assignment HTML/API GET presentation uses an owned transaction-bound source
phase for numeric authority and the complete assignment display together.
Mechanical roster-card consumers such as the Session chooser use a separate
exact-character phase for the full producer and formatter. Detached display data leaves only
after a fresh source/state/audit/Systems read-set guard. Missing-library decline
is selected before producer dispatch; conflicts never replay the producer.
Mechanical card conflicts discard the provisional card and retain historical fallback,
while connection cleanup failures propagate. Ambient transactions, borrowed
phases, nonrequest callers and all write/CAS authority paths are unchanged.
The Flask roster route instead uses `present_character_directory`: only name,
class/level, species, background, search and sheet links are materialized. Its
existing record loader still performs committed pair/portrait/state/journal and
visibility checks; auth, tools, filtering and private/no-store remain. The
directory does not request Systems catalogs, current Character mechanics or
their warnings. Full HP, Hit Dice, resources and rule/repair diagnostics are
qualified on Character open. Session chooser/API mechanical presenters retain
their existing contracts; no completed Character projection is prefetched or
cached for a later request by the directory.
Phase Systems views reuse detached normalized captured policy and its base
cache context within that phase only. Dynamic selected-entry subset identities
are recomputed on each call; the full fresh basis/readset guard remains.

Ordinary successful activated DND Quick/Inventory GET/HEAD construction shares one
selected-character source phase through completed HTML rendering. Selected
Session Character GET/HEAD construction starts its phase after the independent
roster-card phases and closes before returning template context. Both pass
local Systems/page-store readers; no application extension or Flask global is
rebound. Rest previews, error responses, other systems, custom providers
and ambient transactions retain their existing paths.

`character_request_context.py` owns a separate phase-local common qualification
memo. Exact raw/effective definition, state/revision, complete normalized page
records, actor/provider and dynamic subset context bind each reuse. Stock
freeze/thaw detaches base authority; opaque or unsupported inputs/results decline
memoization without replaying entered producers. Each presenter retains its own
catalog, normalization, transient and final numeric-binding recipe. Closure
clears the memo and checks fresh source/state/audit/Systems facts plus every row
and column of the selected character's committed generation history; history
is needed because numeric witnesses read historical generations outside the
Systems readset. No phase handle or authority enters returned Session context.

Ordinary activated DND HP, notes and currency actions can use a separate
state-action source capability only after their own successful writer reserve
and fresh durable original-record capture. Every current-record check and full
numeric projection still runs. Equivalent common qualification reuses detached
facts inside that reservation; proposed state remains separately validated.
Fresh uncached basis/history/Systems guards run on repeated consumption and
before the first store write, with final request/actor/provider/input checks.
Closure invalidates the capability before state-store CAS and its existing
validation. Caller-owned nested/publication reservations, other actions,
custom providers and offline contexts retain their prior path. No new commit,
invalidation, retry, durable snapshot or cross-request authority is introduced.

`pure_observations.py` separately pools successful stock YAML content by exact
text and fixed parser recipe. Its finite immutable entries detach each consumer;
aliases, cycles, unsupported values, small/oversized inputs and changed parser
policy retain ordinary parsing. Parsing runs outside the metadata lock. Source
rows, health, admission and access proofs remain fresh on every original call;
this content pool grants no authorization or positive source verdict.

### Private item and spell read inputs

Default owned roster, character shell, selected-section and assignment read
phases can consume complete immutable item/spell observations through explicit
catalog operations. Unique key, slug and title indices retain ambiguity and
ordered negative evidence. Shared selectors and filters hydrate only the
ordinary records they actually select; they do not construct a second complete
mutable catalog. Auxiliary profiles, references and page support use the same
producers and retain their original container semantics.

A separate private `NativeReadFoundation` carries these inputs through the
shared derivation core. The public prepared foundation, normalization, effective
catalog and static-bundle APIs retain ordinary catalogs and independent mutable
copy behavior. Initial source validators still produce all eight sibling source
families in the original order before constructing options and catalogs; scoped
full-catalog reads retain their narrower original recipe. Targeted and empty
catalogs, unsupported providers and reserved/write scopes retain legacy paths.
No private catalog implements a lazy Mapping or implicit full-catalog conversion.
Configured copy extensions for the supported record/plain/temporal value family
keep ordinary catalogs. The private path binds the trusted startup copy policy;
entered policy drift refuses without replay. Unknown auxiliary values, cycles,
representation bounds and non-UTC timezone objects also retain ordinary values
from the already captured source observation and produced auxiliaries.

These facts are owned by one open source phase, not cached qualification or
permission results. Selected mutable values are local to their logical catalog
origin and preparation. Closing the phase invalidates catalog handles and clears
selection buffers. Full source/state/audit read-set checks, warnings, source
identity, actor authorization and durable write/CAS checks remain independent.

The separate private `character_current_inputs` contract belongs to one ordinary
owned assignment/Features `build_source_authority` invocation. It stages qualified
optional-weapon and instrument outputs at their original demand point, and sends
only the primitive original Constitution basis from the completed main input
stage to HP. This avoids repeating unrelated proficiency qualification just for
that HP input. It does not substitute the main map across different elective
witnesses. Language basis calls and HP language-outcome frames keep their original
recipes. Complete historical witness loading/serialization and current HP source,
recipe, ownership and value checks remain unchanged.

Finite original provider/copy recipes admit stock inputs before native entry;
unknown/custom/nonphase/prospective contexts and reservations other than the
explicit ordinary-state action keep legacy calls. The
private capture binds definition/state/revision, full evidence, current statuses,
source snapshot, phase and request actor. Representation size/depth/node bounds
limit retained validation facts; adapters return detached ordinary values. Drift
after entry refuses, never replays qualification. The object leaves no global or
phase cache and is not attached to public results. This is neither a durable play
snapshot nor permission to omit fresh closing proofs, warnings, authorization or
state CAS. Existing historical Combat snapshots retain their own stale handling.

## Source Pointers

- `run.py`
- `wsgi.py`
- `player_wiki/__init__.py`
- `player_wiki/app.py`
- `player_wiki/publishing_routes.py`
- `player_wiki/dm_content_routes.py`
- `player_wiki/systems_routes.py`
- `player_wiki/mechanics_impact.py`
- `player_wiki/mechanics_impact_presenter.py`
- `player_wiki/systems_api_routes.py`
- `player_wiki/session_routes.py`
- `player_wiki/session_api_routes.py`
- `player_wiki/live_presenter.py`
- `player_wiki/templates/_live_ui_helper.html`
- `player_wiki/static/session-live.js`
- `player_wiki/static/session-shell.js`
- `player_wiki/combat_routes.py`
- `player_wiki/campaign_combat_service.py`
- `player_wiki/static/combat-live.js`
- `player_wiki/character_read_admission.py`
- `player_wiki/character_session_admission.py`
- `player_wiki/character_session_mutations.py`
- `player_wiki/session_projection.py`
- `player_wiki/character_routes.py`
- `player_wiki/character_mechanics_projection.py`
- `player_wiki/systems_service.py`
- `player_wiki/character_*_routes.py`
- `player_wiki/auth_*_routes.py`
- `player_wiki/admin_api_routes.py`
- `player_wiki/campaign_visibility_routes.py`
- `player_wiki/manager_tools_routes.py`
- `player_wiki/api.py`
- `player_wiki/auth.py`
- `player_wiki/admin.py`
- `player_wiki/db.py`
- `player_wiki/csrf.py`
- `player_wiki/security_headers.py`
- `player_wiki/input_limits.py`
- `player_wiki/campaign_page_store.py`
- `player_wiki/character_reconciliation.py`
- `player_wiki/character_update_apply.py`
- `player_wiki/character_update_preview_routes.py`
- `player_wiki/character_portrait_mutation_routes.py`
- `player_wiki/character_portrait_mutation_api_routes.py`
- `player_wiki/character_controls_delete_routes.py`
- `player_wiki/character_controls_delete_api_routes.py`
- `player_wiki/campaign_content_service.py`
- `player_wiki/character_repository.py`
- `player_wiki/character_store.py`
- `player_wiki/file_publication.py`
- `player_wiki/player_wiki_reconciliation.py`
- `player_wiki/player_wiki_reconciliation_inspection.py`
- `player_wiki/player_wiki_reconciliation_operations.py`
- `player_wiki/publishing_mutations.py`
- `player_wiki/session_article_publisher.py`
- `player_wiki/session_routes.py`
- `player_wiki/migrations.py`
- `player_wiki/runtime_lease.py`
- `player_wiki/backup_archive.py`
- `player_wiki/restore_transaction.py`
- `player_wiki/operations.py`
- `manage.py`
- `ops.py`
- `local.ps1`
- `scripts/measure_live_latency.py`
- `player_wiki/systems_importer.py`
- `player_wiki/systems_ingest.py`
- `player_wiki/templates/`
- `player_wiki/templates/manager_tools.html`
- `player_wiki/static/`
- `player_wiki/static/session-shell.js`
- `docs/contracts/route-access-policies.json`
- `docs/contracts/route-api-role-visibility-manifest.json`
