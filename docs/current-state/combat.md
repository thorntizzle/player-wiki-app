# Combat

Last updated: 2026-11-29

## Owns

- Play Combat, Play NPCs encounter controls, Encounter Setup, compatibility Combat reads, combatant source identity, turn order, tactical edits, combat conditions, and selected-PC sheet reuse.

## Current User-Facing Behavior

- Combat tracker is currently implemented for DND-5E campaigns. Before an
  encounter write creates a tracker, native Combat, Play and the Combat API
  observe round 1 with revision 0 and no current turn. Character notifications
  leave an absent tracker uninitialized.
- Player `/combat` bookmarks open Play Combat for DND-5E. Unsupported campaigns
  retain the Combat availability page. The player `/combat/character` page is
  still available for authorized tracked characters, and its poll is compatible.
- The Play Combat reference labels an admitted PC's saved tracker HP when the current Character values need repair. Other combatants remain available, and the reference leaves the tracker and Character state untouched.
- In the integration checkout, players and DMs share the compact Combat
  board in Play. Each combatant has a card with initiative, permitted HP,
  and conditions. The current combatant is called out on its card. DMs can
  advance or set the current turn and use **Edit** on each card to change
  initiative, HP, remaining movement, action, bonus action, reaction, and
  conditions. The board links PCs to Play Character and NPCs to their
  encounter controls in Play NPCs. A linked source that becomes unavailable
  is flagged on the board. The DM can still edit that encounter NPC.
- The compact board shows the current actor below Initiative and Advance
  turn, with room for long names to wrap across the board. On viewports at
  least 30rem tall, the manager's turn controls stay at the top while the
  board scrolls. The manager can jump from the current actor's name to its
  row. Back to Combat from an NPC reference opened on the board returns to
  the originating row's link when it is still available. Encounter Setup also
  links back to the board.
- On wide desktop screens, the Combat cards fill two or three columns in
  initiative order, read left to right across each row. Split-screen widths
  use a single column. On desktop, Edit opens one combatant's controls in a
  scrollable side panel beside the initiative grid. Close editor or Escape
  from inside the panel returns focus to that combatant's Edit control.
  Narrower or shorter windows keep the controls inline. Sheet and statblock
  links identify their destination beside the combatant name. A DM can edit an
  existing PC condition in the card editor or open **Encounter removal** from
  that editor to confirm removal in Play Character.
- An empty Play Combat board tells players no encounter is ready yet. The DM
  opens Encounter Setup from the Play header. Play NPCs stays available to the DM.
- Play Combat announces a change of current combatant or round in a polite live
  region. The first board load and updates to other combat values stay quiet.
- The DM’s compact NPC HP controls show whether players can see that NPC’s HP.
  Change player visibility opens that control in Play NPCs.
- Compact Combat keeps keyboard focus on the corresponding control after a
  board update, including when a successful submission temporarily disables
  the focused button. If the control disappears, focus moves to the same row's
  Edit summary when available, or to the Initiative heading. If the user
  moves focus while saving, the board respects that change.
- Play NPCs can open without an encounter. Its search covers campaign
  statblocks and available Systems monsters. Clear search returns to the
  unfiltered campaign list. A bookmarked detail that becomes unavailable
  returns a 404 with Back to NPCs for viewers who can still open the pane.
  Campaign statblocks display their saved summary and complete authored body.
  Systems monsters use their stored stats and action sections, including
  conditional armor, defenses, and additional saved source text. A section
  index links into long statblocks without collapsing their content.
  Opening an Encounter NPC gives the statblock the wider desktop column,
  beside the controls for vitals, conditions, source counters, movement,
  actions, turn order and player visibility. The desktop columns scroll
  independently so both stay in reach. Narrow screens stack the two
  sections and link between them. Saves return to that NPC. The DM can switch
  encounter NPCs or select the NPCs tab to return to the source library. Each
  encounter instance keeps its own values, including when several share a
  source. Combat managers can reach encounter controls even when DM Content is
  private. Library browsing, full source text and source notes still require
  their applicable access. A library statblock opened on its own is read-only.
  The Combat board polls for encounter state without rendering statblock bodies.
- Compatibility `Combat Character` remains available for tracked PCs.
- Combat Character HTML and the versioned Combat API share action activation,
  availability and historical suppression rules. Each presenter formats its
  existing sections and hidden attack links for its callers.
- The compatibility Combat Character live-state poll validates an explicit `combatant=` or
  `character=` selected-PC relationship before reading the Combat roster, live
  metadata, payload rendering, or unchanged-response short-circuit evaluation. Unassigned explicit
  targets receive `403` for matching, stale, malformed, and absent polling headers; authorized
  polling and the no-selector compatibility empty state retain their existing behavior.
