# Campaign Player Wiki

`Campaign Player Wiki` is a reusable, player-facing web app for tabletop campaigns. It serves curated Markdown content as a searchable wiki while keeping the publishing layer separate from GM-facing source notes.

This starter version is built with Python and Flask so it can run in the current local environment without requiring Node. The important architectural decisions are already in place:

- Campaigns are isolated in `campaigns/<campaign-slug>/`
- Published player content lives separately from GM/wiki source material
- Markdown pages support YAML frontmatter
- `[[Obsidian-style links]]` are resolved into app routes
- Pages can be gated by session number with `reveal_after_session`

## Project Layout

```text
campaign_player_wiki/
  campaigns/
    sample-campaign/
      campaign.yaml
      content/
      characters/
  characters.py
  manage.py
  ops.py
  player_wiki/
    admin.py
    api.py
    app.py
    auth.py
    auth_store.py
    campaign_*_service.py
    campaign_*_store.py
    character_importer.py
    character_models.py
    character_repository.py
    character_service.py
    character_state_service.py
    character_store.py
    config.py
    db.py
    repository.py
    repository_store.py
    models.py
    operations.py
    templates/
    static/
  docs/
    api-v1.md
    current-state/
    workflows/
  requirements.txt
  requirements-dev.txt
  requirements-prod.txt
  run.py
  wsgi.py
  deploy/
```

## Local-First Quick Start

Python 3.12.12 is the canonical local and production interpreter. The three
`requirements*.txt` files hold the human-owned direct dependency ranges;
reproducible installs use the exact, hashed `requirements-prod.lock` or
`requirements-dev.lock` file instead. The development lock includes the full
production set, Gunicorn included, plus the Playwright Python
package for optional live latency diagnostics. Browser binaries remain a separate install.

From the current Git root, point `$python` at the exact configured Python
3.12.12 environment, then run repo-relative commands. Do not assume a checkout
folder name or parent directory:

```powershell
$python = 'C:\path\to\python-3.12.12\python.exe'
& $python -m pip install --require-hashes -r .\requirements-dev.lock
$env:PLAYER_WIKI_DB_PATH = 'C:\path\to\cpw-data\player_wiki.sqlite3'
$env:PLAYER_WIKI_CAMPAIGNS_DIR = 'C:\path\to\cpw-data\campaigns'
& $python .\manage.py init-db
& $python .\manage.py create-admin admin@example.com "Admin User" --password "replace-me"
& $python .\ops.py prepare-runtime --db-path $env:PLAYER_WIKI_DB_PATH --campaigns-dir $env:PLAYER_WIKI_CAMPAIGNS_DIR --backup-root 'C:\path\to\cpw-backups' --confirm-target $env:PLAYER_WIKI_DB_PATH
& $python .\run.py
```

Place the campaign data at the configured campaigns path before preparation.
Keep the database, campaign tree and backups outside the repository. Run the
same migration and preparation steps for a legacy upgrade with CPW stopped.
Preparation reports the failing source identity if it cannot admit the corpus.
Start serving after preparation reports ready.

Then open `http://127.0.0.1:5000`.

### Windows Local Workflow

If you want a single Windows-friendly entrypoint, use:

```powershell
$env:PLAYER_WIKI_PYTHON_PATH = $python
powershell -ExecutionPolicy Bypass -File .\local.ps1 -Action bootstrap -AdminEmail admin@example.com -AdminName "Admin User" -AdminPassword "replace-me"
# Run ops.py prepare-runtime with the confirmed paths shown above.
powershell -ExecutionPolicy Bypass -File .\local.ps1 -Action run
```

Useful actions:

- `install`: install or refresh the hashed development lock in the selected Python environment
- `bootstrap`: verify that installation, initialize the local DB, and optionally create or confirm an admin user
- `run`: start the local Flask app
- `environment-check`: inspect the exact development interpreter and dependency lock
- `runtime-check`: build and exercise the pinned production image in a disposable local Docker container
- `backup`: create a timestamped archive of the local SQLite DB and `campaigns/` content
- `restore`: restore a backup archive back into the active local DB and `campaigns/` content
- `sync-fly`: mirror Fly's live DB and campaign content into the active local app paths
- `deploy-fly`: deploy to the real Fly app using a locally supplied `PLAYER_WIKI_FLY_APP` value

