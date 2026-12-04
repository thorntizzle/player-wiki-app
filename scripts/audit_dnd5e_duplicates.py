from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from flask import Flask, g

from player_wiki.auth import systems_browse_visibilities_for_role
from player_wiki.auth_store import AuthStore
from player_wiki.campaign_visibility import VISIBILITY_ORDER
from player_wiki.committed_publication import CommittedSourceConflict, active, config
from player_wiki.system_policy import DND_5E_SYSTEM_CODE, normalize_system_code
from player_wiki.systems_access import select_source_browse_entry_ids
from player_wiki.systems_importer import (
    CLASS_DATASET_KEYS,
    DATASETS,
    SUPPORTED_ENTRY_TYPES,
    Dnd5eSystemsImporter,
)
from player_wiki.systems_service import SystemsService
from player_wiki.systems_store import SystemsStore

DEFAULT_DND5E_EXPORT_ROOT = Path.home() / "Documents" / "dnd5e-source-export"
DEFAULT_LOCAL_DB_PATH = REPO_ROOT / ".local" / "player_wiki.sqlite3"


@dataclass(slots=True)
class AuditRow:
    source_id: str
    entry_type: str
    title: str
    source_path: str
    page: str
    class_name: str
    class_source: str
    subclass_name: str
    subclass_source: str
    level: str
    payload_hash: str
    identity_seed: str
    has_content: bool

    @property
    def is_stub(self) -> bool:
        return not self.page and not self.has_content

    @property
    def context_key(self) -> tuple[str, str, str, str, str]:
        return (
            self.class_name,
            self.class_source,
            self.subclass_name,
            self.subclass_source,
            self.level,
        )

    def describe(self) -> str:
        parts = [
            f"path={self.source_path}",
            f"page={self.page or '-'}",
        ]
        if self.class_name or self.class_source:
            parts.append(f"class={self.class_name or '-'}[{self.class_source or '-'}]")
        if self.subclass_name or self.subclass_source:
            parts.append(f"subclass={self.subclass_name or '-'}[{self.subclass_source or '-'}]")
        if self.level:
            parts.append(f"level={self.level}")
        parts.append(f"content={'yes' if self.has_content else 'no'}")
        return " | ".join(parts)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Compare upstream rows, import preview, stored Systems rows, and optional campaign browse eligibility."
    )
    parser.add_argument("source_ids", nargs="+", help="One or more source IDs, such as TCE or XGE.")
    parser.add_argument(
        "--data-root",
        default=str(DEFAULT_DND5E_EXPORT_ROOT),
        help="Path to the local DND 5E source export root.",
    )
    parser.add_argument(
        "--db-path",
        default=str(DEFAULT_LOCAL_DB_PATH),
        help="Path to the local Campaign Player Wiki SQLite database.",
    )
    parser.add_argument("--campaign", help="Optional campaign slug from the committed SQLite snapshot.")
    parser.add_argument(
        "--audience", choices=("public", "observer", "player", "dm", "admin"),
        help="Hypothetical browse role to project for the selected campaign.",
    )
    parser.add_argument("--output", help="Optional path to write the local Markdown report.")
    return parser


