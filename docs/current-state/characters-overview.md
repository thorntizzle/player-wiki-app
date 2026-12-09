# Characters Overview

Last updated: 2026-10-19

## Owns

- Character storage, route lanes, permissions, and shared read/session/combat conventions.
- Committed Character definitions, versioned play state, and derived file mirrors.
- Cross-system behavior that applies to DND-5E, Xianxia, and future campaign systems.

## Current User-Facing Behavior

- The Character roster links to each visible sheet by name and shows its class,
  level, species, and background when available. An empty search offers
  **Clear search** to return to the full visible roster. Eligible managers can
  create characters or open the DND-5E import instructions from the roster.
- Character roster, detail, Portrait and authorized Controls are available through
  Flask and the JSON API. DND-5E supports native creation and import, Advanced
  Editor, Progression Repair, Level Up, Retraining and selected live state edits.
  Xianxia sheets remain readable with their existing access rules while editing,
  creation, deletion, import, and Cultivation are paused.
- An active assigned player can open the exact owned full sheet when the parent
  campaign is player-visible, even if the broad Characters, Session and Combat
  scopes are DM-only. The wider roster and other sheets retain their scope gates.
  Campaign Home, accessible Session Character, and selected-PC Combat expose
  direct full-sheet links where supported. Available DND-5E edits keep their
  authorization and revision checks.
- Controls tells the assigned player that the sheet is assigned to them. DMs
  see the owner status and can ask an app admin to assign or change the player.
  App admins can assign and clear ownership. The clear action explains that a
  player who relies on ownership to open the sheet will lose that access.
  Assignment and deletion details remain manager-facing. Character JSON omits
  manager import/source and other-user metadata for non-managers, while the
  exact owner still receives their sheet and supported edit links.
- Character detail pages default to the normal read shell. Legacy `?mode=session` URLs remain compatibility aliases that render the normal Character page for the requested subpage.
- After an eligible DND-5E vitals save, the read shell can request the
  `quick-v1` fragment at `?page=quick`. The native and prepared readers
  return the same fragment layout for editors and keep full documents for
  ordinary navigation. Prepared responses recheck the actor, source, and
  live state before returning the fragment.
- The character read header is stable above the subpage navigation. Its identity summary can display the portrait image/caption and character identity details, but HP, Temp HP, Hit Dice, System, and resource previews live on their owning sheet sections instead of the header summary.
- Standalone Character navigation identifies the current subpage in direct
  documents and when the browser mounts or restores a section. Shared DND-5E
  ability cards use the ability name as the heading and show a prominent score
  above the modifier, save, and associated skills.
- The Character Controls delete card names the Character and the saved data
  and assignment that deletion removes. The manager types the exact sheet
  identifier to confirm. If the confirmation is refused, the same manager’s
  Controls show the reason and a link to reload at the top of the page.
  Unconfirmed results still go to the roster for inspection.
- Shared spell detail popups show resolved upcasting mechanics (`At Higher Levels`) when present and omit the field when no upcast payload is available.
- Character and Play spell details show the effect directly after the casting
  facts. Preparation status, source, grants, and casting restrictions follow.
  Slot availability appears with each pool's counter or read-only row, and the
  combined summary reports overlapping pools or unresolved totals.
- The preparation worker verifies portrait sources and builds signed portrait
  and spell manager display data in an application context. Standalone
  Character and Play generate portrait, spell search, and form URLs from the
  current request, including its mount path. The sheet's current access check
  determines which controls are editable.
- Normal DND-5E Character read-shell item, prepared-spell, and current-spell detail dialogs use the shared presentation lifecycle for trigger, open, Close/Escape/backdrop dismissal, initial Close focus, and focus return. Character still owns their sheet content and real links, page/mode query and History state, panel cache, draft and submitted values, focus and viewport restoration, access, and scoped initialization after every initial, cached, subpage, or mutation-response panel insertion. Every dialog has a unique resolved heading label, and the legacy Character dialog hooks remain available to existing selectors.
- If the shared controller or its `init` function is absent, Character leaves enhancement trigger templates inert without creating ancestor gates or setting an unavailable state; native spell disclosures and item noscript content remain visible, `spell-modal-js` is not activated, and real reference links and direct subpage navigation remain available. When `init` is present, Character clones triggers into hidden ancestor gates until scoped initialization enables every trigger. A present `init` that returns without enabling them or throws leaves those gates hidden, marks the scope unavailable, keeps the native fallback visible, and does not activate `spell-modal-js`; later Character initialization continues. This Slice 5.6a adoption did not extend to Session Character or Combat dialog surfaces.
- DND-5E Session Character item and spell detail dialogs adopt the same shared lifecycle. Session retains content, real links and native fallbacks, scoped initialization after initial, lazy, or mutation-response fragment insertion, query and History state, draft, focus, viewport, mounted Session, polling, and access behavior. Dialogs retain unique resolved labels. Absent shared initialization leaves inert templates without gates or unavailable state; a present no-op or throwing initializer leaves gates hidden and the scope unavailable while preserving fallbacks and later Session initialization. Success exposes every trigger atomically and idempotently. Combat dialogs were adopted separately in the later Phase 5 Combat slice.
- If Back or Forward reaches a temporarily unavailable standalone Character
  pane, the current pane and draft stay visible under their own URL. The
  browser returns to the mounted History entry when it can identify that
  entry, allowing another Back or Forward attempt. The sheet's section
  links also remain available for retry.
- Character Notes uses the shared revision-checked note mutation for both saving and confirmed note deletion; editable users can clear their character note while read-only users cannot see the delete action.
- The Character note field in Play and on the full DND-5E sheet describes the audience based on the campaign's effective Character visibility.
- After an ordinary stale note save, Play and the full DND-5E sheet show the
  latest saved note beside the draft. Save reviewed note checks the latest
  displayed revision before writing.
- Full-sheet Quick Reference places vitals ahead of the projection notices.
  Editable Character forms in the full sheet and Play explain autosave and show
  the result beside the edited control. A confirmed save can still be waiting
  for the sheet to refresh. Rests retain their explicit review and submit step.
- Full-sheet and Play warnings name the saved values needing review and identify
  affected edits. Saved values and diagnostic details are available in a
  disclosure, with a source-review link for authorized managers.
- DND resource cards on the shared CharacterPane use the existing revision-checked resource mutation, retain autosubmit on blur, and expose a compact per-card `Save` action wherever the current-value field is editable.
- After a coin-only edit, the ordinary Quick sheet can reuse its signed display
  with the live revision and supported vitals. Reuse requires matching Character
  source and history and proof that the remaining state is unchanged. Inventory
  reads the new balance through its own current-data path.
- Inventory and Equipment item presentation on Character, Session Character, and Combat selected-PC surfaces uses compact up-to-three-column grids where space allows, stepping down to two columns on tablet/narrow layouts and one column on mobile while preserving item detail dialogs, quantity fields, equipment state toggles, and autosave behavior.
- DND rest confirmations and native saves use the same automatic recovery
  evaluation. Preview changes and repair notices come from the decisions that
  restore eligible tracked resources, item uses, spell slots, and Long Rest
  Hit Dice or preserve their unqualified observations. Play and standalone
  Character show automatic recovery separately from editable final HP and
  Hit Dice. Those fields start from the modeled state, and saving checks
  the revision that the player or manager reviewed.
  A confirmed Play rest reads the saved sheet immediately. The Overview
  return can use the current signed projection and live state when the saved
  rest leaves its baseline valid. If that projection needs a rebuild, the
  ordinary read still shows the committed result.
  Character and Play Character preserve the selected rest in the confirmation URL.
  Returning to a confirmation through browser history reads a fresh preview. An
  ordinary Character pane does not restore a confirmation, and a pending
  confirmation cannot adopt a newer sheet revision.
