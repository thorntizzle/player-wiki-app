# Live Session

Last updated: 2026-10-02

## Owns

- Player Session, DM Session, Session Character, staged/revealed articles, chat logs, post-Session closeout records, session article images, polling, live rerender stability, and session-to-publishing handoffs.

## Current User-Facing Behavior

- Live Session is distinct from published `Sessions` recap pages.
- Campaign navigation uses Play as the entry point for Session, Combat,
  Character, and NPCs. Players and managers open the same compact Combat
  board. Play links managers to Session controls and Encounter setup when
  available. Help describes the views the current viewer can open.
- Play marks the visible view as the current link. The cue follows keyboard
  navigation and browser history and is present on full-page links. A Combat-only
  manager can return to the selected tracked PC from its Character tab. The NPC
  pane exposes only the tabs the viewer can open.
- The manager-only Session Readiness document is an advisory cross-workflow
  view outside the live Session shell and polling surface. It shows whether
  chat is open and links to the Session controls. Its handout card links
  directly to Revealed when handouts need review and keeps a separate link
  to Staged for prep. Staged and revealed counts are bounded to `0`, `1`,
  `2-25`, or `25+`. The source check links to Source Health for details.
  Readiness uses fewer columns at split-screen widths so its status text
  and task links have room.
- Manager Tools exposes a static `Session Closeouts` card without loading or
  counting closeout records on its landing page. Its browser-only hub lists at
  most 26 aggregate summaries. Cards identify the Session by its saved start
  time in UTC and append the Session ID when visible start times coincide.
  Checklist status, resolved-item count, and last update appear separately
  from the title. The hub is limited to summary metadata and detail links.
  The detail overview links to each item with its saved status and lets
  managers jump to the next unresolved item. Complete and Reopen appear
  beside the progress count when available. Once all items are resolved, the
  saved item has a link back to the completion action. On phones, item cards stack
  with full-width fields and save buttons. Wider layouts group the cards
  when the controls fit. The six item cards keep explicit per-item saves
  and owner-workflow reference links. There is no
  closeout API, autosave, polling integration, or
  automatic owning-workflow mutation.
- Closed Session log detail shows the Session dates and closeout action in
  its heading area. The action is `Start closeout` before creation, then
  `Resume closeout` or `View closeout`. `Back to Session logs` returns to the
  manager's log list. The transcript uses the full content width. **Deletion
  options** jumps from the entry count to the separate permanent deletion
  panel after the transcript. A closeout deletion error focuses that panel's
  message and leaves the transcript available.
  The Session Logs list no longer exposes row-level Delete shortcuts. A log
  without a closeout retains ordinary confirmed deletion on its detail page;
  a closeout-bearing log instead uses the distinct acknowledged confirmation
  that atomically deletes the closeout and its stored Session history through
  the accepted service operation. Closed-log detail reads reuse campaign facts
  and navigation under one checked manager read where committed sources support
  it. Access, transcript, and closeout state are checked in that read.
- Qualifying managers may read the closeout hub and detail under View As, with
  a persistent read-only notice and no mutation or deletion controls. Every
  mutation requires the real actor, Campaign Content plus Session-management
  authority, CSRF, and the applicable current revision. Successful mutations
  use full-document `303` redirects. On item validation or conflict, the page
  focuses the affected error and links to it from the overview. The draft
  stays in the 400 response. A stale 409 shows the current saved value
  separately from the draft and requires an explicit second submission when
  the checklist is open. If another manager completed it, the response shows
  the saved and draft values with a selectable draft note and a link to the
  reopen controls.
- Play Character is owned by `/play?view=character`, including `fragment=1`
  reads and ordinary Character section navigation. `/session/character` is a
  temporary GET/HEAD bookmark alias to that authorized route; it performs no
  Character loading or rendering. Native mutation URLs and authorization stay
  unchanged, with validated in-play returns and draft errors rendered in Play.
  Play Character render requests share the standalone Character permit limit.
  A full limit returns the generic Character busy response with HTTP 503,
  `Retry-After: 2`, and `Cache-Control: no-store`. Compact Combat polls and
  native state submissions use their existing request paths independently.
- In the DND-5E Play Character overview, eligible managers and Character
  owners with Session access see when Play controls open beside the read-only
  vitals before a Session starts. During a Session, editable vitals appear
  before the overview's section navigation. Other sections provide them in
  Vitals and rest so the selected section's controls can come first. The
  player sheet fills the Play workspace and offers a switcher next to the
  current Character when multiple sheets are assigned. The DM can switch
  sheets from the same location and open **Compare characters** for roster
  vitals and resource previews. The default chooser and switcher use the
  authorized names without building mechanics for the other sheets.
  A rest action focuses its review and Cancel returns to the invoking rest
  action. Open full sheet takes an authorized viewer to the corresponding
  standalone sheet section.
- `/session` and `/session/dm` share the **Session** heading and shell. Managers
  can switch between **Live chat** and **DM tools**, with the active view marked.
  The **Character** link opens Play when the viewer can access sheets. The old
  embedded Character pane and dedicated Session Character full-page templates
  have been removed. Play Session and
  Combat remain peer subviews alongside the DM-only NPC reference. Existing standalone Combat detail consumers are
  still present pending their separate migration, so consolidation is partial.
  For verified committed storage, the linked Play Character document and fragment
  use the shared shell and one read-only observation of the selected PC. An open
  neither seeds nor synchronizes the encounter. A verified never-activated
  database retains the earlier linked flow. A failed activation proof never
  selects that flow. The existing Character actions still validate and commit
  through their native routes.
- A changed player Session view loads article bodies referenced by its
  visible active feed and image labels for those articles. Image requests
  deliver the bytes under the existing visibility rules. Manager staged
  article previews still read the image content for versioned edit proofs.
- When a Play Session switch takes longer than 250 ms, the Play view links show
  and announce “Opening Session…” while the current pane stays visible. The
  status clears when loading finishes or the user chooses another pane. Failed
  fragment loads from the Session link still open the full Play Session page.
- Outer Session pane loading coalesces an identical in-flight safe GET for the
  same pane URL and lifecycle. Switching to a different pane aborts the obsolete
  GET, while identity checks still prevent stale HTML from being mounted. This
  does not cancel or replay mutations, alter their recovery flow, or establish
  that synchronous server work stopped when the browser aborted its request.
- Player Session owns live chat, message composition, and visible revealed
  article entries. Play and standalone Session show one waiting card while no
  session is active. When the DM starts a session, the status becomes
  **Session live** and the chat window opens. A paused unsent draft can stay
  visible for recovery after chat closes.
- The browser and API build recipient labels from active player memberships and
  assignments in one read snapshot. The selector reads names from assigned
  Character sources and uses the saved slug when a name is unavailable.
  Unassigned players use their account display name, and duplicate labels
  include the account ID.
- The composer identifies messages for everyone who can view Session, DMs and
  app admins, or a specific player. Only the specific-player option shows a
  recipient field and asks the sender to choose a player. DMs and app admins
  can also read those messages. Viewers without posting access see Read-only
  Session beside the chat heading.
