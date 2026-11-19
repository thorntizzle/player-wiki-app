# Roadmap Automation Reference

Use for inspecting or preparing the external Codex-driven roadmap runners.
The scripts historically live under `my_scripts/scripts/roadmaps`, outside
this app repository. Verify their actual source, configured interpreter,
target repository and supported arguments before launch. This document does
not change their implementation or grant permission to run them.

## Authority And Legacy Defaults

Some existing runners default to `--finish-mode ship` and include host-side
commit/push recovery. That is executable legacy behavior, not a human grant.
A task checkbox, mode flag, worker summary, skills-tree access or `Commit:`
line supplies no Git, deployment, live-data or shared-document authority.

Without existing matching shipping authority, explicitly select
`--finish-mode local-only --deploy-mode skip --live-sync-mode skip`.
Do not launch if the runner cannot enforce the current task's ownership,
candidate lifecycle, stop conditions and side-effect limits. In particular,
an autonomous sequence of unchecked boxes must not create new candidate
allowances or bypass independent exact-candidate review.

Commit/push, protected integration, deployment and live sync each require
matching authority under [Repo Guardrails](workflows/repo-guardrails.md).
Reuse a grant already covering the exact operation; do not ask again merely
because a different wrapper performs it. Local-only mode does not authorize
protected local data writes or edits to unrelated files.

Host recovery must preserve the exact reviewed candidate and owned path set,
target and shipping grant. Do not enable recovery based only on a blocked
worker's `Commit:` line. If those properties cannot be proved, leave the
operation unperformed and return its concrete state. The runner's fallback
implementation must be reviewed before reuse; this reference does not certify
its enforcement.

## Base Setup And Inspection

Use the configured interpreter in the actual script workspace. Verify app
root/worktree and current `AGENTS.md`; an old workspace directory or model
default is not current toolchain or model-selection authority. Inspect the
runner's source/help and generated prompt for the task in hand. A dry run
prints a proposed assignment and is not approval to execute it.

Examples below use the historical script-relative locations. Resolve those
locations and the interpreter before use; no dependency installation is implied.

```powershell
.\.venv\Scripts\python.exe .\scripts\roadmaps\run_systems_roadmap.py --dry-run --finish-mode local-only --deploy-mode skip --live-sync-mode skip
.\.venv\Scripts\python.exe .\scripts\roadmaps\run_ux_roadmap.py --dry-run --finish-mode local-only --deploy-mode skip --live-sync-mode skip
.\.venv\Scripts\python.exe .\scripts\roadmaps\run_character_needed_coverage_roadmap.py --dry-run --finish-mode local-only --deploy-mode skip --live-sync-mode skip
.\.venv\Scripts\python.exe .\scripts\roadmaps\run_xianxia_roadmap.py --dry-run --finish-mode local-only --deploy-mode skip --live-sync-mode skip
.\.venv\Scripts\python.exe .\scripts\roadmaps\run_feedback_roadmap.py --list-items
```

Do not infer that a runner is suitable merely because it accepts these flags.
Changes to external runner source belong to that repository's authorized
implementation scope, not this app's documentation-only route.

## Roadmap Authoring Pattern

A roadmap proposes product outcomes, dependencies, decisions and non-goals.
Checklist items are bounded assignments inside an approved requirements
freeze, not independent permission to create, accept, ship or deploy a
candidate. Group related producer/consumer changes into a complete supported
journey rather than making each guard or checkbox a new repair cycle.

Each assignment identifies its owned surface, inputs, expected outcome,
compatibility and preservation contract, affected entry-to-side-effect paths,
and any concrete uncertainty that warrants an optional focused diagnostic.
Use [AGENTS](../AGENTS.md) for the canonical lifecycle and current role/lane
ownership; the runner cannot replace its Scout, freeze or independent review.

Mark only actual completed scope. Distinguish source acceptance, saved native
outcomes, custody, performance and deployment. A refused or skipped operation
does not earn completion credit. Preserve failed evidence and cumulative
program controls; do not let another invocation reset them.

Maintain affected current-state and specialist guidance under
[Current-State And Skill Maintenance](workflows/agent-operating-model.md#current-state-and-skill-maintenance).
Filesystem access to personal skills permits no edits outside task scope.
Keep pending candidate status and repair chronology in local program records.

## Systems Roadmap

Historical runner: `scripts/roadmaps/run_systems_roadmap.py`.
It selects sequential unchecked work; inspect the actual roadmap/target before
assigning any item. Source policy and live Systems writes remain separate
authority boundaries.

## UX Roadmap

Historical runner: `scripts/roadmaps/run_ux_roadmap.py`.
Keep focus, drafts, selection, visibility and shared-shell ownership explicit.
A UI task does not imply deployment or completion of a historical browser gate.

## Feedback Roadmap

Historical runner: `scripts/roadmaps/run_feedback_roadmap.py`.
Its selective interface includes `--item`, `--items` and `--all-items`.
Verify their actual current semantics. Selecting all feedback does not approve
all proposed architecture or product decisions.

## Character Needed Coverage Roadmap

Historical runner: `scripts/roadmaps/run_character_needed_coverage_roadmap.py`.
Preserve source/edition policy, accepted reconstruction and current/spent play
state. A checklist entry is not authority to resume a stopped program or exceed
its existing candidate, repair or native-operation allowances.

## Xianxia Roadmap

Historical runner: `scripts/roadmaps/run_xianxia_roadmap.py`.
Keep DND-only behavior and the Xianxia storage/progression contract separate.

## Artifacts And Close-Out

The historical runner outputs include prompts, console logs, last messages
and per-attempt events under the target repository's ignored
`.local/roadmap-runs/`. Verify the actual output paths and keep protected
evidence out of Git. Immutable prompts/logs describe what ran; they do not
become current policy or authority.

Close out with the exact target/source identity, actual changes, review and
diagnostic limits, cumulative consumption and side-effect outcomes. Preserve
blocked Git work as blocked unless matching authority and exact candidate
identity support a safe continuation. Do not manufacture a `Commit:` recovery
instruction to get past an unresolved review, ownership or authorization gate.
