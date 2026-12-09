# Published Wiki And Publishing

Last updated: 2026-10-05

## Owns

- Player-facing wiki pages, Campaign Home, section/category navigation, page publication, page images, content API writes, session-article promotion, and local/live content conventions.

## Current User-Facing Behavior

- Published wiki pages are read-only for players and manageable by DMs/admins through DM Content -> `Player Wiki` or the content API.
- New browser wiki pages and Session-article editor prefills start unpublished. Content managers can find and edit drafts in DM Content; players cannot discover drafts in section lists or search, and direct player detail reads do not expose them. A manager can explicitly publish a saved draft later.
- Campaign Home is the player-facing landing view for a campaign. It shows the latest visible published session summary as a news-style card above the section list, while section and article pages use section navigation and backlinks.
- Campaign Home uses one named link per assigned Character and Wiki section.
  Section cards show a page count. The featured recap shows its session number
  when the title omits the matching number. Wiki cards retain article summaries.
- When Campaign Home is accessible and the Wiki is restricted, the Wiki panel describes the eligible audience. Its signed-out Sign in link returns to the same Campaign Home after authentication. Signed-in nonmembers see the campaign access handoff for a members-only Wiki. A Wiki with no available pages and a search with no matches have distinct messages.
- Unavailable section and article URLs share the same 404 message. Readers who
  can browse the campaign Wiki and Campaign Home can return there with Browse
  this campaign’s Wiki. Back to campaigns is also available.
- Campaign Home section cards, wiki section navigation, page cards, backlinks, and rendered internal article-body links use ordinary Flask `href` values. Internal links resolve an exact visible canonical path first, then a unique visible normalized fallback. Published Wiki pages show the label of an unavailable or ambiguous reference as ordinary text. Rendered links and backlinks use the same visible target resolution. Authorized saved previews highlight unavailable references, and removal checks include references from unpublished pages.
- With committed sources, stock Campaign Home and Wiki section, article, and API reads verify the requested campaign's page and settings inputs inside a checked snapshot. When those inputs match, the request gets its own copy of the prepared graph and its proved search text. The request still checks access and reads the selected article body. Page edits, publication, reveal changes, and new redirect inputs are reflected in the next read. Search retains the unfiltered visible navigation. Configured repository providers and legacy databases retain their existing read path.
- Wiki, Session and Character Markdown share Obsidian link parsing. Code examples and escaped brackets stay literal. Text in raw HTML comments, attributes and existing anchors adds no Wiki reference. Page links and public backlinks use the same parsed target, including escaped delimiters in an alias. Removal checks still consider genuine references from hidden pages and every candidate for an ambiguous alias. Existing page generations keep their saved projection proof, and readers derive link targets from the proved Markdown.
- The shared global search row is the ordinary ad hoc lookup path for visible wiki pages and accessible Systems entries. Eligibility is applied before the existing result cap and hydration, so hidden early matches cannot crowd out visible later matches. Wiki precedence and ordering, Systems ordering, source/entry overrides, and View As rules remain in force; the assigned Character option has its own separate scope. Campaign Home retains old `?q=` URLs. When a query has no matches, **Browse all sections** returns to unfiltered Campaign Home through a native link.
- Stock global Wiki search and previews share a currently verified campaign
  graph. Search matches the proved text in the existing Wiki order and stops
  at the result cap. Preview reads the selected article and its current links
  and image reference. Configured providers and catalogs that need preparation
  use the ordinary search and preview paths.
- Campaign Home, Wiki sections and articles show loading feedback until the
  page and stylesheet are ready. Article images finish loading independently,
  and the text and navigation remain usable if an image fails. These pages
  use the text loading cover. Protected article images keep their existing
  authorization and revision checks.
- Wiki section pages link to Campaign Home above the title. Published article
  pages put Campaign Home and the section above the title, followed by an
  optional summary and image. Pages that link here groups visible backlinks
  beside the article above 960 px. At narrower widths the article uses
  the full column, with links between the article title and the backlinks
  below it. Articles without backlinks use a single column.
- Published articles with four or more linkable body headings offer a native
  **On this page** disclosure. Links move focus to a heading and can be opened
  directly. Unique authored heading IDs are retained and other headings receive
  IDs derived from their titles.