`local.ps1` routes stateful action scratch into unique ignored run roots under
`.local\tmp\` so consecutive or concurrent work does not share temporary state.
`deploy-fly` removes its exact run root on success,
Fly failure, or a terminating wrapper error; unsafe or incomplete cleanup fails the
action closed rather than broadening the removal target.

For ordinary actions, `local.ps1` resolves Python from explicit `-PythonPath`,
then `PLAYER_WIKI_PYTHON_PATH`, then the shared workspace or repo-local
`.venv`; a linked worktree can also resolve the primary checkout's shared
workspace environment.

`install` and `bootstrap` require the exact interpreter in `.python-version`.
They install `requirements-dev.lock` with pip hash enforcement and verify the
result with the same checks as `environment-check`. Bootstrap begins database
initialization after the dependency checks pass.

For isolated local runs, you can also override the SQLite target with `-DbPath`.

For Fly operations, keep the real app name local instead of committing it into the repo:

```powershell
$env:PLAYER_WIKI_FLY_APP = "your-real-fly-app"
powershell -ExecutionPolicy Bypass -File .\local.ps1 -Action deploy-fly
```

You can also pass `-FlyApp` directly for one-off use. The tracked `fly.toml` stays generic on purpose, and the runtime derives the real base URL and instance name from the actual Fly app at deploy/runtime.

For Codex-driven roadmap runner commands, see [docs/roadmap-automation-reference.md](docs/roadmap-automation-reference.md).

The app is private by default now:

- anonymous users are redirected to sign-in
- authenticated users only see campaigns they can access
- app-wide `admin` users can see every campaign
- campaign access for `dm`, `player`, and `observer` is managed separately from the Markdown content
- the player-facing wiki stays read-only for players, while DMs/admins can manage published pages through the DM Content `Player Wiki` lane or the content API

Prepare drafts in the vault or with the CLI. Publish through DM Content or
the content API. The prepared runtime reads the committed SQLite
publication. Editing or deleting a Markdown mirror leaves the published page in place
until a supported publication action changes it.

The repo keeps live campaign content out of Git.

## App And Data Workflow

The app now treats deployed functionality and live content as separate concerns:

- app code ships through Git and `fly deploy`
- live SQLite-backed content is updated through the JSON API
- live campaign files on Fly live on the mounted `/data/campaigns` volume instead of inside the image
- the JSON API supports management of campaign config, published assets,
  published wiki pages, and Character definition and import records
- Flask serves the browser UI. DND-5E creation, import, and Character editing
  use the supported browser and JSON API routes.
- DMs/admins can create, edit, attach images to, promote staged/session articles into, unpublish/archive, and hard-delete published wiki page files from the browser under DM Content -> Player Wiki; hard delete is blocked when backlinks, character hooks, or session provenance make removal risky
- shared DND 5E source ingest can now be driven through an admin-only JSON API upload plus import-run history endpoints
- Existing Xianxia campaigns and Character sheets remain readable under their
  existing access rules. Xianxia Character mechanics are paused. The Systems
  Wiki defaults to DM-only for those campaigns.
- systems source policy and combat tracker state now have API coverage in addition to the browser UI
- the Systems UI now exposes an initial DM-default DMG book-backed browse slice (`Treasure`, `Running the Game`, and `Dungeon Master's Workshop`) through the normal source/category/detail path while keeping it hidden from players under source policy
- the Systems UI now also exposes player-visible XGE and TCE `Book Chapters` slices through the normal source/category/detail flow; XGE includes the readable `Shared Campaigns` wrapper plus `Tool Proficiencies`, `Spellcasting`, `Encounter Building`, `Random Encounters: A World of Possibilities`, `Traps Revisited`, `Downtime Revisited`, and `Awarding Magic Items`, while the current TCE slice includes `Ten Rules to Remember`, `Customizing Your Origin`, `Changing a Skill`, and `Changing Your Subclass`
- DM session management can lazy-search visible published wiki pages and accessible Systems entries, then pull either into the session article store as a revealable snapshot
- local testing can mirror Fly by pulling down both `/data/player_wiki.sqlite3` and `/data/campaigns`
- published wiki pages are mirrored to `campaigns/<slug>/content/`, but the app now serves them from a SQLite read model
- published wiki routes keep a lightweight metadata index in memory and only hydrate page Markdown when a page is actually viewed
- body-text search now uses the SQLite read model instead of hydrating every page body in memory