def stable_hash(value: Any) -> str:
    payload = json.dumps(value, sort_keys=True, ensure_ascii=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def normalize_text(value: Any) -> str:
    return str(value or "").strip()


def value_has_content(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, list):
        return any(value_has_content(item) for item in value)
    if isinstance(value, dict):
        return any(value_has_content(item) for item in value.values())
    return True


def raw_row_has_content(raw_entry: dict[str, Any]) -> bool:
    content_fields = (
        raw_entry.get("entries"),
        raw_entry.get("entriesHigherLevel"),
        raw_entry.get("classFeatures"),
        raw_entry.get("subclassFeatures"),
        raw_entry.get("optionalfeatureProgression"),
    )
    return any(value_has_content(value) for value in content_fields)


def build_raw_row(
    importer: Dnd5eSystemsImporter,
    source_id: str,
    entry_type: str,
    raw_entry: dict[str, Any],
    source_path: str,
) -> AuditRow:
    return AuditRow(
        source_id=source_id,
        entry_type=entry_type,
        title=normalize_text(raw_entry.get("name")),
        source_path=source_path,
        page=normalize_text(raw_entry.get("page")),
        class_name=normalize_text(raw_entry.get("className")),
        class_source=normalize_text(raw_entry.get("classSource")).upper(),
        subclass_name=normalize_text(raw_entry.get("subclassShortName")),
        subclass_source=normalize_text(raw_entry.get("subclassSource")).upper(),
        level=normalize_text(raw_entry.get("level")),
        payload_hash=stable_hash(raw_entry),
        identity_seed=importer._build_entry_identity_seed(entry_type, raw_entry),
        has_content=raw_row_has_content(raw_entry),
    )


class SourceInputs:
    """Record the exact bytes consumed and reject a change between passes."""

    def __init__(self, root: Path):
        self.root = root.resolve()
        self.observed: dict[str, tuple[str, str | None]] = {}
        self.changed = False

    def read(self, path: Path) -> Any:
        relative = path.relative_to(self.root).as_posix()
        try:
            if not path.resolve().is_relative_to(self.root):
                self.record(relative, "outside supplied root", None)
                raise ValueError("A source input resolves outside the supplied root.")
            payload = path.read_bytes()
        except FileNotFoundError:
            self.record(relative, "missing", None)
            raise
        except OSError:
            self.record(relative, "unreadable", None)
            raise

        digest = hashlib.sha256(payload).hexdigest()
        try:
            data = json.loads(payload.decode("utf-8"))
        except (ValueError, RecursionError):
            self.record(relative, "invalid JSON or UTF-8", digest)
            raise
        self.record(relative, "read", digest)
        return data

    def record(self, relative: str, status: str, digest: str | None) -> None:
        observation = (status, digest)
        if relative in self.observed and self.observed[relative] != observation:
            self.changed = True
            self.observed[relative] = ("changed during audit", None)
            raise ValueError("An input changed between observations.")
        self.observed[relative] = observation


class ObservedImporter(Dnd5eSystemsImporter):
    def __init__(self, inputs: SourceInputs, library_slug: str):
        super().__init__(store=None, systems_service=None, data_root=inputs.root, library_slug=library_slug)
        self.inputs = inputs
        self.read_paths: set[str] = set()
        self.evaluated_arrays: set[str] = set()

    def _source_json_exists(self, path: Path) -> bool:
        relative = path.relative_to(self.data_root).as_posix()
        if not path.resolve().is_relative_to(self.data_root):
            self.inputs.record(relative, "outside supplied root", None)
            raise ValueError("A source input resolves outside the supplied root.")
        exists = super()._source_json_exists(path)
        if not exists:
            self.inputs.record(relative, "missing", None)
        return exists

    def _read_source_json(self, path: Path) -> Any:
        self.read_paths.add(path.relative_to(self.data_root).as_posix())
        return self.inputs.read(path)

    def _source_candidate_array(self, payload: dict[str, Any], key: str) -> Any:
        rows = super()._source_candidate_array(payload, key)
        if key in payload and isinstance(rows, list):
            self.evaluated_arrays.add(key)
        return rows


@dataclass
class Evidence:
    status: str
    rows: list[AuditRow] | None = None
    basis: tuple[str, ...] = ()


def load_raw_rows(importer: ObservedImporter, source_id: str) -> Evidence:
    inputs = importer.inputs
    if not inputs.root.is_dir():
        return Evidence("Source root unavailable")

    rows: list[AuditRow] = []
    coverage: list[str] = []
    evaluated = 0

    def entries(path: Path, families: dict[str, str]) -> None:
        nonlocal evaluated
        relative = path.relative_to(inputs.root).as_posix()
        labels = ", ".join(f"{kind}/{key}" for kind, key in families.items())
        try:
            payload = inputs.read(path)
        except (ValueError, OSError, RecursionError):
            status = inputs.observed.get(relative, ("unavailable", None))[0]
            coverage.append(f"`{relative}` {status} ({labels})")
            return
        for kind, key in families.items():
            data = payload.get(key) if isinstance(payload, dict) else None
            if not isinstance(data, list):
                coverage.append(f"`{relative}` has no array for `{kind}/{key}`")
                continue
            matched = [
                row for row in data
                if isinstance(row, dict) and normalize_text(row.get("source")).upper() == source_id
            ]
            rows.extend(build_raw_row(importer, source_id, kind, row, relative) for row in matched)
            evaluated += 1
            coverage.append(f"`{relative}` evaluated `{kind}/{key}` ({len(matched)} matching rows)")

    for dataset in DATASETS:
        entries(dataset.resolve_path(inputs.root, source_id), {dataset.entry_type: dataset.json_key})
    index_path = inputs.root / "data/class/index.json"
    try:
        index = inputs.read(index_path)
    except (ValueError, OSError, RecursionError):
        status = inputs.observed.get("data/class/index.json", ("unavailable", None))[0]
        coverage.append(f"`data/class/index.json` {status}. Class-family discovery unavailable.")
    else:
        if isinstance(index, dict) and all(isinstance(name, str) for name in index.values()):
            coverage.append(f"`data/class/index.json` referenced {len(set(index.values()))} files.")
            for name in sorted(set(index.values())):
                candidate = index_path.parent / name
                if not candidate.resolve().is_relative_to(index_path.parent.resolve()):
                    coverage.append("A class index file points outside the class directory.")
                    continue
                entries(candidate, CLASS_DATASET_KEYS)
        else:
            coverage.append("`data/class/index.json` has no valid class-file index.")

    return Evidence(
        "Evaluated the listed arrays" if evaluated else "No declared arrays evaluated",
        rows if evaluated else None, tuple(coverage),
    )


def normalized_row(
    source_id: str, entry_type: str, title: str, source_path: str, page: str,
    metadata: dict[str, Any], body: dict[str, Any], identity_seed: str = "",
) -> AuditRow:
    return AuditRow(
        source_id, entry_type, title, source_path, page,
        normalize_text(metadata.get("class_name")), normalize_text(metadata.get("class_source")).upper(),
        normalize_text(metadata.get("subclass_name")), normalize_text(metadata.get("subclass_source")).upper(),
        normalize_text(metadata.get("level")), stable_hash({"metadata": metadata, "body": body}),
        identity_seed, value_has_content(body),
    )


def preview_import(importer: ObservedImporter, source_id: str) -> Evidence:
    if not importer.data_root.is_dir():
        return Evidence("Source root unavailable")
    files: list[str] = []
    attempted = [f"Importer families examined by the enumerator `{', '.join(SUPPORTED_ENTRY_TYPES)}`."]
    try:
        entries = importer.enumerate_source_entries(
            source_id, entry_types=list(SUPPORTED_ENTRY_TYPES), source_files=files, imported_by_type=Counter(),
        )
    except (OSError, ValueError, TypeError, AttributeError, KeyError, IndexError, RecursionError):
        return Evidence("Enumeration failed. No candidate totals are available.", basis=tuple(attempted))
    if importer.read_paths:
        attempted.append("Enumerator inputs " + ", ".join(f"`{path}`" for path in sorted(importer.read_paths)) + ".")
    if not importer.evaluated_arrays and not entries:
        return Evidence("No usable candidate arrays evaluated by the enumerator", basis=tuple(attempted))
    if importer.evaluated_arrays:
        arrays = ", ".join(sorted(importer.evaluated_arrays))
        attempted.append(f"Evaluated candidate arrays `{arrays}`.")
    if files:
        attempted.append("Importer contribution paths " + ", ".join(f"`{path}`" for path in files) + ".")
    rows = [
        normalized_row(
            source_id, row["entry_type"], row["title"], row["source_path"], row["source_page"],
            row["metadata"], row["body"], row["_import_identity"][0],
        )
        for row in entries
    ]
    return Evidence("Enumerated replacement candidates", rows, tuple(attempted))


def load_storage(connection, store, library_slug: str, source_id: str):
    rows = connection.execute(
        """
        SELECT id, entry_key, slug, entry_type, title, source_path, source_page, metadata_json, body_json
        FROM systems_entries
        WHERE library_slug = ? AND source_id = ?
        ORDER BY id
        """, (library_slug, source_id),
    ).fetchall()
    snapshot: dict[int, AuditRow] = {}
    invalid = set()
    for row in rows:
        try:
            metadata = json.loads(row["metadata_json"] if row["metadata_json"] is not None else "{}")
            body = json.loads(row["body_json"] if row["body_json"] is not None else "{}")
            if not isinstance(metadata, dict) or not isinstance(body, dict):
                raise ValueError("Stored content has an unsupported shape.")
        except (ValueError, TypeError, RecursionError):
            invalid.add(row["id"])
            continue
        snapshot[row["id"]] = normalized_row(
            source_id, normalize_text(row["entry_type"]), normalize_text(row["title"]),
            normalize_text(row["source_path"]), normalize_text(row["source_page"]), metadata, body,
        )

    provenance = [[{"sqlite_blob_hex": value.hex()} if isinstance(value, bytes) else value
                   for value in row] for row in rows]
    basis = [
        f"Library `{library_slug}`.",
        f"Selected physical rows `{len(rows)}`.",
        f"Row manifest SHA-256 `{stable_hash(provenance)}`.",
    ]
    if invalid:
        basis.append(f"Excluded `{len(invalid)}` rows with invalid stored JSON.")
    try:
        revision = store.get_durable_revision(connection=connection)
    except (sqlite3.Error, TypeError):
        basis.append("Durable Systems revision unavailable in this database.")
    else:
        basis.append(f"Durable Systems revision `{revision}`.")
    try:
        runs = store.list_import_runs(library_slug=library_slug, source_id=source_id, limit=None)
    except (sqlite3.Error, KeyError, IndexError, ValueError, TypeError, OverflowError):
        basis.append("Import-run history unavailable in this database.")
    else:
        completed = max(
            (run for run in runs if run.status == "completed" and run.completed_at is not None),
            key=lambda run: (run.completed_at, run.id),
            default=None,
        )
        if completed is None:
            basis.append("No import-run receipt with a recorded completion time for this library and source.")
        else:
            families = completed.summary.get("replaced_entry_types") or []
            family_label = ", ".join(str(kind) for kind in families) if isinstance(families, list) else ""
            family_label = family_label or "unrecorded"
            basis.append(
                f"Latest completed import receipt `{completed.id}`, version `{completed.import_version}`, "
                f"completed `{completed.completed_at}`, with replaced families `{family_label}`."
            )
    status = "Evaluated readable stored rows"
    if invalid and not snapshot:
        status = "All selected stored rows had invalid JSON"
    audited_rows = list(snapshot.values()) if snapshot or not invalid else None
    return Evidence(status, audited_rows, tuple(basis)), snapshot, invalid


def campaign_browse(
    *, service: SystemsService, campaign_slug: str, system_code: str, source_id: str,
    audience: str, snapshot: dict[int, AuditRow], invalid: set[int],
) -> Evidence:
    states = {
        state.source.source_id: state
        for state in service.list_existing_campaign_source_states(campaign_slug)
    }
    state = states.get(source_id)
    if state is None:
        return Evidence("Source absent from the campaign-bound catalog")
    basis = (f"Source enablement `{'enabled' if state.is_enabled else 'disabled'}`.",
             f"Effective source audience `{state.default_visibility}`.")
    if not state.is_enabled:
        return Evidence("Source disabled", [], basis)
    if audience == "admin":
        visible_to = tuple(VISIBILITY_ORDER)
    else:
        visible_to = systems_browse_visibilities_for_role(
            campaign_slug, system_code, None if audience == "public" else audience, store=AuthStore(),
        )
    if state.default_visibility not in visible_to:
        return Evidence("Source outside the selected browse audience", [], basis)
    ids_by_kind, enabled_counts = select_source_browse_entry_ids(
        campaign_slug, state, states, service, visible_to, entry_type=None,
    )
    basis += (f"Enabled stored rows after entry overrides `{sum(enabled_counts.values())}`.",)
    selected = {entry_id for ids in ids_by_kind.values() for entry_id in ids}
    basis += (f"Browse-eligible identities `{len(selected)}`.",)
    unavailable = selected & invalid
    rows = [row for entry_id, row in snapshot.items() if entry_id in selected]
    if unavailable:
        basis += (f"Excluded `{len(unavailable)}` eligible rows with invalid stored JSON.",)
    return Evidence("Evaluated source-category browse eligibility", rows if rows or not unavailable else None, basis)


def load_database(db_path: Path, source_ids: list[str], campaign_slug: str | None, audience: str | None):
    storage: dict[str, Evidence] = {}
    campaign: dict[str, Evidence] = {}
    library_slug = DND_5E_SYSTEM_CODE
    if not db_path.is_file():
        return storage, campaign, library_slug, "SQLite input unavailable"

    app = Flask(__name__)
    store = SystemsStore()
    try:
        with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)) as db, app.app_context():
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            g.db_connection = db
            service = None
            system_code = ""
            config_basis = ()
            campaign_status = "Campaign and audience omitted"
            if campaign_slug is not None:
                candidate_service = SystemsService(store, repository_store=None)
                try:
                    if active(db):
                        receipt, settings = config(campaign_slug, connection=db)
                        system_code = normalize_system_code(settings.get("system"))
                        configured_slug = candidate_service.get_campaign_library_slug(campaign_slug)
                        if system_code != DND_5E_SYSTEM_CODE:
                            campaign_status = "Campaign ruleset outside the DND-5E audit scope"
                        elif configured_slug and store.get_library(configured_slug) is not None:
                            service = candidate_service
                            library_slug = configured_slug
                            config_basis = (
                                f"Campaign `{campaign_slug}`, hypothetical role `{audience}`.",
                                f"Committed config revision `{receipt['revision']}` and "
                                f"SHA-256 `{receipt['primary_sha256']}`.",
                            )
                        else:
                            campaign_status = "Campaign-bound DND-5E library unavailable"
                    else:
                        campaign_status = "Committed campaign snapshot is inactive"
                except (CommittedSourceConflict, sqlite3.Error):
                    campaign_status = "Committed campaign configuration unavailable"

            for source_id in source_ids:
                try:
                    stored, by_id, invalid = load_storage(db, store, library_slug, source_id)
                except sqlite3.Error:
                    storage[source_id] = Evidence("SQLite storage schema or read unavailable")
                    campaign[source_id] = Evidence("Stored entry evidence unavailable")
                    continue
                storage[source_id] = stored
                if service is None:
                    campaign[source_id] = Evidence(campaign_status)
                    continue
                try:
                    result = campaign_browse(
                        service=service, campaign_slug=campaign_slug, system_code=system_code, source_id=source_id,
                        audience=audience, snapshot=by_id, invalid=invalid,
                    )
                except (CommittedSourceConflict, sqlite3.Error):
                    result = Evidence("Campaign policy evidence unavailable")
                result.basis = (*config_basis, *result.basis)
                campaign[source_id] = result
    except sqlite3.Error:
        return {}, {}, library_slug, "SQLite input unreadable"
    return storage, campaign, library_slug, "One SQLite read transaction for all requested sources"


