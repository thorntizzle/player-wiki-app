# DM Content

Last updated: 2026-09-28

## Owns

- DM-facing Statblocks, Player Wiki management, Systems management lane, Staged Articles, Conditions, and their handoffs into combat, publishing, and live Session workflows.

## Current User-Facing Behavior

- DM Content is a campaign page with default `dm` visibility.
- Current lanes are `Statblocks`, `Player Wiki`, `Systems`, `Staged Articles`, and `Conditions`.
- The compatibility `/dm-content` entry still defaults to the statblock lane.
- Each lane opens with its task heading and marks the current link in the lane
  navigation. Managers can jump directly to the saved DM Content visibility
  setting. Combat and Session handoff notes sit beside the relevant actions.
- Navigation badges count inactive statblocks, Conditions and Staged Articles
  without loading their Markdown. The active lane reads its own detail rows,
  and the staged list supplies its own badge count. Player Wiki removal checks
  use Session article provenance without article bodies.
- DM Content library and Wiki editor reads can share a verified campaign page
  and configuration observation within the request. Each lane still checks
  its own permissions. The Systems lane retains its separate catalog read.
  Stock Player Wiki reads filter and order verified page metadata before
  loading the displayed cards. Removal guidance checks campaign-wide links,
  Character references, and Session provenance for the displayed targets.
- The versioned DM Content summary, page list and selected-page read reuse
  checked campaign access in a read snapshot. The list still returns every
  eligible management record and current repair warning. Selected-page reads
  load that record and check its removal guidance against the full reference
  inventory. Configured providers retain ordinary rendering.
- Statblock upload and the Statblock, Condition, and Staged Article edit forms
  share verified campaign facts during access checks and error recovery.
  Failed forms retain the submitted values and return privately. On stock
  readers, recovery shows the upload form or the affected record with a link
  back to the library. A rejected staged draft can open the current saved
  version in a separate tab. Write validation still checks the submitted
  revision, and file inputs must be selected again after a rejected upload.
- Player Wiki management searches the full catalog and displays up to 30
  results per page, newest updates first. Returning from an editor or saved
  preview preserves the search and result page. Removal checks still consider
  references from across the campaign.
- Flask covers statblock and condition management, staged-article prep, Player
  Wiki management, image uploads, and Systems management. DM Content owns the
  Player Wiki management surface and its route policy. The publishing module
  owns edit, saved-preview, Session-article prefill, create, update,
  unpublish/archive, and checked-delete routes. `player_wiki/dm_content_routes.py`
  owns the six statblock and condition upload/create, update, and delete mutations.

## Lane Contracts

- Statblocks accepts UTF-8 `.md` or `.markdown` uploads and can edit stored source Markdown body/subsection labels. The parser uses frontmatter `title`/`name`, then first non-generic heading, then `Name:`, then filename. The DM Content service and store persist statblock bodies and parsed fields in SQLite only; these routes do not retain the upload or create mirrored Markdown. A subsection change preserves the saved statblock text and parsed values. Replacing the submitted Markdown recalculates combat values from that text and any supplied frontmatter.
- The browser upload form shows the required Hit Points and Speed lines and a
  Markdown example with optional Armor Class and Dexterity. If the upload is
  rejected, the form keeps the entered group, shows the reason, and prompts the
  DM to select the file again after correcting it.
- The Statblock library filters saved cards by title or group without a page
  reload. Matching groups open automatically, and clearing the filter restores
  the prior group state. Use View statblock text or Edit statblock source to
  open that statblock's saved Markdown. These links work without JavaScript.
  With an editor open, preview and other editor links open in a new tab so
  the draft stays available. With JavaScript the filter carries over between
  details and the library, including after a save.
  Upload a statblock opens the native form above the library. It opens
  automatically for an empty library or upload validation.
- A stale browser edit returns a private recovery copy of the submitted group
  and Markdown. Compare it with the saved version and open the current editor
  in a new tab to apply the intended changes. If the statblock was deleted,
  the recovery page keeps a copy of the draft.