- When a referenced account is deleted, Session chat retains its message content,
  sender and recipient IDs, and original audience. Historical sender and
  recipient labels show “Deleted account” where the account was anonymized.
- The R15 local source candidate admits a chat post only after `BEGIN IMMEDIATE`
  and an authoritative campaign-confined reread confirms the originally
  captured Session is still active. Closure or replacement before admission
  produces the existing validation refusal without a message or revision bump;
  an admitted message and its single live-revision bump commit together. Body
  and recipient validation, server-filtered audiences, and uncertain-outcome
  handling remain intact; posting does not retarget or replay the draft.
  This is a local source contract, not deployment or runtime acceptance.
- The Session message composer is the representative asynchronous adopter of the shared feedback primitive. Successful enhanced posts use one global transient, polite success path, replace and clear the composer, and restore usable textarea focus. A controller-exposed validation response with `ok: false` instead uses one form-local persistent, assertive path with stable form description and form-level invalid state; it does not infer field errors. The mounted composer preserves draft, focus, selection, and visual viewport anchor, including across a Session identity change, and suppresses the final anchor scroll. Success and validation transitions do not leave both feedback roots populated.
- The browser composer submits the Session identity it opened against. The
  writer checks it under the existing reservation before creating the message
  or bumping the revision. Campaign facts can be reused within that browser
  request when a current committed page and settings proof matches. Session,
  permission, and audience checks still run. Closed and replaced Sessions
  return 409. The enhanced composer preserves the original text and audience
  and pauses posting when a conflict or live update makes its Session stale. Native
  recovery shows the submitted text and audience together in a private
  recovery page. Return to Play opens a fresh view in a new tab so the
  original stays available while the sender copies the text and reviews its
  audience before sending.
- DM Session owns five task views under `/session/dm`: `tools`, `staged`,
  `revealed`, `article-store`, and `logs`. Manager access is checked before a
  bare or unknown `dm_view` receives a temporary `302` normalization to
  `dm_view=tools`; generated links use only those five keys. Session controls
  (`tools`) puts chat status and the Begin or Close action first. DND-5E
  managers can load or refresh the passive-score cards in the disclosure below
  the controls. The browser requests the first card separately, then loads
  the remaining cards in groups of up to four. The same link opens Tools
  with all scores when JavaScript is disabled. Each request checks current
  manager access and the requested Characters' visibility. A grouped response
  checks both again after the score reads. The stock
  Tools reader checks the effective Perception, Insight, and Investigation
  bonuses and passive adjustments in an owned Character source phase. It uses
  the Character rules for each score and accepts fixed values only when their
  authority is verified. A source conflict leaves the row marked for repair.
  These cards show score and source warnings. Malformed retained spell slots
  use the established repair path. The stock roster reads can reuse campaign
  page projections and interpreted Systems rows within a request after
  proving the same inputs. The checked browser projection indexes page facts
  from its verified snapshot and loads the item catalog only for a retained
  artisan-tool choice that needs it. Stock browser score reads can also reuse
  detached parsing of identical Character history bytes. Each Character keeps its own
  state, history and closing checks. When Character preparation is enabled,
  the worker can save the three display scores and warnings separately from the
  sheet.
  Editing player Notes text keeps those scores ready. Changes to mechanical
  inputs or source authority make the worker refresh the affected scores.
  Session Tools uses the ordinary calculation while that work is pending or
  when a prepared score cannot be verified. The versioned Session response
  retains its complete authority identity and warning projection. Its optional
  prepared score binds the exact Character state revision and source token, so a
  Notes edit can leave the browser score ready while the versioned row falls
  back to the live calculation. The Character worker refreshes the optional
  versioned values after ordinary sheet and browser score work. During an
  optional refresh, both source phases reuse interpretation of matching
  catalog rows and sanitized text while rechecking current source facts.
  Each task uses the full Session workspace, with columns where its content fits.
- One nested DM shell navigation controller owns switching among those five
  views inside exactly one enclosing `data-session-live-root`; a separate
  single Session DM polling controller owns live updates for that root.
  The navigation controller starts on a direct load and when Live chat first
  loads the DM pane. Switching between DM tasks keeps Live chat and its unsent
  composer draft mounted. The requested view is server-rendered.
  An authorized first switch to another view fetches its fragment and retains
  the mounted pane. A manager-state change
  marks a hidden pane stale for its next activation. If the change arrives while
  a fragment is loading, the shell makes one fresh request before mounting it.
  A further change during that request keeps the pane marked stale. A newer
  navigation choice owns the screen even if an earlier fragment request fails.
  History navigation uses canonical view URLs. Links and full GETs provide the
  no-JavaScript fallback.
- Session Start keeps one active Session per campaign. If managers start
  concurrently, one succeeds and advances the Session revision. The other
  receives the existing already-running validation result. Browser requests
  return to Tools with the message or show it in the current async controls.
  The JSON endpoint uses its standard validation response at HTTP 400.
- An authorized manager closes the active Session from Tools through a
  lower-risk confirmation naming the displayed Session ID and start time.
  Closing ends player chat and retains its DM chat log. Cancel, Escape, and
  backdrop dismissal return focus to the still-current trigger or the controls
  card if the session changed; without JavaScript, a
  disclosure presents the same consequence before a CSRF-protected POST.
  The browser close POST requires the displayed Session ID and refuses a
  missing, malformed, or changed baseline with refresh guidance before any
  close or revision bump. An open confirmation stays mounted through polling;
  a changed active Session disables its final submit until dismissal and
  review of the new controls. Successful close still redirects to the closed
  log, and validation returns to DM Tools. The JSON close API retains its
  existing caller contract.
- Prepare handout saves to Staged and returns the handout title with a link to
  the queue. With JavaScript, the Staged title filter keeps its query through
  polling and task switches. Opening a handout shows Reveal to players near
  its title, with the full preview below. Beginning the Session opens player
  chat. The DM uses Reveal to players from Staged to put the handout in that chat.
- In Manual preparation, Title and Body lead to Save to staged handouts.
  Optional image expands to show the file picker, alt text, and caption.
  Collapsing it keeps the selected image and metadata in the draft.
- Revealing a staged article writes the article state, active Session chat entry,
  and Session revision together. If the Session selected by the action closes or
  changes before the write, the reveal is declined with a refresh instruction.
- Retained DM workflows preserve their relevant local state across switches and
  refreshes: staged edits and selected files, revealed open details and dialog
  focus, Prepare handout mode/search/upload/manual drafts, Logs selection, focus,
  and viewport anchors. The first viewport prioritizes the active workflow and
  current live state before secondary reference or administration material.
- Session's `Clear all`
  revealed-articles action is the Slice 5.6c adopter of the accepted shared
  destructive-confirmation and dialog presentation. This higher-risk
  confirmation names the action, current article count, and scope: it removes
  all revealed session articles and their related reveal chat and log entries,
  while staged articles remain unchanged. Its acknowledgement is a
  client-side confirmation-strength control, not a new route-side policy.