def group_rows(rows: list[AuditRow], key_fn) -> list[tuple[Any, list[AuditRow]]]:
    grouped: dict[Any, list[AuditRow]] = defaultdict(list)
    for row in rows:
        grouped[key_fn(row)].append(row)
    return [(key, group) for key, group in grouped.items() if len(group) > 1]


def find_stub_mixed_groups(rows: list[AuditRow]) -> list[tuple[tuple[str, str], list[AuditRow]]]:
    suspicious_groups: list[tuple[tuple[str, str], list[AuditRow]]] = []
    for key, group in group_rows(rows, lambda row: (row.entry_type, row.title)):
        has_stub = any(row.is_stub for row in group)
        has_non_stub = any(not row.is_stub for row in group)
        has_context_variance = len({row.context_key for row in group}) > 1
        if has_stub and has_non_stub and has_context_variance:
            suspicious_groups.append((key, sorted(group, key=lambda row: (row.is_stub, row.page, row.source_path), reverse=True)))
    return sorted(suspicious_groups, key=lambda item: (item[0][0], item[0][1]))


def summarize_rows(rows: list[AuditRow]) -> dict[str, Any]:
    exact_groups = group_rows(rows, lambda row: (row.entry_type, row.payload_hash))
    identity_groups = [group for group in group_rows(rows, lambda row: (row.entry_type, row.identity_seed)) if group[0][1]]
    same_title_groups = group_rows(rows, lambda row: (row.entry_type, row.title))
    stub_mixed_groups = find_stub_mixed_groups(rows)
    return {
        "row_count": len(rows),
        "exact_groups": exact_groups,
        "identity_groups": identity_groups,
        "same_title_groups": same_title_groups,
        "stub_mixed_groups": stub_mixed_groups,
    }


