# Incident Diagnostics

Status: runtime contract and operator procedure

## Stream and privacy boundary

`PLAYER_WIKI_INCIDENT_DIAGNOSTICS_ENABLED` defaults on and can be set to `false`
independently of the older request trail and live timing switches. Events use
the existing application logger/stdout as one `incident_event_v1` JSON line.
It emits at WARNING so the event is available at the normal production logger
threshold without enabling unrelated INFO logs. WARNING here is a transport
level, not a claim that every recorded access or request is faulty.
No new storage or retention service exists. Confirm the hosting platform's log
availability and retention before an incident; absence of a line is not proof
that an action did not happen.

The allowlisted schema contains `schema`, `event`, random request-local
`request_id`, static `endpoint_category` and `operation`, bounded `method`,
integer `duration_ms`, database query/write/commit/rollback counts, and,
when relevant, numeric `status`, access `decision`, `reason`, `scope`, `role`,
`visibility`, or aggregate recovery counts. The optional
`X-Incident-Request-ID` response header supports correlation. Repeated events
for one request share the same ID. Counts are request-scoped instrumentation,
not a transaction receipt.

Generic `request_outcome` records contain HTTP status, timing, and database
counters without a `decision`. They show an observed response, not whether a
write happened, was refused, rolled back, or is safe to retry. Access decisions
and named operation outcomes have their own event-specific meanings.

The isolated prepared-rest prototype adds `counter_write_path` only to a
long-rest Character POST's `request_outcome`: `prepared` records that the
prepared writer reached its post-CAS marker; `native_or_refused` means that
marker was not reached. The field is derived from server state, contains no
target identifiers, and is diagnostic only. A later commit can still fail;
the marker alone proves neither commit nor absence of reconstruction. The
existing `X-Prepared-Character-Write: ready` response signal is unchanged.

No event includes raw URL/path/query, request or response content, headers or
tokens, IP, account/campaign/character/page identifiers or slugs, filesystem
path, dynamic operation ID/digest, exception message, or audit metadata.
Endpoint categories and decision fields are fixed enums; numeric fields are
clamped. The logger is best effort, so its failure must never change an access
decision or write result. Other older log streams may have separate privacy
properties; use only `incident_event_v1` as this contract's event source.

Example with fabricated correlation only:

```text
incident_event_v1 {"db_commit_count":0,"db_query_count":0,"db_rollback_count":0,"db_write_count":0,"duration_ms":1,"endpoint_category":"api","event":"access_decision","method":"POST","operation":"http_request","reason":"authentication_required","request_id":"0123456789abcdef01234567","scope":"content","role":"anonymous","decision":"deny","schema":"incident_event_v1"}
```

## Isolated native Character read attribution prototype

The retained local prototype extends existing `LIVE_DIAGNOSTICS` Character
read timings; this is not a deployment or a production performance result.
Existing route classification and disabled-diagnostics behavior are unchanged.
`Server-Timing` uses `character-<component>;dur=<milliseconds>` and
`X-Character-Read-<Component>-Ms` retains the same numeric duration format.
The added fixed components are:

- `session-roster`: Session chooser construction, from card-list initialization
  through prepared/native admission, card assembly and selected/href fields.
- `roster-phase-open`, `roster-phase-finish`, `roster-phase-cleanup`,
  `roster-campaign`, `roster-pages`: only source purpose `roster-card-read`.
- `selected-phase-open`, `selected-phase-finish`, `selected-phase-cleanup`,
  `selected-campaign`, `selected-pages`: only source purpose
  `selected-character-read`.

Open covers the existing BEGIN, phase construction, phase assignment and count,
ending before the caller's yield. Finish covers only the original `finish()`
call. Cleanup covers the original invalidation, owned rollback and cleanup
exception handling, preserving their order. Campaign covers the original
configuration/page mapping, hydration, alias index and link resolution. Pages
covers the original visible-record resolution, sorting and thawing. Unsupported
purposes and calls outside a Flask request use a no-op context before any
request-local diagnostics lookup; CLI/worker paths remain unmeasured.
Campaign/pages timing reads only the captured native phase instance dictionary;
custom phase subclasses or replacement dictionaries retain no-op timing. A
caller-supplied diagnostics component map lacking a new attribution key also
uses no-op timing for that key; existing component validation is unchanged.