- Encounter Status bookmarks now redirect to Play. `/combat/status` retains the
  `campaign_combat_status_view` endpoint and checks manager authorization before
  resolving a target. It returns a temporary GET/HEAD `302`, like `/combat/dm`
  and `/combat/dm?view=status`. A selected PC opens in Play Character and a
  selected NPC opens in Play NPCs. Links without a selection open Play Combat.
  Manager entry through `/combat` or `/combat/character` uses the same destinations.
  `/combat/dm` and manager `/combat` fall back to the board when a selection is
  unavailable, including after a legacy removal form deletes the selected row.
  `/combat/status` still returns `404` for an invalid explicit selection.
- The `/combat/status/live-state` endpoint retains endpoint ID
  `campaign_combat_status_live_state` and its existing methods, access policy,
  headers, payload, selected-detail token/skip behavior, fallback selection,
  fault behavior, and legacy `live_url`. Its `page_url` and generated board links
  still use `/combat/dm`, which now redirects to the corresponding Play view.
  `/combat/dm/live-state` and legacy asynchronous mutations retain their existing
  response shapes for Status and Setup callers.
- The Status live-state poll is manager-only: campaign DM/admin authorization is checked before
  live metadata, Combat roster observation, payload rendering, or unchanged-response
  short-circuit evaluation.
- The player Combat, manager Status, and owned Combat Character compatibility
  polls and the owned Character document can share verified campaign facts.
  With stock providers, the roster read can reuse numeric Character projections
  from the same observed SQLite version. Every poll still reads its current
  tracker, roster, Character inputs, and viewer scope before comparing the
  delivered revision and token. Changed responses can still render the full
  selected workspace.
- Encounter Setup at `/combat/dm?view=controls` owns setup, seeding, and cleanup.
  Its browser polling keeps the saved encounter selection, mode, page, and
  fragment in the URL. The Setup controller updates its own controls. Retired
  carousel navigation and rich Status fragment application are inactive in the
  browser. The legacy endpoints still serialize their original fragments.
  The Character chooser can reuse its display fields for matching definition and
  import bytes. Each read still verifies current admission, holds, portrait,
  Character state, and tracker membership. Setup can also use the Play board's
  numeric Character projection when the same source and state proofs hold after
  a Combat write. When Setup builds a stock numeric projection on a cold read,
  it can share detached page and history decoding inside that verified source
  snapshot. Adding a Character or applying a preset checks current inputs in
  the existing mutation path.
- The player-facing `/combat/character` remains a separate compatibility family. An explicit
  `combatant` takes precedence over an authorized legacy `character=<slug>`;
  its existing access, empty-state, and invalid-target denial behavior remains
  unchanged for reassessment after the compatibility horizon.
- Play NPCs provides DM controls for selected source-backed NPC counters. Each row
  shows the resource label, current and maximum values, reset label, and source;
  the CSRF-protected form requires the current parent combatant revision and sets one
  counter to an absolute value. Recharge counters accept `0` or `1`, while
  daily and generic counters accept `0` through their source-backed maximum.
  The DM physically rolls recharge and records the result; Campaign Player Wiki
  has no roll mechanics and does not generate or retain a die result.
- Player and View As surfaces expose no DM counter controls. Native submission
  returns to the selected NPC. The current round, turn, and Advance turn are on
  the Play Combat board.
- Selected-PC combat workspaces expose combat-specific character sections from the presented character data, including Actions, Bonus Actions, Reactions, Attacks, and Features when present, followed by shared durable sheet sections and mutable-state edits.
- Play Character's **Remove from encounter** confirmation names the selected PC
  and its encounter-only data. After confirming, the DM returns to Combat.
  The linked sheet, saved Character state, and assignment are preserved.
- Encounter Controls presents **Clear combat tracker?** with one Cancel
  action. The scope identifies the encounter's combatants, conditions,
  counters, and notes and explains the reset to round 1 with no current turn.
  Confirming requires a browser acknowledgement before the CSRF-protected
  POST. With JavaScript disabled, Cancel returns to Encounter Controls.
- Selected-PC item and spell detail dialogs in player Combat and
  compatibility Combat Character
  are bounded adopters of the accepted shared presentation lifecycle. The shared controller owns the generic
  trigger and native modal lifecycle: open, Close/Escape/backdrop dismissal, initial Close focus,
  and focus return only to a still-connected invoker.
- The Combat workspace initializer owns scoped fail-safe gating and shared-controller retry on the
  initial mount plus its existing `init` and `restore` seams.
  Missing, no-op, or throwing shared
  initialization keeps native item and spell details visible without exposing an inert trigger;
  a later successful initialization can recover the same scope. Legacy Combat direct dialog
  listeners explicitly exclude this adopted scope, while Session Character initialization and
  Character/Session ownership remain unchanged.
- Item detail adoption preserves each real dedicated-page `href`; it does not invent a dedicated
  spell link. JavaScript-disabled clients retain native item and spell disclosures, and existing
  form and navigation fallbacks remain available.

## Live Update And Conflict Contract