def render_group_block(groups: list[tuple[tuple[str, str], list[AuditRow]]]) -> list[str]:
    if not groups:
        return ["None."]
    lines: list[str] = []
    for (entry_type, title), rows in groups:
        lines.append(f"- `{entry_type}` / `{title}` ({len(rows)} rows)")
        for row in rows:
            lines.append(f"  - {row.describe()}")
    return lines


def render_exact_group_block(groups: list[tuple[Any, list[AuditRow]]], *, limit: int = 10) -> list[str]:
    if not groups:
        return ["None."]
    sorted_groups = sorted(
        groups,
        key=lambda item: (-len(item[1]), item[1][0].entry_type, item[1][0].title),
    )
    lines: list[str] = []
    for index, (_, rows) in enumerate(sorted_groups):
        if index >= limit:
            remaining = len(sorted_groups) - limit
            if remaining > 0:
                lines.append(f"- `{remaining}` additional exact-content groups omitted for brevity.")
            break
        titles = ", ".join(sorted({row.title for row in rows}))
        lines.append(f"- `{rows[0].entry_type}` ({len(rows)} rows): {titles}")
        for row in rows:
            lines.append(f"  - {row.describe()}")
    return lines


def render_evidence(heading: str, evidence: Evidence, *, include_identity: bool = False) -> list[str]:
    lines = [f"## {heading}", "", f"- {evidence.status}.", *[f"- {item}" for item in evidence.basis]]
    if evidence.rows is None:
        return [*lines, "- Counts unavailable.", ""]
    summary = summarize_rows(evidence.rows)
    counts = Counter(row.entry_type for row in evidence.rows)
    families = ", ".join(f"{kind}={count}" for kind, count in sorted(counts.items())) or "none"
    lines.extend((
        f"- Rows compared `{summary['row_count']}`.",
        f"- Observed entry families `{families}`.",
        f"- Equal payload hash groups `{len(summary['exact_groups'])}`.",
        f"- Same-type same-title groups `{len(summary['same_title_groups'])}`.",
        f"- Stub mixed groups `{len(summary['stub_mixed_groups'])}`.",
    ))
    if include_identity:
        lines.append(f"- Importer identity seed groups `{len(summary['identity_groups'])}`.")
    return [
        *lines,
        "",
        "### Equal payload hash groups",
        *render_exact_group_block(summary["exact_groups"]),
        "",
        "### Stub mixed groups",
        *render_group_block(summary["stub_mixed_groups"]),
        "",
    ]