- Each staged or revealed article on Session DM has a named Delete confirmation
  showing its title, ID, and state. Deleting a staged article removes it from
  the prep queue and deletes its stored image. Deleting a revealed article also
  removes related reveal chat and log entries. A published Player Wiki copy
  remains available in either case. Cancel and a native no-JavaScript POST
  disclosure are available for each article. Each browser confirmation binds
  the displayed article ID, staged or revealed state, and content/image token.
  The Session service compares these inside the same write transaction as
  deletion; missing or changed baselines refuse with refresh-and-compare
  guidance before any article, message, image, or revision change. JSON DELETE
  and bulk clear keep their existing unconditional contracts.
- The shared presentation controller owns generic dialog lifecycle and focus
  return. The Session controller owns async submission, busy state, existing
  known feedback, and scoped reinitialization after staged or revealed article
  fragments are replaced. A known `ok: false` payload keeps the existing
  global feedback path and does not show unknown-result recovery. A non-2xx
  response, network failure, or malformed response instead focuses persistent
  local guidance that the result could not be confirmed and directs the manager
  to refresh Session before repeating; it does not infer success, failure,
  rollback, or journal state. A peer update leaves an open per-article
  confirmation and its Cancel control mounted while the newest fragment waits.
  If its article or baseline changed, the dialog disables Delete and gives
  local guidance.
  Closing it applies the pending fragment and focuses the matching replacement
  Delete trigger when available; a removed or unusable trigger falls back to a
  stable card focus target. The bulk Clear all dialog retains its separate
  count, scope, acknowledgement, submission, and refresh behavior.
- The real CSRF-protected POST form remains the native no-JavaScript fallback,
  and manager access is unchanged. Slice 5.6c changes no route, API, method,
  authorization or View As, CSRF, storage, revision, persistence ordering, or
  bulk deletion-policy contract. Polling,
  open-details, focus, viewport, composer draft, query, loading, and theme
  behavior remain owned by their existing Session paths. Other Session
  destructive workflows remain separate. Combat selected-PC dialogs were
  adopted independently in the later Phase 5 Combat slice.
- Session message specific-player labels use character-first display when possible: `Character Name (username)`. Players without assigned characters fall back to username, duplicate labels are disambiguated with the user id, and emails are not shown in the picker.
- The shared in-play Character panel mounts only in Play, with full-document
  and fragment/no-JS reads using the same native producer. Its picker remains
  outside the Character card, with `Open full character page` linking durable
  standalone Character management. Internal `session-character` form markers
  and panel data attributes remain compatibility contracts, not extra views.
- An active assigned player may open the exact owned Session Character full page or fragment while broad Session is hidden. Its Play full page opens the authorized Character pane without Session chat, DM controls, or a Session switch link; other independently authorized Play peers may remain available, and `/session` remains separately gated. Session-mounted editing controls depend on an active Session; the normal full Character sheet retains ordinary editing after Session closes and Session-origin writes receive the existing closed-session feedback.
- DND-5E Session Character uses DND sheet sections and active-session controls for HP/temp HP/Hit Dice, resources, spell slots, equipment state, inventory quantities, currency, notes, and rests. Editable resource cards use the shared resource mutation and include a visible per-card `Save` action in addition to blur autosave. Rest confirmations can set final Current HP and current Hit Dice before applying the rest.
- A Session Character save ending in `403` or `404` shows the same reason-neutral unavailable-sheet guidance. Mounted and queued local values are kept for copying, while mutations and automatic retries stay disabled until a fresh admitted sheet is mounted or the user navigates away. If queued copies cannot be displayed, guidance discloses that and retains the original fields and paused queue. The client does not infer why access is unavailable or whether a redirected save committed. Network and service ambiguity, ordinary validation/conflict recovery, and server authorization remain separate. Recovery copies use clean labels and stacked, full-width, readonly but selectable fields; local text is displayed literally.
- The isolated prepared-rest prototype returns ordinary stale AJAX Session
  Character submissions through the existing `409` recovery view, with the
  stale-sheet message and explicit refresh guidance. The shell retains local
  recovery copies and pauses queued mutations without replay. Native
  non-AJAX redirects and protected/unavailable recovery remain unchanged.
  Its long-rest POST may reuse the existing page batch only within the
  current native lexical read snapshot; source/provider checks, ordered
  page proofs and bounded-retention fallback remain in force. These are
  local source changes; runtime verification and deployment remain separate.
- The isolated prepared vitals, resource, spell-slot and long-rest mutation
  routes can consume the current signed campaign summary for their minimal
  campaign context and draft-only recovery, without constructing wiki pages
  or choosing decorative loading images. The summary supplies public campaign
  facts only. Current permissions, typed character loading, revision checks,
  reserved source/access closure and atomic writes remain required. Unprepared
  context retains native loading before any positive fact is consumed; changed
  facts refuse. Notes, short rests and other nonparticipating routes retain
  their existing context paths. Runtime and deployment remain separate.
- The isolated Avatar prototype reuses the reserved, transaction-bound native
  source-read phase for current-authority and proposed-state checks. Immutable
  Systems/page facts can be reused in that phase; numeric authority remains
  bound to the specific state, and fresh history/readset, access, revision and
  atomic-write checks remain required. Its worker can issue explicit mutation
  proof for supported independent HP, temporary-HP and ordinary-slot edits on
  recognized active or inactive Avatar state, including retained history,
  cooldown and pending resolution. Display variants alone grant no write
  authority. Each independent edit preserves lifecycle state exactly; zero HP
  still uses the native automatic-end path. Avatar resources and rests retain
  native fallback where indirect capacity/reset dependencies are unproved.
  Exhaustion stays bound to the worker-proved value (absence and explicit zero
  are compatible only for reusable proof); a changed value uses native fallback.
  Local source review, isolated runtime evidence and deployment are separate.
- Session Character restores an open dialog only when its unique semantic
  identity survives the pane refresh. Confirmation context includes action,
  method and any resolution identifier; replaced context does not inherit its
  old values, focus or queued confirmation. Disappeared dialogs never fall
  back to another dialog's position. Surviving dialogs reopen through the shared
  controller with their newly mounted exact trigger for keyboard return focus.
  Equipment preview IDs use stable campaign/character/item identity. Ordinary
  field/caret/queue handling, details restoration and server acknowledgment
  requirements remain in force; this does not claim every Inventory preview
  has a stable identity.
