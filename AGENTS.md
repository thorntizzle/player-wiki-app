# Campaign Player Wiki

The current Git root is the app root. Start with the
[README](README.md#local-first-quick-start) for local commands. Use
[docs/current-state](docs/current-state/INDEX.md) for shipped behavior, then
confirm it in the owning source and available evidence. Use `.local/roadmaps/`
for unresolved work or explicitly named evidence packages.

## Choose the delivery route

- **Routine local change.** For bounded edits within existing contracts, one
  owner can inspect, edit, and verify the affected behavior. Examples include
  presentation copy, styling, and display fixes within established behavior
  and audience boundaries. Check Git status and worktree ownership, trace the
  affected path, and review the final diff. Use a focused local diagnostic
  when inspection cannot resolve a material execution question.
- **Documentation.** Check the owned diff, accuracy, links, and formatting.
  Canonical workflow, plan, policy, requirements, migration, and operator-runbook
  docs also receive one focused independent semantic review.
- **Bounded local tooling.** Use the existing compact route for development or
  evidence tooling within existing application and protected-operation contracts.
- **Changes requiring independent candidate review.** Use the canonical
  lifecycle when changing authorization, privacy, visibility or publication
  behavior, data custody, persistence or integrity, schema or migrations,
  concurrency/retry semantics, runtime contracts, or related security,
  compatibility, or preservation guarantees. Use it for protected integration
  or release and when impacts cannot be bounded with confidence.

[Proportionate Delivery](docs/workflows/agent-operating-model.md#proportionate-delivery)
defines the routes by their actual effects, including later execution.
[Repo Guardrails](docs/workflows/repo-guardrails.md) owns validation and the
exact toolchain requirements where applicable. CPW's former automated suite
and candidate gate are retired. Use `./local.ps1` or the configured shared
Python environment for local diagnostics.

For new goals and other authorized local work, the operating model's
[candidate repair rules](docs/workflows/agent-operating-model.md#assembled-freeze-and-candidate-budgets)
let evidence-backed repairs continue within the original scope and authority.

## Ownership and authority

- Before tracked changes or implementation validation, inspect
  `git status --short --branch` and `git worktree list --porcelain`. Keep
  unrelated work separable and confirm exclusive ownership of the edited paths.
  Main is the sole active worktree by default. An additional active worktree
  requires explicit authority for a named need.
- Before assigning or resuming a lane, follow
  [Instruction Delivery And Reuse](docs/workflows/worktrees.md#instruction-delivery-and-reuse).
  Frozen or stopped work retains its bound authority, evidence, verdicts, and
  allowances. Adopting these rules for future work grants no replay or new
  allowance for an existing packet.
- Keep live SQLite, private campaign and vault material (including
  `campaigns/{campaign-slug}/`), secrets, personal paths, private identifiers,
  proprietary source data, backups, and protected evidence out of Git.
  Preserve player/GM visibility, authorization, and player-safe publication
  boundaries on all affected paths.
- Commit/push, protected-target integration, PR, merge, deploy, live
  content/data or credential writes, destructive operations, unusual branch
  or remote changes, and unresolved product, architecture, compatibility,
  privacy, or security-policy decisions require explicit matching authority.

## Domain routes

- Characters: `$campaign-player-wiki-characters`
- Combat, Session, DM Content, polling, and rerender stability: `$campaign-player-wiki-live`
- Systems sources, imports, rules, and rendering: `$campaign-player-wiki-systems`
- Player-safe wiki and session publication: `$campaign-player-wiki-publishing`
- Runtime, validation, Git, Fly, backup, auth, and SQLite: `$campaign-player-wiki-ops-deploy`
- Feedback capture without implementation: `$campaign-player-wiki-feedback-logger`
- Broad or mixed app work: `$campaign-player-wiki-app`
- GM/canon vault source work: `$campaign-wiki-vault`

Use the [workflow index](docs/workflows/INDEX.md) and open only the reference
needed for the current route. Ordinary close-out gives the scope, checks,
findings, and unresolved decisions. Maintain owning current-state and skill
guidance under [Current-State And Skill Maintenance](docs/workflows/agent-operating-model.md#current-state-and-skill-maintenance).