Useful commands for that workflow:

```powershell
& $python .\ops.py sync-from-fly --output-dir $privateBackupRoot --yes
& $python .\ops.py pull-fly-db
```

Set `$privateBackupRoot` to a private directory outside this repository before
running the sync. `sync-from-fly` captures a verified SQLite and campaign archive while briefly
holding an exclusive request gate on Fly. Other app requests receive a retryable
503 during capture; health checks remain available. Keep other live maintenance
commands stopped for the capture window. The private output directory retains
the source archive, provenance, and the mandatory pre-restore backup when the
local target is nonempty.
The wrapper form is `local.ps1 -Action sync-fly -ForceSyncFromFly -BackupDir $privateBackupRoot`.

Stop the local app before restoring. An interrupted local restore is inspected
with `ops.py restore-status`, then explicitly resumed or rolled back with the
corresponding restore command. The standalone `pull-fly-db` command downloads
only the SQLite main file and is not a safe restore source when WAL is active.

The app surfaces a version/build footer in the UI. The public `/healthz` and
`/api/v1/app` endpoints include the app version and build ID. The semantic app version lives in the repo-root `VERSION` file, while deploy builds can stamp the exact Git state through `PLAYER_WIKI_BUILD_ID` and `PLAYER_WIKI_GIT_SHA`.

The image excludes campaign data. For legacy volume seeding, supply a
separately provisioned, authorized source via `--remote-source-dir`. Verify
that the target is empty before running `ops.py prepare-fly-campaigns`.

## Fly Identity Hygiene

The public repo intentionally keeps `fly.toml` sanitized:

- the tracked `app` value is a placeholder
- the tracked `iad` region and `player_wiki_data` volume are generic, non-secret sample defaults
- the tracked config does not hardcode the real Fly base URL or instance name
- `deploy/fly-entrypoint.sh` derives `PLAYER_WIKI_BASE_URL` from `FLY_APP_NAME` on Fly when needed
- `player_wiki/version.py` derives the runtime instance name from Fly when `PLAYER_WIKI_INSTANCE_NAME` is unset

Recommended workflow for real deploys:

1. Set `PLAYER_WIKI_FLY_APP` locally in your shell or PowerShell profile.
2. Run `powershell -ExecutionPolicy Bypass -File .\local.ps1 -Action deploy-fly`.
3. Let the helper pass `--app <real-app>` plus build metadata to `flyctl deploy`.

That keeps the real app identifier out of Git while still making the normal deploy path deterministic.

If `flyctl auth whoami` starts reporting `no access token available` in a shell even though `C:\Users\thorn\.fly\config.yml` still has a saved login, `local.ps1` and the shared Python Fly helpers now fall back to that saved token for the current process. That keeps normal deploy and sync flows working without storing the token in tracked repo files or rewriting the persisted Fly login state.

For live content automation, use bearer tokens against `/api/v1/campaigns/<campaign-slug>/...`. DM/admin tokens can manage:

- campaign config values such as `current_session`
- published asset files under `assets/`
- published page files under `content/`
- staged session articles, including snapshots pulled from visible published wiki pages or Systems entries
- Character definition and import records through the content endpoints
- systems source policy and entry overrides
- combat tracker state and DM-side combat mutations

App-admin tokens can additionally manage the shared systems library through:

- `POST /api/v1/systems/imports/dnd5e`
- `GET /api/v1/systems/import-runs`
- `GET /api/v1/systems/import-runs/<import_run_id>`

That means the normal workflow can now be:

1. sync local state from Fly when you want a fresh mirror
2. test app changes locally
3. deploy app functionality to Fly
4. push live content changes through the API instead of editing the server filesystem manually
5. use the admin-only systems ingest API when shared DND 5E source data needs to be refreshed

## Fly Capacity And Upgrade Checklist

The current Fly shape is intentionally simple:

- one always-on machine
- one mounted volume at `/data`
- one SQLite database on that volume
- one Gunicorn worker with a small thread pool

That is still a valid live setup for modest use. In practice, keep the current shape when:

- you usually have one active table or campaign group at a time
- most traffic is page browsing with intermittent chat, combat, or API writes
- uptime expectations are tolerant of a brief interruption during deploys or a machine restart