- Session Character Inventory and Equipment reuse the compact shared item-grid convention, using up to three columns where space allows and one-column mobile stacking without losing quantity, item-detail, or equipment-state controls.
- DND-5E Session Character item and spell detail dialogs are adopters of the shared presentation controller. The shared controller owns generic trigger, open, Close/Escape/backdrop dismissal, initial Close focus, and return to a still-connected invoker. Session retains dialog content and real links, native fallbacks, scoped initialization after initial, lazy, or mutation-response fragment insertion, query and History state, draft, focus, viewport, mounted Session, and polling behavior. Dialogs retain unique resolved heading labels.
- If the shared controller or its `init` function is absent, Session Character leaves trigger templates inert without creating gates or setting an unavailable state; native item and spell fallbacks remain visible, and `spell-modal-js` stays inactive. A present `init` that no-ops or throws leaves hidden trigger gates in place, marks the Session Character scope unavailable, preserves the fallbacks, keeps `spell-modal-js` inactive, and allows later Session sections and forms to initialize. Success exposes every trigger atomically and idempotently.
- This adopter changed no shared controller, CSS, base template, spell partial, Session shell or live controller, CSP/static order, route/API/method, access, authorization or View As, CSRF, service/store, storage, persistence, mutation, polling, loading, or theme contract. Combat selected-PC dialogs were adopted in the later Phase 5 Combat slice and retain Combat-owned initialization and replacement behavior.
- Xianxia Session Character mirrors Xianxia read-sheet subpages except `Controls`, which stays on the full Character page.
- The Xianxia Session Character Portrait subpage displays its exact-character image or a no-portrait state.
- Xianxia Session Character full-document and fragment reads stay outside the
  DND manager path: they do not construct the DND item catalog or DND
  equipment-state manager. DND-5E Session Character continues to build the
  scoped catalogs and managers required by its selected section.

- The isolated prepared-read prototype can prepare a closed, action-free
  Session Equipment display from ordinary current-source presentation. Fully
  validated Inventory-owned v2 casting and storage contracts can coexist with
  that display; their actions remain owned by Inventory. Unknown contracts or
  unsupported Equipment output use native presentation with warnings and Issues.
  HTTP reads overlay supported counters and current form revision; permissions
  and active-session editability remain request-time decisions.
- Equipment writes retain native authority and baseline invalidation. A separate
  Equipment-only dependency read may reuse signed source presentation after
  certified neutral `is_equipped` changes, updating the shared manager labels
  and counts from current state. Admission binds the remaining source token,
  audit and portrait inputs, compiled counter basis, numeric custody and Armor
  Model dependencies. Armor, hands, grants, capacities, attunement, wield and
  other unsupported changes retain native fallback; this is not general
  incremental numeric derivation. Avatar display still requires proved body
  and manager equivalence. These local prototype contracts do not establish
  deployed support or performance for every Equipment shape.

- Ordinary native DND-5E Play Character reads can derive their shell and
  section counts from one counts projection inside the selected read phase.
  This includes Overview, Notes, Features, Spells, Resources, Personal,
  Abilities and Skills, Equipment, and Inventory. Selected sections continue
  to run their scoped calculation. The shared shell/counts recipe requires
  the stock provider and current actor, source and record bindings.

- Isolated Character read diagnostics separate the Session chooser from source
  phase opening, finishing, cleanup, Campaign hydration and page materialization
  for roster-card and selected-character lifetimes. Fixed numeric timing and
  invocation headers appear only with existing live diagnostics. These spans
  overlap: chooser includes its phases, and hydration can nest within opening
  or producer work. They are neither additive CPU costs nor acceptance gates.

## Technical Ownership

- Local Foundation Slice A source delegates actual selected Session reads and
  presentation to the independently invocable `session_projection.py` use
  case. App composition supplies authorized viewer context and explicit
  service/presenter/source-resolution dependencies; it retains route access,
  request adaptation, view/manager tokens, templates and response assembly.
  This slice is integrated into `main` but has not been deployed. Historical
  release evidence below remains separate.

- The integrated return reuse changes only return construction for nine ordinary
  Character session-state runner entries: vitals, resource, inventory quantity,
  currency, Xianxia active state, and Xianxia inventory add/update/remove/equipped.
  It is integrated into `main` and has not been deployed. A separate response-only admission
  carries the first full load's campaign/definition facts to normal or Session
  URL construction; each actual consumer validates exact issuance, request,
  current effective actor and target identities without consuming another attempt.
  Competing response and established context channels refuse with 403. Session
  return eligibility, active-session decision and ended feedback retain their
  ordering before inactive URL validation; protected/unavailable private 409
  precedes new return validation. Ordinary normal Controls still checks late
  permission. Rest/item/spell paths, first-load initialization, one mutation
  attempt, revision and protection checks, feedback, and unexpected errors
  retain their ordering without an automatic retry. Vitals saves include the
  Session refresh revision in the same transaction.
  Reuse constructs URLs only. Current source/visibility/protection, campaign,
  system/spellcasting and missing-state observations from the removed second
  load move to the destination full or fragment GET's existing read/access and
  normalization boundary. A POST may now redirect where its old return load
  failed, or select an earlier supported page before GET normalization; it never
  renders the POST snapshot or performs return-time initialization/recovery.
  This bounds full target loads in those POSTs to one, excluding the destination
  GET, and promises no atomic freshness, latency or whole-Foundation completion.

- `CampaignSessionStore.get_readiness_summary()` and the Session service expose
  one campaign-confined read-only aggregate for active start time plus bounded
  staged/revealed counts. The query omits article bodies and image blobs,
  creates no Session, and performs no write, revision bump, polling action, or
  state initialization. `manager_tools_routes.py` consumes that aggregate only
  after effective Campaign Content and Session management authorization;
  `session_readiness_presenter.py` owns the advisory row wording and state.