Each fixed component also emits `X-Character-Read-<Component>-Count`, a numeric
integer clamped to 0 through 2147483647. Counts record attempted entries into
`measure`, including entries whose body raises; they distinguish repeated
hydrations from a few expensive calls. Access uses its existing separate
completion timer rather than `measure`, so its entry count remains zero.
No identifier, source value, callback name or exception text is recorded.

All spans are inclusive elapsed wall time, not CPU time. Chooser total includes
its source lifetimes. Campaign hydration can nest in open or in a consumer
body; page materialization can occur in a consumer body. Selected presentation,
page-record, catalog and manager spans can also nest or overlap, and database
time overlaps applicable spans. These values must not be summed or subtracted
as independent CPU/arithmetic attribution. A roster remainder is not proven
mechanics cost; unmeasured work remains unknown. Counters and timings neither
reuse a source proof nor change source freshness/transaction ownership.

## Optional isolated real-request profiling

The local normal `run.py` entry can opt into the installed Werkzeug request
profiler with `PLAYER_WIKI_LOCAL_PROFILE_DIR`. It is disabled by default and
requires existing live diagnostics plus an absolute, existing directory outside
the source checkout. Set it only for a bounded local investigation and remove
it for unprofiled timing comparisons. It does not activate through HTTP and
module/Gunicorn import does not enable it. Setup failures remain inside normal
runtime cleanup.

This is the real WSGI application with its normal authentication, sources and
response. The standard middleware buffers the eager HTML response, profiles its
actual execution and writes `request.<timestamp>.prof` with no request path in
the filename or automatic stdout statistics. Treat the files as private: they
contain source paths, function names, call counts and timings. They do not dump
arguments or locals. Profiling changes execution cost, so its wall times are
causal diagnostic evidence rather than latency benchmarks. Do not infer
streaming or iteration-failure behavior from this eager HTML diagnostic, and
do not use profiling as a routine acceptance gate or production monitor.

## Incident drill

This procedure is for a concrete incident or uncertainty. It is not a routine
candidate acceptance drill; candidate acceptance follows the independent
precommit adversarial review in [Repo Guardrails](workflows/repo-guardrails.md).

1. Record the symptom, time window, environment, and authorized scope outside
   tracked history. Verify that the stream is enabled; a live configuration
   change or deploy needs its separate operator approval.
2. Use a disposable local database and content root for reproduction. Send an
   anonymous browser access, an API access, a hidden resource read, an allowed
   read, one refused mutation, and one authorized mutation only against this
   disposable environment. Exercise wiki reconciliation and character apply
   only when a disposable case can be safely induced.
3. Take `X-Incident-Request-ID` from the response and search application logs
   for the exact ID. Group `access_decision`, `request_start`,
   `request_outcome`/`request_exception`, and named `operation_outcome`
   records. Compare observational HTTP status, duration, and DB counters with
   event-specific access and operation decisions. Do not infer a write outcome
   from the generic response record or copy raw production logs into tracked
   files.
4. For a possible interrupted file publication, distinguish `confirmed`,
   `pending`, `refused`, and `uncertain`; inspect the existing read-only
   reconciliation procedure before any repair. Both 2xx and >=400 responses
   can coexist with side effects. Inspect named operation and data-level
   evidence before any retry or repair; escalate missing or conflicting
   evidence rather than inferring success, rollback, or retry safety.
5. Redact and retain only the minimum incident evidence under approved local
   storage. Document any missing lines, disabled logging, sampling or retention
   gaps, and scope that was not reproduced. Seek explicit approval before any
   deploy, live write, credential, recovery, or retention change.

Diagnostics narrow hypotheses and support correlation. They cannot prove
correctness, establish the absence of silent faults, or replace data-level
inspection when a write's outcome is uncertain.

For native Session roster attribution, distinguish the whole `session-roster`
span from phase open/finish/cleanup and their nested campaign/page spans. A
large roster remainder includes source qualification and data handling; it is
not evidence that character arithmetic alone is expensive. The isolated request
YAML cache uses bounded recency after successful detached hits. Keep parser
costs, cache-policy hypotheses and actual unprofiled latency comparisons separate;
the presence of repeated parses does not identify every eviction or miss cause.

Native Session source-fact diagnostics additionally expose fixed roster/selected
`catalog-shape-check`, `catalog-shape-reuse` and `guard-catalog-direct` components.
The shape-check duration encloses the actual structural checker. Reuse and
direct-guard entries count completed branches; their small completion spans do
not measure the preceding operation's latency. Counts establish observed branch
selection, not coverage of custom/error/changed-state or concurrent behavior.
Fresh guard SQL and row interpretation still execute on the direct path.