Treat the following as upgrade triggers:

- users start hitting `database is locked`, `SQLITE_BUSY`, or similar write-contention symptoms
- session, combat, or API write activity feels slow when multiple people are active at once
- the single Fly machine is regularly close to its CPU or memory ceiling
- you want zero-downtime expectations instead of a single-machine service window during deploys
- you need more than one app machine for redundancy or traffic
- you expect multiple groups to use the app heavily at the same time

Recommended upgrade path:

1. Strengthen the current single-machine setup first.
   Increase the Fly VM size before changing the storage model. This is the lowest-risk step and may be enough for moderate growth.
2. Make backups and monitoring explicit.
   Keep regular DB/volume backups and watch Fly machine health, memory pressure, and app logs so upgrade timing is based on signals instead of guesswork.
3. Move the primary database from SQLite to Postgres before adding multiple app machines.
   The current SQLite-on-volume design is good for simplicity, but it is not the right long-term base for horizontal scaling or stronger availability.
4. Only add multi-machine Fly deployment after the database move.
   Multiple app machines with a single SQLite volume-backed writer is not the direction to scale this app.

A practical rule of thumb:

- if growth only means "more readers," upgrade the Fly VM first
- if growth means "more simultaneous writes" or "higher uptime expectations," plan the Postgres migration
- if growth means "redundancy across app machines," Postgres becomes a prerequisite

## Git And Release Workflow

Use Git for application state, and use the API plus Fly volume sync for content state.

- app code, templates, styles, scripts, docs, and sanitized fixtures belong in Git
- live SQLite files and live campaign content do not belong in Git
- content-only updates should go through the API and do not require `fly deploy`
- app functionality changes should be versioned, committed, and released only
  after the applicable review and operator gates pass

Candidate-producing work follows repo-root `AGENTS.md` and the canonical files
under `docs/workflows/`: one Scout brief and approved Requirements Freeze, one
implementation wave, one assembled candidate, and one independent verification
sweep per cycle. Pushes, pull requests, protected-target integration, deploys,
and live-data operations remain explicit user gates.

Recommended flow for other app changes when the relevant Git and deploy steps
are authorized:

1. sync from Fly first if you want local app data to match production
2. make and test the app change locally
3. review `git status` and confirm the diff is app-only
4. update `VERSION` when the app state has meaningfully changed
5. commit the change to `main`
6. push `main` to `origin`
7. deploy that pushed app revision to Fly

Recommended flow for content changes:

1. leave the app code alone unless the feature itself is changing
2. pull Fly state locally if you want a fresh mirror before editing
3. push content updates through the authenticated API
4. pull from Fly again locally if you want your active local copy to mirror the new live state

## Content Model

Each published page is a Markdown file with optional YAML frontmatter:

```yaml
---
title: Captain Rowan Vale
section: NPCs
type: npc
aliases:
  - Eliza
summary: A player-safe profile of Sample Campaign harbor captain Captain Rowan Vale.
reveal_after_session: 1
source_ref: Sample Campaign/NPCs/Harbor Watch/Captain Rowan Vale.md
---
```

Supported fields:

- `title`: display title
- `slug`: optional route slug; defaults to the relative file path
- `section`: top-level grouping shown in the UI
- `type`: freeform content type such as `npc`, `location`, `session`
- `aliases`: alternate names used for link resolution and search
- `summary`: short preview text
- `reveal_after_session`: hide the page until the campaign reaches that session number
- `source_ref`: optional pointer back to the GM-side source document
- `published`: if `false`, the app will not serve the page

Player-facing visibility is controlled by:

- `published`
- `reveal_after_session`

Editorial-only fields such as `source_ref` stay in frontmatter and internal tooling. They are not shown in the normal wiki page UI.

Published page files still matter operationally because they are the portable mirror format and the draft/publish pipeline still writes them, but the running app now reads published wiki pages from SQLite. Browser writes from DM Content -> Player Wiki, API writes, and publish flows update both the DB read model and the mirrored Markdown file so local/Fly sync and backups still behave the same way. In the browser lane, inline image uploads copy PNG, JPG, GIF, or WEBP files into campaign assets and update page image frontmatter in the same save. Staged/session articles can also open in the Player Wiki editor before publication; saving that promoted draft preserves session-article provenance and copies its staged image into campaign assets when no replacement image is supplied. Unpublish/archive keeps a risky page file recoverable, while hard delete is reserved for pages without backlink, character-hook, or session-provenance blockers.