def render_report(
    *, source_id: str, inputs: SourceInputs, db_path: Path, snapshot_status: str,
    upstream: Evidence, preview: Evidence, storage: Evidence, campaign: Evidence,
) -> str:
    return "\n".join((
        f"# DND 5E Duplicate Audit - {source_id}",
        "",
        "## Scope",
        "",
        f"- Requested source `{source_id}`.",
        f"- Source export root `{inputs.root}`.",
        f"- Resolved SQLite input `{db_path}`.",
        f"- SQLite basis. {snapshot_status}.",
        "- Upstream evidence covers direct rows in the listed arrays with a matching top-level source. "
        "Book chapters, wrapper sections, subrace synthesis, inherited template sources, and transformations "
        "belong to importer enumeration.",
        "- The importer preview uses the same replacement-candidate enumerator as import. "
        "Storage admission, preservation of retained identities, and commit require an actual import.",
        "- Stored counts cover the supplied database and include rows held back by campaign policy. "
        "Import receipts record prior replacements and can precede later changes.",
        "- Campaign counts project source-category browse for a hypothetical role using committed settings, "
        "source enablement and entry overrides. Account admission, search, and Character automation are outside that projection.",
        "- Equal payload hashes compare canonical JSON within one entry type. Same titles and mixed stubs "
        "are leads for inspection and need context before any cleanup.",
        "",
        *render_evidence("Upstream Rows", upstream, include_identity=True),
        *render_evidence("Importer Preview", preview, include_identity=True),
        *render_evidence("Stored SQLite Rows", storage),
        *render_evidence("Campaign Browse Projection", campaign),
        "## Consumed Source Files",
        "",
        *[f"- `{path}` {status}" + (f" with SHA-256 `{digest}`." if digest else ".")
          for path, (status, digest) in sorted(inputs.observed.items())],
        *([] if inputs.observed else ["- No source inputs opened."]),
        "",
    ))


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    if bool(args.campaign) != bool(args.audience):
        parser.error("--campaign and --audience must be supplied together.")
    source_ids = [source_id.strip().upper() for source_id in args.source_ids]
    if not all(source_ids):
        parser.error("Choose a nonempty source ID.")

    data_root = Path(args.data_root)
    db_path = Path(args.db_path)
    resolved_database = db_path.resolve()
    storage, campaign, library_slug, snapshot_status = load_database(
        resolved_database, source_ids, args.campaign, args.audience,
    )
    protected = {
        Path(str(path) + suffix)
        for path in (db_path, resolved_database)
        for suffix in ("", "-wal", "-shm", "-journal")
    }
    reports: list[str] = []
    for source_id in source_ids:
        inputs = SourceInputs(data_root)
        importer = ObservedImporter(inputs, library_slug)
        upstream = load_raw_rows(importer, source_id)
        preview = preview_import(importer, source_id)
        if inputs.changed:
            upstream = Evidence("Source input changed between observations", basis=upstream.basis)
            preview = Evidence("Source input changed between observations", basis=preview.basis)
        protected.update(inputs.root / path for path in inputs.observed)
        reports.append(render_report(
            source_id=source_id, inputs=inputs, db_path=resolved_database, snapshot_status=snapshot_status,
            upstream=upstream, preview=preview,
            storage=storage.get(source_id, Evidence(snapshot_status)),
            campaign=campaign.get(source_id, Evidence("SQLite or campaign scope unavailable"
                                                       if args.campaign else "Campaign and audience omitted")),
        ))

    report_text = "\n\n".join(reports)
    if args.output:
        output_path = Path(args.output)
        for input_path in protected:
            if (output_path.resolve() == input_path.resolve()
                    or output_path.is_file() and input_path.is_file() and output_path.samefile(input_path)):
                parser.error("The output path must differ from the audit inputs.")
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(report_text, encoding="utf-8")
    else:
        print(report_text)


if __name__ == "__main__":
    main()