- The accepted Character Read Performance code point anchored in
  [Characters Overview](characters-overview.md#current-tests-or-verification)
  is on pushed `main` and owns the Xianxia/DND dispatch boundary above. The
  subsequent read-only fairness gate retained normal Character's two-render
  admission guard and added no shared Session Character admission lane or
  worker/configuration change. Its exact clean documentation/build descendant,
  recorded under
  [Ops And Fly Deployment](ops-deploy.md#current-fly-deployment-shape),
  was deployed as current Fly release `v235` with this code point as the
  runtime-bearing parent. Read-only production verification included one
  existing authenticated GET-only direct Session then Session Character
  navigation that rendered without a visible error at a coarse `~352 ms` for
  a Xianxia-or-non-DND sheet; the selected section was not recorded. This one
  read is not representative group-load or causal capacity evidence.
- The Phase 6 Session workspace and shared async-read contract are independently
  accepted, integrated on pushed `main`, and deployed in historical program
  release `v229` from exact clean commit
  `2c6774b269995320c149dd81e59d842304e740a8`, tree
  `c297efdfaa67e6aa98bef3d52194100fc47948f0`, with runtime subtree
  `8df5d77456ec84877fcb43caf0b26761630bceb1` and test subtree
  `0ea591db4faf8ee86d582958e6506da1c1760ef9`. Its CPython 3.12.12
  canonical suite passed 4,789 tests, skipped 25, and failed 0. Later pushed-main
  workflow, test, and documentation commits were not part of that release; the
  `v229` artifact's runtime subtree remains exact. No live content/database
  write or incident causality is implied. Separately, historical user-supplied
  production provenance on 2026-07-28 reported hotfix commit `24f65346` as the
  deployed state at that time; later formal releases `233` and `v235`
  supersede it as the current deployment record. The Session-to-wiki one-shot
  durability contract first
  shipped in Phase 4; Phase 5 Session presentation was deployed in historical
  Fly release `225` from exact clean commit
  `8766292816f2f91f10085f09f2e372651545eced`. The deployment performed no
  explicit database/content sync or private-data write.
- Frozen Phase 8 release base
  `0f144e51a6a00dd74b005cbf7a19af5acd720be9`, tree and index
  `f989201a91e46bd0c75ed829b5957d5fd88d4294`, has exact runtime subtree
  `aec65a79385049ebf7f201fb2461ca20e6b1361f` and test subtree
  `c2d983699b6e62d48ab8373e61c03d03921600a2`. Its independent exact suite
  collected 5,039 tests, passed 5,007, skipped 32, and had zero failures or
  errors in one invocation. The final exact-candidate comparison is
  `WAIVED_BY_OPERATOR_RUNNER_FAILURE`, with program credit `NONE` and accepted
  residual unmeasured-regression risk; the zero-sample runner failures support
  no product or performance inference. The accepted Phase 4 versus
  `af3f122e` comparison remains historical support only. See
  [Ops And Fly Deployment](ops-deploy.md#phase-8-local-candidate-and-release-boundary).
  This candidate contains the current pushed-main legacy Player Wiki URL delta
  but is itself local only, not `main`, pushed, deployed, or observed live, and
  the qualification performed no Session content or database write.
- `player_wiki/session_routes.py` owns the Session Blueprint and its 19
  live-session browser handlers/rules: nine GET and ten POST rules.
  `player_wiki/session_closeout_routes.py` explicitly registers the two GET
  and five POST browser-only closeout rules, bringing the live-session browser
  inventory to 26. `player_wiki/session_api_routes.py` owns all 13 live-session
  JSON handlers/rules through explicit registrations on the existing API
  Blueprint. Closeout adds no JSON handler. Public Flask and `api.*` endpoint
  identifiers, methods, wrapper order, payloads, and implicit `HEAD`/`OPTIONS`
  behavior outside the new route family remain unchanged.
- `player_wiki/app.py` and `player_wiki/api.py` retain shared Session composition, renderers, serializers, request/auth/error helpers, service composition, and registrar dependency wiring. Local `app.py` context adapters delegate selected reads/presentation to `session_projection.py`. The final qualified Phase 3B inventory leaves 26 direct route decorators in `app.py` and 35 in `api.py`; the change from the earlier Session checkpoint also reflects the later Character, Auth, and Admin extractions, not a Session contract change.
- `/session/character` and the character-session route family remain Characters-owned even when surfaced inside the Session shell. Low-level content APIs remain Publishing-owned. Neither family is part of the 26 browser plus 13 API live-session transport inventory.

## Post-Session Closeout Contract

- One durable closeout may belong to one closed Session. Creation is explicit;
  closing a Session, navigating, resting Characters, publishing an article,
  changing Combat, or recording an external receipt never creates, resolves,
  completes, or prunes a closeout.
- A closeout is `open` or `completed` and owns six ordered items: table notes,
  Character rests, rewards and boons, encounter disposition, Session article
  publication, and external archive acknowledgement. Item state is `pending`,
  `complete`, `not_applicable`, or `table_managed`; the external-archive item
  accepts only `pending` or `table_managed`.
- Optional item notes normalize newlines and outer whitespace, reject NUL, and
  are limited to 500 Unicode characters and 2,000 UTF-8 bytes. No note text or
  digest enters audit metadata. External-archive notes containing HTTP(S) URL
  markers are rejected.
- The checklist names the encounter task **End or save the encounter** and
  labels editable notes as private and optional. A rejected over-limit note
  shows both limits beside the affected item.
- First open creates all six pending items at revision 1. Duplicate open is an
  idempotent read of the existing record, including a completed record; it
  does not write, reopen, audit, or change revision/timestamps.
- Item changes require the current aggregate revision and an open closeout.
  Exact no-ops do not write or audit. Completion is explicit and requires all
  six items to be non-pending. Completed records reject edits until an explicit
  current-revision reopen, which retains item state.
- Reads require effective Campaign Content and Session management access. A
  qualifying manager may read under View As, while every mutation rejects View
  As/read-only state and requires the real authenticated actor. Authorization
  occurs before payload parsing and Session/closeout reads.
- Browser reads use the dedicated `session_closeout_read_browser` route-policy
  profile and real-actor mutations use
  `session_closeout_mutation_browser`. The Manager Tools hub remains
  record-lazy. Detail owner links navigate to the stored Session log,
  Character roster, Combat DM controls, or DM Content Player Wiki only when
  their existing access/capability gates permit; they never perform those
  workflows' mutations or resolve an item automatically.
- Stock Closeouts hub and detail reads share the current manager access and
  selected campaign graph within one read snapshot. Configured closeout or
  Session readers use ordinary document rendering. Opening a closeout
  rechecks current credential, Campaign Content and Session authority after
  reserving the write.
- Mutations use campaign-confined `BEGIN IMMEDIATE` transactions, revision
  guards, and atomic audit writes. Closeout-only changes do not bump the live
  Session polling revision. Audit records identifiers, transitions, bounded
  counts, and note-presence/change booleans, never note content.
- Ordinary `delete_session_log()` refuses when a closeout exists. The distinct
  confirmed service operation requires the current closeout revision and
  atomically deletes its items and aggregate, then the owning closed Session
  history, with the existing single live-revision bump and one audit event.
  The acknowledged browser-only closeout deletion route is its sole caller;
  no API route invokes it.
- **Close this session?** shows the start time and explains the effect on
  player chat. The two log deletion confirmations explain which history is
  removed and where to find the revealed handouts after deletion. Each of
  these three confirmations has one Cancel in both browser modes.
- Migration `0013_campaign_session_closeouts` creates the aggregate and item
  tables without backfill. Actor references use `ON DELETE SET NULL`; items
  cascade with their closeout, while the owning Session relationship restricts
  implicit deletion. Both tables are private `session_history` in campaign
  package and cutover exports, including actor-account closure, and survive the
  verified v3 backup and restore contract.

## Session Article Contract

- Session article store creation modes are Manual, Upload, and Lookup.
- Upload mode accepts UTF-8 `.md` or `.markdown` files and can attach separately uploaded referenced images from frontmatter, Markdown images, or Obsidian embeds.
- Lookup mode lazily searches visible published wiki pages plus accessible Systems entries and stages a revealable snapshot.
- In activated committed-source mode, pulling a visible published wiki page stages its selected committed body (or summary) and an image only when the exact selected revision has a proved managed image BLOB. A nonmanaged legacy page image is omitted, with a notice on Session DM, DM Content, and JSON API success; its file bytes are not read for the pull. An image-only legacy page is refused before the Session article write, with guidance to convert the page image to managed form or create a manual article with a separate upload. Closed never-activated mode retains its file-backed page-image copy behavior. Managed image proof failures still refuse the pull.
- The article-source lookup on Session DM and DM Content clears the selection as
  soon as the query changes. A result becomes selectable only while its search
  is current. A short or empty query leaves the source selection disabled.
- Staged articles are hidden from wiki/search until converted or saved through the Player Wiki editor.
- The versioned article image read shares checked campaign access with the
  selected article's audience lookup. Managers can read staged images, and
  other Session viewers can read an image only after reveal in the active
  Session. Authorization and the image read use one snapshot.
- DMs/admins can update unrevealed staged article title, body, image alt/caption, or replacement image from Session DM or DM Content -> `Staged Articles`. Each edit carries the original article conflict baseline; title, body, image and image metadata commit together. An unchanged save leaves the article unchanged. A stale, revealed, or deleted article refuses the edit. Native and enhanced forms retain entered drafts after refusal, and replacement files must be selected again. When a response leaves the outcome uncertain, refresh the committed article before another edit.
- Revealed session articles render into the session chat feed and remain visible in stored DM chat logs.
- Session article conversion shows publish settings beside the preview above 900 px and above the preview at narrower widths. Links move focus between settings and preview while retaining the form draft. The publication outcome appears immediately before Publish to wiki.
- One-shot conversion prepares sanitized mirrored Markdown with stable provenance
  `source_ref: session-article:<campaign>:<article-id>`. A keyed in-process
  source lock plus finalized page provenance and active prepared-or-conflict
  journal provenance prevents converting the same source twice, including
  after process restart. Valid unrelated provenance does not block conversion;
  malformed or untrusted private recovery payload fails closed with a repair
  error and is not disclosed.
- Destination creation is decided transactionally with the Player Wiki journal.
  A concurrent one-shot or editor promotion has one winner; the loser does not
  overwrite the page or leave an orphaned image. The optional Session article
  image is validated, converted to a protected campaign asset, and remains
  readable after the source article is deleted. Only a losing or otherwise
  uncommitted prepared image is cleaned up.
- Conversion uses Player Wiki forward reconciliation across Markdown, the
  optional image, SQLite, and repository refresh; it does not claim
  cross-filesystem/database atomicity. A refresh failure remains retryable as
  `repository_pending`. If the later live-revision bump fails, the committed
  page and image remain readable; if response generation fails after the bump,
  the revision has advanced exactly once. Normal success also advances the live
  revision exactly once.
- Immediately visible conversions redirect to the player-readable wiki page.
  Future-reveal conversions return to a receipt showing the scheduled session,
  current session, and a link for managers with access to the Wiki editor.
  Players receive 404 until the campaign reaches the reveal session.
  The one-shot path emits no browser
  `campaign_wiki_page_created` audit, while promotion through the Player Wiki
  editor retains that audit. Existing manager authorization, CSRF, validation,
  submitted-form preservation, route, and redirect behavior is
  unchanged.

## Live Update Contract

- Session pages use lightweight polling and server-rendered or JSON-backed partial refreshes rather than websockets.
- Ordinary signed-in player polls use one checked campaign access observation
  for route admission and the revision and view-token checks. The short read
  snapshot also checks the current credential and membership. It closes before
  rendering the response templates. The active player interval is three seconds.
- A stock browser can identify its mounted composer on a conditional player
  poll. When the active Session and view token still match, the same snapshot
  prepares the authorized chat window and status. For revealed handouts it
  reads the referenced articles and image labels and uses the current committed
  Wiki pages to resolve visible links. The response keeps the mounted composer
  and its draft. Unsupported handouts, a replaced Session, different permissions
  or preferences, and forced refreshes use the complete response.
- Changed DM polls and full manager replies use a manager-only context scope.
  They obtain the active chat-entry count from
  the authorized aggregate query without listing or presenting message bodies
  or rendering player chat/composer fragments. Status, controls, all staged and
  revealed articles, closed-log summaries and manager tokens remain complete.
  Player responses and lazy DM task fragments retain their existing scopes;
  matching revision/view-token polls still bypass projection and rendering.
- Begin, Reveal and Close verify the current manager and credential inside
  their write reservation. A stock DM browser on Tools or Staged can request
  a compact Begin or Reveal reply. The server verifies the committed Session
  and action in a separate read, then returns current status and the visible
  pane. A later poll reconciles the manager projection. Validation and older
  clients use the full response. Close redirects to the stored Session log.
- The DM browser establishes a manager projection token during a complete
  poll. A matching token allows a chat change to return current Session
  status and its chat count. The article, controls and log panes stay
  mounted. A cold or forced request, manager change, current access change,
  or unproved token uses the full response. Campaign publication, Systems
  and visibility changes are observed separately from the live revision.
- Full manager rendering still uses image contents for article write
  preconditions. Chat-only status polling reads no article images.
  Stored Session logs use image labels and fetch actual images through
  the existing image route.
- The player Session view and changed responses show the latest 24
  visible entries in the viewer's selected order. Their status displays the
  size of the live window when older entries exist. The optional browser
  chat poll reads the same window in one snapshot, including its history
  link and revealed handouts. Its cursor covers the current viewer, posting
  permission, chat order, active Session, visible rows, handout text and image
  labels, and visible Wiki links used to render the handouts. It does not
  fetch the image files. A matching cursor skips rendering. Unsupported
  sources, a replaced Session, or unavailable proof use the ordinary native
  refresh, and the browser still makes a periodic native read.
- The stock standalone Session document starts with its selected pane.
  Live chat prepares its visible entries and composer. The DM document
  prepares its selected task. The existing fragment links load the other
  pane on first use, and mounted panes retain their local drafts. Native
  links open the selected document when scripting is unavailable. If an
  initial fragment fails, the current pane stays open and offers a link to
  the full document. The complete manager poll still covers all of its
  negotiated regions.
- Play and standalone Session put the composer beside the scrollable chat feed
  when both panels fit. Where they stack, the feed uses a shorter scrollable
  region ahead of the composer. Posting users can
  reach the composer from Write a message at the chat heading. Live updates
  keep a visible message in place while it remains in the live window. At the
  newest edge the feed follows incoming entries.
- Chat history opens in a labeled new tab. The page offers pagination
  above and below the entries and includes revealed articles from the current
  Session.
  Each older-page anchor must belong to that Session and be visible to the
  effective viewer. History rechecks the current sign-in and reads campaign
  data without running mirror recovery. The owned history snapshot can
  share its verified campaign facts across scope checks and use the current
  selected campaign graph for article links and the document shell. An
  unavailable history request returns a private 404. Once the viewer's
  current Session access is verified, the 404 offers Return to Session.
  Closing the Session ends player history access, and DMs retain their
  stored Session logs.
- The shared root-scoped async-read policy in
  `player_wiki/templates/_live_ui_helper.html` owns one in-flight safe read per
  live root, a 30-second read timeout, hidden/offline/pane-hidden cancellation,
  and the visible/online resume path. Safe-read errors back off from the
  surface idle interval with exponential delay capped at 30 seconds; the
  visible `Retry live update` control performs one explicit safe refresh.
  Phase 8 does not change those timing, retry, or pause contracts.
- The R15 local source candidate reserves a live root for each admitted
  mutation, supersedes its prior safe read and queued replacement HTML,
  including the staged editor's deferred queue, and blocks new safe reads
  until mutation cleanup. Shared Session polling responses are checked before
  HTTP permission/error effects and again after JSON parsing, before metadata
  or HTML application.
  Mounted drafts, files and focus remain protected; fresh deferred fragments
  survive read settlement and can flush after protection ends. Every mutation
  outcome releases root ownership in cleanup, without mutation replay or a
  change to timing, backoff, recovery, or native form fallbacks. This contract
  has no runtime/browser or deployed-main acceptance claim. Separate shell
  lazy-navigation requests retain their existing request-identity policy and
  are outside this polling supersession boundary.
- In accepted local-only Phase 8, `changed: false` clears the error state
  without replacing DOM or announcing an update. A changed response performs
  one synchronous successful-read status settlement and supplies a deferred
  replacement result containing only roots that were actually written.
  Session records status, chat, composer, controls, staged, revealed, and logs
  in that semantic order immediately after each write. For the staged editor,
  `replaceHtml(...)` counts as a write only when its result has
  `.applied === true`; the direct fallback counts its root immediately after
  assigning `innerHTML`.
- Exact update-announcement visibility is evaluated only in the existing
  `requestAnimationFrame`. A replacement root must be an `HTMLElement`, not
  have `hidden`, have no `[hidden]` ancestor, and have at least one client rect;
  the enclosing live root must additionally pass `!document.hidden`,
  `!root.hidden`, no `[hidden]` ancestor, and at least one client rect. The
  announcement frame rejects a superseded announcement sequence before it
  evaluates those predicates.
- `Session updated.` is not announced for unchanged, no-write, hidden,
  detached, superseded, poll-error, offline, or no-visible-root outcomes.
  Existing poll-error/offline status announcements remain distinct, and the
  established revision-conflict message and retry behavior are preserved.
- Session timings are active/idle `3000/6000 ms` for Player Session and
  Session Character, and `2000/5000 ms` for Session DM, with a `30000 ms`
  idle threshold and read timeout. Successful active Player Session polls
  schedule from the previous request start, with at most one poll in flight.
  `session-live.js` owns polling, response
  application, retry/status state, and pause/resume; `session-shell.js` owns
  History API pane navigation, lazy fragment loading, retained/stale pane
  activation, and canonical full-GET fallback. Shell navigation does not own
  polling, and polling does not replace the shell's real-link/no-JavaScript
  fallback.
- Live roots are paused while hidden where applicable. Polling continues at the existing cadence while an individual fragment has a draft, focus, or selected file: that fragment is deferred and unaffected fragments still advance. The latest deferred content catches up when protection ends, preserving focus and selection, scroll anchors, previews, disclosure state, and permission-loss handling.
- During enhanced composer submission, the existing request-in-flight state sets form `aria-busy` and disables submit controls without mounting the full-page or live loader. Validation preserves the mounted composer. HTTP `503` and network failures restore controls and retain its state without claiming success, failure, rollback, or a safe mutation retry; native no-JavaScript POST remains available. This changes no Session route, API response schema, authorization or View As rule, CSRF/CSP/no-store behavior, polling ownership, mutation/audit behavior, or event ordering.
- Safe Session fragment GET failures can fall back to the canonical full GET,
  and safe live reads may back off and retry. A response that leaves a mutation
  outcome ambiguous instead directs the user to refresh and search current
  state before repeating the action and is never blindly retried. Phase 8
  retains the explicit revision-conflict message on its owning workflow and
  does not change mutation retry, route/API/method or payload schema,
  authorization/View As/CSRF, storage, polling cadence/retry/timeout,
  request-token/header, or no-JavaScript behavior. Private-journal and durable
  write-outcome presentation remain deferred without a phase assignment.
- Player Session polling should preserve the viewport while a user is reading older chat messages.
- The retained DM workflow panes preserve staged-article edit drafts and files,
  open details, Prepare handout mode/search/upload/manual drafts, focus, selected
  log state, and viewport anchors across live polling, stale-on-activation
  refreshes, and Session-shell pane switches.
- DM staged/revealed article details should preserve open state across live polling and async mutation rerenders.
- Revision values, view tokens, and state revisions are implementation details; do not render user-facing `Revision` or `Live revision` counters.

## Current Tests Or Verification

- Session changes usually need focused route tests, browser checks, or direct API checks around lifecycle, staged/revealed articles, image handling, chat/log behavior, Session Character, and rerender stability.
- The independently accepted 9B Repair C1 candidate froze tree
  `2c68cc9a93d75bc1b7bae4c9de127506a22b1a2c` over base commit
  `00de9611d5993eda5cce9bc5ff8dd6ec93526b11`. Its single decisive split
  candidate gate passed 6,614 Linux tests with three intentional skips and 55
  deselected, plus 55 Windows-host tests with 429 deselected and zero failures.
  Canonical Linux real-browser evidence used Chromium 149.0.7827.55 and
  Playwright 1.61.0. The accepted repair changed
  only the maintained CSRF source inventory; all 9B production bytes were
  identical to rejected C0 tree
  `8f1ff2dc9f35b5c31849dd5c09625a5998bc8de8`. No deployment, live closeout,
  Session content, or database write occurred.
- The accepted 9A Repair C1 candidate froze tree
  `550008e001b6f824bc1c501e50e0c9f3d0edafd1` over split-gate base
  `c4172ed0d7ab79ebc9f48402b3ed2299997675c0`. Its one decisive composite
  passed 6,604 Linux tests with three intentional skips and 55 Windows-host
  tests with zero failures. The strict-browser repair changed only its test
  harness; Session runtime JavaScript remained byte-identical. No deployment,
  hosted migration, live closeout, content, or database write occurred.
- The June 25, 2026 browser pass covers inactive/active Session chat
  presentation, the Session DM presentation then in place, character picker placement,
  specific-player labels without email, player-chat viewport preservation
  during polling, and DM staged-editor state/focus/viewport preservation during
  polling.
- Slice 4.3 verification covers immediate and future real-browser conversion,
  source/destination races, restart-visible provenance, malformed-payload
  refusal, optional-image cleanup and retention, reconciliation refresh faults,
  revision/response faults, audit separation, and preserved route/form/security
  contracts.
- Phase 5 focused coverage in `tests/test_campaign_session_page.py`,
  `tests/test_character_read_shell_browser.py`, and `tests/test_static_assets.py`
  covers composer feedback, Session Character dialog initialization and
  fallbacks, clear-revealed confirmation, async replacement, focus/draft/
  viewport preservation, native CSRF/no-JavaScript behavior, and Session/
  Combat ownership boundaries. Those slices were independently accepted and
  assembled into final Phase 5 candidate `8766292816f2f91f10085f09f2e372651545eced`.
- Slice 6.4 coverage in `tests/test_campaign_session_page.py` and
  `tests/test_static_assets.py` checks the five-key route and access matrix,
  normalization redirects, lazy retained panes, stale-on-activation refresh,
  History and no-JavaScript fallbacks, retained workflow state, shared
  root-scoped safe-read timeout/backoff/pause/resume/retry behavior, unchanged
  short-circuit responses, and ambiguous-mutation guidance. The exact deployed
  Phase 6 runtime/test trees above passed the CPython 3.12.12 canonical suite
  with 4,789 passed, 25 skipped, and 0 failed. The Tools-only lightweight
  passive-score projection remains covered by
  `tests/test_session_passive_score_containment.py`. Named local anchors
  include `test_shared_live_async_policy_and_session_adoption_are_root_scoped`,
  `test_browser_shared_live_async_policy_backoff_conflict_and_mutation_state`,
  `test_browser_session_safe_read_policy_recovers_pauses_and_retains_mounted_state`,
  and the Session unchanged-response checks in
  `tests/test_campaign_session_page.py`.
- Phase 8 coverage in `tests/test_static_assets.py` and
  `tests/test_campaign_session_page.py` checks the single synchronous
  successful-read status settlement, deferred exact visibility predicates,
  actual-write root order, the staged helper's `.applied` refusal path, visible
  and hidden/detached replacements, unchanged/no-write/superseded outcomes, and
  preserved poll-error/offline/revision-conflict behavior. The frozen exact
  local candidate suite collected 5,039 tests, passed 5,007, skipped 32, and
  had zero failures or errors. Its final exact-candidate comparison was waived
  after zero-sample runner failures and provides no exact-candidate
  performance credit. The earlier Phase 4 versus `af3f122e` ratio
  `1.1444007858546168` remains historical support only.
- The independently accepted Character Read Performance package is anchored in
  [Characters Overview](characters-overview.md#current-tests-or-verification).
  Its verifier replay measured ordinary Session fragment and unchanged Session
  polling server-p95 improvements of `21.095%` and `15.174%` against the exact
  predecessor run. Under overload, every Session Character fragment succeeded
  at `56.583 ms` request p95 while readiness, liveness, and campaign access
  also succeeded. These sanitized local-host results remain distinct from the
  later `v235` production observation. In the sanitized live window, the one
  Session Character document request completed below the `750 ms` slow-log
  threshold with zero `5xx`, busy `503`, request exception, SQLite busy/locked,
  OOM/crash, or unexpected-restart signal. Because it stayed below that
  threshold, query count and response bytes were unavailable. The result was
  materially favorable to the incident baseline but does not establish
  causality, production-wide performance, or a natural group-load result.
- The independently verified Phase 5 complete suite collected 4,674 tests:
  4,649 passed, 25 expected skips, and none failed, errored, or xfailed. The
  accepted candidate was pushed on `main` and deployed as historical Fly
  release `225`, superseded by Phase 6 release `v229`.

## Known Limits

- No Session-specific anti-jumpiness items are currently open after the June 25, 2026 browser verification pass. Cross-surface refresh work should use the owning current-state doc and backlog.

## Related Backlog

- `.local/roadmaps/session-backlog.md`
- `.local/roadmaps/dm-content-backlog.md`
- `.local/roadmaps/publishing-backlog.md`

## Source Pointers

- Primary Slice 4.3 sources and focused tests:
  `player_wiki/session_article_publisher.py`,
  `player_wiki/publishing_mutations.py`,
  `player_wiki/player_wiki_reconciliation.py`,
  `player_wiki/session_routes.py`,
  `tests/test_campaign_session_page.py`,
  `tests/test_dm_content_player_wiki.py`, and
  `tests/test_player_wiki_reconciliation.py`.
- `player_wiki/campaign_session_store.py`
- `player_wiki/campaign_session_service.py`
- `player_wiki/session_projection.py`
- `player_wiki/session_routes.py`
- `player_wiki/session_closeout_routes.py`
- `player_wiki/session_closeout_presenter.py`
- `player_wiki/session_api_routes.py`
- `player_wiki/live_presenter.py`
- `player_wiki/app.py`
- `player_wiki/api.py`
- `player_wiki/session_source_presenter.py`
- `player_wiki/templates/session.html`
- `player_wiki/templates/session_dm.html`
- `player_wiki/templates/session_log.html`
- `player_wiki/templates/session_closeouts.html`
- `player_wiki/templates/session_closeout.html`
- `player_wiki/templates/_session_composer_card.html`
- `player_wiki/templates/_session_revealed_articles_card.html`
- `player_wiki/templates/_destructive_confirmation.html`
- `player_wiki/static/session-live.js`
- `player_wiki/static/session-shell.js`
- `player_wiki/templates/_live_ui_helper.html`
- `player_wiki/static/presentation-controller.js`
- `player_wiki/templates/_session_character_panel.html`
- `player_wiki/templates/_session_character_dnd_workspace.html`
- `player_wiki/templates/_combat_workspace_scripts.html`

### Re-selecting the mounted Character section

Choosing the already mounted Session Character section cancels any pending
Character safe read and clears its busy marker. The mounted panel, fields,
focus and viewport stay in place; a delayed response for an older section
cannot replace that latest choice. This no-op selection adds no fetch, history
entry or state write and does not interrupt the mutation queue.

### Optional prepared Play Character comparison cards

Play Abilities and Skills can use the signed Quick projection for ability
scores, saving throws, skills and proficiencies. The reader applies the same
live-state checks and supported overlays as Quick. The full-sheet link opens
Quick at the matching section. If the selected prepared baseline is missing,
the pane can still use the ordinary Character read.

A DM's explicit Play comparison can reuse each eligible prepared card while
the selected pane uses its current read. The authorized roster governs
selection, visibility and card order.
Each adopted card uses signed current metadata and a detached live overlay.
The response closes with fresh token, live-state and access checks. A ready
header on a mixed response describes the prepared comparison cards consumed.

Cards with missing, stale or unsupported data use their ordinary numeric
producer. The ordinary chooser remains a directory. Manage, rest, draft,
Combat-linked, custom-presenter and ambient-transaction paths retain the
ordinary read. A failed closing freshness check after any card was consumed
returns the unavailable, no-store response.

An ordinary Play Personal pane can use the current signed Character header
and render the saved physical description and background from live state.
It uses the prepared campaign's verified visible link index and the same
Markdown renderer. The pane and any comparison cards carry fresh access and
state checks. Personal comparison uses this path when every visible card is
enrolled and the selected pane is ready. Unready secondary cards retain their
identity and place in the roster and show that details are awaiting
preparation. An unavailable selected pane or an unenrolled comparison
Character uses the ordinary pane and its per-card fallback.

After an ordinary coin balance edit, comparison can keep a card ready from
its signed prepared data while the worker refreshes the whole sheet. It
checks the current state, exact Character source and history inputs, and
the current live revision. The same proof can keep the selected Overview
or Personal pane ready during comparison. Inventory still follows its own
currency refresh rules. A Character with an older artifact lacking the
comparison proof keeps the previous fallback until preparation publishes
the new proof.