- Statblock and Condition library cards name the item and its Combat consequence
  before deletion. Both use a confirmation dialog with a native disclosure
  fallback. Cancel returns to the item. Browser deletes require confirmation,
  and the JSON delete routes retain their existing contract.
- Player Wiki preserves unknown frontmatter and blocks unsafe hard delete
  through the shared removal-safety rules. Browser create, update, and
  unpublish route sanitized mirrored-Markdown, optional changed-image, SQLite
  read-model, browser-audit, and repository-refresh work through the durable
  `player_wiki_reconciliation` coordinator. Its private recovery journal is
  not exposed in DM Content, APIs, logs, audits, or ordinary page reads. The
  publishing-owned management handlers use the supported bare Flask
  endpoint identifiers rather than Blueprint-namespaced identifiers. The page
  editor section choices include `Bestiary` for encountered-enemy or monster
  articles.
- The Player Wiki lane now leads with search and recently updated pages before
  its result list. Unfiltered pages use descending `updated_at` ordering with
  stable title and page-reference ties; matching searches retain the query and
  use a `Search results` state, while no-match searches use an explicit empty
  state. The native details-based editor follows search, precedes results,
  and is closed by default. It opens for
  edit, Session prefill, retained submitted validation/error state, and
  advanced-field state when required. Primary authoring fields stay visible.
  Page metadata and Page image open separately, with related short fields
  sharing a row where width permits. Validation opens any affected optional
  group. Publication and reveal timing sit
  beside Save, with a summary of draft, visible-now, or scheduled result.
  Ordinary new pages and Session-article editor prefills start unpublished;
  edits retain the existing publication state, and managers can publish a
  saved draft later. Manager search/list and edit views include drafts; player
  lists, search, and direct detail do not reveal them. The native form remains
  usable without JavaScript. Direct GETs, editor anchors, and the staged
  Session handoff remain intact.
- Opening a saved page from Wiki search keeps the query through editor
  saves, recovery, and saved previews. **Back to search results** returns to
  the selected page when the editor lists a matching card, or to the results
  heading. The recovery page opens the submitted form directly and keeps the
  search and page link. A stale edit returns a private
  409 with a copy of the draft and a link to the current saved editor when the
  page still exists. A validation error retains the submitted generation for
  a corrected retry. Opening the library or saved editor restores the normal
  publication and removal guidance.
- The Wiki editor opens saved unpublished or scheduled pages in a separate
  read-only preview tab. The preview uses the manager's DM Content access,
  normal Wiki formatting, player-visible link resolution, and the existing
  asset route. It reads the saved page and leaves unsaved edits in the editor.
- Search and **New Wiki page** sit at the top of the Player Wiki management
  list. The new page editor links to staged Session articles. **Archive and delete help**
  explains Markdown retention and says to refresh or search the current page list
  before repeating an action whose result could not be confirmed. It coexists
  with known validation feedback, makes no success, failure, rollback, repair,
  or safe-retry claim, and exposes no private journal, blind retry, or repair
  surface.
- Browser checked-delete retains its existing content-manager authorization,
  CSRF, explicit confirmation, reference-blocker refusal, flash/redirect, and
  status behavior. A successful delete now completes through the private
  deletion journal and records exactly one
  `campaign_wiki_page_deleted` browser audit; page assets are retained.
- **Archive page** is the lane's normal removal action and hides a
  page without deleting its Markdown or page record. Each published-page card
  presents a named confirmation with Cancel and a native no-JavaScript disclosure
  fallback, explaining immediate loss of player access or cancellation of a
  scheduled reveal. After archiving, the lane keeps the result page and any
  search that still matches the card. On later pages it returns to the results
  heading because archiving can reorder the card. Blocked pages show exact
  blockers without any hard-delete disclosure, form, acknowledgement,
  button, or disabled substitute. Only a currently unreferenced safe page shows
  a closed native hard-delete exception disclosure naming the exact title and
  `.md` page reference, permanent removal of the file and Player Wiki entry,
  browser irreversibility, and retained unchanged campaign assets. The existing
  CSRF POST requires `confirm_delete=1`; browser presentation and submission do
  not expose `force`. Removal policy, blocker graph, transport, persistence,
  authorization, status, audit, and asset-retention behavior are unchanged.