- Native Flask create and level-up live previews preserve field focus and viewport position while async preview fragments refresh. Normal Character Systems item lookup keeps the current result list visible while a fresh search is in flight.
- During play, the Character link opens `/play?view=character`. Play owns
  the full Character view and its optional fragment. The old
  `/session/character` GET/HEAD URL redirects there and the Session shell
  links to Play.
- Play Combat uses a compact board with extra DM controls. Full sheets open
  in Play Character, and DM NPC statblocks open in the separate NPC view.
  Standalone Combat detail and DM status consumers still use the shared
  Character presentation and state-edit contracts where applicable.
- With no sheet open, Play Character lists the manager's available sheets by
  name at the top of the pane. The chooser can mount within the current Play
  document. The selected sheet has a name-only switcher for managers and
  players with multiple available sheets. Managers can open **Compare
  characters** for the full roster previews when needed.
- A normal Character read constructs only the managers and catalogs required by
  the selected section. One request-level campaign-page scan is reused by the
  selected presentation and any required manager instead of repeating the scan
  per component.
- Play Character keeps that work system-specific. DND-5E builds the scoped
  item/spell catalogs and sheet managers required by its selected section;
  Xianxia full-document and fragment reads do not construct the DND item
  catalog or DND equipment-state manager.
- Read-time mechanics normalization is revision-aware and single-flight for an
  identical cold key. Cached definitions are returned as detached values, and
  each request merges its own mutable state. Repeated Systems entry rendering
  and optional-feature lookup work is request-local, revision-aware where the
  rendered entry requires it, detached from mutable cache containers, and
  cleared by the owning Systems mutation paths.
- Shared committed page proofs reuse bounded pure projection construction,
  while each use still proves current source and projection rows. Pure HTML
  sanitation can reuse exact text under the same policy across HTTP requests.
  In the isolated prepared-read prototype, each normal native compilation also
  explicitly enables that bounded pure-string cache through its closing source
  checks, then restores its prior enablement on every exit. It retains the
  existing 8,192-entry / 16 MiB / 128 * 1024 characters per-value limits and
  complete current
  sanitizer-policy key. Preparation keeps fresh row interpretation, source and
  live-state checks; no Cleaner, mutable model, character value or authority is
  reused. Other nonrequest operations keep their ordinary uncached behavior.
  Ordinary character reads
  also avoid filesystem mirror diagnostics; the diagnostic consumer observes
  those mirrors on demand. The Flask character roster is an identity directory:
  name, class/level, species, background, search and sheet links. It retains the
  existing committed record/pair, portrait, state, journal, visibility and access
  checks, but does not build current mechanics, HP/Hit Dice/resource previews or
  full rule/repair warnings. Those are qualified when the character is opened;
  deliberately deferred mechanics does not produce an authority-unavailable
  warning on the directory. Initial full record acquisition remains in use.
- Activated DND assignment GETs construct authority and their complete detached
  display inside one owned source-read phase. The explicit Play Character
  comparison retains the full mechanics projection, including all item,
  recipe and attack warnings. Each card remains scoped to its exact saved
  character and is exposed only after the fresh post-snapshot guard succeeds.
  The identity directories do not enter those mechanical card phases.
  Ordinary source conflicts retain historical fallback; connection cleanup
  failures propagate. Existing write authority, ambient transactions and
  nonrequest callers retain their original paths.
- Native feature lookup in an open source phase can detach only its exact
  class/source bucket while retaining the full producer, source readset,
  caller validation and fresh guard. Native foundations own catalogs detached
  on input in every branch. Reusable prepared foundations keep independent
  consumer copies; the private create-and-consume-once path transfers its
  locally owned catalogs without a second copy. Exact-ref phase page reads
  detach only their indexed row, retaining campaign checks, projection proof
  and the complete fresh guard. No catalog index aliases or positive authority
  are shared.
- Within one actual source-phase reconstruction-basis invocation, repeated
  proficiency targets can reuse their private category-owner content. Every
  target keeps its selection and digest; unphased providers retain per-target
  production. Source-state and entry-override point reads detach only their
  selected records, with full producers/readsets and fresh guards retained.
  Missing records, explicit disabled overrides and all enabled checks remain
  distinct; no authority or historical-witness result is cached across calls.
- Native confirmed requalification verification performs canonical generation
  production at each original consumer boundary. Raw-byte equality does not skip
  model conversion or canonicalization. Every witness still checks its actor,
  revision, raw digest, ownership and unique generation; historical validation
  and the closing source/history guard remain.
  Phase dictionary lookups thaw the complete map before selecting, preserving
  constructor effects and errors for unselected records. The existing outer
  selected-result cache slot, complete producers/readsets and detached public
  results remain in use. Page mapping still reads the captured config revision
  as a scalar. Unsupported providers retain ordinary behavior.
- Normal Character Inventory and Spellcasting search initialization is owned by
  the idempotent read-shell initializer for both initial and mounted panels.
  Initial documents do not attach a second inline set of search handlers.
- Ordinary owned assignment/Features authority calculations can compile a small
  staged set of current reconstruction inputs within that single invocation:
  optional weapon labels/basis, the validated instrument basis, and the original
  Constitution input basis used by HP. HP still checks its classes, features,
  recipe, current Constitution and maximum. Complete ordered historical evidence,
  authority identities, warnings and fresh closing proofs remain in use. Language
  basis calls remain separate; language-outcome frames retain the legacy HP tail.
  Custom providers, unsupported representations, reserved/nonread callers and
  prospective checkpoints retain the original path. Nothing is persisted or
  reused across phases, requests or actors; entered drift refuses without replay.
- Activated native DND Features GET/HEAD reads give the shell and selected
  Features producers separate guarded source phases. Each retains its own
  derivation recipe and exact shell-then-section page-body inputs; only its
  detached result leaves the phase after the fresh guard. Other sections,
  noneligible reads and writes retain their existing paths. Activated shell
  projection caching remains disabled.
- Stock Character documents, the roster, and ordinary Play Character GET/HEAD
  requests use the current campaign page and settings proof for access and
  navigation. Character sheets still resolve the selected campaign's Wiki
  links. The roster and loading cover only need page metadata. The loading
  cover can reuse the same campaign within the request after checking that its
  committed inputs still match. Character source phases retain their own
  ownership and closing freshness checks.
- Stock native DND-5E Spellcasting reads use one owned Character source phase
  for the shell, selected section, and spell manager. Each retains its own
  presentation recipe. They share current spell and class-owner qualification
  only for matching inputs, and the closing guard checks the saved Character,
  campaign pages, and Systems observations before the response leaves.
  Catalogs that require provisioning use the ordinary read.
- Ordinary Session Character Equipment and Inventory GET/HEAD reads can derive
  the shell and section counts from one native counts projection under the same
  exact stock recipe, actor and source-phase guards. The counts projection
  supplies the shell fields as well as navigation counts; selected Inventory
  and native roster producers remain separate. Fresh source checks and detached
  results are retained. Management, rest-confirmation, draft, custom and ambient
  paths retain the original fallback. Request diagnostics distinguish Equipment
  and Inventory combined-branch admission; neither flag claims delivery or speed.
- Character roster API search checks the admitted name, class label, species
  and background before loading matching Character records and building their
  detailed cards. Assigned-only viewers search their assigned identities.
  Stock DND-5E roster cards keep their verified HP, Hit Dice, resource previews,
  warnings, and authority identity. The worker can prepare those exact API
  values in a roster source phase. Reads with missing or out-of-date values use
  the live numeric projection. Names, ordering, portrait links and access
  remain request-time decisions.