- The R15 local source candidate reserves each live root for an admitted
  mutation, aborts and supersedes its prior safe read, and suppresses new safe
  reads until mutation cleanup. Polling and selected-target reads reject
  superseded responses before HTTP permission/error effects and again after
  JSON parsing, before metadata, URLs or fragments change. Admission discards
  queued replacement HTML while retaining mounted drafts; fresh response
  fragments can still defer and flush after protection ends. Numeric revision
  ordering is not the application barrier. This describes the local source
  contract, not deployment or runtime/browser acceptance.
- In that candidate, player-character vitals saving rereads the
  campaign-confined Combat row
  after protected Character CAS acquires the same uncommitted SQLite writer
  reservation. It requires the same PC/character identity and preserves the
  current remaining movement, clamped to derived total movement. A missing or
  changed row refuses the aggregate and rolls back the Character write;
  Character revision/protection and Combat/Session invalidations remain intact.
- Encounter Setup's `combat-live.js` owns its controls poll, async mutation
  state, and safe-read pause/resume. The shared root-scoped policy owns one
  in-flight read, the 30-second timeout, exponential read backoff, retry
  guidance, and unchanged-versus-updated settling.
- Combat polling uses active/idle `500/3000 ms` for player Combat, Combat
  Character, and Controls, and `1500/4000 ms` for DM Status, with a `30000 ms`
  idle threshold. Hidden roots, hidden documents, and offline windows abort or
  pause safe reads; returning visible/online resumes with an immediate read.
  An unchanged response is `changed: false` and does not replace the mounted
  workspace; a changed response applies the appropriate partials and restores
  the active state. A draft, focus, or selected file protects only its affected control fragment; other Combat fragments continue to advance on the same schedule. The latest deferred fragment catches up when protection ends while preserving selection, scroll, and permission-loss behavior.
- While a current combatant is set, a successful Play Combat poll schedules
  the next read one second after it started. If the read takes longer, the
  next poll waits until it finishes. Failed reads retry after the regular
  interval, and between encounters polls wait three seconds after completion.
  A read still running after five seconds shows a status message over the
  last board.
  The browser cancels after 15 seconds and resumes the regular cadence.
  A successful read clears the status, and an access denial clears the
  board. An unsaved Play Combat form keeps its values and reviewed revisions
  while the current turn and other controls update. If the board cannot keep
  the draft in place, it indicates the pending update and pauses turn controls.
  Discard edits applies the latest received board.
- A Play DM mutation returns the compact board after the ordinary domain
  write. Advance and Set current turn compare the displayed tracker revision
  inside the writer transaction and refuse stale submissions. Set current
  checks the revision before refreshing resources or entering the turn.
  The form stays read-only
  while its save is pending. If another draft delays showing the new
  board, the saved form remains unavailable until the board updates.
  After an unconfirmed result, the form stays unavailable until a fresh
  board appears. The board shows the submitted values for comparison.
  Adding a condition also checks the displayed tracker revision inside
  the writer transaction.
- Each Play read pins a current SQLite snapshot and checks the actor and
  campaign access. The stock poll runs its route scope check and ruleset
  check in the board's snapshot. They share one proof of the committed
  campaign pages and settings without loading the full campaign graph. A
  conditional poll can reuse the viewer's board receipt when the request
  matches its revision and token. On the same SQLite version it skips
  roster, condition, and Character reads after checking portrait paths.
  After a write, a signed-in player using native rules can reuse the
  receipt when the current credential, board rows, conditions, Character
  ownership and source inputs, and any portrait proofs still match.
  Managers and other viewers use the full observation after a write.
  When the scoped source inputs cannot be proved, the poll uses the full
  observation.
  With native rules, the projected Character values can be reused across
  encounter writes when current Character, campaign and Systems source
  epochs, the Character baseline epoch, and the
  activation marker all match. This path verifies the installed
  invalidation schema. Otherwise reuse requires the same database version.
  A stock poll that cannot confirm the database version while pinning its
  read can still use a completed native Character projection when its
  scoped inputs match. The board receipt and newly calculated projections require
  database-version proof before they can enter the cache.
  The committed Advance response and its player polls share this cache.
  When the compact board needs a fresh Character projection, its verified
  read view can share checked historical origins and detached visible page
  records within that snapshot. When the current page and configuration
  witness matches the page memo, stock compact Advance checks the selected
  campaign's ruleset and redirects without rebuilding the Wiki graph.
  Otherwise it uses the ordinary ruleset callback. The reserved writer
  checks the current ruleset and Character inputs before changing the turn.
  For Play Advance, the reserved writer can reuse a completed projection
  after proving the same current inputs. A cache miss recomputes the
  Character values under the reservation.
- During a deferred refresh, a buttonless Combat autosubmit form can still
  submit its mounted draft when the incoming fragment exposes the same
  editable controls. It uses the revision fields from that form. If those
  controls disappear or become unavailable, Combat retains the draft and
  blocks its submission.