- Wiki articles and authorized saved previews keep wide tables inside the
  article. Overflowing tables have a labeled horizontal scroll region that
  accepts keyboard focus. Native documents retain a labeled region. Enhanced
  documents remove the extra tab stop when the table fits.
- Article images are campaign-owned protected assets, not public static files. PNG/JPG image uploads are converted to WebP by the shared image-publishing helper, while GIF/WebP uploads pass through validation; character portrait uploads reuse that same conversion rule.
- Protected campaign assets follow Wiki-scope access. Existing legacy assets remain readable within that scope even when no visible published page links to them; path traversal outside the campaign asset root remains denied. Newly uploaded browser Wiki images, copied Session-prefill images, and direct one-shot conversion copies use unique immutable refs under `wiki-managed/v1/`. A content manager can GET/HEAD a canonical managed image for draft preview even without Wiki-scope access; other viewers need Wiki-scope access, an exact currently published, nondeprecated, reveal-eligible page in that campaign referencing it, and no active publication/deletion reconciliation journal owning the page or image. Denied reads return 404; authorized and denied managed responses use `private, no-store`, including Range and conditional responses. Symlinked or noncanonical aliases cannot bypass the managed boundary. The generic content asset API cannot PUT or DELETE this reserved namespace, though authorized managers can still read it. The generic content asset API accepts only byte-validated PNG, JPEG, GIF, and WebP images whose bytes match the asset reference suffix (case-insensitively, with `.jpg` and `.jpeg` both JPEG). Validation is limited to 8 MiB of file bytes, 16 million pixels per frame, 64 million decoded pixels total, and 256 frames. GIF validation also allows at most 65,536 encoded extension bytes total, counting each extension introducer, label, sub-block length, payload, and zero terminator; image data is excluded. It preserves accepted bytes, including animation, without conversion. Raster assets within those limits display inline; unsupported, unknown, invalid, or over-budget legacy assets download as `application/octet-stream` attachments with `nosniff` and a restrictive document CSP. Character portraits use the same safe serving rule under Characters-scope access. New Wiki and Session article uploads, Session-to-Wiki copies, and Character portrait uploads share the raster limits before conversion or storage. Approved PNG and JPEG sources still convert to WebP where the Wiki or portrait workflow owns conversion. GIF and WebP keep their accepted bytes. Legacy inline delivery uses the validated byte snapshot. Larger retained files remain available as attachments and authorized manager API detail keeps the complete base64 payload using bounded server chunks.
- A legacy page image remains readable under Wiki scope, but activated Wiki-to-Session pull omits its mutable bytes. The manager receives an omission notice when committed page text is staged; an image-only legacy page needs conversion to a managed page image or a separate manual Session article image upload. Managed page images used in activated pulls must match the selected committed revision's proved BLOB.
- In activated committed-source mode, managed page-image files are recoverable mirrors of committed BLOBs. Replay checks the original campaign-to-image path for linked or non-directory ancestors, compares every current managed file with its committed bytes, creates a missing file without replacement, and retains a differing or unsafe file in place as a draft conflict. The manager-only page list reports a bounded page repair reason for a missing, differing, or unsafe image even when an earlier outbox entry was complete. After an operator corrects the file to the committed bytes, restarting the app gives current page conflicts a one-time retry during eligible requests. Player image delivery and Session pulls continue to read the committed BLOB.
- Wiki page detail and its JSON equivalent prove the selected page and campaign settings revisions and check publication, reveal, and Wiki access each time. Stock reads pinned to the same SQLite database version and decoder registry can reuse the media type established by verifying that page generation's exact immutable image bytes. Discovery uses the ordinary image payload path until that proof exists and whenever an image proof provider or decoder is configured. The link and media type remain available if the mirror is missing or differs. A failed image proof omits the image from page detail. Asset delivery and Session pulls verify the BLOB for every read. Legacy nonmanaged image discovery uses protected asset files.
- Config/page primary mirror replay observes the final safe path after file publication and image checks before recording its hash. A final primary mismatch is a conflict; successful creation/replacement or tombstoned absence records the current observation, preserving no-replace publication and retained prior files. This does not replay already completed outbox entries or alter committed page authority.
- Previously published `wiki-pages/`, `session-articles/`, and generic asset refs retain their established access behavior. Their image bytes may remain reachable after a page becomes a draft, is archived, or is deleted; this accepted legacy privacy residual is not retroactively migrated by the managed namespace.
- The publishing transport owns the protected asset, section, and page reads. Their bare Flask endpoint identifiers (`campaign_asset`, `section_view`, and `page_view`) are supported compatibility surfaces, with exactly one registered rule per path.
- Stock manager asset detail reads verify the current authenticated account,
  campaign access, and selected asset root in one committed read snapshot.
  The file opens after the snapshot ends. GET streams the existing JSON
  representation, and HEAD returns the same declared length with an empty body.
