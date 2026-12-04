# Admin, Auth, And Visibility

Last updated: 2026-10-02

## Owns

- Authentication, account settings, user preferences, app/campaign roles, campaign visibility settings, character assignment choices, admin audit/activity, and bootstrap/admin recovery boundaries.

## Current User-Facing Behavior

- Signed-in users have an `Account` link in the global header. `/account` exposes account settings.
- User-level color themes are stored in SQLite and drive shared shell/card/form styling through CSS variables.
- User-level live-session chat order is stored in SQLite and controls the signed-in viewer's live Session chat order.
- Current theme presets are `Parchment`, `Moonlit Ledger`, `Verdant Archive`, and `Ember Court`.
- App admins can access Admin dashboard/user-detail surfaces and campaign-wide controls.
- Admin browser and API account disable use the same SQLite writer as the
  operator's `manage.py disable-user` command. Status, auth version, browser
  session revocation, API token revocation, and the success audit commit
  together. The HTTP adapters recheck the acting admin and original
  credential within that reservation. A failed write preserves the
  previous account state. Re-enabling
  a disabled account leaves the revoked credentials unusable. Credential
  issuance checks active status and the account version observed by the
  originating sign-in, setup, reset, or token request at the account write.
- Checked account deletion removes credentials, memberships, assignments, and
  preferences in the same transaction as its audit. When historical records
  reference the account, deletion replaces its name and address, clears its
  password and admin privileges, and retires the numeric identity permanently.
  Historical records still point to that anonymous ID. Admin audit attribution
  shows the generic label and ID without a link to account management. The retired row is
  excluded from user lookup and management. Accounts with only access or
  preference references are physically removed. The writer discovers attribution
  references from the schema and also checks player-scoped Session recipients.
  Schema 38 indexes attribution in the audit log, Session chat, and committed
  generation and publication history to shorten retirement's write reservation.
- App admins can use `View as` to preview campaign pages as another active user. The real admin remains the authenticated actor for `/me`, account, and admin surfaces, while campaign-facing safe reads use the selected user's effective role, memberships, and visibility.
- Campaign DMs can manage campaign content and scoped surfaces according to campaign permissions.
- Source Health is a campaign-manager read: direct campaign DMs and direct app admins may use it, while signed-out users follow browser sign-in behavior and outsiders, players, and observers receive the existing management denial. `View as` uses the effective actor, so an app admin viewing as a non-manager cannot open the report or trigger its diagnostic inventory.
- Session Readiness is also an effective-actor campaign-manager read, but it
  requires both Campaign Content and Session management before any readiness
  owner is consulted. Each row then preserves its owning boundary: Character
  visibility, Source Health authorization, and Combat management/support can
  independently produce `unavailable` or `not applicable` without weakening
  the page-level gate. An app admin using `View as` receives only the selected
  actor's campaign access and cannot use the page to inventory a campaign that
  actor could not manage.
- Encounter preset service reads use the same effective Combat-manager policy.
  Direct campaign DMs and app admins may mutate presets, but every `View as`
  or other read-only mutation is denied before payload parsing or preset-store
  access. Successful create, update, and delete events record the real
  authenticated actor with preset ID, revision, and entry-count metadata only.

## Role And Visibility Contract

- App roles include app-wide `admin` plus campaign-scoped `dm`, `player`, and `observer`.
- Visibility states are `public`, `players`, `dm`, and `private`.
- Effective visibility for a campaign scope is the more private of campaign-level visibility and that scope's own visibility.
- Browser and API scope decorators share the policy for the assigned Character
  exception. Each transport checks campaign presence and returns its own response.
  The Content and Visibility entry points share their manager rule. Systems,
  Combat, Session, and DM Content each evaluate their own scope.
- Only app admins can set `private` or change a scope already set to
  `private`. DMs see Private section settings as locked in campaigns where
  they can manage visibility. A Private campaign itself restricts access to
  the Control Panel to app admins. Omission or resubmission of the saved
  value leaves the scope unchanged.