- A stale combatant or character mutation is an explicit conflict: the server
  returns `X-Live-Mutation-Outcome` (`combatant-revision-conflict` or
  `character-revision-conflict`), and a `409` `state_conflict` payload is also
  recognized. Combat marks the form `revision-conflict`, tells the user that
  the view changed elsewhere and must be refreshed/reviewed, exposes safe
  refresh guidance, and never repeats the mutation automatically. The route
  tests also prove the stored combat row/state remains unchanged after a stale
  write.
- `app.py` attaches local live diagnostics (`X-Live-State-Changed`, live
  revision, payload/query timings, and `Server-Timing`).
  `scripts/measure_live_latency.py` samples the canonical player Play Combat
  endpoint with full and conditional responses. The report records server
  timing, database work and payload size. Standalone Combat and Session keep
  their existing cold, steady and forced-apply browser samples and active and
  idle pressure projections.
- For turn application, run the separate local three-browser scenario with
  the configured interpreter from the repository root.

  ```powershell
  & $env:PLAYER_WIKI_PYTHON_PATH -B -m scripts.measure_play_combat --output-dir .local/live-metrics
  ```

  The tool starts a temporary loopback runtime with seven synthetic PCs and
  three NPCs by default and keeps the background preparation worker stopped.
  A campaign DM advances turns while two players observe
  the compact board through stock polling. The report separates each viewer's
  click-to-DOM, response-to-DOM and next-frame timing from HTTP payload and
  database work. Each run records its own JSON and Markdown. Use
  `--tracked-characters 2` for a smaller comparison against the same app.

## Combat State Contract

- The Phase 6 Combat compatibility and shared async-read contracts are
  independently accepted, integrated on pushed `main`, and deployed in current
  Fly release `v229` from exact clean commit
  `2c6774b269995320c149dd81e59d842304e740a8`, tree
  `c297efdfaa67e6aa98bef3d52194100fc47948f0`, with runtime subtree
  `8df5d77456ec84877fcb43caf0b26761630bceb1` and test subtree
  `0ea591db4faf8ee86d582958e6506da1c1760ef9`. Its CPython 3.12.12
  canonical suite passed 4,789 tests, skipped 25, and failed 0. Later pushed-main
  workflow, test, and documentation commits were not redeployed; the app runtime
  subtree remains exact. No live content/database write or incident causality is
  claimed.

- Combatants persist source identity through `source_kind` and `source_ref` so DM detail can load linked characters, DM Content statblocks, Systems monsters, or manual/missing-source fallbacks without title matching.
- Shared turn order sorts by initiative descending, Dexterity modifier descending, tie priority ascending, then display name/id fallback. Play Combat, Encounter Setup, and saved encounter forms use Initiative and Tie priority. A hint beside Tie priority explains when the lower number goes first.
- DM or owner-player users can edit HP/temp HP where permitted.
- Player resource/spell-slot edits and owner/DM selected-PC equipment-state edits use shared durable character-state paths and can bump combat tracker revision for live refresh.
- Combat turn entry is transport-neutral: browser Advance, API Advance, browser/API Set Current, and compatibility views all use the same service transition. A real entry dispatches the updated tracker revision as a durable monotonic mechanic event; re-selecting the already-current combatant is a no-op. The tracker/resource update, active Divine Avatar Form event, Character state write, and Session invalidation share one SQLite transaction, so a mechanic conflict rolls the turn back instead of reporting partial success. Avatar of Mourning counts each accepted entry once, ends on its tenth counted turn, and exposes its pending table resolution before live selected-character projections refresh.
- Combat row-owned tactical writes use combatant-row revision where relevant.
- NPC movement edits accept whole numbers from zero through the current stored total. The browser shows that range. The shared service refuses an out-of-range edit before changing resources or advancing the tracker revision. An action-only edit retains the saved movement, including historical over-limit values that the manager can correct through the movement control. Committed DND PC movement uses the current verified Character speed.
- Native and API Combat reads observe an empty tracker as round 1 at revision 0. Populated reads project current Character values with their source proof and keep the saved encounter revision. A missing or unresolved source leaves the last saved encounter snapshot visible as historical. An assigned player can still open a readable Character's Combat panel when its numeric source proof is unavailable.
- Native conditional polls pair the durable tracker revision with a token for the observed Character values. A changed response uses that same roster observation. Prepared polling falls back to the native read when saved order or movement differs from current verified Character facts. Turn commands resolve current Character tie-breakers inside the write and refresh the selected combatant's verified encounter snapshot with the normal row revision check.
- The versioned Combat and Combat live-state API reads can skip the selected
  Character workspace after a matching revision and view token. The read
  still verifies the current roster, viewer, credential, and any manager
  sidebar choices and their portrait paths.
  The fast response requires a completed ordinary projection for that viewer
  and request at the same verified committed database version. A missing or
  invalidated receipt uses the full projection and its ordinary error handling
  before the response is chosen. The receipt contains revision metadata only.
