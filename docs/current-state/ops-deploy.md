# Ops And Fly Deployment

Last updated: 2026-10-05

## Owns

- Local Windows wrapper usage, Python/runtime conventions, backups/restores, Fly deploys, SQLite volume boundaries, deployment verification, and operational safety rules.

## Current Local Contract

Choose the delivery route in [AGENTS.md](../../AGENTS.md). The
[Repo Guardrails](../workflows/repo-guardrails.md#diagnostic-review-ladder)
define when focused diagnostics and independent review apply. The former
automated suite and candidate gate are retired. Historical acceptance
statements below record completed releases.

A local host requested for later browser inspection must outlive its automation
terminal. Verify the exact isolated database/campaign roots, loopback listener
and process identity after launch; a background-process ID observed during a
tool call alone does not prove later availability. Keep the existing signing
configuration and leave only the explicitly requested host running. A detached
launch does not grant scheduled startup, installation, credentials, publication
or live-data authority.

- Work from the confirmed app repository root. Use Python 3.12.12 from
  `.python-version`; do not rely on bare `python` from `PATH`.
- `requirements.txt` owns direct runtime ranges, `requirements-prod.txt`
  adds Gunicorn, and `requirements-dev.txt` adds Playwright for optional live
  latency diagnosis. Their hashed locks support reproducible installs.
- The Windows wrapper's `install` and `bootstrap` actions check the selected
  interpreter against `.python-version`, install `requirements-dev.lock` with
  pip hash enforcement, and verify the resulting environment. Bootstrap
  starts database initialization after dependency verification succeeds.
  Repeating `install` brings applicable installed dependencies back to the lock.
- Refresh locks with pinned uv 0.9.28 through
  `scripts/refresh_requirements_locks.ps1`. The production lock is unchanged
  by the suite retirement.
- `local.ps1` supports install, bootstrap, run, environment-check,
  phase-closeout-anchor render/write/verify, runtime-check, backup, restore
  and restore transaction actions, artifact
  inventory/retention assessment, Player Wiki reconciliation inspection/apply,
  prepare-fly-campaigns, sync-fly, and deploy-fly.
- `phase-closeout-anchor-*` preserves the
  [historical suite-based evidence ledger](../contracts/phase-closeout-evidence-anchors.md).
  The write action uses the shared Git-common-directory lock in
  `scripts/evidence_lock.psm1`. Current candidates use the
  [diagnostic review ladder](../workflows/repo-guardrails.md#diagnostic-review-ladder).
- `environment-check` reports the selected interpreter, exact Python version,
  development-lock SHA-256, installed pinned dependencies, and dependency
  consistency. It does not invoke pytest.
- The wrapper resolves Python from `-PythonPath`, then
  `PLAYER_WIKI_PYTHON_PATH`, then the shared or repo-local environment. It
  uses unique ignored `.local/tmp/` roots for stateful actions.
- `deploy-fly` cleans only its own validated temporary root and reports
  deployment and cleanup failures separately. It does not expand cleanup to
  historical or unrelated worktrees.
- The explicit route/access policy and route/API/role/visibility manifest in
  `docs/contracts/` remain static security and compatibility references.
  Runtime authorization is enforced in application code.

## Local Artifact Inventory And Retention Assessment

`artifact-inventory` and `artifact-retention-assess` report filesystem metadata
from explicit local roots. Use `--data-root`, `--archive-root`, or
`--scratch-root` with `ops.py`, or the matching `-ArtifactDataRoot`,
`-ArtifactArchiveRoot`, and `-ArtifactScratchRoot` wrapper options. Both
commands return path-redacted aggregates and leave the inputs untouched.

Recognized backup staging ZIPs follow the age and recovery rules for incomplete
stages. The scanner treats other ZIPs under an archive root as protected
unverified candidates, including archives verified by a separate operation.
The ordinary verified archive and pre-restore/pre-sync assessment rows retain
their threshold IDs and configured limits. Their `assessment_status` is
`unavailable` because this scanner has no reviewed archive evidence. Both rows
set `assessment_blocked` to true, `triggered` to false, and `triggered_by` to an
empty list. Check availability before interpreting the trigger fields.

Other rows have `assessment_status` set to `assessed`. The existing
`assessment_blocked` field still reports scan or protection blockers. The
top-level `complete` field describes the inventory scan. All thresholds are
advisory and all rows have `actionable` set to false.

## Local Exports And Token Listing

- The account exporter reads one SQLite snapshot in a read-only transaction.
  It requires a recognized CPW migration ledger and verifies the required
  account tables against that schema version. A valid database with no accounts
  can produce an empty package. The exporter verifies references, counts,
  sanitization, and artifact digests before publishing. The original SQLite
  database stays external to the package.
- The campaign reference CLI checks the destination first. It captures existing
  SQLite state into a disposable working database. Schema preparation, legacy
  page synchronization, and Systems materialization use that working database.
  With no source database, it initializes only the disposable database.
  The private operator package can include unpublished pages, private Session
  messages, and Character data for the selected campaign. Choose a restricted
  local directory outside campaign source and public app asset storage. The
  Systems artifacts include the bound library's shared definitions and the
  selected campaign's attributable custom sources and entries. The same
  scope controls bindings, links, indexes, and Systems entries resolved for
  Character sheets. The Systems summary counts only the selected campaign's
  recorded shared-entry edit events, including retained history. Protected
  backups keep raw edit records and the complete catalog. A committed reference
  package records managed images and page-linked legacy assets whose resolved
  files are present in the checked campaign snapshot. A supplied app URL
  formats links to proved assets. Missing references stay in the audit.
  Image binaries stay in their original storage. The optional legacy image
  report contributes existing local PNG
  paths when page and asset URLs agree on the selected campaign, current
  association, and any supplied HTTP(S) app URL. Conflicting paths leave the
  association unresolved.
- The standalone DND-5E sheet exporter checks the destination against the
  campaign root and SQLite storage before opening the database. Empty source
  or destination options are rejected. It checks the campaign's configured
  source directories before rendering and publication.
  The command requires an existing source database and prepares the sheets on a
  disposable SQLite snapshot. Campaign files used for presentation are read
  in place. SQLite read-only access may use WAL coordination files. File and
  directory exports verify their staged bytes and publish to a fresh path.
  A single sheet can also be printed to stdout.
- Both package export commands require a new output directory. They assemble and
  verify the package in a private staging directory and publish it by a single
  no-clobber move. Destinations cannot occupy SQLite's source or companion
  paths. Reference verification compares staged files against the inventory
  and digests recorded by the builder. Account export binds its manifest to
  the artifact bytes checked by validation. Windows output paths with ambiguous
  names are refused before staging. A failed assembly leaves no published
  package. A concurrently created destination is preserved.
- `manage.py list-api-tokens` reads token status from an existing initialized,
  current database without starting the application or running migrations.
  Read-only SQLite access can use WAL coordination files when needed.
- `manage.py normalize-character-state --campaign <slug> --character <slug>
  --expected-revision <number>` previews the inventory default repair on an
  existing, current, stopped installation with the Character configured for
  prepared reads. The preview uses a read-only SQLite connection and validates
  the proposed state against the committed Character and Systems sources.
  Pass `--apply` with the reviewed state revision to write the defaults. Schema
  migration and runtime preparation are separate operator commands.
- Prepared Character workers and `manage.py prepare-character-reads --watch-seconds`
  back off failed campaign summary preparation per campaign, from 2 seconds
  up to 30 seconds. A new campaign input token restarts the retry schedule.
  A broad watch rotates among campaigns while a summary remains unavailable.
  When the current summary becomes available, the worker can compile pending
  Characters at the same Character source token. Older
  `campaign_unavailable` markers are cleared only when an attempt takes the
  Character lease. Character compile failures still use their own token.
  The application starts the supervised worker by default. With no explicit
  diagnostic scope, it discovers exact admitted DND-5E campaign and Character
  pairs from current SQLite records in batches of up to 256. Publication
  and import can make pairs eligible while the worker is running. On restart
  after a restore, the worker discovers the pairs from the restored database.
  Supply both diagnostic scope lists to restrict enrollment. An incomplete
  explicit scope leaves the web app available and skips worker startup.
  One-shot Systems saves do not start a background worker.
  Readers prefer verified prepared data for every eligible Character. The
  existing `PLAYER_WIKI_PREPARED_CHARACTER_READS` environment setting supplies
  the explicit operator opt-in for scoped prepared writes and state
  normalization. Prepared writes also require their separate write opt-in.
  Detailed compiler diagnostics require live diagnostics.
  The worker observes its current batch of heads together on idle ticks.
  It reuses a verified Summary for scheduling while the observed database and
  producer stay current. An actual attempt rechecks the Summary, then verifies
  its source and lease at claim and publication.
  Passive-score and API refresh queues each continue from their own last
  observed pair, independent of the main preparation rotation.

## Diagnostics And Live Health

- `scripts/qualify_local_read.py` provides one fixed credential-free local
  `/readyz` GET on explicit stopped isolated `.local` inputs, with complete
  typed SQLite/file preservation, source identity, native-process closure and
  timing evidence. It makes no live/network/Character request, installs no
  data and grants no retry. [Local Read Qualification](../workflows/local-read-qualification.md)
  owns invocation, quiet-corpus requirements and evidence limits. Its reusable
  primitives live in `scripts/local_qualification.py`; this is optional focused
  local tooling, not a standing candidate gate or a replacement backup.

- The default-on, separately disableable `PLAYER_WIKI_INCIDENT_DIAGNOSTICS_ENABLED` stream emits privacy-bounded `incident_event_v1` records for access decisions, non-read requests, and named publication/apply outcomes. [Incident Diagnostics](../incident-diagnostics.md) owns its schema and runbook. It writes through the existing app logger; no new durable store or retention guarantee is added.
- The latency and Compact Combat measurement commands write each run's `samples.json` and `summary.md` together in a distinct UTC-stamped directory under the requested output parent. Use the command's printed destination to compare runs. A run is published only when both files have been written.
- The older request trail and live timing stream remain off by default behind `PLAYER_WIKI_REQUEST_TRAIL_ENABLED` and `PLAYER_WIKI_LIVE_DIAGNOSTICS`. The request-trail payload no longer includes a path or remote address. It omits health/static requests.
- Slow-request trail records measure buffered response bodies. For streamed and direct-passthrough responses, they use the declared Content-Length when present and omit `response_bytes` when it is unknown. Logging leaves the stream available for WSGI to consume.
- `player_wiki/character_read_diagnostics.py` remains in the runtime and attaches request-scoped Character read timing and outcome headers only when `PLAYER_WIKI_LIVE_DIAGNOSTICS` is enabled. The dedicated Character read measurement harness was retired; the retained `scripts/measure_live_latency.py` measures Session and Combat surfaces. Production activation and monitoring require a separately authorized deployment/configuration decision.
- `/livez` reports process liveness and `/readyz` reports service readiness; normal authorized deploy verification reads both. Activating or changing live diagnostics, monitors, deployment configuration, or live data is a separate operator gate, not an effect of local candidate review.

## Phase 8 Local Candidate And Release Boundary

- **Frozen local release base:** Phase 8 candidate
  `0f144e51a6a00dd74b005cbf7a19af5acd720be9`, tree and index
  `f989201a91e46bd0c75ed829b5957d5fd88d4294`, has runtime subtree
  `aec65a79385049ebf7f201fb2461ca20e6b1361f`, test subtree
  `c2d983699b6e62d48ab8373e61c03d03921600a2`, and workflow subtree
  `3569ceda3e1ab22ed6bd9932aa2cd6d1ac018cda`. Its tracked `fly.toml` blob is
  `ea61988ae4118dfa7c180fa6075f80f3d110807d`. P8.1 composite parity is closed.
- **Exact-candidate suite:** the independent suite was accepted with 5,039
  collected, 5,007 passed, 32 skipped, and zero failures or errors in exactly
  one invocation. It remains reusable while the runtime and test identities
  above remain exact and no unresolved application ambiguity appears. Its
  retained terminal verdict, evidence index, and seal are under
  `.local/phase8-p84b-measurement-support/complete-suite/p84bcs-20260730T005135Z-393f3dbc1742/`
  with SHA-256
  `99BFBEE73C2700BCECC3118BDFF18F082709E4DC38BC80F334444E51F265C6C2`,
  `F190F598C62BA2E3B6E4E57E1C71A8AE2022F312CB177DCFA2B9B2F82666A98F`,
  and `65A194340E4F2ECA0F4BB9AAEA4246712BB14FB36B682572C509D4DBB7B4F05E`.
- **Exact-candidate comparison disposition:** the final gate is
  `WAIVED_BY_OPERATOR_RUNNER_FAILURE`; program credit is `NONE`, and the
  operator explicitly accepts the residual unmeasured-regression risk. The
  immutable first and final zero-sample readiness receipts are
  `.local/phase8-p84b-measurement-support/runner-readiness/p84breadiness-20260730T025509Z-fb2e412b2a10/terminal-verdict.json`
  at SHA-256
  `939ABF0F17A781DFFEA3A1F31BD725F07F5C0513A2B3E7A3E5EA0ADB0C3DF32D`
  and
  `.local/phase8-p84b-measurement-support/runner-readiness-final/p84breadiness-final-20260730T032440Z-d96369714408/preflight-terminal.json`
  at SHA-256
  `3CDEAFD961F4147164620C6F35DADEC38450F0BC1E35A5F2F4B6B8062D8FAB83`.
  They support no product or performance inference and do not establish a
  measured exact-candidate result.
- **Historical comparison support:** the independently accepted comparison
  between Phase 4
  `b80af7c7b441bb2fcecc763bf6ea4a73f9d85365`, tree
  `30dc769f0f8d40b1f89307459cf2700541815c02`, and historical Phase 8
  candidate `af3f122edca1a9eb80645fc8f1ac3870371f3484`, tree
  `d1cf551bc840b12560ce4cc47920c6589a179cee`, retained 135 samples per
  candidate, observed zero unexpected errors, and recorded maximum ratio
  `1.1444007858546168` within the `1.15` ceiling. It is supporting history only,
  never exact-`0f144e51` credit.
- **Accepted distribution boundary:** the docs-only accepted descendant
  `53fc8b5059d01464f70e99a54142cb03780cd17d`, tree
  `4f413a6470e4ed96e9bdebd6b8ebac486cb2192c`, is the exact clean local and
  remote `main` and the exact clean local and remote Phase 8 source branch.
  Its executable parent remains `0f144e51` with the runtime, tests, accepted
  suite, and comparison disposition recorded above. The single authorized
  deploy produced Fly release `233`, image
  `sha256:9e7728168dfdcbc315a80054df61e20809d28fe0f570c530529ebb3d2633ddd9`,
  and started machine `185516dc4576e8` in `iad` at `performance/2` and
  4096 MB. Read-only source-derived live correctness passed 10/10 checks.
  The bounded public-only observation completed 30 serial requests with five
  warmups and 25 retained samples, zero errors or identity mismatches, and
  endpoint p95 values from 67.386 ms through 106.4 ms. That observation did
  not include authenticated database, render, or apply-path performance and
  does not replace the explicit `WAIVED_BY_OPERATOR_RUNNER_FAILURE`, credit
  `NONE`, exact-candidate comparison disposition.

## Backup, Migration, And Recovery Contract

Snapshot coherence streams retained generation payloads to verify their
digests and keeps only narrow generation evidence for later checks. An
outbox entry checks the earliest matching prior digest pair for its object.
Current payloads needed for semantic verification are reloaded within the
same snapshot. The verifier restores the caller's row factory and preserves
the ownership of any transaction the caller already has open.

- SQLite schema changes use ordered numbered migrations with recorded migration state. `manage.py init-db` applies pending migrations before the production server starts.
- The integrated prepared-read baseline reaches schema 26. Migrations 19-20
  add prepared artifacts, heads, summaries and full/baseline invalidation epochs;
  migrations 21-25 refine invalidation while retaining the full observation
  path. Migration 26 adds single-walk
  duplicate-object-key detection in prepared resource metadata. It preserves
  parent/key grouping and all surrounding validity and invalidation guards;
  authorization and character-write transactions are unchanged. Historical
  migrations 1-25 remain immutable. The normal cumulative schema payload runs,
  with a final schema delta confined to the owned state-update trigger. Schema
  changes invalidate prepared input tokens, so reprepare under the actual new
  source/build before measuring its prepared paths. Local source acceptance,
  isolated migration/runtime evidence and live deployment remain separate.
- Prepared producer identity uses a canonical full lowercase Git commit ID.
  Runtime resolution happens once; the same resolved commit and dirty state
  feed the default build ID and worker configuration. A local abbreviated
  override must resolve to one commit object; Gitless images require full
  trusted build metadata. Explicit build IDs remain unchanged and must bind
  the reviewed dirty source snapshot. Native startup can retain diagnostic
  unknown metadata, but unknown identity cannot create reusable prepared
  tokens, signatures, claims or publications. Keep exact token/MAC and source,
  schema, activation, build and dirty checks. After source/build changes, use
  normal scoped preparation of the intended characters and campaign summary;
  do not rewrite old signed tokens or use prefix equality to admit them.
  The local request trail's `prepared_character_write` flag identifies the
  prepared persistence path; interpret it with response status and measured
  write/commit/rollback counts, not as standalone evidence of a committed save.
- Migration `0002_player_wiki_reconciliation_operations` adds the private
  publication recovery journal. Migration
  `0003_player_wiki_deletion_reconciliation_operations` adds its distinct
  private deletion journal. Migration
  `0004_character_reconciliation_operations` adds the private new-character
  publication journal. Migration `0005_character_reconciliation_updates`
  extends that journal with interactive-update revision evidence and
  constraints; `0006_character_reimport_reconciliation` adds existing-target
  Markdown/PDF reimport kinds; `0007_character_content_api_update_reconciliation`
  adds complete existing-target raw content API updates; accepted migration
  `0008_character_portrait_reconciliation` owns historical schema version 8
  and adds bounded portrait asset evidence; and accepted migration
  `0009_character_deletion_reconciliation` owns historical schema version 9 and
  adds the separate private character deletion journal. Forward-only migration
  `0010_campaign_encounter_presets` owns historical schema version 10 and adds the
  campaign-owned preset aggregate, ordered entries, actor metadata, cascade,
  source lookup index, and store-facing constraints without altering tracker
  tables. Forward-only migration `0011_character_update_apply` owns historical
  schema version 11. It rebuilds the character publication journal losslessly,
  admits `character_update_apply`, enforces exact state or one reviewed state
  reconciliation, and adds apply-only audit event/metadata with nullable
  actor/target foreign keys. Forward-only migration
  `0012_npc_recharge_metadata` owns historical schema version 12. It rebuilds
  `campaign_combatant_resource_counters` with `reset_kind` constrained to
  `source`, `daily`, or `recharge_d6` and a `recharge_threshold` that is
  required from 2 through 6 only for `recharge_d6`. It preserves existing
  counter rows and the combatant lookup index, and backfills case-insensitive exact `Per day`
  labels as `daily` with all other existing rows as `source`; both backfills
  retain a null threshold. Forward-only migration
  `0013_campaign_session_closeouts` owns historical schema version 13. It adds the
  campaign-confined closed-Session closeout aggregate and six-item checklist,
  explicit revision and actor evidence, restrictive Session ownership,
  cascading item ownership, and nullable actor foreign keys without creating
  or backfilling lifecycle rows. Forward-only migration `0014_systems_revision`
  owns historical schema version 14 and adds the singleton durable
  opaque Systems token and 21 transaction-bound triggers over seven tables.
  The version-1 through version-13 migration payloads and checksums remain
  immutable. This is the
  accepted executable contract, not evidence that a live database has applied
  it.
- Preset schema/store, guided Character apply, NPC recharge metadata, and the
  post-Session closeout kernel and durable Systems revision are application
  capabilities only. Their accepted candidates or commits do not establish that a deployment,
  hosted migration, live Character apply, or other live database/content write
  occurred. Migrations 11 through 14 change no backup archive format.
  Campaign cutover projects selected preset rows in the existing
  `session_history` family; out-of-scope rows remain sealed preservation and
  selected actor references participate in the existing account closure.
- Backup uses SQLite-aware online snapshots so committed WAL state is included.
  Pre-committed schemas use format v2. Committed-source schemas 15–38 use
  verified format v3, with reader support explicitly bounded to schema 38.
  Migration 33 adds a nullable retired-account marker and a row constraint
  requiring retired accounts to stay disabled, without administrator privileges
  or a password. Existing account rows start with no retirement marker.
  Migration 34 adds partial indexes for global and campaign-scoped mirror
  recovery. It preserves outbox rows, source generations and the version-18
  activation marker. Restoring an older supported archive reports migration
  required until the stopped target applies all pending migrations.
  Migration 35 adds the manager Session revision table and triggers.
  Existing Session, article, and image rows retain their stored values.
  Migration 36 separates the prepared mechanics and Character directory
  epochs. Existing authoritative rows are preserved. The prepared worker
  refreshes derived artifacts against the new schema.
  Migration 37 indexes spell-storage and prepared-ammunition custody.
  It classifies retained audit receipts without changing their contents or
  saved Character state. Older archives retain their original migration
  evidence and gain the locators when migrated.
  Migration 38 adds account-attribution indexes without rewriting historical rows.
  The Python entry point `backup_archive.write_backup_archive` selects the
  format from the source schema. The compatibility name
  `create_backup_archive_v2` invokes the same writer.
  Historical v3 archives retain their original producer registry evidence;
  their applied ledger version, name and checksum must match the archived
  database and the complete trusted migration prefix. Schema proof uses each
  frozen version's payload and trusted replay, not today's schema in place of
  historical version 18. Exact objects, columns, constraints and triggers,
  stored CHECK predicates, integrity, foreign keys and canonical/mirror
  coherence are validated. Unknown future schemas/reader ranges and malformed
  evidence fail closed. Backup support does not change cutover or activation
  eligibility, and source support is not evidence of live deployment.
- Migration 28 permits the ordinary confirmed native edit audit in the legacy
  Character journal. It uses the existing guarded migration and SQLite snapshot
  path and preserves retained journal rows and indexes. The archive format and
  committed authority marker version stay unchanged.
- Migration 29 restored three prepared Character invalidation triggers on the
  journal table rebuilt by migration 28. Migration 30 moved that invalidation
  to the Character operation holds projection.
- Migration 30 indexes unresolved pre-activation Character publication and
  deletion records as Character operation holds. The original rows remain
  part of verified backup and restore. Since migration 36, a hold change
  invalidates the campaign directory and the affected Character's mechanics.
  Preparation and readiness verify the hold schema and its correspondence
  with the retained records.
- Migration 31 retires superseded prepared Character artifacts while preserving
  the current heads and signed sections. A successful rebuild retires its
  previous version in the same transaction. SQLite can reuse the freed pages.
  The supported migration path backs up the database before upgrading.
  SQLite lock contention during worker build or publication uses the existing
  bounded scheduling backoff for the same input. Deterministic refusals retain
  their input token. If a lock also prevents lease release, the lease expires
  normally and the same input becomes eligible again.
- Migration 32 adds an index for Character Review and Apply receipts. It preserves
  the original audit rows and uses the existing SQLite backup and upgrade path.
- `sync-from-fly` captures one archive using the deployed writer's supported
  format on the selected Fly machine.
  The capture helper rejects database or campaign paths that differ from the
  deployed app configuration. A request-scoped shared gate drains before the
  helper takes an exclusive gate across its SQLite snapshot and campaign-file
  scan; new non-health requests receive a retryable 503 during that capture.
  Read-only health checks remain available. Operators must keep separate live
  maintenance/CLI writers stopped during the capture window. One local
  operation lease excludes overlapping pulls to the same target through
  transfer and restore. The downloaded archive is checked against remote size
  and SHA-256, then archive hashes, bounds, SQLite integrity, foreign keys, and
  migration compatibility before local publication. Its source archive and
  app/machine/path provenance remain in a required private backup directory
  outside every worktree; any repository-owned root placeholders are included
  in a separately verified publication archive. The existing restore
  transaction supplies a mandatory prebackup for a nonempty local target and
  journaled resume/rollback. The local app must be stopped for restore.
  `pull-fly-db` remains a main-file diagnostic transfer and cannot establish a
  WAL-aware restore source. This source contract does not establish that the
  repaired command has been deployed or run against live data.
- The entire coherent database survives backup/restore: mutable character play
  state and revision, auth/audit rows, Systems data/revision, committed source
  history/current pointers, admission/publication/outbox/mirror rows, private
  portrait bytes, Session history and reconciliation/deletion journals. Restore
  publishes the verified database payload byte for byte. Campaign Rules
  Settings preparations, enabled selections, and selection serials are part
  of that payload.
  Prepared versions, signed sections, heads, full/baseline epochs, campaign
  summaries, signed Session passive-score rows and worker lease/failure metadata
  are preserved too. Backup preserves these derived rows even when the signing
  secret is unavailable or the rows are stale. Ordinary currentness and
  signature checks determine which prepared rows the app can serve after restore.
  These archives remain private recovery material.
  Committed setup and verified archives support schema 39, which adds the
  Session passive-score cache. Use `ops.py inspect <archive>` for the archive's
  version and eligibility.
  It reports `verified_v3` for an admitted v3 archive. Supported v1 and v2
  archives remain inspectable. Direct restore and rehearsal require verified v3. Self-consistent historical v3 archives can restore to
  an eligible absent target with `migration_required=True`; restore itself
  does not apply migrations. Restore, successful resume, and rehearsal report
  the runtime status. Current databases with committed authority report
  `ready`. If the status includes `migration_required` or
  `migration_and_preparation_required`, run the guarded `manage.py init-db`.
  For `preparation_required` or `migration_and_preparation_required`, run
  `ops.py prepare-runtime` after any required migration while CPW is stopped.
  The normal readiness gate applies before serving the restored installation.
  Current-version active deletion rows retain exact metadata-only recovery
  evidence and resume forward recovery; any captured file bytes remain only in
  private same-parent tombstones and are included with the campaign files.
  Tampered, future, and internally inconsistent producer migration evidence is
  rejected.
- Restore requires explicit confirmation. An existing database, including a
  schema-only database, requires a transaction-correlated safety backup and
  reinspection before publication. Use `--output-dir` or the wrapper's
  `-BackupDir` to select the backup directory. Restore can publish directly to
  a genuinely absent target with no database, SQLite sidecars, or campaign
  files when the remaining eligibility checks pass.
  Restore refuses older authority over an upgraded target, deactivation of active
  committed authority, or a nonempty target whose logical database or campaign
  files differ from the archive. Later edits and drafts require reviewed
  admission/import, not overwrite through restore.
- Backup and restore carry the `systems_revision` token introduced by
  migration `0014_systems_revision`. Covered Systems writes update its
  opaque identity within their transaction. Rollback preserves the prior
  committed token. Restore returns the token stored in the recovered snapshot.
  [Systems](systems.md#durable-systems-revision-and-custody) owns the seven-table
  contract and cache/process/prepared-value identity boundaries. Campaign
  cutover seals the revision table as runtime-only preservation and validates
  all 21 revision triggers against trusted application SQL, rejecting missing,
  altered, or extra triggers. Keep that custody intact in database export/sync
  planning; do not transplant a source revision token to label different merged
  data or accept arbitrary source trigger definitions. The
  [migration registry](../../player_wiki/migrations.py) defines the current
  initialization target.
- Restore publication is journaled and atomic. The runtime lease prevents concurrent state-changing operations, and startup refuses to proceed while an interrupted restore journal requires recovery.
- Direct restore expands the source archive once from a bounded private copy of
  the compressed input. It releases the compressed copy after verifying the
  staged files. Under the exclusive lease, it rechecks the selected archive's
  exact size and SHA-256, bounded by the admitted size. It releases the extracted
  source after verifying the restore work copies. A verified pre-restore backup
  still protects an occupied target. If that backup differs from the proposed
  restore, the command refuses before switching the target's SQLite journal mode.
- `restore-status` reports a path-redacted recovery summary and fails closed
  for invalid or tampered journal state. `restore-resume` and `restore-rollback`
  require explicit confirmation. After publication enters cleanup, status
  recommends resume. Each retry verifies the published database and campaign
  files and continues cleanup from the recorded phase. Remaining files in a
  partially removed rollback tree must match the original evidence. Rollback
  verifies the original and any files it will replace or remove. Unexpected
  SQLite sidecars block recovery. Rollback is unavailable after commit.
- `restore-rehearsal` requires a verified-v3 archive. It uses a disposable,
  nonempty synthetic target matching that archive, forces a mandatory v3
  prebackup, then verifies the exact archive database hash, integrity/FKs,
  migration and runtime status, campaign hashes,
  counts, committed/clean journal state and cleanup. It does not apply pending
  migrations or publish into active application data.
- Committed authority uses marker version 18. Activation requires a closed
  target at the current supported database
  schema with a verified migration ledger and exact schema proof. Restore
  support for older schemas does not grant eligibility to activate them.

- The isolated prepared Session Equipment extension advances producer identity
  and requires preparation under the actual current source/build. Worker
  eligibility validates raw and resolved source contracts, physical ownership
  and closed presentation outputs. Valid Inventory-owned v2 capabilities do
  not alone exclude Equipment. No viewer permission is cached in artifacts.
- Native equipment mutations retain baseline invalidation and existing write
  authority. A separate display-only dependency admission can reuse same-version
  signed Equipment for certified neutral equipped flags, while checking every
  other source-token component, bounded audit/portrait fingerprints and the
  existing compiled state basis. It registers current token/revision for closing
  freshness and grants no stale-artifact write authority. Unsupported effects
  use native presentation until ordinary renewal. No schema or live-counter
  invalidation exemption is added. Local acceptance and bounded measurements
  remain separate from deployment readiness.

- Actual native Equipment POST campaign/access/recovery reads may use the
  existing page batch and mapper only inside their current native lexical read
  snapshot, with the original provider/connection/YAML/config guards and point
  fallback. This admission ends before writer reservation or any write; a
  recovery read obtains a fresh owner. API PATCH and other mutation endpoints
  are not added to this exception. Equipment source proof, activation checks,
  final validation, CAS and baseline invalidation remain unchanged.
- Hybrid native Session Equipment chooser reads require the configured prepared
  scope, ordinary provider and current access observation. They reuse signed,
  current live-overlaid cards without caching permissions; every consumed card
  is checked at response closure. Stale/unavailable cards stay native rather
  than becoming pending placeholders. Response identity includes the visible
  hybrid roster. Existing request diagnostics report actual reuse/fallback
  counts; preparation coverage and first/warm timings must be distinguished.

- The isolated native Session Equipment shell/count combination uses the
  current owned selected-character read phase and ordinary producer recipes.
  Existing request diagnostics mark successful combination; missing admission
  keeps the original producers. It adds no worker, store, schema or persistent
  numeric cache. Controlled native read measurements must distinguish selected
  presentation time from whole-request costs. Native roster and source-phase
  lifecycle work outside those spans remains unattributed; local acceptance
  does not establish deployed or multiplayer performance.

- Isolated native read attribution uses fixed purpose-labelled source spans
  and invocation counts in the existing diagnostic headers. Source transactions,
  closing proofs, rollback/error ownership and no-request/worker behavior stay
  intact. Compare matched native configurations and preserve inclusive overlap;
  native-only timings cannot establish hybrid or production performance.

- The isolated normal `run.py` entry has an opt-in installed-Werkzeug request
  profiler, disabled by default. Existing live diagnostics and an absolute,
  existing external output directory are required. Keep the profile files
  private and disable profiling for before/after latency measurements; this
  targeted eager HTML diagnostic changes no default hosting or deployment.

- The isolated committed-YAML request cache retains recently consumed byte
  inputs after a successful detached cache hit. Its existing 16 MiB and 64-entry
  bounds, parser-policy invalidation, ordinary fallback and source qualification
  are unchanged. This is pure parsing reuse; it does not cache source authority
  or skip generation/audit checks. Request profiling identified repeated parsing
  as material, but a recency policy alone does not establish a latency gain.

- Committed configuration has a narrower request cache with eight entries for
  exact inputs up to 64 KiB. A miss reaches the general committed-YAML request
  loader through the mapping reader. Full reads detach the parsed mapping for
  their callers. Eligible system-only reads use the private mapping to
  determine the validated system code. The private mapping also supplies a
  shape check for the guarded page batch. Source generation, admission, and
  visibility checks keep their own proof.

- The general committed-YAML request cache serves other source readers and
  separates Character import sidecars from ordinary YAML by key. It detaches
  returned content and checks parser and codec policy before sharing it.
  An ordinary YAML request-cache miss enters the parser path. Eligible stock
  YAML there can use a bounded process-wide cache of frozen content, keyed by
  the exact text. A hit there thaws a detached result for a new request.
  Small inputs and unsupported representations use the ordinary parser.
  These layers reuse content while each read still proves its source and
  evaluates the applicable permissions. [Architecture details](flask-architecture.md#pure-committed-yaml-parsing)

- Native source phases retain one structural eligibility result for an identical
  immutable catalog under the unchanged stock checker policy. Fresh source
  guards may construct the complete frozen signature directly for the four
  native unlimited non-book catalog selectors. They still reread SQL, interpret
  every row and compare the full source observation. Custom declarations and
  unsupported selectors retain the ordinary reader; a policy change during an
  entered direct read fails closed without replay. No authority/history cache,
  source-check omission or public phase capability is introduced.

## Player Wiki Reconciliation Inspection And Apply

- Operators can run `python ops.py player-wiki-reconciliation-dry-run` or
  `local.ps1 -Action player-wiki-reconciliation-dry-run` to inspect active
  Player Wiki reconciliation journals without creating the Flask app or
  initializing storage. The Python command accepts `--kind` with `all`,
  `publication`, or `deletion`; `--campaign-slug`; `--page-ref`; `--state`
  with `prepared`, `repository_pending`, or `conflict`; and a 32-hex
  `--operation-id`;
  `--page-ref` requires `--campaign-slug`. The PowerShell wrapper exposes the
  same filters through `-ReconciliationKind`,
  `-ReconciliationCampaignSlug`, `-ReconciliationPageRef`,
  `-ReconciliationState`, and `-ReconciliationOperationId`.
- Inspection is deliberately narrower than a repository audit. It covers the
  active publication journal under a verified applied version-2 ledger and
  both the publication and deletion journals under verified applied version-3,
  version-4, version-5, version-6, version-7, version-8, version-9, version-10,
  version-11, version-12, version-13, or version-14 ledgers in the current version-14
  registry. It remains a Player Wiki inspection:
  Character publication and deletion rows, their private YAML, portrait, or
  tombstone recovery evidence, character slugs, and operation identities are
  omitted. It validates the
  complete ledger-owned table and
  active-index inventory before applying filters; it does not report
  unjournaled Markdown or asset drift.
- The command is pre-application and fully zero-write: it acquires no runtime
  lease and creates no lock, temp root, backup, schema, database parent,
  recovery state, repository refresh, filesystem publication, audit event, or
  other application state. It rejects active restore recovery before database
  inspection, opens SQLite with `mode=ro`, `query_only=ON`, and zero busy
  timeout, and observes committed WAL state. Two matching scans plus unchanged
  database, WAL, shared-memory, lock, restore-journal, configuration, and
  relevant-file evidence are required; busy or changing evidence is reported
  as indeterminate rather than repaired.
- Output is deterministic JSON schema version 1. Scope reports only filter
  presence and the selected kind. Operation entries expose the operation ID,
  journal kind/state, operation kind, classification, reason code, recommended
  action, and `backup_required`; they do not expose campaign/page/path/digest,
  recovery payload, audit metadata, timestamps, configuration, or exception
  text. Exit `0` means a stable current-schema inspection with no active rows;
  `1` means stable active rows or supported version-2 migration evidence; `2`
  means invalid, unsupported, or untrusted evidence; and `3` means busy,
  concurrent, or otherwise indeterminate evidence.
- Classifications distinguish precommit-abortable, forward-recoverable,
  Markdown-publication-required, refresh/cleanup-retryable, conflict, and
  manual-attention states. Their exact values are `precommit_abortable`,
  `forward_recoverable`, `forward_recoverable_requires_markdown_publish`,
  `refresh_cleanup_retryable`, `manual_conflict`, `manual_attention`, and
  `manual_repair_or_abandon`. Recommended actions are the advisory values
  `abandon_precommit_after_backup`, `resume_forward_after_backup`,
  `resume_forward_publish_markdown_after_backup`,
  `retry_refresh_cleanup_after_backup`, `repair_or_abandon_after_backup`, and
  `inspect_and_repair_after_backup`; every operation has
  `backup_required: true`. The dry run remains zero-write and has no apply,
  repair, abandon, cleanup, or deletion authority.
- Unsupported migration versions, future or tampered ledgers, missing or
  inconsistent journal tables/indexes, malformed recovery payloads or digests,
  unsafe references, symlinks/reparse points or special files, and missing or
  malformed campaign configuration or roots all fail closed without exposing
  the rejected evidence. A version-2 database is reported as
  `legacy_supported` with `migration_required: true`; a deletion-only request
  at version 2 is unsupported because that ledger does not own the deletion
  journal.
- Operators can apply one supported deterministic recommendation with
  `python ops.py player-wiki-reconciliation-apply`, required
  `--kind <publication|deletion>`, `--operation-id <32-hex>`, and
  `--action <abandon-precommit|resume-forward|retry-refresh-cleanup>` arguments,
  and explicit `--yes`; `--output-dir` is optional. The wrapper exposes the same
  boundary through
  `local.ps1 -Action player-wiki-reconciliation-apply`,
  `-ReconciliationKind`, `-ReconciliationOperationId`,
  `-ReconciliationApplyAction`, `-ConfirmReconciliationApply`, and optional
  `-BackupDir`.
- The retained schema-14 apply operation refuses active restore recovery,
  acquires the exclusive runtime lease, and requires schema-14 inspection.
  The exact operation and recommendation must match the request. The command
  creates a verified v2 safety backup and revalidates that evidence after backup. It then invokes the existing
  publication or deletion coordinator and proves the selected journal row is
  gone while other rows are unchanged. Manual-conflict and manual-attention
  classifications are refused. Repeating an already completed exact request
  returns the redacted `no_active_operation` failure instead of repeating the
  mutation.
- Apply failures emit bounded redacted JSON without private campaign, page,
  path, payload, digest, audit, configuration, or exception evidence. Success
  may report the retained verified backup path and bounded backup evidence.
  This is a local CLI-only exact-operation boundary: it adds no UI or API
  repair surface, live or bulk operation, product-policy or schema change, or
  character-journal authority.

## Current Fly Deployment Shape

- Fly is the canonical supported production target. The tracked standalone systemd/nginx files are secondary examples aligned to the same one-process, one-Gunicorn-worker SQLite rule.
- Fly release `222` is the historical Phase 3A artifact at exact commit `a5e337bc39fd5a9ca07ca8e2adde3093f988556e`. Fly release `223` is the deployed Phase 3B artifact built from exact pushed-`main` commit `e5bd742676b958fa5af932c2489b8972d3bbca1a`, image `registry.fly.io/linden-pass-player-wiki:deployment-01KXTW2HJ2E9M6S8MG7GAMYS55`, and build id `20260718-110347`. Machine `185516dc4576e8` is healthy 1/1. The later documentation closeout is not part of that deployed image.
- Fly release `224` is the historical Phase 4 artifact from exact clean commit
  `b80af7c7b441bb2fcecc763bf6ea4a73f9d85365`. Fly release `225` is the
  historical Phase 5 artifact from exact clean commit
  `8766292816f2f91f10085f09f2e372651545eced`, tree
  `292d130a3e76b5208061dd7f58b477305461530b`. Phase 6 release `v229` was a
  later formally recorded program deployment, from exact clean commit
  `2c6774b269995320c149dd81e59d842304e740a8`, tree
  `c297efdfaa67e6aa98bef3d52194100fc47948f0`, image
  `deployment-01KY2WVT1XF8BTXBNQ6Q63G1AH`, digest
  `sha256:de8157f9799099094a1a411e3c6c825dd3276bb795f3801b492c2c8802794869`,
  machine `185516dc4576e8`, and build `20260721-135131`. Health and readiness
  checks were green. The accepted release candidate's test subtree is
  `0ea591db4faf8ee86d582958e6506da1c1760ef9`. Later pushed-main workflow, test,
  and documentation commits were not part of that deployment; release `v229`
  had exact runtime subtree
  `8df5d77456ec84877fcb43caf0b26761630bceb1`.
- Phase 8 release `233` is the later accepted distribution boundary recorded
  under the
  [Phase 8 release boundary](#phase-8-local-candidate-and-release-boundary).
- Historical Fly release `v235` was built
  from exact clean pushed documentation/build commit
  `0a68c134af3a81ac4dc59f50a388bc95d275fe06`, tree
  `556af9d69aaee506a59d4c84c3a062bc1b4b5a8d`; its runtime-bearing accepted code
  parent is `7151116a0b6074808e2326e0280591aa02019210`, tree
  `b9bf347ddc238862aa038606b208c917d1dd9fc6`. The release completed with image
  `deployment-01M00HDP6XCXJ66JZC9TFGW7A3`, manifest
  `sha256:155d648673491dd0ccfc8d6960a162b08a791de4423293bb64e5cb1eab031d77`, and
  build `20260814-122427`; health metadata reported the exact Git commit with
  `dirty=false`.
- At `v235`, machine `185516dc4576e8` remained started in `iad` with `1/1` health checks
  passing, retained two performance CPUs and 4096 MB, and kept the existing
  volume attached. The release performed no resize, configuration change,
  content/database sync, private-data write, cleanup, or rollback.
- After `v235`, `/livez`, `/readyz`, and legacy `/healthz` returned HTTP `200`.
  Anonymous `/` returned the contract-valid `302` to `/campaigns` for the
  current multi-public-entry state; the public picker and a representative
  direct public campaign route returned HTTP `200`.
- One existing authenticated task-local browser session performed GET-only
  direct Session then Session Character navigation. Session Character rendered
  without a visible error at a coarse `~352 ms` for a Xianxia-or-non-DND sheet;
  the selected section was not recorded. No forms or mutations were used, and
  no credentials or browser storage were inspected.
- The sanitized UTC observation window
  `2026-08-14T16:24:26.783Z`-`2026-08-14T16:31:50Z` included one Session
  Character document request. Starting process RSS/high-water memory was about
  `76.7/79.3 MiB`, with zero `5xx`, busy `503`, request exception, SQLite
  busy/locked, OOM/crash, or unexpected-restart signal. The request completed
  below the `750 ms` slow-log threshold, so query count and response bytes were
  unavailable. Compared cautiously with the incident baseline of `8-31 s`,
  `281-735` queries, `88-443 KB`, `430-451 MiB` RSS, and multiple busy `503`s,
  the single read is materially favorable but is not causal proof, a
  production-wide result, or a natural group-load window. That read did not
  independently justify a resize. A separate 14-day utilization and
  billing review informed the operator-approved cost-reduction trial below.
- Historical user-supplied provenance on 2026-07-28 reported hotfix commit
  `24f65346`, healthy readiness, and the same two-performance-CPU/4096 MB shape.
  Later formal releases `233` and `v235` superseded that historical record.
- On 2026-09-27 the operator approved a cost-reduction trial at one performance
  CPU and 2048 MB. Fly release `v239` completed at 22:44 UTC. Read-only live
  observation found one started machine with one performance CPU and 2048 MB,
  passing readiness, and HTTP `200` from `/livez` and `/readyz`. Legacy
  `/healthz` reported `git_sha` `07e0a5d5` and `git_dirty=true`; this does not
  establish an exact clean source commit. The observed `v238` and `v239` image
  tags differ, and there is no historical volume comparison, so image or
  volume continuity is unverified.
- The tracked `fly.toml` is sanitized. Its `iad` region and `player_wiki_data`
  volume are generic, non-secret sample defaults; real app identity remains
  private local ops configuration. Its `[[vm]]` block specifies
  `memory = '2048mb'`, `cpu_kind = 'performance'`, and `cpus = 1`; it does not
  use the lower-precedence `size` preset. Before a future deploy, check that
  the accepted clean pushed target contains the intended VM block. A local
  candidate and the observed dirty live source do not establish that target.
- The `v239` readiness and endpoint checks show service availability at the
  smaller size; they do not measure memory headroom under natural group load.
  Observe a future natural group-use window before judging capacity for that
  workload. The historical two-performance-CPU/4096 MB size remains the
  recovery size if the trial shows insufficient headroom or instability.
- Fly enforces a tracked `[[vm]]` section on later deploys. A manual `fly scale vm` or `fly scale memory` change is reset to the committed `[[vm]]` requirements by the next deploy unless `fly.toml` is updated.
- Docker's context admits the app package, runtime launchers, the production lock, version, and license. Recursive exclusions keep local SQLite, sidecars, environment configuration, backups, and local working data outside eligible directories. The local PowerShell admin bootstrap pipes the password to `manage.py` and reports bounded progress and the outcome. Child output is withheld from the wrapper console.
- The Dockerfile pins `python:3.12.12-slim-bookworm` to immutable OCI index digest `sha256:593bd06efe90efa80dc4eee3948be7c0fde4134606dd40d8dd8dbcade98e669c` and installs only `requirements-prod.lock` with pip hash enforcement.
- The real container entrypoint runs `manage.py init-db`, then Gunicorn with one worker, four threads, and a 60-second timeout. Fly retains one always-on machine, one `/data` volume, and one SQLite writer.
- Fly mounts the production SQLite/content volume at `/data`; the app DB lives on that mounted volume.
- `/livez` is the minimal dependency-free liveness endpoint. `/readyz` checks
  database access, schema/migration state, committed authority, and campaign
  storage without self-healing, mutating dependencies, or initializing
  storage. The lightweight compatibility endpoint `/healthz` returns status,
  app version and build ID. Public `/api/v1/app` returns the same app version
  and build ID. The matched app metadata endpoint and the three health paths
  bypass automatic recovery before any recovery database or repository access.
  Health probe GET and HEAD requests stay available during a capture lease.
  The probe routes skip identity loading and credential maintenance. Probe
  JSON uses private, no-store and no-referrer when the request carries an
  Authorization or session cookie value.
  The exact Flask `static` endpoint
  also skips recovery, including conditional, range and missing-file
  responses. Existing favicon and Mechanics Impact exclusions remain in place.
  Campaign assets, Session article images and Character portraits remain
  eligible, as do static-looking dynamic routes and unmatched routes when
  earlier request guards allow them. An eligible activated request runs one
  shared committed-mirror sweep of up to eight entries under the runtime
  state lease. The unprepared Wiki compatibility path retains its own
  publication and deletion recovery.
  App construction and static-only traffic leave queued work untouched.
- Character publication and deletion use committed authority during serving.
  Browser requests cannot start or replay pre-activation Character journal
  operations. Preparation reports an unresolved Character record before
  activation. An activated restore preserves existing holds, which protect
  affected Character reads and writes and appear in manager repair diagnostics.
  Retained operations require review against their original evidence. The
  Player Wiki dry-run and apply commands cover Wiki journals only.
- Real app identity comes from `PLAYER_WIKI_FLY_APP`, `local.ps1 -Action deploy-fly`, or an explicit Fly app argument.
- Fly deploys snapshot the current working tree. Deploy from a clean copy if live should match committed state exactly.
- `.local/`, SQLite files, and local content mirrors are intentionally excluded from images.
- The Docker image is Python-only; it no longer builds or copies a separate browser bundle.

## Data And Volume Boundaries

### Preparing the serving runtime

After schema migration, run `ops.py prepare-runtime` for the stopped installation. It
takes explicit absolute database, campaigns and backup paths outside the
checkout and requires confirmation equal to the resolved database path.
It verifies a backup of the original corpus and groups staged paths by
campaign. Under one corpus writer reservation, it checks legacy enum
compatibility once and admits each object with its own source, identity, and
receipt checks. Readiness and activation each perform their own compatibility
check. Standalone admission also checks compatibility in its own transaction.
It creates missing source projections, built-in catalog metadata, and reference
seeds for empty built-in sources. Existing source rows and Character state
retain their identity and bytes. Preparation refuses a Systems library whose
ruleset differs from the campaign's, keeping the configured binding intact.
A partial incompatible reference seed or a
source path that differs from the canonical portable mirror needs review.
Configured content, Character and asset roots must use their exact directory
spelling. Paths with a trailing dot or space, reserved Windows names, or
filesystem aliases are refused before activation.
A disagreement, incomplete source, or pending recovery produces a bounded
operator refusal. Readiness checks both the current schema and committed
authority. The normal launcher refuses to serve an unprepared database.

The preparation command exits 2 for a refusal or uncertain outcome. After
the admission commit starts, its JSON receipt reports the phase, the
admission and activation outcomes, and the verified `preparation_backup`
of the corpus before admission. A committed admission also reports the
schema and admitted campaign and object counts. When available,
`activation_backup` identifies the separately verified corpus before
activation. Activation can be refused or require readback after admission
commits. Inspect the reported phase and evidence before retrying. Only
`ready` or `already_ready` is a successful preparation result.

The migration lock and runtime state lease use independent files and ownership
rules. Both use the POSIX flock helper in `player_wiki/file_lock.py`. Windows
migration locking uses the existing CRT byte lock and the runtime lease uses
the existing Win32 shared/exclusive byte lock.

### Committed-source activation (integrated, separately gated)

The integrated Stage 7 source provides private `ops.py committed-activation-inspect` and
`ops.py committed-activation-apply`. Both require explicit `--db-path` and
`--campaigns-dir`; apply also requires `--backup-root`, `--confirm-target`
equal to the resolved database path, and the fresh `--readiness-sha256` from
inspect. Inspect reports bounded object identities and reason codes, without
source payloads. Readiness is bound to the current verified database schema as
well as the corpus. Apply creates and verifies a private v3 backup, then takes
one SQLite writer reservation and recomputes global readiness before the
format-18 marker changes from closed to active. Activation is one-way. The default
after migration remains closed, and any blocked or missing configured object
prevents activation. Apply requires the app to be stopped and holds the
exclusive runtime lease through backup and commit. External campaign-file
writers must also be quiesced; SQLite cannot make a filesystem scan atomic
with its commit. Integration into local `main` grants no deployment, live, or
protected-data authority; use on a real target needs a separate operator gate.

For source-bound native spell formula/choice and page tracker values, inspect
proves both closed and projected active bases from one SQLite snapshot. Apply
stores a private, versioned transition audit in the same transaction as the
marker. A missing, copied, duplicate, stale, or mismatched original witness
blocks readiness with a bounded reason; a failed append rolls back the marker.
Postcommit readback checks both marker and transition records, and uncertainty
requires inspection before any further action.

For the single deprecated legacy `index`,
`legacy_page_exclusion.exclude_legacy_index` is a private operator service on a
trusted closed v18 target. It binds the reviewed complete page row and exact
regular source file to the existing exclusion seal, and uses the ordinary
exclusion reader to prove the claim before and after commit. It preserves the
page row and file; a blocked exclusion is neither admission nor publication.
The service refuses active targets, ambiguous or already-admitted identities,
page journal records, a different existing claim, or source/preimage drift. It
does not authorize another page exclusion. Its caller must own exclusive
target access, quiesce external file writers and supply the exact expected
source and marker digests. Commit/readback uncertainty requires inspection;
it is not permission to retry. No web endpoint or automatic startup action
creates this seal.

For activated page-image mirror conflicts, inspect the
manager-only content page list for the affected page and repair reason. Preserve
the differing file while investigating it; compare or restore the canonical
managed file against the verified committed image through an authorized
operator procedure. Restart the app after correction and make an eligible
request to give current page conflicts their one-time retry, within the
shared batch limit and preserving competing files. A missing file
can be recreated from the committed BLOB by replay. A current mismatch remains
visible to manager diagnostics even if an older outbox entry was complete.

Activated config/page mirror replay records a safe bounded observation of the
final primary path after publication and image checks. A successful creation,
replacement or removal cannot retain the pre-publication observation hash;
a final differing file is a conflict and is preserved. Existing no-replace,
retained-draft and image checks remain in force. Completed outbox rows are not
replayed simply to refresh observation metadata.

A failed entry proof or unsafe primary path records a `source_proof` retry.
A differing or unsafe Wiki image mirror remains a file conflict. Transient
filesystem errors record `mirror_io`. Both wait at least 30
seconds before another eligible sweep can retry them, and other selected
entries can advance. Eligible pending and retry entries are ordered by their
last update, followed by the existing one-time page-conflict allowance.
Request recovery reads ordered pending and due-retry ranges from the
mirror queue indexes. The conflict pass takes only a bounded batch of
page conflicts. Campaign-scoped replay uses its own index range.
Completed rows remain available to custody and backup checks.
Page replay verifies the selected managed image identity, digest and media
before touching the mirror. Character replay verifies the current and prior
generation's portrait claims before changing files. Global activation,
database and transaction errors stop the sweep. Web recovery logs bounded
counts or the exception class. Postcommit config, Wiki
and Character publication share this reporting policy and keep the durable
generation as the success boundary. Retries require eligible activity.

For an otherwise matching current config mirror whose observation metadata is
stale, `committed_publication.reobserve_config_mirror` is the private Python
operator entry point. It runs outside request and startup processing. A separately
authorized operation supplies the exact revision/hash and complete mirror and
outbox preimages. The service uses the configured campaign root and durable
exclusive source reservation; it proves current admission, completed publication,
retained prior bytes when replacement required them, and no pending campaign
publication/recovery. It safely reads the actual file and refuses any mismatch.
Only the observed primary hash and observation timestamp may change; an already
correct observation is a no-op. Files, generations, outbox attempts and history
are preserved, with no new Character audit. Operators must quiesce external file
writers and retain independent before/after evidence; the observation describes
one instant. Source availability grants no authority to invoke this data write,
republish settings, reset an outbox or deploy the change.


- On Fly, app code is baked into the image.
- SQLite and campaign content live on the mounted `/data` volume.
- Numbered schema migrations come online through startup `manage.py init-db` against the mounted DB before Gunicorn starts.
- Systems imports, auth rows, memberships, session rows, combat state, and other SQLite-backed changes are not changed by a code deploy unless explicit DB sync is performed.
- Content API writes on Fly update the live volume immediately but do not update local mirrors unless synced down.

## Verification Contract

Use these operational diagnostics for a concrete uncertainty. Protected
integration and release follow the
[complete release review](../workflows/agent-operating-model.md#complete-release-review)
on the exact assembled source and relevant inputs. The acceptance records
below describe historical releases.

- For dependency incidents, the development-lock, pip, WSGI import, Gunicorn, and lock-script checks are available as focused diagnostics.
- `local.ps1 -Action runtime-check` uses a local Docker Unix socket or Windows
  named pipe. It pins that socket and uses the engine's bundled builder. A
  one-shot container initializes and prepares the fixture in a named
  disposable volume. A separate serving container mounts it at `/data` and
  uses the image's declared default command on an ephemeral localhost port.
- The smoke checks `/livez`, `/readyz`, public `/healthz` and `/api/v1/app`,
  Python 3.12.12, Gunicorn 23.0.0, `pip check`, production WSGI, and one worker.
  It moves the fixture's campaign directory aside and verifies that liveness
  stays healthy, readiness returns 503 with `campaigns_missing`, and the
  directory stays absent. Ordinary runs remove their containers, image, and
  volume. The direct validator's `-KeepArtifacts` option retains the serving
  container, image, and volume for inspection.
- Historical acceptance: the deployed Phase 3B runtime commit has runtime identity `973202997e403d2a8402280d427ee72e419a9fbc`, test identity `8d1f1c0e9e10f184c8c04c200e85284ecba6fed6`, and pre-release documentation identity `4ee14ebb29cb96d9db7330ce7382774a7dbad55a`. Its authoritative pushed-`main` complete suite collected 4,092 tests: 4,083 passed and nine were fully classified Windows symlink-capability skips, with zero failures, errors, or xfails and exit code 0 in 1,310.37 seconds. That qualification was reusable under the former exact-identity rule; it does not establish current candidate credit.
- Normal deploy verification checks Fly status plus live `/livez` and `/readyz`; legacy `/healthz` remains an application-metadata compatibility check.
- For a concrete browser-route uncertainty, representative Flask `/campaigns/...` URLs are available as a focused diagnostic.
- For a concrete app-shell/static-serving uncertainty, inspect versioned CSS/JS cache headers where relevant.
- For a concrete campaign-asset-serving uncertainty, inspect representative asset content type.

The formally recorded operational history includes releases `222`, `223`,
`224`, `225`, Phase 6 release `v229` from exact clean commit
`2c6774b269995320c149dd81e59d842304e740a8`, tree
`c297efdfaa67e6aa98bef3d52194100fc47948f0`. Its canonical Python 3.12.12 suite
passed 4,789 tests, skipped 25, and failed 0. The deterministic release
manifest bound 25 expanded node IDs and eight read-only GET routes; its focused
run passed 25/25. Health/readiness, representative public and access-denial
routes, and static assets were read-only green. The release task had no
browser backend or authenticated-session fixture; the operator explicitly
accepted HTTP-only live closeout. Accepted local real-browser evidence remains
the interaction proof, and authenticated production browser interaction was
not run. The `v229` deploy performed no explicit database/content sync or
private-data write. Later Phase 8 release `233`, historical Character Read
Performance release `v235`, and the current `v239` size trial are recorded
above with their respective evidence limits.

## Related Backlog

- `.local/roadmaps/ops-backlog.md`

## Source Pointers

- `local.ps1`
- `scripts/phase_closeout_anchor.py`
- `scripts/validation_evidence.py`
- `scripts/evidence_lock.psm1`
- `ops.py`
- `player_wiki/migrations.py`
- `player_wiki/campaign_combat_preset_store.py`
- `player_wiki/combat_preset_models.py`
- `player_wiki/campaign_cutover_exporter.py`
- `player_wiki/backup_archive.py`
- `player_wiki/character_reconciliation.py`
- `player_wiki/character_update_apply.py`
- `player_wiki/player_wiki_reconciliation.py`
- `player_wiki/player_wiki_reconciliation_inspection.py`
- `player_wiki/player_wiki_reconciliation_operations.py`
- `Dockerfile`
- `fly.toml`
- `.dockerignore`
- `deploy/fly-entrypoint.sh`
- [Fly `[[vm]]` configuration and deploy-reset precedence](https://fly.io/docs/reference/configuration/#the-vm-section)
- [Fly `performance-2x` CPU and memory equivalence](https://fly.io/docs/launch/scale-machine/#scale-by-process-group)
- `$campaign-player-wiki-ops-deploy` private skill references for machine-local app identity and Fly commands.