## Campaign Config

Each campaign defines its own metadata in `campaign.yaml`. The important fields are:

- `title`
- `slug`
- `summary`
- `current_session`
- `system`
- `systems_library`
- `player_content_dir`
- `source_wiki_root`

Set `system: DND-5E` explicitly when preparing a new DND-5E campaign.
Omit `systems_library` to select the default library, which preparation seeds
if the catalog is empty. An explicit library must already exist and match the
campaign's ruleset. Existing archived Xianxia campaigns retain their binding.

Only content in the player content directory is published by the app. This avoids accidentally exposing GM-only notes.

A new campaign can start with an empty `content/` directory. For a prepared
campaign, use the supported unpublish action to remove a published page from
player view.

## Draft And Publish Workflow

Use the CLI to find source pages and import them into local drafts.

```powershell
& $python .\publish.py search sample-campaign Rowan
& $python .\publish.py draft sample-campaign "Sample Campaign\NPCs\Harbor Watch\Captain Rowan Vale.md" --dry-run
& $python .\publish.py draft sample-campaign "Sample Campaign\NPCs\Harbor Watch\Captain Rowan Vale.md"
```

Draft imports are marked with `published: false` and written to the campaign's
`drafts/` directory, outside the player Wiki. Review and redact the Markdown,
then open **DM Content → Player Wiki** in CPW and create a Wiki draft from the
reviewed material. Publish the draft there when it is ready for players.

## Character Import Workflow

Import a Markdown source sheet on a prepared installation by passing its
absolute path.

```powershell
& $python .\characters.py import sample-campaign 'C:\path\to\Rowan - Character Sheet.md'
```

For offline source discovery before runtime preparation, `characters.py search`
reads `character_source_root` and `character_source_glob` from the local campaign
configuration in the default project layout.

```powershell
& $python .\characters.py search sample-campaign Rowan
```

Markdown must supply a usable value in a supported sheet section. Presentation
Markdown exported by CPW is for reference. The importer can turn parseable
trackers into structured resources and retain ambiguous source text for review.

For DND-5E PDF form exports, use `pdf-pilot` to review a draft bundle or
`pdf-import` to commit the sheet. The pilot uses a temporary copy of an existing
SQLite database. Both commands require a usable form value, such as class and level,
Armor Class, maximum HP, or an ability score.

```powershell
& $python .\characters.py pdf-pilot sample-campaign .\Rowan.pdf
& $python .\characters.py pdf-import sample-campaign .\Rowan.pdf
```

SQLite stores the authoritative Character definition, import metadata, and
versioned play state. An import commits a new definition and import generation
with the corresponding state. First import initializes state. Reimport keeps
prior generations and reconciles the current state without resetting play
progress. If reconciliation leaves state unchanged, its saved value and
revision stay exact. Partial Markdown refreshes supplied values and preserves
omitted or blank values. Both formats retain approved links, spent tracker
state, and the managed portrait where applicable.

The publication queue maintains `definition.yaml` and `import.yaml` under
`campaigns/<campaign-slug>/characters/<character-slug>/` by default. These files
are derived mirrors of the committed generation. Use the documented Character
and backup recovery paths if a save or mirror needs repair. A verified backup
captures SQLite together with campaign files.