- Current Linden Pass defaults are campaign/wiki `public`, systems/session/combat `players`, and DM Content/characters `dm`.
- Campaign system policy can override unconfigured per-scope defaults before SQLite visibility rows exist.
- The browser and JSON Control Panel saves read current actor, membership and
  visibility under one SQLite write reservation. All submitted supported
  scopes are validated before changes, and changed settings plus their audit events commit
  together. Successful saves preserve settings for omitted scopes and clear
  the request visibility cache. The JSON save returns campaign metadata
  and visibility rows from its write reservation. The browser redirects to
  the Control Panel, and the JSON GET reads the current view.
- GET/HEAD campaign source checks repeat the ordinary config, complete page
  proof and redirect interpretation in their existing snapshot and error order.
  Equal database observations do not substitute for these producers. Actor
  permissions, membership, assignment, visibility, audiences and View As remain
  separate fresh evaluations. Reconstruction scopes retain their complete
  repository witness; no request-local positive source-facts memo is used.
  Configuring SQLite hooks through the connection facade, or obtaining its raw
  handle through a cursor or facade attribute, conservatively disables native
  optimizations for that handle; delegation and callback evaluation remain on the
  ordinary path. Native internal unwrapping retains its explicit stock recipe.

## Admin Contract

- Admin dashboard and user detail share context helpers for campaign titles, campaign select choices, character assignment choices, invite defaults, membership edit defaults, assignment edit defaults, audit user references, and dashboard user-card summaries.
- Account-admin Character owner assignment and clear share one SQLite writer
  with their audit event. Set validates the visible Character without writing
  before loading display context. Save rechecks the visible Character and the
  target's active player membership. Clear rechecks the current owner,
  including assignments to former members or Characters no longer visible.
  Any needed legacy Character state initialization joins the same transaction.
  A save or audit failure rolls back the transaction. The browser and API
  report success after commit.
- Admin and Character Controls ownership writes use the shared Admin account
  and request credential proof inside the writer.
- Browser and API membership changes, invitation creation and link replacement, reset-link
  issuance, re-enable, and checked deletion commit with their audit rows. Writes recheck the
  current Admin credential and target inside the transaction. The CLI invite, membership,
  and reset-link commands use the same write operations. Setup and reset links are delivered
  after commit, and the existing account transition and browser sign-in recovery remain
  separate. The account settings API commits submitted theme and chat-order changes together.
- Audit/activity presentation is shared between Flask Admin and the Admin API.
- The browser and JSON Admin dashboards each read memberships and Character
  assignments in two queries scoped to the listed accounts. They resolve names
  only for those assignments. User detail reads names for the assignment
  picker across configured campaigns. Both use the verified active Character
  identity projection without loading sheet state or portraits. Committed
  identities still require their saved state row. Held, inactive, and deleted
  Characters are omitted from the picker. Existing assignments without a
  visible name display their saved Character slug.
- The two Admin activity exports stream rows from one ordered SQLite query
  using the same filters and metadata redaction as paged activity. Each CSV
  keeps its existing columns, filename, and encoding. The server omits
  Content-Length. The export opens its read-only SQLite cursor before sending
  response headers. If WSGI accepts the response, the download owns the cursor,
  its connection, and the original request's capture lease until response
  close. HEAD authorizes the requester and checks the target account on the
  user route without opening the audit cursor.
- Account-action and destructive admin workflows should keep checked/confirmed flows where needed.
- `View as` is admin-only, cannot be enabled by non-admin users, clears stale or invalid targets, and blocks campaign API writes while active with `403 view_as_read_only` so previewing another user's access does not accidentally mutate campaign state.

## Technical Ownership