- Prepared linked-Character Combat facts use native campaign Rules. An active
  Rules Settings override makes those prepared facts unavailable to DM status.
  Deactivation keeps the Rules selection history and restores eligibility for
  current native facts. The worker refreshes Characters it prepared while the
  override was active. Their other prepared Character sections stay readable
  while the Combat facts are refreshed.
- Source-backed NPC resource counters are combatant-owned durable rows. DM Content statblocks and Systems monsters can seed supported limited-use counters at combatant creation, and current values persist on the combatant without mutating the underlying source entry. Common daily counters retain their existing behavior. A strict terminal `Recharge 6` or `Recharge 2–6` through `Recharge 5–6` suffix in a Markdown ATX ability heading, or the equivalent terminal literal/tag form in a typed Systems ability-name position, seeds a full one-use counter (`current_value = max_value = 1`) with internal `reset_kind = recharge_d6` and a `recharge_threshold` from 2 through 6.
- Ambiguous, body-only, nonterminal, out-of-range, qualified, conflicting, or otherwise unsupported recharge prose remains a read-only source note, as do at-will and other unmodeled mechanics. A daily/recharge key collision keeps the existing daily counter and the recharge note.
- Recharge parsing runs while source-backed combatant or preset seeds are materialized, not on live reads. Source identity, preset source-version drift fingerprints, preset apply materialization, and cutover/package export preserve the structured metadata. Public combat counter objects retain their existing keys and display `reset_label`; they do not expose `reset_kind` or `recharge_threshold`, and the accepted live query counts are unchanged.
- The integrated 6A parser/model slice itself added no browser mutation.
  Integrated source slice `QOL-NPC-6B-C1`, product commit
  `3d374f9209e73f0fac93efc6913a6cedaf68bc7b` and documentation integration
  commit `025c433949a79c61c5fd4433cee5000817752f7e`, adds only the bounded DM
  Status absolute-value forms described above. It
  reuses the existing combatant resource service/store update and adds no RNG,
  roll receipt or persistence, schema or migration, audit, group reset,
  restore/reset action, automatic event, or source inference. The existing API
  `PATCH .../npc-resources` request and response behavior, public counter keys,
  and accepted live query behavior are unchanged. No deployment or live use is
  claimed.
- Combat payloads include `selected_player_combat_sections` for the selected tracked PC so API/browser clients can render combat-only Actions/Reactions/Attacks/Features inside the unified Combat Character workspace without leaving the combat route.
- Player-facing combat selection keeps meaningful focus in `combatant=` query state where relevant.
- Combat remains the owner of destructive form fetches, busy state, known global transient success/failure feedback, payload rendering, and shared-dialog reinitialization after authority or controls fragment replacement. For a non-2xx, network, or malformed response, it shows and focuses only persistent local guidance that the result could not be confirmed and that Combat should be refreshed before repeating; it does not infer mutation, rollback, or journal state.
- Phase 5's confirmation adoption changes no Combat route, API, manager authorization, CSRF, service/store, persistence ordering, deletion policy, or source-record behavior.
- Slice 5.6d changes no query, hash, selected section, focus, draft, viewport, carousel, polling,
  loading, theme, access, form, CSRF, CSP, static-order, route, API, method, authorization, View As,
  presenter/service/store, storage, persistence, or mutation contract. Its independently accepted
  runtime/test milestone was exact commit `c0a442a275b8d7513a82f53cef9a8161cb8f67d8`, tree
  `4fd26d9c16c37ae35284f47d4eacf74ce73288ee`, and is included in final Phase 5
  candidate `8766292816f2f91f10085f09f2e372651545eced`, which was pushed and
  deployed as historical Fly release `225`, superseded by Phase 6 release
  `v229`.

## Seeding And Source Detail

- DM controls can add combatants from player characters, Systems monsters, DM Content statblocks, or custom combatants.
- Creation-time priority is available for player, Systems, DM Content, and custom combatants.
- DM Content statblocks copy currently parsed HP, speed, initiative bonus, DEX tie-breaker modifier, source identity, supported daily/explicit counters, strictly typed terminal recharge counters, and read-only unsupported mechanic notes into new combatants.
- Systems monster combatants copy parsed HP, speed, initiative/DEX tie-breakers, source identity, supported daily/explicit counters, strictly typed terminal recharge counters from ability-name positions, and read-only unsupported mechanic notes into new combatants.
- The integrated 10A mechanics-impact extension can compare current and
  proposed versions of one exact Systems monster by reusing the existing
  monster combat-seed and NPC-resource seed interpreters. This is a future-seed
  projection only: it does not rewrite existing encounter presets or active
  combatants, seed a new combatant, change Combat revisions, or add a Combat
  route or UI. Exact commit
  `2ae1d0b4e6f866c727266cfe43b78c6f3cfedec1` is on protected `main` and
  `origin/main`; it is not deployed.