- Prepared Character sheets keep their signed mechanics when a different
  Character changes the directory. Play uses current committed identities
  while its prepared directory refreshes. The selected Character's records
  and the applicable campaign, page, and Systems inputs still govern freshness.
- Character source-authority lookups can index exact immutable row tuples for
  the current HTTP request. An individual prepared Character compilation
  indexes its numeric field and resource rows inside the owned source snapshot.
  The original tuples still supply all proof and serialization inputs. Lookup
  precedence and fresh grant payloads retain their existing behavior.
- Ordinary Session Character absolute Inventory quantity saves can share private
  detached source-qualification facts within their owned writer reservation under
  exact stock quantity method, provider, store, actor, target, form and
  current-revision guards. Both
  complete numeric authority producers, state validators, fresh closing proofs,
  revision CAS and structural prepared-baseline invalidation remain. Quantity
  recipes are checked again before commit; no final numeric result or proposed
  state is shared. Under the same exact native invocation proof, a positive
  mismatched revision with an integer-coercible nonnegative absolute quantity
  is refused after the current Character source/state reload and actor/target
  checks, before positive numeric reconstruction. This negative decision grants
  no authority and retains ordinary conflict feedback and its fresh response
  reads. Stale malformed/negative quantities, delta, custom, ambient, API, full
  Character and other item actions retain their original paths. This does not
  add a prepared quantity writer, change save feedback or promise a latency
  improvement.
- Ordinary committed page-list batches establish activation once inside their
  exact snapshot while preserving every canonical per-row proof and current
  page/config revision read. They still allocate fresh Page objects through
  the same constructor; other mapping and custom-store paths retain their
  existing checks. No access or source-admission result is cached per request.
- Canonical page proofs can privately project validated config system identity
  without copying unused settings. Every row still freshly proves config
  admission/digest and runs the complete schema validator. Public config reads
  retain detached mutable mappings; deep, unsupported, large and non-request
  inputs retain the original decoder/copy fallback. No validation result or
  private mapping escapes into a shared authority cache.
- One numeric-status pass can reuse its private native plain-data inputs for
  owner hashes; every target decision and witness check still runs. Historical
  requalification replay reconstructs only its privately owned expected source
  once per batch, preserving marker order and public defensive-copy behavior.
  Custom, cyclic, deep or oversized inputs retain the original paths. No
  authority result, witness success or mutable input frame crosses a pass.
- Repeated committed Character YAML parsing can reuse exact-byte plain
  mappings within a bounded HTTP request cache. Cached returns are deeply
  detached; unsupported/deep/oversized/nonfinite values and parse failures
  retain original behavior. All current-row, digest, actor, revision, history,
  ownership, source, fresh-guard and transaction/CAS checks still run; no
  positive authority or verified history is cached. Character pair, portrait
  and record-load readers retain their original failure semantics.
- Campaign access checks requiring existence or system avoid alias/backlink
  graph construction while freshly proving target configuration and page
  projections, including duplicate-route and visible-redirect refusals.
  Actual user, membership, role, visibility and own-character checks remain
  unchanged. Captured phase policy normalization is reusable only within its
  open phase; dynamic subset identities and fresh finish guards remain.
- Standalone Character and Play Character share the process-local limit of
  two concurrent Character renders. Campaign access and any required Player
  assignment checks precede admission. Play uses the same permit for ordinary,
  prepared, and Combat-linked reads, including chooser and document requests.
  Play checks ordinary Character source availability during the admitted read,
  so a saturated request can receive the generic busy response before it
  discovers a missing sheet.
  Saturation returns a generic private `503` with `Cache-Control: no-store`
  and `Retry-After: 2`, without exposing campaign or character identity.
  During in-sheet section navigation, the browser retains the mounted
  section and prompts the user to wait and choose the section again.
  After a save redirects into a busy read, the standalone Character shell
  preserves the mounted panel and makes up to four delayed GET-only refresh
  attempts using the server's `Retry-After` guidance. Play keeps the draft,
  pauses queued saves, and asks the user to refresh and inspect the sheet
  before repeating the action.
- These character-load protections remain unchanged by the earlier
  Flask-rewrite Phase 6 closeout: selected-section construction still builds
  only the required manager matrix and reuses one request-level campaign-page
  scan; bounded admission is still capped at two expensive renders; access
  still precedes admission; saturation remains a generic private no-store
  `503` with `Retry-After: 2`; and the browser still retains the mounted
  section without retrying it. Session DM passive-score projection remains
  limited to the Tools workflow.

## Current Data Contract