- The final Phase 3B Auth/Admin ownership inventory is integrated on pushed `main` and deployed as Fly release `223`, built from exact commit `e5bd742676b958fa5af932c2489b8972d3bbca1a`. This deployment performed no explicit database or content sync and no private-data write; the later documentation closeout is not part of the deployed image.
- Twelve Auth registrar modules own all 13 Auth rules and 15 method/path contracts with singular ownership and dedicated transport coverage. `auth.py` retains request hooks, shared auth/access helpers, dependency wiring, and one direct route decorator.
- Admin owns 30 rules and 30 method/path contracts: 14 browser rules remain in `admin.py`, 12 API rules are registered by `admin_api_routes.py`, and four campaign-visibility rules are registered by `campaign_visibility_routes.py`. The extraction preserves supported endpoints, methods, authorization, payloads, redirects, audit ordering, persistence behavior, and wrapper order.

## Security And Runtime Contract

- Failed authentication uses constant-cost credential checking and bounded per-client/per-account throttling. In the current single-process runtime,
  the combined account-client and client bucket limit is 10,000.
- Browser mutations require CSRF validation. Existing JSON API bearer-token behavior and the public route, role, and visibility contracts are unchanged.
- If trusted committed-source activation proof fails during campaign-scope access or a Wiki-to-Session campaign lookup, browser and JSON API routes return an empty `503` with `Cache-Control: private, no-store` and a short `Retry-After`. This response does not disclose campaign existence or role. The Wiki pull stops before a Session write. Ordinary missing-campaign, sign-in, and permission responses retain their usual behavior.
- Production startup fails fast when the application secret is missing, weak, or still a known development default.
- Request and application logging omit query values, redact one-time path credentials, and avoid exception text that could disclose tokens or other credentials.
- Auth, token-bearing, account, and Admin HTML responses use `no-store`. Shared security and privacy headers apply to browser responses, including nonce-based content security policy and production HSTS where appropriate.
- Source Health success, error, denial, redirect, HEAD, and OPTIONS responses explicitly use `Cache-Control: private, no-store` and `Referrer-Policy: no-referrer` while retaining the shared CSP and other security headers. Campaign existence and effective management authorization occur before continuation validation and every diagnostic adapter/resolver.
- The private Session Readiness GET inherits the same shared no-store,
  no-referrer, CSP, and security-header boundary. Campaign lookup and both
  page-level management checks precede Session, Character, Source Health, or
  Combat readiness reads; owner failures are sanitized into independent row
  states rather than exposing exception or private source details.

## Current Tests Or Verification

- Auth/admin changes usually need focused route tests, permission checks, audit assertions, API checks for membership, assignment, theme/preference, and visibility behavior, and security checks for throttling, CSRF, log redaction, cache policy, and production configuration.

The Phase 3B transport boundary is on pushed `main` and deployed as release `223`. The deployed startup kept schema version 1 at version 1 and created no pre-migration backup because no migration was pending; no explicit database/content sync or private-data write was performed.

## Known Limits

- CLI/bootstrap recovery remains the safest path when browser access or initial admin setup is broken.

## Related Backlog

- `.local/roadmaps/ops-backlog.md`

## Source Pointers

- `player_wiki/auth.py`
- `player_wiki/auth_*_routes.py`
- `player_wiki/auth_store.py`
- `player_wiki/admin.py`
- `player_wiki/admin_api_routes.py`
- `player_wiki/admin_character_assignments.py`
- `player_wiki/admin_context.py`
- `player_wiki/admin_audit.py`
- `player_wiki/campaign_visibility.py`
- `player_wiki/campaign_visibility_routes.py`
- `player_wiki/player_choices.py`

## Response privacy

The shared response handler applies `Cache-Control: private, no-store` and
`Referrer-Policy: no-referrer` to authenticated JSON and CSV, including
conditional poll responses, downloads, and errors. Browser sessions, bearer
tokens, and View As use the same policy. Credential-bearing JSON and CSV
errors refused before identity admission receive the same headers. Dynamic
JSON and CSV vary by authorization and cookie.

The Admin API endpoints that create an invitation, issue another invitation,
or issue a password reset receive both privacy headers on success and error
responses regardless of identity admission. HTML, versioned static assets,
and restricted assets use their existing response policies.