- [Character data contract](docs/current-state/characters-overview.md#current-data-contract)
- [DND-5E source and reimport rules](docs/current-state/characters-dnd5e.md#source-locking-and-reimport)
- [Local backup and restore](#local-backup-and-restore)

## Character Read Routes

Imported characters now have dedicated player-facing routes:

- `/campaigns/<campaign-slug>/characters`
- `/campaigns/<campaign-slug>/characters/<character-slug>`

The roster route is campaign-scoped and read-only. It includes a lightweight search over the character set.

The campaign's ruleset determines which Character operations are available.
DND-5E supports the level-1 builder, native editing, level-up, progression
repair, PDF import, and spellcasting management. Existing Xianxia Characters
remain readable with their existing permissions. Xianxia creation, import,
editing, deletion, and Cultivation are paused.

The detail route renders the structured character definition plus live SQLite-backed state in read mode:

- system-aware subpage navigation: DND-5E sheets include lanes such as `Quick Reference`, `Spellcasting`, `Features`, `Equipment`, `Inventory`, `Personal`, `Notes`, and `Controls`; Xianxia sheets use `Quick Reference`, `Martial Arts`, `Techniques`, `Resources`, `Skills`, `Equipment`, `Inventory`, `Personal`, `Notes`, and `Controls`
- an `Equipment` manager for authorized DND-5E editors to add Systems-linked
  or custom gear
- a portrait slot on `Personal`, stored as a campaign asset and shown in read mode and on editable Character views
- a permissioned `Controls` subpage with owner status, and admin assignment
  and checked deletion where supported
- current HP and temp HP
- saved Xianxia Stance, Jing/Qi/Shen, Yin/Yang, Dao, and active Stance/Aura
  values on the Resources subpage
- resource trackers
- spell slots
- attacks
- features and traits
- inventory and currency
- reference notes and biography

## Character Edit Paths

The normal DND-5E Character page supports quick state-backed edits. Legacy
`?mode=session` Character links resolve to that page with the requested `page`
argument:

- `/campaigns/<campaign-slug>/characters/<character-slug>?mode=session`

That compatibility path is not a separate visible lane.

The quick in-page edit lane on the normal Character page is available to:

- app `admin`
- campaign `dm`
- assigned `player` owner of that character

Campaign `observer` users remain read-only and do not get inline state-edit forms.

- Character supports HP, resource, spell, inventory, currency, and notes edits
  where authorized.
- `Advanced Editor` opens definition-level edits. Level-up and retraining have
  their own flows.
- Play Character opens the sheet during table play. Older `/session/character`
  bookmarks redirect to `/play?view=character`.
- Play Combat is a compact board with additional controls for the DM. The
  separate DM-only NPC view holds statblock details.

### Editable MVP State

For DND-5E sheets, the current normal Character inline lane supports:

- current HP
- temp HP
- generic resource tracker values
- spell slot usage
- inventory quantities for existing items
- currency values
- player notes

Archived Xianxia sheets display saved state. See
[the Xianxia reference](docs/current-state/characters-xianxia.md) for the retained
model and paused mechanics.

### Save Behavior

The inline state forms save immediately by form and follow the same revision-guard pattern used by Session and Combat.

Not every Character subpage or campaign system is yet fully migrated to this pattern. Profile text remains outside the inline state-edit scope for now, and
broader sheet maintenance and advancement tooling stay in `Advanced Editor`.

If a stale write is submitted, the app shows a conflict message and asks the user to refresh before trying again.

## Auth Bootstrap And Local User Management

The app now uses a local SQLite database for identity, memberships, session tracking, invite links, password reset links, and audit events.

It also stores mutable character state in the same SQLite database.

By default the database lives at:

```text
.local/player_wiki.sqlite3
```

That file is ignored by git.

### Common Local Admin Commands

Initialize the auth schema:

```powershell
& $python .\manage.py init-db
```

Create the first app-wide admin:

```powershell
& $python .\manage.py create-admin admin@example.com "Admin User" --password "replace-me"
```

Invite a user and print a local setup URL:

```powershell
& $python .\manage.py invite-user player@example.com "Player One" --actor-email admin@example.com
```

Grant campaign access:

```powershell
& $python .\manage.py set-membership player@example.com sample-campaign player --actor-email admin@example.com
```

Assign a character owner:

```powershell
& $python .\manage.py assign-character player@example.com sample-campaign rowan-vale --actor-email admin@example.com
```

Issue an admin-managed password reset:

```powershell
& $python .\manage.py issue-password-reset player@example.com --actor-email admin@example.com
```

Disable a user and revoke active sessions:

```powershell
& $python .\manage.py disable-user player@example.com --actor-email admin@example.com
```

The CLI remains the required admin path for MVP bootstrap and recovery. The internal admin screen is now available for lighter work, but it still stays a convenience layer on top of the same auth service.

## Internal Admin Screen

The app now includes a minimal internal admin screen for lighter operational work:

- `/admin`

It is available only to app-wide `admin` users.

Current admin screen capabilities:

- invite a new user
- review existing users
- open a user detail page
- review recent auth and access activity
- page through and export filtered audit activity as CSV
- set campaign membership
- edit or remove existing campaign memberships from the user detail view
- assign a visible character to a player
- clear existing character assignments from the user detail view
- generate invite links for invited users
- generate password reset links for active users
- disable another user

The screen intentionally stays thin. It uses the same underlying auth-store actions and audit events as the CLI, and the CLI remains the safer path for bootstrap, recovery, and bulk changes.

Recent activity panels are now available on:

- the main admin dashboard for cross-app activity
- each admin user-detail page for user-specific history

The admin activity views now support lightweight filtering by:

- free-text search
- event type
- campaign

They also now support:

- page navigation through longer activity histories
- CSV export of the currently filtered result set

The audit view intentionally redacts raw invite and password-reset URLs, so the log stays useful without becoming a store of live credentials.

## Local Backup And Restore

For local iteration, the app now includes a separate operations CLI:

```powershell
& $python .\ops.py backup
```

That writes a timestamped zip archive under:

```text
.local/backups
```

Each archive includes:

- a SQLite snapshot with accounts, committed Character definitions and import
  metadata, other committed sources, and versioned play state
- the current `campaigns/` directory
- a small manifest describing the archive format

You can add an optional filename label:

```powershell
& $python .\ops.py backup --label before-import
```

Backups from the current runtime use verified format v3. Use `inspect` to read
an archive's format and eligibility or `restore-rehearsal` to verify restoration
in a disposable workspace.

```powershell
$archive = '.\.local\backups\player-wiki-backup-EXAMPLE.zip'
& $python .\ops.py inspect $archive
& $python .\ops.py restore-rehearsal $archive
```

Direct restore and rehearsal accept verified v3 archives. Supported v1 and v2
archives can be inspected. For a direct restore, stop CPW and confirm the
database and campaigns paths selected by `PLAYER_WIKI_DB_PATH` and
`PLAYER_WIKI_CAMPAIGNS_DIR`. Use a genuinely absent target or one whose database
contents and campaign files match the archive. A genuinely absent target has
no database, SQLite sidecars, or campaign files. An existing database, including
one containing only the schema, requires a verified pre-restore safety backup
with a transaction-generated name. Use `--output-dir` to choose its directory.

```powershell
& $python .\ops.py restore $archive --yes
```

The `local.ps1` wrapper provides backup, rehearsal, and restore.

```powershell
powershell -ExecutionPolicy Bypass -File .\local.ps1 -Action backup -BackupLabel before-session
powershell -ExecutionPolicy Bypass -File .\local.ps1 -Action restore-rehearsal -BackupArchive $archive
powershell -ExecutionPolicy Bypass -File .\local.ps1 -Action restore -BackupArchive $archive -ForceRestore
```

The wrapper uses `-BackupDir` for the safety backup directory. Follow the
reported runtime status for any migration or preparation required before serving.
[Backup, migration, and recovery](docs/current-state/ops-deploy.md#backup-migration-and-recovery-contract)

## Configuration

Environment variables:

- `PLAYER_WIKI_ENV`: `development`, `testing`, or `production`
- `PLAYER_WIKI_SECRET_KEY`: required in production
- `PLAYER_WIKI_HOST`: local development bind host, defaults to `127.0.0.1`
- `PLAYER_WIKI_PORT`: local development port, defaults to `5000`
- `PLAYER_WIKI_BASE_URL`: base URL used when the CLI prints invite/reset links, defaults to the local host and port
- `PLAYER_WIKI_CAMPAIGNS_DIR`: optional override for the campaign content root, useful for testing against a temporary content set
- `PLAYER_WIKI_DB_PATH`: SQLite path for auth and other mutable MVP state, defaults to `.local/player_wiki.sqlite3`
- `PLAYER_WIKI_RELOAD_CONTENT`: `true` or `false`
- `PLAYER_WIKI_CONTENT_SCAN_INTERVAL_SECONDS`: how often to check for content changes when reload is enabled
- `PLAYER_WIKI_TRUST_PROXY`: enable `ProxyFix` when running behind nginx or another reverse proxy
- `PLAYER_WIKI_PROXY_FIX_HOPS`: number of trusted proxy hops, usually `1`
- `PLAYER_WIKI_PREFERRED_URL_SCHEME`: defaults to `https` when proxy trust is enabled
- `PLAYER_WIKI_SESSION_TTL_HOURS`: session lifetime for signed-in users, defaults to `336`
- `PLAYER_WIKI_SESSION_TOUCH_INTERVAL_SECONDS`: how often to update `last_seen_at`, defaults to `300`
- `PLAYER_WIKI_INVITE_TTL_HOURS`: invite link lifetime, defaults to `72`
- `PLAYER_WIKI_RESET_TTL_HOURS`: password reset link lifetime, defaults to `24`
- `PLAYER_WIKI_SESSION_COOKIE_NAME`: Flask session cookie name, defaults to `player_wiki_session`
- `PLAYER_WIKI_SESSION_COOKIE_SECURE`: defaults to `true` in production and `false` locally
- `PLAYER_WIKI_SESSION_COOKIE_SAMESITE`: defaults to `Lax`

## Production Deployment

Fly is the canonical supported production target. The supported shape keeps a
single app machine attached to the `/data` volume so SQLite and campaign
content retain one writer. Production dependency installations use the hashed
`requirements-prod.lock`. The tracked Dockerfile pins Python 3.12.12 on Debian
Bookworm to an immutable OCI index digest and preserves the real startup path:
`manage.py init-db`, then Gunicorn with one worker, four threads, and a 60-second
timeout. The tracked `iad` region and `player_wiki_data` volume name in
`fly.toml` are generic sample defaults; real Fly app identity stays local.

Use a local Docker Unix socket or Windows named pipe to exercise the pinned
image's default startup.

```powershell
powershell -ExecutionPolicy Bypass -File .\local.ps1 -Action runtime-check
```

The check prepares a disposable Docker volume and starts the image with its
default command on an ephemeral localhost port. It checks health, public app
metadata, dependency pins, and the single Gunicorn worker. It also confirms that
readiness fails when the fixture's campaign directory is missing and leaves
the directory absent. The check removes its containers, image, and volume.
[Runtime verification details](docs/current-state/ops-deploy.md#verification-contract)

For a secondary standalone Linux example, create a Python 3.12 environment and
install the same production lock:

```bash
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install --require-hashes -r requirements-prod.lock
```

Any SQLite-backed standalone example must also retain one app process and one
Gunicorn worker; threads are allowed. For example:

```bash
export PLAYER_WIKI_ENV=production
export PLAYER_WIKI_SECRET_KEY='replace-with-a-real-secret'
export PLAYER_WIKI_TRUST_PROXY=true
export PLAYER_WIKI_PROXY_FIX_HOPS=1
export PLAYER_WIKI_RELOAD_CONTENT=false
export PLAYER_WIKI_DB_PATH='/srv/campaign-player-wiki/.local/player_wiki.sqlite3'
gunicorn --workers 1 --threads 4 --timeout 60 -b 127.0.0.1:8000 wsgi:app
```

The tracked systemd and nginx files are generic secondary examples, not an
equally validated production target:

- Sample `systemd` unit: `deploy/campaign-player-wiki.service`
- Sample nginx config: `deploy/nginx-campaign-player-wiki.conf`
- Health endpoint: `/healthz`

Prepared deployments serve committed campaign data from SQLite. Local draft
edits enter that data through the supported publication workflow.

The local-first workflow is still the recommended place to iterate:

1. curate content on Windows
2. manage users locally with `manage.py`
3. validate behavior at `http://127.0.0.1:5000`
4. use the reviewed Fly workflow when the app is ready for production

## Dependency Locks And Optional Diagnostics

The local and production Python baseline is 3.12.12. The development lock
adds Playwright for optional live latency diagnosis; browser binaries are
installed separately. Refresh locks with uv 0.9.28 when a direct requirement
changes:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\refresh_requirements_locks.ps1 -Write
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\refresh_requirements_locks.ps1 -Check
```

Choose the delivery route in [AGENTS.md](AGENTS.md). Consequential changes
and protected releases use independent review of the exact frozen candidate
under [Repo Guardrails](docs/workflows/repo-guardrails.md).
Focused diagnostics, including `local.ps1 -Action environment-check`,
`local.ps1 -Action runtime-check`, and `scripts/measure_live_latency.py`,
are available when they resolve a concrete uncertainty.