- Stock browser asset reads use the selected campaign's current settings and
  verified catalog in one committed read snapshot. Scoped permission checks
  still run in that snapshot. Managed image reads select references to the
  requested asset before proving the current page generation and validating
  its image bytes. Configured readers retain the ordinary repository and
  page selection paths.
- Pushed `main` commit
  `b18bc6e9b85946844487b060309f4a834b10c2ea` adds legacy page-route
  redirects through `redirect_from` frontmatter: when the legacy slug no
  longer names a visible page, Flask and player-wiki API detail reads return a
  permanent HTTP `308` redirect to the visible page's canonical route, while a
  still-visible page at the legacy slug takes precedence. Frozen local Phase 8
  candidate `0f144e51a6a00dd74b005cbf7a19af5acd720be9` descended from that
  `main` commit and contained the same contract. At that review, the Phase 8
  head was local-only and had not been pushed, deployed, or observed live.
- `Overview` pages and `type: overview` pages are legacy artifacts and are not visible through public wiki discovery, section navigation, search, section routes, or direct page routes.
- The integrated Stage 7 sealed-guide rule permits one operator-proven, deprecated `Overview` page to remain hidden as sealed legacy source. A unique, exact `legacy_excluded:` admission marker binds its page row and Markdown file; readiness rejects a changed or ambiguous proof. Ordinary app writes cannot change or promote the marked page while its marker remains present. The excluded page stays out of committed page reads, search, navigation, links, Session pulls, and managed-image delivery. Its `index` route is not reserved: with no eligible redirect, Flask and API detail reads return 404; another visible page may use `redirect_from: index` and receive the ordinary 308 redirect, so an old bookmark may open that other page. The retained guide row still occupies the canonical `index` route slug for page uniqueness. Backup and cutover custody retain the exact file and raw database row; cutover labels both operator-only sealed preservation rather than player projection. Integrating this source does not deploy it or change live content; marker insertion and activation require separate operator authority.

## Current Content Conventions

- Current sections include `Sessions`, `Notes`, `Locations`, `NPCs`, `Races`, `Factions`, `Gods`, `Discoveries`, `Bestiary`, `Items`, `Spells`, `Mechanics`, and `Lore`.
- `Bestiary` is the dedicated player-facing section for enemy or monster articles the party has encountered; do not place those articles in `Discoveries`.
- The Campaign Home latest-session card is selected from visible published pages where `section: Sessions` and `type: session`, ordered by highest `reveal_after_session` with stable title/slug tie-breaks.
- Grouped section pages can use subsections and top-level featured pages.
- Browse groups lists the visible groups below any featured pages. Its links
  jump to and open the chosen group, retaining the state of other groups.
- **Collapse groups** and **Expand groups** affect the subsection
  disclosures. The browser tab remembers collapsed groups for each
  campaign section when readers return from an article. Top-level featured
  pages stay visible.
- Pages with `display_order < 10000` render as pinned featured cards at the top of their section or subsection.
- Gods use subsection-aware display labels in cards and search results.
- Item, spell, and mechanic detail pages suppress the summary lede even when summaries appear in cards/search.
- Published item pages are player-facing prose and can be linked as provenance for campaign-owned Systems `item` mechanics records. The Systems item record, not the article body alone, is the mechanics intake/source of truth for character-facing behavior.
- Current publication conventions for guilds, gods, civic NPCs, NPC buckets, notes, session handouts, Bestiary articles, and images are documented in the app repo map until fully atomized here.

## Management And Safety Contract

- The Session-to-wiki one-shot durability statements below were independently
  verified in Phase 4 and are included in pushed `main` and deployed Fly
  release `224` from exact clean runtime commit
  `b80af7c7b441bb2fcecc763bf6ea4a73f9d85365`. The deployment performed no
  explicit database/content sync or private-data write.