- Combat can inspect source-backed PC, DM Content statblock, Systems monster, or manual/missing-source detail.

## Encounter Preset Persistence Boundary

- Schema version 10 adds campaign-owned encounter preset aggregates and ordered
  entry rows for character, manual NPC, DM Content statblock, and Systems
  monster source kinds. Presets retain typed source pointers, optional paired
  source-version tokens, quantities, turn values, initiative priorities, and
  custom-NPC setup defaults; they do not copy source titles or bodies.
- The bounded persistence store provides campaign-filtered list/detail,
  transactional aggregate creation, revision-guarded metadata/entry/reorder
  updates that preserve retained entry IDs, and revision-guarded hard deletion
  with entry cascade. Preset revision is the sole aggregate concurrency token.
- The composed preset service provides manager-only campaign-confined list,
  detail, create, update, and delete operations with a 50-entry and 50-expanded-
  combatant ceiling. Reads use the effective identity; View As and other read-
  only contexts cannot mutate. Each successful mutation resolves all sources
  before its existing preset-plus-audit transaction, then the aggregate and
  sanitized audit commit together or roll back together.
- Character, DM Content statblock, and enabled Systems monster rows accept only
  exact campaign-scoped identities. Save/update derive a deterministic
  `combat-seed-v1-sha256` version from the current normalized seeding facts and
  resource seeds; manual NPC rows retain setup fields and no version. Character
  resolution reads one exact active, complete character with existing state and
  never initializes missing SQLite state. Current and temporary HP flow into
  apply materialization but remain excluded from the Character source-version
  projection. DM Content uses one bounded ID query, and Systems uses only an
  existing library plus exact entry identities and current source/entry
  enablement; missing library rows are not seeded by preset reads.
- Explicit inspection reports only sanitized current, changed, disabled, or
  missing/inaccessible states. Explicit apply materialization re-resolves each
  unique source, derives current setup and pristine resource values, honors an
  explicit saved turn value, and rejects drift or unavailable sources without
  adopting a new version.
- Each durable source-backed preset entry now participates as one opaque
  affected consumer in the manager-only Source Health report. Manual NPC rows
  are excluded; quantity does not multiply consumers; repeated source rows stay
  distinct affected consumers while exact source resolution is request-locally
  deduplicated. Source Health compares the saved and current
  `combat-seed-v1-sha256` fingerprints by exact equality after ordinary source
  eligibility and access checks, classifying eligible mismatch with the
  existing `stale-version` result without exposing preset names, raw row IDs,
  source titles, or fingerprint values.
- Encounter Controls now includes a compact manager-only `Saved encounters`
  browser on the existing `/combat/dm?view=controls` GET surface. It provides
  bounded pagination, compose, semantic review, create, stable detail links,
  edit/reorder/update, and revision-guarded delete. Draft row operations and
  review render the complete Controls document without persistence; successful
  create/update/delete use post/redirect/get. Ordinary parsed create/update
  validation errors retain the bounded draft, associate error guidance, and
  mark/focus the Name control. Structural envelope failures rebuild only a
  bounded minimal draft, and an oversized body fails with `413`; stale or
  conflicting writes return review/refresh guidance without retrying.
  The saved encounter list offers paging at its opening controls and after
  the results.
  The read-only review opens at Saved encounters with Save and Back to edit
  beside the reviewed values. Back to edit submits the current draft to the
  same editor, preserving the encounter name, ordered rows, source selections,
  and search fields. The editor requires a fresh review before saving.
- Review resolves current accessible Character, DM Content, and Systems sources,
  normalizes the bounded rows, and issues a canonical digest. Save re-parses and
  re-prepares the draft and accepts only the matching digest; source drift,
  disabled/missing/inaccessible sources, aggregate conflicts, and cross-campaign
  selectors fail without partial persistence. Source disclosure is limited to
  safe labels, stable campaign references, source kind, and sanitized status.
- The preset browser is outside the live-replaced Combat controls root. Changed
  polls preserve its exact mounted node, draft values, source selection, open
  confirmation, focus, combatant URL, viewport, and theme. JavaScript-disabled
  clients retain native row actions, review/save/apply navigation, and
  destructive confirmation/delete. Preset create/edit/delete never mutates the
  tracker or any source. Presets still store no current HP loss, conditions,
  spent resources, action economy, movement remaining, turn state, tracker
  revision, or current turn.
- The accepted QOL Preset 3B candidate adds manager-only, explicitly requested
  additive apply review and a native CSRF-protected apply POST. Review
  first passes campaign, manager, and supported-system checks, then uses the
  mutation-capable service authorization before rematerializing current sources.
  **Review additions** shows proposed and existing combatants in separate
  groups, states the count and turn behavior, and names the final **Add** action.
  The receipt reports the number added. Ordinary list/detail/live reads do not
  perform apply materialization.