- These Player Wiki presentation statements for Phase 7 Slices 7.1 through 7.3
  were independently accepted at
  `a704e5f9090e60fc16ae47f7843e7392ee177e6c` and are included in pushed
  `main`: at that review, local `main` and `origin/main` tracking ref were both
  `b18bc6e9b85946844487b060309f4a834b10c2ea`. They are not part of the
  retained deployed-runtime evidence and are not claimed as deployed or live.
  The slices performed no content or database writes.
- Frozen Phase 8 release base
  `0f144e51a6a00dd74b005cbf7a19af5acd720be9`, tree and index
  `f989201a91e46bd0c75ed829b5957d5fd88d4294`, also contains those Phase 7
  presentation contracts and pushed `main`'s later legacy Player Wiki URL
  contract. At that review it was a local-only head; local `main` and
  `origin/main` were
  `b18bc6e9b85946844487b060309f4a834b10c2ea`. The independent
  exact-candidate suite collected 5,039 tests, passed 5,007, skipped 32, and had
  zero failures or errors in one invocation. The final exact-candidate
  comparison is `WAIVED_BY_OPERATOR_RUNNER_FAILURE`, with program credit
  `NONE` and operator-accepted residual unmeasured-regression risk; the runner
  failures support no product or performance inference. The accepted Phase 4
  versus `af3f122e` comparison remains historical support only. See
  [Phase 8 Local Candidate And Release Boundary](ops-deploy.md#phase-8-local-candidate-and-release-boundary).
  This qualification does not make the candidate `main`, pushed, deployed, or
  live and adds no DM Content route, API, method, authorization, CSRF, storage,
  content, or database write.
- Player Wiki creation with a nonblank `source_session_article_id` requires Session-manager authority before the source is looked up or any mutation-side-effect code runs. Unauthorized valid and nonexistent source IDs both return the same 403; blank or absent source IDs do not add the Session-manager requirement.
- Systems separates Source Enablement, Entry Overrides, Custom Entries, Shared Source Imports, and Import-Run History.
- Staged Articles opens with the Session reveal queue. Preparation sits beside
  it at wide desktop widths and below it in a split screen. The opening links
  jump to either section, and moving between sections retains the form draft.
- Staged Articles and Session DM use the same article lookup controller.
  Changing the query clears and disables the old choice immediately. Only the
  current request can fill the select. Exact titles appear first among returned
  matches. With multiple matches, choose a source before staging. The selected
  source appears beside Save. Draft title, body and uploads stay in their own
  form controls.
- Staged Articles and Session DM share the staged-article file picker for
  upload and replacement-image fields. Enter or Space opens the chooser.
  Dropping files selects the first file and updates its field label. DM
  Content binds the rendered page once. Session binds newly loaded regions
  and refreshes the label after a successful Article store form reset.
- Staged Articles writes directly into the Session DM staged article queue. Editing an unrevealed article requires its original conflict baseline and commits text, image, and metadata together; stale/revealed/deleted edits are refused without replacing the draft. File inputs require reselection after a refusal. Reveal timing and revealed-article management remain on Session DM.
- DM Content starts with the staged queue's titles and save times. **Open article**
  loads the selected draft, protected image and current edit token. It works
  without JavaScript. With a draft open, other articles open in a new tab.
  **Open in Player Wiki editor** opens the prefilled private draft with a link
  back to the Wiki library.
- Each staged article has a named Delete confirmation showing its title and ID.
  It explains that deletion removes the prep-queue article and stored image
  while any published Player Wiki copy remains available. Cancel and a native
  no-JavaScript POST disclosure use the existing DM Content redirect flow.
  The browser form submits the displayed ID, staged state, and content/image
  token. The Session service verifies all three under its delete transaction;
  a stale, malformed, missing, revealed, or deleted article refuses without
  deletion or revision change and asks the manager to refresh and compare.
- Conditions creates, edits, and deletes SQLite-backed custom combat condition definitions, which augment the built-in DND-5E condition list by name. The six statblock/condition mutation routes retain their supported bare Flask endpoint identifiers through an explicit compatibility registration layer, with exactly one registered rule per method/path.
- The Conditions lane opens on saved definitions. New condition expands the
  create form and opens automatically for an empty library or after a rejected
  creation.
  Creating or updating a custom condition reads only the campaign's existing Condition IDs and names
  for the uniqueness check inside the same write transaction. Case, punctuation and spaces use the
  existing normalized comparison. An API edit that omits a field keeps the value read inside
  that transaction. Existing catalog rows stay readable, and managers can rename them to an
  available name or delete them.
  Browser edits carry the saved Condition version and check it inside the same
  transaction. A stale edit returns a private 409 with a separate copy of
  the draft so the manager can compare it with the saved Condition before
  copying in changes.

## Cross-Surface Handoffs

- Statblocks populate the DM-side combat NPC picker. Seeding copies the creation-time combat values, resource counters, and statblock source identity into the new combatant. Later source edits leave that snapshot and the Combat revision intact. Play Combat links to the selected NPC's statblock and encounter controls in Play NPCs. The controls remain available if the statblock is deleted. Compatibility DM Combat detail resolves the current source and has its own unavailable-source fallback.
- Custom conditions are name-only suggestions in the Combat picker. Active Combat conditions do not retain a definition identity, so renaming or deleting a definition changes future picker options without rewriting existing active-condition rows or bumping the Combat revision.
- Staged articles can be edited before reveal or conversion. Open in Player Wiki
  editor lands at the prefilled editor and identifies the initial private draft.
  Page metadata and image details start collapsed. The submit label follows
  the selected outcome with Save draft, Schedule for session N, or Publish now.
  Without JavaScript, Save Wiki page submits the same fields and the adjacent
  text explains the outcomes. Direct Session conversion shows the article
  preview and its reveal outcome before the Publish action.
- The conversion receipt and Player Wiki list use the same publication status. The receipt includes the current session and links to the saved scheduled or unpublished page editor for authorized managers. When the page becomes visible, the receipt offers the published page to readers with Wiki access.
- New Player Wiki image uploads and copied session-article images use unique immutable campaign asset refs under `wiki-managed/v1/`; previously published `wiki-pages/` refs remain readable under their legacy access rule.
- Systems source policy and custom entries affect Systems browsing and downstream character/combat links.

## Current Tests Or Verification

- DM Content changes usually need focused route/API tests around the touched lane, plus combat/publishing/session checks when a handoff changes.
- Phase 7 Slices 7.1 through 7.3 have focused Flask assertions for Player Wiki
  ordering/search, editor state and native form/deep-link behavior, static
  outcome guidance, nested fields, absence of draft-preview/force controls, and
  safe-removal presentation, plus Chromium matrices for the native workflow and
  safe removal. Their original slice evidence did not include a complete test
  suite; the frozen exact local Phase 8 candidate suite collected 5,039 tests,
  passed 5,007, skipped 32, and had zero failures or errors.

## Known Limits

- Some advanced session-article prefill/promotion and automatic WebP conversion behavior remains browser-first rather than raw API-first.

## Related Backlog

- `.local/roadmaps/dm-content-backlog.md`
- `.local/roadmaps/publishing-backlog.md`
- `.local/roadmaps/systems-backlog.md`
- `.local/roadmaps/session-backlog.md`
- `.local/roadmaps/combat-backlog.md`

## Source Pointers

- `player_wiki/campaign_dm_content_store.py`
- `player_wiki/campaign_dm_content_service.py`
- `player_wiki/dm_content_routes.py`
- `player_wiki/publishing_routes.py`
- `player_wiki/publishing_mutations.py`
- `player_wiki/player_wiki_reconciliation.py`
- `player_wiki/app.py`
- `player_wiki/templates/dm_content.html`