- The manager Character Update reconstruction mode establishes an existing supported single-class DND-5E foundation only after committed-source readiness. Assigned-player edit access does not grant this manager action; View As remains read-only. Explicit original/confirmed/reconstructed inputs, exact source owners and accepted HP contributions are distinct from current play observations. The [DND foundation contract](characters-dnd5e.md#existing-character-native-foundation-contract) owns its bounded choices, preservation, qualification and continuation behavior.
- Reconstruction and its exact-preserving renewal retain the entire raw SQLite state tuple and definition-owned current selections, including absent/null/opaque values, rather than initializing older state. Stable identity, original import/history evidence, personal content and portrait data remain retained. Unknown or incompatible owners/maxima require an honest unresolved/separate disposition; saved totals or copied origin/authorization metadata supply no authority.
- A missing legacy equipment-activation marker can remain absent only through the proof-bound reconstruction compatibility contract. The same prerequisite is checked during Review and publication; ordinary writes, malformed markers and ambiguous physical owners keep their existing repair requirements. Reconstruction does not insert activation defaults or change current equipment selections.
- Already-valid activation marker ordering remains unchanged. Authenticated source metadata for the same physical item does not retire its retained spell ownership; both spell-retirement and aggregate-transition checks require the same current proof, including the publication reservation. Ordinary item removal or unproved relinking keeps its existing safeguards.
- Reconstruction entry loading also refuses unsupported/mismatched systems without initializing missing state. Its typed historical evidence remains distinct from current source qualification. Exact same-origin item-mapping history survives removal and unrelated advancement by stable ID and complete-entry comparison; its page references supply no mechanics and cannot restore a removed physical owner. New choices and extant equipment still require their current sources and ordinary publication proof. Reconstructed advancement preview and strict construction share physical HP/Constitution/effect inputs; ambiguous retained whole gains combined with continuing effects refuse until reliable included-effect evidence has a separately supported representation.
- A necessary physical item mapping is an explicit same-owner source-authentication choice, requiring a unique current approved published-page relation. It adds only source metadata under independent reconstruction proof; existing page content, IDs and complete inventory state remain exact. Source identity and support for individual clauses are separate. Inert selected-subclass containers, actual attained domain/preparation rules and distinct bonus-cantrip owners use the bounded [DND foundation contract](characters-dnd5e.md#existing-character-native-foundation-contract). Requalification still has a managed-resource boundary; unsupported retained templates can block renewal without being removed or initialized.
- Activated reconstruction reuses the reserved committed update, immutable generation, matching audit and existing mirror/outbox recovery. Prospective proof is internal to the transaction; a half-published origin is not effective authority. Confirmation requires actual definition/state/generation/audit and mirror/portrait readback. An uncertain result may have committed and requires supported inspection/recovery before deciding another action, without automatic Apply resubmission. Source support and local diagnostics do not authorize deployment, database preparation or live writes.
- DND aggregate formulas qualify their own dependencies before arithmetic, preserving independent outputs when Constitution or another required input is unavailable. Qualified spell rows supply a unique single-class summary; feature/item reminders and item-action DC labels consume qualified numbers. Trusted pending reconstruction refresh precedes ordinary candidate projection while retaining currentness checks. Anticipated numeric failures known before reservation report a failed update; possible-publication/readback failures remain uncertain, without claiming a phase that was not established. These source behaviors do not establish a completed runtime reconstruction.
- On a prepared installation, the current SQLite generation owns the Character
  definition and import metadata. The versioned Character state row owns mutable
  play state. The derived `definition.yaml` and `import.yaml` mirrors default to
  `campaigns/<campaign-slug>/characters/<character-slug>/`. Unprepared
  legacy sources use that YAML pair for offline admission and recovery.
- For a retained mirror record with a different saved system from its campaign,
  the Character and Play views use a browser projection of the saved record.
  The selected Combat Character workspace and Combat API each use their own
  display projection. Committed-source admission still requires the campaign's
  ruleset, and normal app startup still requires runtime preparation.
- Character slugs are exact, cross-platform-safe directory names; Character reads, creation/import,
  and deletion reject path-like or escaping identities before state or filesystem effects.
- `definition.yaml` carries a normalized top-level `system` discriminator.
- Strict committed-source admission, snapshot coherence, exact read and load-for-write interpret a legacy character with both `system` and `system_code` absent using the existing DND-5E model default while preserving its stored bytes. Explicit null, invalid/code-only aliases and other systems retain their existing treatment. This compatibility does not admit or activate a target by itself.
- Committed roster, readiness and Source Health reads share that same system interpretation. Source Health receives the effective system already checked against campaign settings; raw definitions remain unchanged for exact snapshot comparison.
- The versioned play-state row owns current pools and equipment activation.
  The guarded spell-management path saves prepared marks on the committed
  definition's spell rows. Moving those marks to the separate mutable-state
  row requires an explicit compatible migration.
- DND equipment equip, attune, and wield choices use versioned SQLite inventory state joined to definition rows by one exact stable item ID. Activation fields retained in the definition are historical evidence in the prepared runtime. A temporary state overlay supplies read-time mechanics. This is a DND-only storage rule, and Xianxia inventory dispatch stays separate. Existing equipment browser/API/Combat actions retain their access and route contracts while serializing a state-only revision against current definition identity and publication/deletion journals.
- Structural Character publication commits the definition, import metadata, and
  mutable state together in SQLite. The committed mirror queue handles campaign
  files. Publication refuses ambiguous activation joins. A manager-only repair
  choice can preserve an exact state row, remap a selected row to a unique
  definition ID, or discard stale activation while retaining inventory evidence.
  See [DND character equipment](characters-dnd5e.md#current-equipment-ac-and-attack-contract).
- DND-5E stores versioned authoritative ability inputs in
  `stats.ability_inputs` separately from effective `stats.ability_scores`.
  Explicit zero, capped bonuses/minima, and recoverable penalties normalize
  from inputs without compounding output on repeated saves. Unambiguous legacy
  inputs can be recovered; lossy inputs remain unresolved and retain effective
  read values until an authorized Advanced Edit submission confirms the
  requested base/pre-penalty scores. Dependent recalculation refuses before
  persistence when confirmation is missing or invalid. Independent reads,
  SQLite-only state actions, and portrait/profile-only preparation preserve
  compatibility under existing permissions, revision and journal protection.
  This DND-5E contract does not impose ability recovery on Xianxia. The
  [owning ability-input contract](characters-dnd5e.md#authoritative-ability-inputs-and-conditional-recovery)
  defines the conditional fields, stages, and raw-content update boundary.
- Browser native creation, Character publication and deletion use the
  committed Character coordinator. Markdown and PDF CLI imports use that same
  coordinator on a prepared installation, including the reimport lane for
  existing Characters. Structural saves pair the stable definition and import
  metadata with the versioned state change. SQLite-only edits retain their
  state-service path.
- Raw Character content PUT uses the committed creation lane for a new key and
  the revisioned update lane for an existing key. A reimport or raw update
  that preserves mutable state keeps its exact serialized value, revision,
  timestamp, and updating actor. Conflicts require manager review.
- The committed publisher handles portrait set, replacement, and removal
  through the existing revisioned browser and API routes. Portrait byte
  custody and mirrors follow their committed generation.
- Hard delete uses the existing browser Controls POST, Controls API DELETE,
  and raw content API DELETE. Committed deletion records a tombstone, removes
  the matching state and assignment, and queues mirror convergence. Controls
  deletion writes its audit. The Controls API requires the definition and
  state revisions the manager reviewed, as the browser form does. API clients
  can read both in the same manager content Character response. Raw content
  deletion preserves its established
  no-audit behavior. Unrelated files and historical Combat references remain
  intact.
- Controls deletion opens the Character roster with a named receipt for the
  authorized manager after a confirmed delete. A stale confirmation refreshes Controls for review. If the
  result cannot be confirmed, the browser opens the roster with guidance to
  inspect it before trying again.
- Older interrupted publication and deletion records remain private archived
  evidence. Their Character operation holds protect the affected keys from
  ordinary reads and writes, keep unrelated Characters available, and appear
  in manager repair diagnostics. Setup and restore preserve the retained
  evidence. See [Flask Architecture](flask-architecture.md) for the historical
  recovery contract and [Ops And Fly Deployment](ops-deploy.md) for migration
  and backup behavior.
- Reimports may refresh stable sheet structure, but must preserve live mutable state and safe native-managed overlays.
- Combat JSON reads expose `selected_player_combat_sections` for the selected tracked PC. Those sections are read-only projections of presented character data; durable combat edits still use the normal combat or character-state mutation lanes.

Activated DND Quick, Inventory, Notes, Equipment and Features GET/HEAD reads
and selected Session Character GET/HEAD reads can use a selected-character
source phase after the existing access checks. Native Features can read the
sheet shell and feature body in that same phase. Explicit Session comparison
cards keep their independent phases. A comparison card that needs a native
read can use the qualified roster calculation for HP and resource values.
Common source qualification may be
reused only for complete matching request/actor/provider, definition, state and
normalized page inputs inside that phase; each display recipe still derives
its own catalogs, transient effects and final numbers. The closing guard also
compares every value in the selected Character's committed generation history
in revision order. Stock SQLite rows share one set of column names for the
whole history. Equivalent mapping rows compare the same way, using their
original keys and values. Detached display values leave after the guard succeeds. Rest previews,
custom providers, ambient transactions and error responses retain their existing
behavior. Ordinary HP, notes and currency saves can share equivalent original-
record qualification after their own writer reservation and durable capture.
For stock Notes and eligible absolute Vitals saves, the numeric producer
materializes only the campaign page sections it consumes. The writer can
recheck its exact first authority result against the complete captured source
basis after validating the proposed state. Fresh source, history, Systems,
actor and provider checks still close the observation before the first
state-store write. Custom providers, zero-HP transitions and borrowed
publication reservations retain their original write paths. Native Notes and
Vitals forms can also reuse their request's campaign facts and graph after a
current config and page proof. Batching runs inside the owned read snapshot,
and writes still acquire their own reservation and current Character state.

Eligible browser panes always prefer verified prepared data. Read availability
depends on the Character's current sources and preparation, independent of
operator write enrollment or the worker's scheduling settings.
When a browser pane lacks a current prepared campaign summary,
Character head, or section, the sheet and Play use their current scoped reads.
This includes newly created Characters before the worker publishes. The route
still applies ordinary sheet access and current source checks. Prepared facts
already used by access checks remain subject to closing freshness validation.
Every Character presentation declares its output fields. Character, linked
Combat, versioned detail, archived Xianxia and operator exports each use the
scope their response needs. Preparation and current reads share the Character
mechanics calculation.

Stock Notes reads and saves can reuse detached decoding of identical history
bytes and the frozen page index from their respective source phases. A Notes
save can also reuse interpreted catalog facts from matching current rows during
that request. A stock history check can reuse a reconstructed origin for its
retained fields while the same SQLite transaction is protected. Each field
still verifies its own marker and saved input. Configured providers run the
ordinary checks. The save computes current numeric authority and validates the
proposed state inside its writer reservation.
Full-sheet Notes stays editable when the campaign Session is closed.
Session-origin edits retain the active-Session gate.

The standalone Notes `mode=session` compatibility link can use the prepared
read shell for ordinary GET and HEAD requests. It preserves the existing
editor, revision, saved note, reference links and compatibility navigation.
Rest confirmations, queued feedback and mutation recovery use their ordinary
paths. If the prepared display cannot be verified, the ordinary Notes reader
remains available.

Standalone Personal and Portrait can use the current signed Character display
and header actions. Personal renders the saved description and background
against the verified visible wiki link index. Portrait uses the verified image
reference and text, and the image route checks access to the current file.
The page checks current visibility and edit access on every read. Portrait
forms carry the current Character revision. Older artifacts without the
prepared header actions and unavailable or unsupported projections retain
the ordinary display path.

Standalone D&D 5E Controls can reuse that prepared shell. The reader gets
ownership, account choices and permissions from the ordinary Controls
builder inside the current read snapshot. It pins delete review to both the
current committed definition and play-state revisions. Before responding, it
checks that the source, revisions, access and visible Controls facts still
match. Reloads carrying mutation feedback use the ordinary Controls reader.

Stock Notes reads can retain their verified shell and static display values
across a note-only save. The cache binds the reader, source inputs and every
other state value. The view renders the current note and reference links again
and checks the exact live revision and source basis before returning.

The versioned Character detail and eligible selected-PC Combat reads can use
the selected-character read phase. Matching Combat receipts continue
to skip rebuilding the workspace. Versioned roster cards retain HP, Hit Dice,
resource previews and warnings, with an independent proof for each Character.
Stock readers can reuse a detached copy of the campaign link graph within the
same verified phase. The phase closes before its result is returned.

With preparation enabled for the Character, the worker can also publish exact
versioned card values. Each card matches the committed record and live state
revision, including its roster-specific authority identity. During a rebuild,
the compiler and the separate roster phase can reuse detached decoding of the
same committed historical bytes. Each phase checks its current rows and verifies
its history and authority independently. The worker refreshes those optional
values after a live-only edit without rebuilding the sheet. The API uses the
current roster calculation while the optional values are unavailable.

Numeric roster cards can also reuse detached campaign projections within one
request when their independently checked config and page inputs match. On the
versioned roster, each Systems catalog observation reads the current selected
rows. Identical stock inputs can reuse their interpreted entries. Character
state, recorded authority and the closing checks remain specific to each card.

Stock Play comparison builds each card's page index from the verified facts
already frozen within that card's source phase. Current page proofs, Character
mechanics, catalog resolution and the closing checks still run for each card.

Browser Create and Level Up can reuse detached campaign and visible-page
projections after checking the current committed inputs. The stock Level Up
review uses the same checked Character source phase as incremental previews.
Custom full-review readers use the ordinary service. Eligible stock
preparation on save can share a read-only view of campaign settings and Systems
inputs. The existing publication reservations and post-save confirmation read
their own current authority and saved revisions.

Browser and JSON Currency writes share one intent. A submission sets absolute
amounts or applies one nonzero relative adjustment to the reviewed revision.
Only the selected denomination receives the delta, and subtraction stops at
zero. Empty or ambiguous submissions leave the saved state and revision
intact. The absolute sheet-edit batch uses its existing contract.

Shared Character state API writes expose the saved revision from the
writer. Clients can request a compact receipt with
`X-Character-Save-Ack: state-v1`. A full sheet refresh is a separate
observation. If it fails, the API returns the successful save receipt and
marks the refresh unavailable. Clients can GET current sheet data separately.
The ordinary successful full response keeps its existing Character payload.

Character Vitals writes require a supplied value supported by the Character's
ruleset or an explicit clear of temporary HP. Empty requests leave the saved
sheet and live revisions intact. Explicit values, including zero and a
zero-count Hit Dice pool, follow the existing validation and write path.

An owned native absolute Resource edit can use the same lazy observation only
after its stock service, route, actor and finite resource-row checks succeed.
All three native numeric projections, resource authority and range validation,
and fresh source guards still run. Ready prepared writes remain lazy; custom,
ambient, delta and unsupported Resource paths retain their existing fallback.

## Route And Component Ownership

- System capability and route-lane dispatch belongs in `player_wiki/system_policy.py`.
- DND-5E native create/edit/level-up/repair/retraining behavior belongs in the DND character helpers and shared derivation path.
- Xianxia create/import/model/cultivation behavior belongs in the Xianxia-specific helpers.
- `player_wiki/character_reconciliation.py` owns durable absent-target,
  interactive existing-character, existing-target Markdown/PDF reimport, and
  existing-target raw content API PUT and portrait definition/import/state
  publication through `CharacterPublicationCoordinator`, plus character hard
  deletion and forward recovery through `CharacterDeletionCoordinator`;
  `CharacterRepository` and `CharacterStateStore` enforce the active-operation
  read and state boundaries.
- `player_wiki/campaign_content_service.py` owns raw character content
  validation and selection of the absent-create or complete-existing update
  lane.
- Flask route handlers and templates own browser presentation; shared JSON helpers own API/client contracts.
- Portrait upload/remove uses the existing portrait mutation contract and is mounted on the dedicated `Portrait` subpage. PNG/JPG portrait uploads are converted to WebP with the same image-publishing helper used by article images, while GIF/WebP uploads pass through validation. The dedicated Portrait subpage renders the current portrait as a large unframed image rather than a thumbnail card, and upload/remove redirects return to `page=portrait`.

## Permissions

- Editable character-session state users: app admin, campaign DM, assigned player.
- Read-only users: campaign observer and unassigned player.
- Assigned players can list/read their assigned character through live/session/combat JSON lanes even when full Characters navigation is DM-only.
- Assigned DND-5E owners can use ready one-level Level Up for their own sheet; progression repair remains manager-only.
- Controls owner assignment and clear are app-admin-only. They reserve one
  SQLite writer, check current administrator authority and a visible Character,
  and commit the owner change and its audit together. Set requires an active
  campaign player. Clear removes and audits the owner at the time of the
  reserved write. Character deletion is DM/admin-only.

## Save And Revision Rules

The Foundation Slice A ownership and rest/item reuse below are integrated into
`main`. This slice has not been deployed;
the historical release evidence elsewhere in this document remains separate.

For DND-5E after equipment activation cutover, ordinary Character loads do not
initialize a missing SQLite state row from historical YAML. A source-only pair
is withheld for separate operator reconciliation. The older initialization
notes below continue to describe Xianxia and the pre-cutover Foundation slice.

- Writes are server-validated and revision-checked.
- In the isolated prepared-read prototype, the normal read-mode Notes shell
  negotiates a direct committed-save acknowledgement from the stock Notes
  writer after its owned source transaction commits. Other callers retain the
  existing redirect and validation/conflict behavior. The acknowledgement is a
  historical save result, not current read, source or access authority.
  The shell refreshes with a separate GET. If that read is pending or interrupted,
  it says the note was saved, offers `Refresh sheet`, and never offers to repeat
  the acknowledged write. Newer drafts and distinct queued changes remain intact;
  the queue waits for an admitted fresh sheet at or beyond the committed revision.
  When that read includes a later update, already queued revision-bearing changes
  retain the browser's own committed revision as their expected revision, including
  on retries. The ordinary server conflict then preserves the newer saved state
  and offers local drafts for copying before a fresh reload and review. A newer
  read does not silently authorize overwriting another update. An exact own-revision
  read still permits normal queued continuation.
  Common header revision metadata permits that check on read-only panes too;
  it must agree with any revision-bearing forms in the same response.
  The standalone shell reuses cached panes at the same revision. On a newer
  admitted revision it evicts older server markup and preserves local drafts
  separately. Fresh edits use the revision from their form. A restored draft
  keeps its original revision and shows a notice if its form is newer. A
  validated save receipt can advance a draft or queued write across the exact
  next revision from the same starting revision. Legacy HTML and later reads
  cannot advance a queued write.
  Navigation keeps ownership of its chosen pane. A stale revision or an unknown
  POST outcome still uses the existing conflict or unconfirmed-result safeguards.
- The prototype also negotiates a distinct committed Vitals receipt for an ordinary
  absolute HP or Temp HP edit on the read-mode Quick page, with positive HP before
  and after. It requires the actual typed action result and a proved native
  commit. The Character, Session refresh, and Combat refresh for an existing
  tracker commit together. A failed write rolls back the transaction and issues
  no receipt. The shell says `Vitals saved` while a separate refresh is
  pending and retains the same read floor and queued revision pins as Notes.
  Hit Dice, delta/clear actions, zero-HP transitions, other modes/pages/actions and
  custom or ambient unproved callers keep their existing response behavior.
- An ordinary absolute resource-current edit on read-mode Quick can negotiate
  its own committed receipt. It requires the native resource policies before
  and after the owned commit, the actual typed action result, and a unique
  canonical resource ID with a finite positive capacity and an integer current
  within range. These shape checks only narrow acknowledgement; current native
  authority and validation still decide whether the write is allowed. The
  seven-field resource receipt binds that target ID to the captured form row
  and exact action path; Notes and Vitals retain their six-field protocols.
  The shell says `Resource saved` while a GET-only refresh is pending and uses
  the existing read floor and queued revision pins. Resource saves add no
  Vitals notifications. Delta, unbounded/zero-capacity, unsupported, custom or
  ambient unproved cases keep legacy responses, including ordinary CAS
  redirect-and-error feedback rather than a new HTTP status contract.
- The spell-slot form POST reuses one noninitializing Character admission through
  mutation and return construction. Its trusted context is bound to the request,
  actor and target; a missing state row returns 404 without creating state.
  Historical Slice A left ordinary runner return-context reloads in place;
  the integrated return reuse described below changes only those returns.
- Rest and item-action form POSTs reuse one loaded Character context through
  their prechecks, mutation and redirect construction. Loading still initializes
  missing state at its existing early point, including before some later
  visibility, support, edit-permission, confirmation or inactive-Session refusals.
  It invokes that initializer at most once per request. Global View As/CSRF
  and Characters-scope checks still precede loading; spell-slot missing-state
  refusal remains noninitializing.
- `character_session_admission.py` distinguishes a loaded target context from
  trusted mutation admission. Early redirects do not gain Controls or mutation
  authority from context reuse. Trusted execution remains bound to the concrete
  request, current actor, target and exact app issuance, and may be consumed
  only once. `character_session_mutations.py` owns the independently invocable
  sequence of admission, active-Session policy, submitted revision validation,
  action dispatch and expected outcome classification. Flask authorization,
  flashes, private conflict responses and redirects remain app-owned.
- The existing missing-row SELECT/INSERT race, separately committed initial
  state, and Session-close race are not changed by context reuse. Revision CAS
  and protected-state guards still decide writes. No automatic mutation retry
  or inferred rollback/success is introduced.
- The integrated return reuse uses the first full Character load for URL
  construction in exactly nine ordinary runner entries: vitals, resource,
  inventory quantity, currency, Xianxia active state, and Xianxia inventory
  add/update/remove/equipped. This return reuse is integrated into `main` and
  has not been deployed. The first initializing load, access checks and one issued/consumed
  mutation attempt stay at their existing points; rest/item loaded-context and
  spell-slot admission paths retain their established behavior.
- Ordinary return reuse uses a separate response-only admission channel. Each
  normal or Session URL consumer validates exact issuance, concrete request,
  current effective actor and all target identities without consuming again.
  Competing response and established context channels refuse with 403. Normal
  Controls still evaluates its late permission check. Inactive Session returns
  keep eligibility and active-session checks before ended feedback and URL
  validation; protected/unavailable private 409 remains before new response
  validation. Outcome feedback and unexpected errors retain their established
  ordering without an automatic retry. Vitals refresh revisions now commit with
  the Character save.
- The reused campaign and definition are navigation facts only, never a rendered
  sheet or updated-state snapshot. Source, visibility, protection, campaign,
  system, spellcasting and missing-state changes previously observed by the
  second full load now belong to the destination GET's existing read/access and
  normalization boundary. A POST may redirect where its former return load
  failed, or choose an earlier supported page before GET normalization. No
  return-time state initialization/recovery or stronger atomic freshness is
  promised. This is a POST source-work bound, not a latency or GET-work claim.
- Character-page, Session Character, and other sheet-state writes use the shared character-state revision.
- Combat row-owned tactical writes use combatant-row revision where relevant.
- Read-mode forms posted with `mode=read` should return to read mode.
- Stale Character-page conflicts stay on the same shell surface and preserve submitted values only for validation or conflict feedback.
- Session Character and combat conflict recovery should stay on their respective surfaces.

## Current Tests Or Verification

- The Character Read Performance evidence gate independently accepted exact
  pushed-`main` code commit
  `7151116a0b6074808e2326e0280591aa02019210`, tree
  `b9bf347ddc238862aa038606b208c917d1dd9fc6`. The sealed sanitized local-host
  run `slice0b-baseline-20260814-7151116a`, manifest SHA-256
  `a114f4f627e5f2226c1c6e2849dbf0247bd932c2a884ba07683e51cd2858711f`,
  recorded all 600 planned attempts (37 warmups and 563 measured), zero
  unexpected errors, zero ordinary `5xx`, exactly three expected generic
  normal-Character busy `503`s, zero unexpected overload `5xx`, and a clean
  privacy scan. Against the exact accepted predecessor run, Xianxia Session
  document server p95 fell by `36.701-64.768%` across measured sections, query
  p95 fell from `44` to `32`, and response-byte p95 was unchanged. Verifier raw
  replay measured ordinary Session fragment, unchanged Session polling, and
  unchanged Combat polling server-p95 improvements of `21.095%`, `15.174%`,
  and `34.129%`; normal inventory under pressure was `+4.657%`, inside the
  frozen `15%` ceiling. During overload, Session fragment, readiness, liveness,
  and campaign-access request p95 were `56.583 ms`, `45.750 ms`, `13.931 ms`,
  and `48.496 ms`, and all succeeded. This was independently verified local
  performance evidence. Its raw ignored bundle was later removed under
  authorized repository cleanup; the accepted identities, replay results, and
  claim limits remain recorded here and in the local program roadmap. Its exact
  clean documentation/build descendant recorded under
  [Ops And Fly Deployment](ops-deploy.md#current-fly-deployment-shape) was
  subsequently deployed as Fly release `v235` with the accepted code point
  above as its runtime-bearing parent. Read-only release verification recorded
  green health and public routing plus one existing authenticated GET-only
  direct Session then Session Character navigation that rendered without a
  visible error at a coarse `~352 ms` for a Xianxia-or-non-DND sheet; the
  selected section was not recorded. That single live read and its sanitized
  observation window were
  materially favorable to the incident baseline, but they do not establish
  causality, production-wide performance, a natural group-load result,
  query/response-byte improvement, or capacity. That single `v235` live read
  did not independently justify a resize. A separate 14-day utilization and
  billing review informed the operator-approved smaller-VM trial described in
  [Ops And Fly Deployment](ops-deploy.md#current-fly-deployment-shape). A future
  natural group-use window is still needed to assess memory headroom.
- The Phase 6 Character read-load contract is independently accepted,
  integrated on pushed `main`, and deployed in historical Fly release `v229`
  from exact clean commit `2c6774b269995320c149dd81e59d842304e740a8`,
  tree `c297efdfaa67e6aa98bef3d52194100fc47948f0`, with runtime subtree
  `8df5d77456ec84877fcb43caf0b26761630bceb1` and test subtree
  `0ea591db4faf8ee86d582958e6506da1c1760ef9`. Its CPython 3.12.12
  canonical suite passed 4,789 tests, skipped 25, and failed 0. Later pushed-main
  workflow, test, and documentation commits were not redeployed; the app runtime
  subtree remains exact. Historical Character read-route evidence proved
  selected-section construction and one page scan;
  `tests/test_character_performance_caches.py` proves revision keys, detached
  results, single-flight, failure recovery, and request-local Systems caching;
  `tests/test_character_read_route_transport.py` proves access-first
  two-render admission, generic saturation response, slot release, and worker
  preservation; `tests/test_character_read_shell_browser.py` proves ordinary
  navigation's no-retry `503` presentation at `1280x900` and `390x800` plus
  bounded GET-only refresh recovery after a redirected successful save; and
  `tests/test_session_passive_score_containment.py` proves that only Session DM
  Tools uses the lightweight mechanics projection. These are the accepted
  Phase 6 evidence anchors for the unchanged runtime protection above.
- Character behavior is covered across focused route tests, shell/browser checks, API tests, and native/import/repair/level-up suites depending on the touched lane. The June 25, 2026 character stability pass specifically verified native create/level-up live-preview focus and viewport preservation, Systems item lookup result visibility during pending searches, and portrait upload/remove return to the dedicated Portrait subpage.
- Phase 5 Character and Session Character dialog adoption is covered by focused read-route, static ownership, and browser checks for initial and replacement-panel initialization, labels and keyboard dismissal, focus/viewport/query/cache/draft preservation, loading exclusion, native no-JavaScript fallbacks, fail-safe gating, idempotence, and cross-surface ownership. The independently accepted slice milestones `67a57d48` and `db6d0d7a` are included in final Phase 5 candidate `8766292816f2f91f10085f09f2e372651545eced`.
- The final Phase 5 candidate's independent complete suite passed 4,649 tests with 25 expected skips and no failures, errors, or xfails. It was pushed on `main` and deployed as historical Fly release `225`, superseded by Phase 6 release `v229`.
- Choose the smallest realistic character flow for validation: import, repair, native create, native edit, native level-up, spellcasting, inventory, controls, reimport, read/session sheet, or combat selected-PC behavior.

## Known Limits

- Admin remains a broader app surface.
- PDF import and some spellcasting-management authoring remain narrower than the primary Flask character lanes.
- Current-state docs are now the source of current behavior. Older completed roadmap notes may be stale.

## Related Backlog

- `.local/roadmaps/character-backlog.md`
- Historical source: `.local/character-system-roadmap.md`

## Source Pointers

- `player_wiki/system_policy.py`
- `player_wiki/api.py`
- `player_wiki/app.py`
- `player_wiki/campaign_content_service.py`
- `player_wiki/character_reconciliation.py`
- `player_wiki/character_repository.py`
- `player_wiki/character_store.py`
- `player_wiki/migrations.py`
- `player_wiki/character_state_service.py`
- `player_wiki/character_read_admission.py`
- `player_wiki/character_read_diagnostics.py`
- `player_wiki/character_read_projection.py`
- `player_wiki/character_routes.py`
- `player_wiki/character_mechanics_projection.py`
- `player_wiki/systems_service.py`
- `player_wiki/character_assets.py`
- `player_wiki/character_portrait.py` prepares both browser and API portrait mutations against the loaded Character and its revision. The shared owner prepares numeric source proof from the current provider. Browser publication uses its configured coordinator. The API resolves the current coordinator at publication.
- `player_wiki/character_portrait_mutation_routes.py`
- `player_wiki/character_portrait_mutation_api_routes.py`
- `player_wiki/character_controls_delete_routes.py`
- `player_wiki/character_controls_delete_api_routes.py`
- `player_wiki/player_wiki_reconciliation_inspection.py`
- `player_wiki/templates/character_read.html`
- `player_wiki/templates/_character_spellcasting_section.html`
- `player_wiki/static/character-read-shell.js`
- `player_wiki/templates/_character_session_panels.html`
- `player_wiki/templates/_session_character_dnd_workspace.html`
- `player_wiki/templates/_combat_workspace_scripts.html`
- `docs/api-v1.md`


### Native request YAML cache

The isolated prepared-read prototype keeps the existing request-local committed
YAML cache limits (16 MiB, 64 entries, 256 KiB per input) and source/numeric
qualification. Stock-parser plain mappings may use a compact process-local
immutable graph, so repeated history documents fit without retaining mutable
character models. Every result has fresh mutable containers; graph references
preserve YAML aliases and cycles. Dictionary order and scalar values are kept.
The original graph/depth admission still applies. Configured parsers, dates,
custom values and declined shapes retain the ordinary deepcopy cache path.

The compact bytes are generated internally from exact admitted immutable data,
never read from a database, file or client. Marshal format 4 is an ephemeral
implementation detail of the pinned Python process, not a storage format or
input interface. Native codec bindings and the unchanged stock YAML recipe are
checked around codec audit callbacks. An optional codec error disables this
representation for the rest of that request; memory exhaustion and cancellation
propagate. No authority result, character model or current play state is cached
by this representation. Runtime performance remains evidence-specific.

### Native roster invocation inputs

Ordinary roster-card source phases may use the same bounded invocation-local
reconstruction inputs as selected reads. Full source and numeric qualification,
warnings and authority identity remain fresh for each card. Only already
validated optional/instrument facts and the completed Constitution input basis
are shared inside that one authority invocation; public nested values remain
detached. Custom providers, unsupported inputs and language-outcome HP tails
keep their existing fallback. Phase closing guards still run before a card
leaves its snapshot. This does not retain a prepared character base or reuse
authority across cards or requests.

An ordinary native Character read may verify a historical reconstruction once
per origin in a numeric requalification batch. Each retained field still checks
its own marker and value. Roster-card opening and closing guards include the
Character's ordered source history. The versioned roster and selected Character
routes can use the same current campaign proof as their browser counterparts.
The protected source inventory retains campaign-wide repair checks. A selected
source response checks repair and mirror status for that Character and can
project its current mechanics from the same read snapshot. Configured readers
retain their existing fallback.

The opening and closing guards read all columns and bytes of the ordered history
again at each observation. Plain immutable SQLite values use an exact tuple
comparison. Other value shapes use the general typed comparison. Within a
qualified native read with a large history, a numeric audit entry naming an
exact generation can load that generation directly. The history limit still
counts every generation, and older receipts without an exact generation use
the complete ordered lookup. A selected browser sheet whose source basis
changes while rendering returns the private retry response.

### Native grant digest validation

Native grant validation checks each current input and still returns detached
models. Exact builtin strings use a bounded native scan for the existing
64-character lowercase hexadecimal shape. Ordinary builtin bindings are proved
before that path; string subclasses, other inputs and changed predicate bindings
retain the original ordered predicate and its exceptions. No model validation,
source qualification or authority result is shared between spells or batches.

### Prepared Session Inventory

The isolated prepared-read prototype can publish an optional complete Session
Inventory display through the native Inventory-scoped mechanics projection.
Current requests retain permissions, source tokens, live observations and closing
checks. They overlay HP, temporary HP, qualified slot usage and independent
resource usage on detached display data. Complete qualified slot pools retain
exhausted slots so restoring usage restores paid-casting and storage choices;
independent item free-use budgets retain their native eligibility and reasons.
The native mutation handlers still qualify every submitted action.

Missing, stale or unsupported selected models, changed native helpers, management
requests and unsupported Avatar numeric-selector transitions retain native
fallback. Quantity, currency, charges, activation, storage and infusion changes
remain baseline-invalidating. An explicit manager comparison shows pending
details for unsupported nonselected prepared cards.

Full-character Inventory can use a separate complete prepared section containing
the native Inventory display, its add/edit/removal manager and qualified external
spell-storage choices. The request evaluates editor and manager permissions
freshly; external choices appear only for a current content manager. Native
published/revealed page options, supplemental observations and repair warnings
are retained. Missing, stale, incomplete or changed-provider sections decline
before selected consumption to the complete native page; management requests
and rest confirmation stay native. Session's prepared pane is not substituted
for an incomplete full page.

An ordinary absolute inventory-quantity save from full Character read mode can
use the same invocation-local native source observations and early valid-input
stale rejection as Session Inventory. It remains limited to the exact browser
form, actor, physical row, revision and unchanged native recipes. Numeric/source
validation, fresh prewrite checks, CAS, rollback, redirects and queue pins remain
native. Quantity changes still invalidate the prepared base, including a later
restoration to the original quantity. An optional full-Inventory-only dependency
plan may reuse the same signed metadata/display version for strictly certified
ordinary gear after a positive-to-positive quantity edit. It proves the complete
remaining state and current source/audit/portrait basis, then overlays only those
quantities and existing supported live counters on detached results. The old
head stays stale for other panes and Session; the exception is display-only.
Zero boundaries, effect-bearing/uncertified rows, changed providers, source or
unsupported state changes retain complete native fallback. Normal preparation
still publishes the next current complete model. This dependency grants no write
authority or live quantity/currency exemption.

In this isolated, unintegrated prototype, an optional current-snapshot quantity
write plan extends the signed constraints to schema 6. A normal worker validates
the actual complete old state with full native authority and ordinary custody
checks; strict neutral-source eligibility is only an additional target filter.
The independent write plan binds the complete old state, raw definition and exact
worker revision. Only an ordinary authenticated browser-session full Read
Inventory positive absolute edit can consume it, once, with current signed-head,
source/access, reservation and protected CAS checks. Every intervening write,
even a same-value or HP/Notes save, makes the old quantity plan unavailable.
Feature states, Avatar proof, infusion rows, zero/effect-bearing/unsupported
quantities and custom behavior retain native fallback. Existing counter paths do
not consume this new plan. The native scalar runs once on detached state; only a
comparison copy restores its old quantity for the fixed-point proof. All other
leaves and native no-intent ledgers remain preserved. Normal invalidation still
runs, and a subsequent quantity write uses native authority until preparation
publishes a new current plan. This does not update prepared mechanics
incrementally or establish a latency improvement without actual measurements.
Optional dispatch requires the retained authentic app/package/module objects,
three independently held caller module anchors installed once by trusted app
bootstrap, and original helper recipes before callbacks run. The Inventory
read dependency and the quantity writer each compare the same bootstrap
capture of the shared state-basis functions within their own policy.
Candidate helper identity is checked before its namespace or declarations can establish trust. Native neutral-row
producer provenance is checked before and after preparation; unsupported startup
or custom dispatch declines, while drift after action entry raises without replay.

Stock full-read absolute Inventory quantity forms can negotiate `inventory-v1`
acknowledgement after an owned native commit. The exact item/result/revision
proof is separate from current read
permission or mechanics authority. Ordinary flash, late response-admission and
Controls checks run before the canonical full Inventory redirect may be replaced
with the receipt. Session, delta, other item actions, unsupported form or custom
service/provider paths and nonnegotiated requests retain their legacy responses.
Any ordinary authenticated HTTP client with the supported real form/header may
negotiate this protocol. Notes, Vitals and
Resource protocols are unchanged; native fallback quantity writes can still
take seconds.

The read shell shows status beside the matching quantity form. Only a validated
receipt confirms the captured submitted quantity; newer local/queued values and
newer server values are described separately. A pending or interrupted read
keeps that historical acknowledgement and offers GET-only Refresh sheet,
without repeating the POST or taking navigation ownership. Unknown results stay
unconfirmed. Existing fresh-read revision floors, draft retention and pinned
queued revisions remain in force. Source/runtime acceptance and observed case
coverage belong to the external prototype checkpoint, not release readiness.

Prepared display coverage does not establish production latency,
competing-writer or sustained-load safety.

Within one Character compilation the worker can share validation of the
built-in migration definitions and reuse detached decoding of identical
historical source bytes. Database ledger checks, witness admission, fresh
source and state checks, and signed publication still run. Each compilation
starts with a fresh scope.

Committed DND-5E Markdown and PDF imports can use prepared display even when
the saved record has no native reconstruction choices. Preparation preserves
the stored definition and import metadata. These imports keep the native edit
path and receive no prepared mutation certificate.

The opt-in full Character Equipment read can consume a separately signed
`equipment_full` display only at its current input head. Preparation must retain
the native scoped presentation and the complete native manager built with the
full route's ordinary catalog and Equipment page frame. A closed native provider
check runs before projection and before/after manager construction; existing
Session Equipment artifacts alone cannot qualify this path. Common live and
Avatar display overlays remain detached, with fresh access and native forms.
No retained Equipment dependency pair or state-epoch exemption is used here.
Missing, stale, unsupported or custom full artifacts use native rendering before
selected consumption. Manage, rest and unproved mode variants also remain native.
Native writers, action applicability, source guards and repair warnings are
unchanged. This improves eligible ready-state reads; it does not implement
incremental reconstruction after an item or armor change.

Prepared counter and Notes write admission declines to the ordinary native writer
when its initial current access observation has no active campaign Session. Notes
also uses the ordinary writer when the runtime cannot identify an eligible prepared
producer. Full
Character editing therefore remains available after Session close. Session-origin
routes retain their active-Session gate, and an admitted prepared write still
requires the same fresh active Session and exact access observation before commit.

Historical reconstruction-origin validation evaluates the complete native producer
for each retained field outside the fenced Notes check. Callback-aware database
facade admission does not treat a public raw-handle probe as proof of a reusable
native result. Configured,
marked, unowned and otherwise unproved provider contexts retain ordinary full
evaluation. Historical alias scans can reuse a complete batch of detached
hits from the bounded stock YAML cache in one parser observation. Each stored
row still gets its own byte, actor, identity and canonical-digest checks.
Explicit revision lookups read the named generation. If any entry misses or
the parser is configured, the whole scan uses its ordinary decoding sequence.
Historical authority and current source checks run independently.
Earlier proposals for positive campaign source-facts reuse and selected-only
map thaw carry no retained performance credit.