- On POST, request identity loading and View As mutation denial precede CSRF;
  CSRF precedes campaign-object disclosure; campaign scope, manager, and
  supported-system checks precede service authorization and bounded payload
  parsing. The service reauthorizes before opening `BEGIN IMMEDIATE`. Inside that
  transaction the browser apply rechecks the current credential, membership,
  visibility and campaign rules, then reloads the guarded preset/tracker baseline, rebuilds the
  materialized review, and compares the review digest before writing. It refuses
  an empty or zero-combatant result; missing, disabled, drifted, inaccessible, or
  cross-campaign sources; duplicate Characters within the proposal; a Character
  already on the tracker; stale preset, tracker, source, Character-state,
  authorization, or digest state; and campaign, manager, View As, authentication,
  or CSRF failures. These refusals do not partially write the candidate roster.
- Encounter Setup monster search, source-backed NPC additions, Play NPC edits,
  and preset application can reuse verified campaign facts within a request.
  Reuse requires a current committed settings and page observation. Each action
  runs its own authorization and uses the existing response or redirect. The
  versioned Advance response can read its selected Character in an owned source
  phase. If that phase conflicts, only the response is rebuilt through the
  ordinary path. The completed turn action is issued once.
- A successful apply adds every expanded combatant plus its source-derived
  counters and notes in that single transaction, then bumps the tracker revision
  once and records one sanitized audit event. Existing combatants and dependent
  rows, round and current-turn state, the selected `combatant` URL, saved
  presets, and source records remain unchanged. The one revision transition
  exposes the completed additive roster to subsequent live reads as one tracker
  state change rather than an increment per inserted row.
- The apply transaction verifies the exact tracker revision and each added
  combatant, counter, and note before recording the audit event. The event binds
  the confirmed review digest, new combatant IDs, counts, and tracker revision.
  After commit, the server reads that exact audit event to confirm the receipt.
  Later tracker changes can proceed independently of that receipt. If commit
  acknowledgment or audit readback is uncertain, the page directs the manager to
  refresh and inspect the tracker before beginning a fresh review. The
  server-rendered workflow remains usable without JavaScript.

## Current Tests Or Verification

- Combat changes usually need route/API tests, browser checks, and focused source-detail or mutation checks around turn flow, selected combatant, conditions, seeding, and selected-PC sheet behavior.
- Current combat verification includes route/API coverage for unified Combat Character workspace structure, summary-band Advance Turn placement, folded snapshot controls, selected-PC combat sections, source-backed NPC resource seeding/edit/conflict/permission behavior, strict recharge positive/false-positive parsing, migration/backfill constraints, provenance/export preservation, unchanged public counter shape/query budgets, and browser smoke checks for player Combat, DM Status, and Encounter Controls placement.
- Accepted `QOL-NPC-6B-C1` evidence is bound to status SHA-256
  `b77249d28ea123a6d525d93abb844a5c41ccbf697a197cb99f062fa23ee93bd7`
  and manifest SHA-256
  `d0008d48e6d7d7fb7f2f723e4989f7aea841c0b226f50705320db1725654c495`.
  Focused route and browser coverage checks absolute recharge/daily/generic
  bounds, one-counter writes, revision conflicts, CSRF, DM/admin authorization,
  player and `View As` control absence, selected-resource no-JavaScript return,
  async selected-NPC/focus/viewport/open-state preservation, and uncertain-
  response guidance. Product commit
  `3d374f9209e73f0fac93efc6913a6cedaf68bc7b` and documentation integration
  commit `025c433949a79c61c5fd4433cee5000817752f7e` are on protected `main` and
  `origin/main`; no deployment or live use is claimed.
- Phase 6 acceptance in `tests/test_campaign_combat_page.py`,
  `tests/test_combat_dm_controls_browser.py`, `tests/test_static_assets.py`,
  `tests/test_route_contract_manifest.py`, and
  `tests/test_measure_live_latency.py` checks authorization-before-target
  disclosure, the GET/HEAD `302`, authorized target preservation, canonical
  Status and Controls URLs, unchanged `/combat/status/live-state` behavior,
  separate `/combat/character` compatibility, no presentation construction on
  redirect, shared-policy adoption, safe-read fault/pause/retry behavior,
  unchanged responses, explicit mutation conflicts, and local diagnostic/
  pressure-check contracts. Accepted desktop `1280x900` and mobile `390x800`
  local browser checks include all four live surfaces. The exact deployed
  Phase 6 identities above passed 4,789 tests, skipped 25, and failed 0 under
  CPython 3.12.12. Named local anchors include
  `test_combat_live_roots_adopt_shared_async_policy_without_global_loading_state`,
  `test_browser_shared_live_async_policy_backoff_conflict_and_mutation_state`,
  `test_flask_combat_safe_read_policy_fault_pause_retry_across_surfaces_and_viewports`,
  `test_flask_dm_status_explicit_revision_conflict_is_not_retried_browser`,
  the unchanged-response checks in `tests/test_campaign_combat_page.py`, and
  `test_build_pressure_projection_uses_unchanged_steady_samples_when_available`
  plus `test_build_checklist_evaluation_marks_pressure_reduction_passes` in
  `tests/test_measure_live_latency.py`.