- The DM Content -> Player Wiki presentation statements below for Phase 7
  Slices 7.1 through 7.3 were independently accepted at
  `a704e5f9090e60fc16ae47f7843e7392ee177e6c`. That commit is an ancestor of
  both pushed `main` and frozen local Phase 8. At that review, the local `main`
  and `origin/main` tracking ref were
  `b18bc6e9b85946844487b060309f4a834b10c2ea`; that commit is the merge base
  with and an ancestor of local candidate
  `0f144e51a6a00dd74b005cbf7a19af5acd720be9`. The candidate therefore
  included the pushed-main legacy-route delta, but at that review it was not
  itself `main`, pushed, deployed, or observed live. The Phase 7 presentation
  was not part of the retained deployed-runtime evidence and was not claimed
  as deployed or live. The slices performed no content or database writes.
- The historical exact Phase 8 candidate above, tree and index
  `f989201a91e46bd0c75ed829b5957d5fd88d4294`, was locally frozen at that review. Its
  independent exact-candidate suite collected 5,039 tests: 5,007 passed, 32
  skipped, and none failed or errored in one invocation. The final
  exact-candidate comparison gate is
  `WAIVED_BY_OPERATOR_RUNNER_FAILURE`, has program credit `NONE`, and carries
  operator-accepted residual unmeasured-regression risk. The two zero-sample
  runner receipts support no product or performance inference. The earlier
  accepted Phase 4 versus `af3f122e` comparison, whose maximum ratio was
  `1.1444007858546168` within the `1.15` ceiling, is historical support only
  and is not exact-`0f144e51` credit. See
  [Phase 8 Local Candidate And Release Boundary](ops-deploy.md#phase-8-local-candidate-and-release-boundary)
  for the retained evidence hashes. This documentation reconciliation
  performs no content or database write.
- Wiki article detail and the saved-page preview size the lead image against
  the reading area and viewport height. The image keeps its aspect ratio,
  alternative text, and caption. **Open full-size image** uses the same asset
  URL as the inline image.
- Browser Player Wiki management can create, edit, search, preview saved pages,
  attach inline images, promote staged or Session articles, unpublish and archive,
  and hard-delete published pages. Publishing transport owns the edit, saved-preview,
  Session-article prefill, create, update, unpublish/archive, and checked-delete
  routes within DM Content.
- The management page leads with search and then recently updated pages. With
  no query, pages are ordered by descending `updated_at` with stable title and
  page-reference tie ordering. A query remains in the search field, matching
  pages appear under `Search results`, and an explicit no-match state replaces
  the result list when nothing matches.
- The native details-based create/edit/session-prefill editor follows search
  and conservative outcome guidance and precedes the page results. It is closed
  by default and opens for edit, Session prefill, retained submitted
  validation/error state, and advanced-field state when required. Title, slug
  when creating, section, page type, and Markdown body remain visible.
  Publication and reveal timing sit together beside Save. The checkbox starts
  unchecked for a new page or Session prefill, while editing an existing page
  retains its publication state. The summary updates to say whether Save will
  keep a draft, make the page visible now, or schedule a future reveal; the
  native form still works without JavaScript. Subsection, summary, aliases,
  display ordering, provenance, and image fields remain under `Advanced
  publishing fields`. Direct GETs, editor anchors, native no-JavaScript forms,
  and the staged Session handoff remain available.
- An existing page's browser editor submits the committed generation it
  loaded. The publication writer checks that generation before applying the
  entire edit, including publication and reveal settings. A stale save returns
  a private 409 with the submitted draft and a link to the latest editor when
  the page still exists. Open the latest editor to review and copy in changes.
- Static guidance tells an operator who cannot confirm a result to refresh or
  search the current page list before repeating the action. It remains visible
  beside known validation feedback but does not claim success, failure,
  rollback, repair, or safe retry and does not expose journal state, blind
  retry, or a draft preview.
- Supported Flask endpoint identifiers include `campaign_dm_content_edit_player_wiki_page`,
  `campaign_dm_content_preview_player_wiki_page`, `campaign_dm_content_new_player_wiki_page_from_session_article`,
  `campaign_dm_content_create_player_wiki_page`, `campaign_dm_content_update_player_wiki_page`,
  `campaign_dm_content_unpublish_player_wiki_page`, and `campaign_dm_content_delete_player_wiki_page`.
  Their route-policy, manifest, and browser product surface belong to `dm-content`.
- Creating a page with a nonblank `source_session_article_id` also requires Session-manager authority. That check occurs before source-article lookup or mutation side effects, so unauthorized callers receive the same 403 for valid and nonexistent source IDs. Blank or absent source IDs retain ordinary content-manager page creation behavior.
- Browser page create, update, and unpublish plus API page upsert use the
  `player_wiki_reconciliation` coordinator to publish authoritative mirrored
  Markdown before completing the SQLite read model. Browser authorization,
  CSRF, response behavior, and audit behavior remain unchanged; the API path
  retains its existing authorization and response boundary and does not add a
  browser audit.
- API page creation with omitted `metadata.published` stores explicit
  `published: false`; omission on update preserves the page's current state.
  The omitted-field path guards its observed page snapshot and returns
  `409 page_conflict` before reconciliation side effects if the page changed.
  A supplied `metadata.published` must be a JSON boolean. Other values return
  `400 validation_error` before page preparation or publication.
- The coordinator keeps the exact sanitized rendered Markdown in a private,
  transient recovery BLOB while an operation is prepared. The payload must be
  nonempty and no larger than 96 MiB; it is not a read authority and is never
  returned through the API, logs, or audit metadata. Image bytes are not stored
  in the journal.
- An image with changed destination bytes is published as the primary file;
  each new managed ref starts absent, so new uploads and copies take that path.
  An operation without an image or with an identical legacy image is
  Markdown-primary. After an image commit, the
  coordinator verifies or atomically publishes the desired Markdown before it
  updates SQLite. Page-row and browser-audit writes plus the transition to
  `repository_pending` share one SQLite transaction. Repository refresh is
  derived from that finalized database state, final file authority is checked
  again, and successful cleanup deletes the journal row rather than retaining
  completed operations.
- Recovery classifies each prepared file as previous, desired, or a third
  conflicting state. Conflicts retain the private Markdown payload and block
  new operations for that page until explicit repair or abandonment.
  `repository_pending` operations have already cleared that payload and retry
  refresh and cleanup. While a prepared, repository-pending, or conflicted
  operation exists, filesystem reload skips upsert and deletion for that page
  across restarts while continuing to synchronize unrelated pages; normal
  reload resumes after journal deletion.
- Successful hard delete uses a distinct deletion journal. After journaling, it
  atomically moves the bounded regular Markdown file without replacement to a
  short, private, same-directory operation tombstone whose name does not end in
  `.md`; that move is the deletion commit. Symlink and Windows reparse sources,
  out-of-bound paths, existing tombstone destinations, empty files, and files
  larger than 96 MiB are rejected. Page-row deletion, the single browser audit
  when applicable, and `repository_pending` share one SQLite transaction;
  refresh reads finalized SQLite, then durable tombstone cleanup and journal
  deletion complete forward. API deletion writes no browser audit. Referenced
  and unreferenced campaign assets are always retained.
- Deletion recovery recognizes the precommit, committed, completed, and
  conflicting file arrangements without repeating the page delete or browser
  audit. Prepared, repository-pending, and conflict deletion rows protect that
  page from filesystem reload upsert/deletion across restart while unrelated
  pages continue to synchronize. A conflict retains the journal and any private
  tombstone evidence; successful retry removes the tombstone and journal so
  normal sync resumes.
- The integrated Foundation Slice B refresh implementation observes source metadata and
  reads/parses only unprotected pages before its own write transaction. Apply
  rechecks source witnesses, complete page rows, sync state and both active
  journal identities before changing pages. A stale or invalid plan refuses
  without an in-call retry; unchanged normalized pages keep both timestamps and
  receive no page-row upsert. Direct saves retain their timestamp behavior.
  Protection release is part of freshness, so unchanged source metadata cannot
  keep a formerly protected page indefinitely skipped. Database-authoritative
  recovery refresh does not seed or acknowledge newly scanned filesystem
  content. Required sync rejects a caller's active transaction without commit
  or rollback; warm reads needing no sync remain supported.
- Automatic repository refresh selects affected campaigns from retained config
  ownership and source/protection evidence, including shared and external
  roots, and installs a coherent replacement repository generation. Unaffected
  Campaign objects are reused. Explicit full refresh, first load and ambiguous
  ownership retain full-build behavior; removed configs do not erase old page
  rows. Campaign transactions are separate: earlier committed work can survive
  a later failure, which invalidates the shared view for a later full rebuild.
  This Slice B implementation is accepted and integrated into main; acceptance
  is recorded in program evidence. It has not been deployed. Publication, reveal,
  visibility and recovery custody rules are unchanged; no latency or
  whole-Foundation closure is claimed.
- The operator reconciliation dry run reports only active journal-owned
  publication and deletion work; it is not a generic Markdown, image, or
  repository-drift audit. Its redacted classifications distinguish abortable,
  forward-recoverable, refresh/cleanup-retryable, conflicting, and
  manual-attention states without publishing, deleting, refreshing, recovering,
  or otherwise repairing content. Every recommended mutation is advisory and
  marked as requiring a backup.
- A separate local CLI-only apply command can execute one exact active
  publication or deletion operation by 32-hex operation ID. It supports only
  `abandon-precommit`, `resume-forward`, and `retry-refresh-cleanup`, requires
  explicit `--yes`, and can accept an optional backup directory. It refuses
  manual-conflict and manual-attention cases rather than inferring a repair.
- The retained schema-14 apply operation refuses active restore recovery,
  holds the exclusive runtime lease, and requires stable schema-14 inspection.
  It creates a verified v2 safety backup and revalidates the same operation
  and recommendation. It delegates mutation to the existing coordinator and proves terminal journal
  deletion. Repeating a completed request reports `no_active_operation`.
  Failure output is redacted; success may retain and report the verified backup
  path and bounded evidence. This adds no browser or API repair path, live or
  bulk operation, policy or schema change, or character-journal authority.
- Each mirrored Markdown file and each uploaded or generated campaign asset is
  published through a flushed and fsynced temporary sibling in the destination
  directory followed by atomic replacement, except new managed Wiki image refs,
  which use no-replace publication. Concurrent readers therefore see
  either the prior file or the complete replacement file, rather than a
  truncated or partially written file. File formats, final paths, sanitization,
  size/type validation, protected serving, and caller ordering remain unchanged.
  This per-file guarantee does not make a multi-file page/image operation, a
  SQLite write, an audit write, or repository refresh transactionally atomic;
  it also does not provide cross-file atomicity. The Player Wiki coordinator
  supplies durable forward recovery across those boundaries, not a claim of
  filesystem/database atomicity.
- Campaign Item Mechanics import/refresh is available only through the JSON API
  or operator CLI. DM Content -> `Systems` does not render a browser lane for
  that operation; DM Content -> `Player Wiki` remains the place to edit the
  public item article.
- **Archive page** is the normal removal action and hides a page
  without deleting its Markdown or page record. On each published-page card,
  the action opens a named confirmation with Cancel and a native no-JavaScript
  disclosure fallback. It distinguishes immediate loss of player access for a
  visible page from preventing a scheduled page's future reveal. It returns
  to the archived card in the matching search results. A manager can edit and
  republish the retained page. Pages blocked by backlinks,
  character hooks or sheet references, session article source refs, or
  session-article conversion provenance show the exact blockers and archive
  guidance but no browser hard-delete disclosure, form, acknowledgement,
  button, or disabled substitute. Only a currently unreferenced safe page
  receives a closed native hard-delete exception disclosure naming its exact
  title and `.md` page
  reference, permanent file and Player Wiki entry removal, browser
  irreversibility, and unchanged retained campaign assets. Its existing CSRF
  POST requires `confirm_delete=1`; the browser neither exposes nor submits
  `force`. The blocker graph, API and transport behavior, durable deletion
  mechanics, asset-retention policy, authorization, status behavior, and audit
  behavior are unchanged.
- The management list shows references from admitted records. Committed hard
  deletion also verifies any retained legacy index exclusion under the writer
  reservation. The checker includes proved outgoing links and names their
  source with a generic retained-index label if they block the submitted delete.
  Missing, changed, or ambiguous exclusion evidence continues to block deletion.
- Session-only articles enter player wiki lists and search only after an explicit
  publication action (direct one-shot conversion or publishing a saved editor
  page) and only when `current_session` reaches the page's
  `reveal_after_session` threshold. Saving an editor prefill as an unpublished
  draft alone does not make it visible to players.
- Direct Session conversion and Player Wiki editor promotion share the stable
  sanitized provenance
  `source_ref: session-article:<campaign>:<article-id>`. A keyed source lock and
  persisted finalized or active prepared/conflict provenance guard the source
  across restart. Unrelated valid provenance remains allowed; malformed private
  reconciliation payload fails closed without exposing its content.
- One-shot conversion prepares the page and optional validated/converted image
  for the Player Wiki coordinator. Destination creation has one transactional
  winner across competing one-shot and editor paths; the loser neither
  overwrites the winner nor leaves an orphaned asset. A committed converted
  asset is protected campaign content and survives deletion of the source
  Session article. Cleanup is limited to losing or otherwise uncommitted image
  preparation.
- Direct Session one-shot conversion continues to use its explicit publishing
  action and reveal timing; the draft-first default applies to the Player Wiki
  editor prefill, not to that conversion form.
- Forward reconciliation supplies retryable completion rather than a claim of
  cross-filesystem/database atomicity. A refresh failure leaves
  `repository_pending`; a later Session live-revision failure leaves the
  committed page/image readable; and a response fault after the revision bump
  does not repeat that bump. Normal one-shot success bumps the live revision
  once. Immediate content redirects to its readable wiki page, while a future
  reveal returns to a `Scheduled for session N` receipt with the current
  session and an authorized editor link. Players receive 404 until the campaign
  reaches the reveal session.
- The direct one-shot path deliberately omits the browser
  `campaign_wiki_page_created` audit; the Player Wiki editor promotion path
  retains it. Existing manager authorization, CSRF, validation, submitted-form
  preservation, route, and redirect behavior remains unchanged.

## Current Tests Or Verification

- Publishing/wiki changes usually need focused route/API tests around section grouping, visibility, content API writes, image serving, removal safety, and Flask page rendering.
- Live content writes through the API do not update local content mirrors automatically; sync down from Fly when local state must match live.
- Slice 4.3 verification covers source and destination concurrency, persisted
  restart guards, fail-closed private provenance parsing, image lifecycle,
  reconciliation/revision/response faults, audit separation, and immediate and
  future real-browser publication behavior.
- Phase 7 Slices 7.1 through 7.3 have focused Flask assertions for management
  ordering/search, editor state and native form/deep-link behavior, static
  outcome guidance, nested fields, absence of draft-preview/force controls, and
  safe-removal presentation, plus Chromium matrices for the native workflow and
  safe removal. Their original slice evidence did not include a complete test
  suite; the frozen exact local Phase 8 candidate suite collected 5,039 tests,
  passed 5,007, skipped 32, and had zero failures or errors.

## Known Limits

- Some advanced publishing workflows are still browser-first, especially session-article prefill/promotion and automatic WebP conversion.

## Related Backlog

- `.local/roadmaps/publishing-backlog.md`
- `.local/roadmaps/dm-content-backlog.md`

## Source Pointers

- Primary Slice 4.3 sources and focused tests:
  `player_wiki/session_article_publisher.py`,
  `player_wiki/publishing_mutations.py`,
  `player_wiki/player_wiki_reconciliation.py`,
  `player_wiki/session_routes.py`,
  `tests/test_campaign_session_page.py`,
  `tests/test_dm_content_player_wiki.py`, and
  `tests/test_player_wiki_reconciliation.py`.
- `player_wiki/repository.py`
- `player_wiki/campaign_page_store.py`
- `player_wiki/campaign_content_service.py`
- `player_wiki/file_publication.py`
- `player_wiki/player_wiki_reconciliation.py`
- `player_wiki/player_wiki_reconciliation_inspection.py`
- `player_wiki/player_wiki_reconciliation_operations.py`
- `ops.py`
- `local.ps1`
- `player_wiki/campaign_wiki_safety.py`
- `player_wiki/publishing_routes.py`
- Legacy-route evidence first added on pushed `main` at
  `b18bc6e9b85946844487b060309f4a834b10c2ea`:
  `player_wiki/publishing_routes.py`, `player_wiki/repository.py`,
  `player_wiki/api.py`, and `tests/test_auth_and_wiki.py`. Frozen local Phase 8
  candidate `0f144e51` descended from that commit and retained the redirect
  contract at the time of that review.
- `player_wiki/publishing_mutations.py`
- `player_wiki/publisher.py`
- `player_wiki/session_article_publisher.py`
- `player_wiki/templates/dm_content.html`
- `player_wiki/app.py`
- `docs/api-v1.md`