- Phase 5 coverage in `tests/test_campaign_combat_page.py`, `tests/test_combat_dm_controls_browser.py`, and `tests/test_static_assets.py` verifies the two confirmation scopes, proportional acknowledgement, manager-only access, CSRF, real no-JavaScript POSTs, dependent-row cleanup and unchanged source records, round/current-turn reset, cancellation and focus return, fragment replacement, known versus ambiguous outcomes, loading exclusion, and both themes.
- Selected-PC dialog coverage in `tests/test_campaign_combat_page.py`,
  `tests/test_combat_dm_controls_browser.py`, `tests/test_static_assets.py`, and
  `tests/test_security_headers.py` checks all four Combat surfaces, scoped initial and replacement
  initialization, native dialog lifecycle and focus, connected-invoker return, fail-safe recovery,
  no-JavaScript detail content, the real item link, legacy-listener isolation, Session regressions,
  access/security/route preservation, and static adopter ownership. Independent verification first
  rejected exact parent `b858b27a6172a40267bb23e6a9b20e1df0dbadb0` only because its maintained
  production-adopter allowlist omitted the new Combat template. Exact repair
  `c0a442a275b8d7513a82f53cef9a8161cb8f67d8` added that allowlist entry and received `ACCEPT`.
  Fresh repaired checks passed the one former failure, four lifecycle static checks, three
  security/route checks, one Combat browser check, four Session browser checks, and all 138 contract
  tests. The rejected parent's broader 148-test Combat run and one adversarial browser check are
  supporting evidence only. Exact integration passed nine canonical focused/browser checks plus the
  same 138 contract tests. The repaired slice was assembled into final Phase 5
  candidate `8766292816f2f91f10085f09f2e372651545eced`; its independent complete
  suite passed 4,649 tests with 25 expected skips and no failures, errors, or
  xfails. That candidate was pushed on `main` and deployed as historical Fly
  release `225`, superseded by Phase 6 release `v229`.

## Current Boundaries

- Source-backed NPC resource support models explicit current/max counters,
  common daily limited-use patterns, and the strict one-use recharge grammar
  described above. The integrated 6B source slice adds manual absolute-value
  recording only. Ambiguous or unsupported recharge prose, at-will lines,
  spell-specific casting rules, shared pools, RNG, roll receipts, group reset,
  automatic reset behavior, and inferred source semantics stay visible as
  read-only source notes or remain unmodeled.
- Combat automation is currently DND-5E-only. Xianxia campaigns keep their character/session surfaces without combat automation.
- Encounter setup currently seeds individual player, Systems, DM Content, or
  custom combatants. Saved preset persistence, manager-only service CRUD,
  source eligibility/versioning, sanitized inspection, and read-only apply
  materialization are modeled, and source-backed preset entries participate in
  manager Source Health. Manager-only preset route/browser presentation is
  available through Encounter Controls. The accepted QOL Preset 3B candidate
  adds explicit reviewed atomic additive application to the tracker through the
  native manager-only browser workflow; replacement apply, an apply API,
  asynchronous apply, and a durable outcome ledger remain outside this boundary.

## Related Backlog

- `.local/roadmaps/combat-backlog.md`
- `.local/roadmaps/xianxia-backlog.md`

## Source Pointers

- `player_wiki/campaign_combat_store.py`
- `player_wiki/campaign_combat_preset_store.py`
- `player_wiki/campaign_combat_preset_service.py`
- `player_wiki/campaign_combat_preset_sources.py`
- `player_wiki/combat_preset_models.py`
- `player_wiki/source_health.py`
- `player_wiki/campaign_combat_service.py`
- `player_wiki/templates/_combat_status_snapshot.html`
- `player_wiki/combat_models.py`
- `player_wiki/combat_presenter.py`
- `player_wiki/combat_routes.py`
- `player_wiki/app.py`
- `player_wiki/live_presenter.py`
- `player_wiki/templates/combat.html`
- `player_wiki/templates/combat_dm.html`
- `player_wiki/templates/_combat_preset_browser.html`
- `player_wiki/templates/_combat_player_workspace_sections.html`
- `player_wiki/templates/_combat_workspace_scripts.html`
- `player_wiki/templates/_destructive_confirmation.html`
- `player_wiki/templates/_combat_dm_controls.html`
- `player_wiki/templates/_combat_dm_selected_authority.html`
- `player_wiki/static/presentation-controller.js`
- `player_wiki/templates/_live_ui_helper.html`
- `player_wiki/static/combat-live.js`
- `scripts/measure_live_latency.py`
