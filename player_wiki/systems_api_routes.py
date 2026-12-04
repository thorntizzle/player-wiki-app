from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable

from flask import Blueprint, abort, jsonify, request, url_for

from .db import get_db
from .input_limits import IngressLimitError
from .systems_access import parse_source_category_page, read_campaign_source_browse
from .systems_presenter import (
    SourceEntryGroups, present_source_detail, present_source_entry_groups, read_systems_source_policy_rows,
)
from .systems_labels import systems_entry_type_label
from .systems_importer import Dnd5eImportBatchError
from .systems_ingest import SystemsIngestError
from .systems_import_upload import (
    Dnd5eUploadSelection, normalize_import_values, run_dnd5e_upload, write_dnd5e_upload_audit,
)
from .systems_service import SystemsPolicyValidationError
from .systems_custom_entry_writes import SystemsCustomEntryDenied
from .systems_mutations import (
    SystemsSourcePolicyDenied, parse_source_policy_updates, require_source_policy_manager,
    save_campaign_sources, save_campaign_override,
)


@dataclass(frozen=True)
class SystemsApiReadDependencies:
    login_required: Callable[[Callable[..., Any]], Callable[..., Any]]
    admin_required: Callable[[Callable[..., Any]], Callable[..., Any]]
    systems_scope_access_required: Callable[[Callable[..., Any]], Callable[..., Any]]
    systems_source_access_required: Callable[[Callable[..., Any]], Callable[..., Any]]
    systems_entry_access_required: Callable[[Callable[..., Any]], Callable[..., Any]]
    build_systems_index_payload: Callable[..., dict[str, Any]]
    get_repository: Callable[[], Any]
    get_systems_service: Callable[[], Any]
    get_systems_store: Callable[[], Any]
    can_access_systems_source: Callable[[str, str], bool]
    can_access_systems_entry: Callable[[str, str], bool]
    can_manage_systems: Callable[[str], bool]
    serialize_campaign: Callable[[Any], dict[str, Any]]
    serialize_systems_library: Callable[[Any], dict[str, Any] | None]
    serialize_systems_source_state: Callable[..., dict[str, Any]]
    serialize_systems_entry_summary: Callable[[Any], dict[str, Any]]
    serialize_systems_entry_record: Callable[[str, Any], dict[str, Any]]
    serialize_systems_import_run: Callable[[Any], dict[str, Any]]
    json_error: Callable[..., Any]


@dataclass(frozen=True)
class SystemsApiMutationDependencies:
    systems_management_required: Callable[[Callable[..., Any]], Callable[..., Any]]
    login_required: Callable[[Callable[..., Any]], Callable[..., Any]]
    admin_required: Callable[[Callable[..., Any]], Callable[..., Any]]
    get_current_user: Callable[[], Any]
    load_source_policy_json: Callable[[], dict[str, Any]]
    load_json_object: Callable[[], dict[str, Any]]
    get_systems_service: Callable[[], Any]
    get_auth_store: Callable[[], Any]
    coerce_bool: Callable[..., bool]
    serialize_datetime: Callable[[Any], str | None]
    serialize_systems_source_state: Callable[..., dict[str, Any]]
    serialize_systems_entry_record: Callable[..., dict[str, Any]]
    serialize_custom_systems_entry: Callable[[str, Any], dict[str, Any]]
    project_custom_systems_entry: Callable[..., dict[str, Any]]
    normalize_source_ids: Callable[[object], list[str]]
    supported_entry_types: frozenset[str]
    get_archive_limits: Callable[[], Any]
    decode_archive_base64_to_spool: Callable[..., Any]
    extract_archive: Callable[..., Any]
    build_importer: Callable[[Path], Any]
    get_import_run: Callable[[int], Any]
    serialize_systems_import_result: Callable[[Any], dict[str, Any]]
    serialize_systems_import_run: Callable[[Any], dict[str, Any]]
    build_dm_content_systems_payload: Callable[..., dict[str, Any]]
    json_error: Callable[..., Any]


def _serialize_source_entry_groups(groups: SourceEntryGroups) -> list[dict[str, object]]:
    return [
        {"entry_type": group["entry_type"], "entry_type_label": group["label"], "count": group["count"]}
        for group in groups.visible
    ]


def register_systems_api_read_routes(
    api: Blueprint,
    *,
    dependencies: SystemsApiReadDependencies,
) -> None:
    def systems_import_run_list():
        raw_limit = request.args.get("limit", "20").strip()
        try:
            limit = int(raw_limit)
        except ValueError:
            return dependencies.json_error(
                "limit must be an integer.",
                400,
                code="validation_error",
            )

        library_slug = request.args.get("library_slug", "").strip() or None
        source_id = request.args.get("source_id", "").strip().upper() or None
        import_runs = dependencies.get_systems_store().list_import_runs(
            library_slug=library_slug,
            source_id=source_id,
            limit=limit,
        )
        return jsonify(
            {
                "ok": True,
                "import_runs": [
                    dependencies.serialize_systems_import_run(import_run)
                    for import_run in import_runs
                ],
            }
        )

    def systems_import_run_detail(import_run_id: int):
        import_run = dependencies.get_systems_store().get_import_run(import_run_id)
        if import_run is None:
            abort(404)
        return jsonify(
            {
                "ok": True,
                "import_run": dependencies.serialize_systems_import_run(import_run),
            }
        )

    def systems_index(campaign_slug: str):
        query = request.args.get("q", "").strip()
        reference_query = request.args.get("reference_q", "").strip()
        return jsonify(
            {
                "ok": True,
                **dependencies.build_systems_index_payload(
                    campaign_slug,
                    query=query,
                    reference_query=reference_query,
                ),
            }
        )

    def systems_source_list(campaign_slug: str):
        systems_service = dependencies.get_systems_service()
        library = systems_service.get_campaign_library(campaign_slug)
        can_manage = dependencies.can_manage_systems(campaign_slug)
        if can_manage:
            source_rows = read_systems_source_policy_rows(campaign_slug, systems_service)
        else:
            source_rows = [
                (state, None)
                for state in systems_service.list_campaign_source_states(campaign_slug)
                if state.is_enabled
                and dependencies.can_access_systems_source(
                    campaign_slug,
                    state.source.source_id,
                )
            ]

        return jsonify(
            {
                "ok": True,
                "campaign": dependencies.serialize_campaign(
                    dependencies.get_repository().get_campaign(campaign_slug)
                ),
                "library": dependencies.serialize_systems_library(library),
                "sources": [
                    dependencies.serialize_systems_source_state(campaign_slug, state, entry_count=count)
                    for state, count in source_rows
                ],
                "permissions": {
                    "can_manage_systems": can_manage,
                },
            }
        )

    def systems_source_detail(campaign_slug: str, source_id: str):
        systems_service = dependencies.get_systems_service()
        reference_query = request.args.get("reference_q", "").strip()
        browse = read_campaign_source_browse(
            campaign_slug, source_id, systems_service=systems_service,
            include_books=True, include_reference_types=True, reference_query=reference_query,
            include_campaign=True,
        )
        if browse is None:
            abort(404)
        state = browse.state
        book_entries = browse.entries
        presentation = present_source_detail(
            browse, systems_service=systems_service, show_book_policy=bool(book_entries),
        )
        groups = presentation.groups

        return jsonify(
            {
                "ok": True,
                "campaign": dependencies.serialize_campaign(browse.campaign),
                "source": dependencies.serialize_systems_source_state(
                    campaign_slug, state, entry_count=sum(browse.enabled_counts.values()),
                    permissions={"can_access": True, "can_manage": browse.can_manage},
                ),
                "entry_groups": _serialize_source_entry_groups(groups),
                "book_entries": [
                    dependencies.serialize_systems_entry_summary(entry)
                    for entry in book_entries
                ],
                "entry_count": groups.entry_count,
                "browsable_entry_count": groups.browsable_entry_count,
                "hidden_entry_types": groups.hidden_entry_types,
                "has_rules_reference_search": presentation.has_reference_search,
                "rules_reference_search_meta": presentation.reference_search_meta,
                "rules_reference_scope_note": presentation.reference_scope_note,
                "reference_query": reference_query,
                "rules_reference_results": presentation.reference_results,
                "book_visibility_policy_note": presentation.book_policy_note,
                "permissions": {
                    "can_manage_systems": browse.can_manage,
                },
            }
        )

    def systems_source_category_detail(
        campaign_slug: str,
        source_id: str,
        entry_type: str,
    ):
        systems_service = dependencies.get_systems_service()
        normalized_entry_type = str(entry_type or "").strip().lower()
        if not normalized_entry_type:
            abort(404)
        query = request.args.get("q", "").strip()
        requested_page = request.args.get("page")
        try:
            page = parse_source_category_page(requested_page) if requested_page is not None else None
        except ValueError as exc:
            return dependencies.json_error(str(exc), 400, code="validation_error")
        browse = read_campaign_source_browse(
            campaign_slug, source_id, systems_service=systems_service,
            entry_type=normalized_entry_type, query=query, include_sidebar=True,
            include_campaign=True, page=page,
        )
        if browse is None or not browse.counts.get(normalized_entry_type):
            abort(404)
        state = browse.state
        entries = browse.entries
        entry_count = browse.counts[normalized_entry_type]
        groups = present_source_entry_groups(browse.counts)

        return jsonify(
            {
                "ok": True,
                "campaign": dependencies.serialize_campaign(browse.campaign),
                "source": dependencies.serialize_systems_source_state(
                    campaign_slug, state, entry_count=sum(browse.enabled_counts.values()),
                    permissions={"can_access": True, "can_manage": browse.can_manage},
                ),
                "entry_groups": _serialize_source_entry_groups(groups),
                "entry_type": normalized_entry_type,
                "entry_type_label": systems_entry_type_label(normalized_entry_type),
                "query": query,
                "entry_count": entry_count,
                "filtered_entry_count": browse.filtered_entry_count,
                **({"pagination": asdict(browse.pagination)} if browse.pagination else {}),
                "entries": [
                    dependencies.serialize_systems_entry_summary(entry) for entry in entries
                ],
                "permissions": {
                    "can_manage_systems": browse.can_manage,
                },
            }
        )

    def systems_entry_detail(campaign_slug: str, entry_slug: str):
        systems_service = dependencies.get_systems_service()
        entry = systems_service.get_entry_by_slug_for_campaign(
            campaign_slug,
            entry_slug,
        )
        if entry is None:
            abort(404)

        can_manage = dependencies.can_manage_systems(campaign_slug)
        has_management_entry = can_manage and systems_service.classify_management_entry(campaign_slug, entry) is not None
        return jsonify(
            {
                "ok": True,
                "campaign": dependencies.serialize_campaign(
                    dependencies.get_repository().get_campaign(campaign_slug)
                ),
                "entry": dependencies.serialize_systems_entry_record(campaign_slug, entry),
                "permissions": {
                    "can_manage_systems": can_manage,
                },
                "links": {
                    "flask_entry_url": url_for(
                        "campaign_systems_entry_detail",
                        campaign_slug=campaign_slug,
                        entry_slug=entry.slug,
                    ),
                    "flask_source_url": url_for(
                        "campaign_systems_source_detail",
                        campaign_slug=campaign_slug,
                        source_id=entry.source_id,
                    ),
                    "flask_source_category_url": url_for(
                        "campaign_systems_source_type_detail",
                        campaign_slug=campaign_slug,
                        source_id=entry.source_id,
                        entry_type=entry.entry_type,
                    ),
                    "dm_content_systems_url": (
                        url_for(
                            "campaign_dm_content_subpage_view",
                            campaign_slug=campaign_slug,
                            dm_content_subpage="systems",
                            entry_key=entry.entry_key,
                            _anchor="systems-entry-overrides",
                        )
                        if has_management_entry
                        else ""
                    ),
                },
            }
        )

    systems_import_run_list_view = dependencies.login_required(
        dependencies.admin_required(systems_import_run_list)
    )
    systems_import_run_detail_view = dependencies.login_required(
        dependencies.admin_required(systems_import_run_detail)
    )
    systems_index_view = dependencies.systems_scope_access_required(systems_index)
    systems_source_list_view = dependencies.systems_scope_access_required(
        systems_source_list
    )
    systems_source_detail_view = dependencies.systems_source_access_required(
        systems_source_detail
    )
    systems_source_category_detail_view = dependencies.systems_source_access_required(
        systems_source_category_detail
    )
    systems_entry_detail_view = dependencies.systems_entry_access_required(
        systems_entry_detail
    )

    api.add_url_rule(
        "/systems/import-runs",
        endpoint="systems_import_run_list",
        view_func=systems_import_run_list_view,
        methods=("GET",),
    )
    api.add_url_rule(
        "/systems/import-runs/<int:import_run_id>",
        endpoint="systems_import_run_detail",
        view_func=systems_import_run_detail_view,
        methods=("GET",),
    )
    api.add_url_rule(
        "/campaigns/<campaign_slug>/systems/search",
        endpoint="systems_index",
        view_func=systems_index_view,
        methods=("GET",),
    )
    api.add_url_rule(
        "/campaigns/<campaign_slug>/systems",
        endpoint="systems_index",
        view_func=systems_index_view,
        methods=("GET",),
    )
    api.add_url_rule(
        "/campaigns/<campaign_slug>/systems/sources",
        endpoint="systems_source_list",
        view_func=systems_source_list_view,
        methods=("GET",),
    )
    api.add_url_rule(
        "/campaigns/<campaign_slug>/systems/sources/<source_id>",
        endpoint="systems_source_detail",
        view_func=systems_source_detail_view,
        methods=("GET",),
    )
    api.add_url_rule(
        "/campaigns/<campaign_slug>/systems/sources/<source_id>/types/<entry_type>",
        endpoint="systems_source_category_detail",
        view_func=systems_source_category_detail_view,
        methods=("GET",),
    )
    api.add_url_rule(
        "/campaigns/<campaign_slug>/systems/entries/<entry_slug>",
        endpoint="systems_entry_detail",
        view_func=systems_entry_detail_view,
        methods=("GET",),
    )


def register_systems_api_routes(
    api: Blueprint,
    *,
    read_dependencies: SystemsApiReadDependencies,
    mutation_dependencies: SystemsApiMutationDependencies,
) -> None:
    dependencies = mutation_dependencies

    def systems_import_dnd5e():
        user = dependencies.get_current_user()
        if user is None:
            return dependencies.json_error(
                "Authentication required.",
                401,
                code="auth_required",
            )

        try:
            payload = dependencies.load_json_object()
            source_ids = dependencies.normalize_source_ids(payload.get("source_ids"))
            entry_types = payload.get("entry_types")
            if entry_types is not None:
                if not isinstance(entry_types, list):
                    raise ValueError("entry_types must be an array when provided.")
                entry_types = normalize_import_values(entry_types, case=str.lower)
                invalid_entry_types = sorted(
                    set(entry_types) - dependencies.supported_entry_types
                )
                if invalid_entry_types:
                    raise ValueError(
                        "Unsupported entry_types: " + ", ".join(invalid_entry_types)
                    )
            archive_payload = payload.get("archive")
            if not isinstance(archive_payload, dict):
                raise ValueError("archive must be an object.")
            archive_filename = str(archive_payload.get("filename") or "").strip()
            archive_base64 = archive_payload.get("data_base64")
            if not archive_filename:
                raise ValueError("archive filename is required.")
            if not archive_base64:
                raise ValueError("archive data_base64 is required.")
            if not archive_filename.lower().endswith(".zip"):
                raise ValueError("archive filename must end with .zip.")
            preview_replacement = payload.get("preview_replacement", False)
            replacement_confirmation = payload.get("replacement_confirmation")
            if type(preview_replacement) is not bool:
                raise ValueError("preview_replacement must be a boolean.")
            if preview_replacement and replacement_confirmation is not None:
                raise ValueError("Preview or confirm a replacement in separate requests.")
            upload = Dnd5eUploadSelection(
                source_ids, entry_types, archive_filename,
                str(payload.get("import_version") or "").strip(),
                str(payload.get("source_path_label") or "").strip() or f"api-upload:{archive_filename}",
                preview_replacement=preview_replacement,
                replacement_confirmation=replacement_confirmation,
            )
        except (SystemsIngestError, ValueError) as exc:
            return dependencies.json_error(
                str(exc),
                400,
                code="validation_error",
            )

        archive_limits = dependencies.get_archive_limits()
        try:
            results = run_dnd5e_upload(
                upload,
                dependencies.decode_archive_base64_to_spool(
                    archive_base64,
                    max_decoded_bytes=archive_limits.max_raw_bytes,
                    message="archive data_base64 must be valid base64 and stay at or under 64 MiB.",
                ),
                archive_limits=archive_limits,
                extract_archive=dependencies.extract_archive,
                build_importer=dependencies.build_importer,
                actor_user_id=user.id,
            )
        except Dnd5eImportBatchError as exc:
            return dependencies.json_error(
                str(exc), exc.status_code, code="systems_import_incomplete",
                details={"source_outcomes": exc.outcomes},
            )
        except FileNotFoundError:
            return dependencies.json_error(
                "Import archive does not contain the selected source data.",
                400,
                code="validation_error",
            )
        except (IngressLimitError, SystemsIngestError, ValueError) as exc:
            return dependencies.json_error(
                str(exc),
                400,
                code="validation_error",
            )

        if preview_replacement:
            return jsonify({"ok": True, "replacement_preview": results})

        try:
            write_dnd5e_upload_audit(
                dependencies.get_auth_store(), upload, results,
                actor_user_id=user.id, library_slug="DND-5E",
                source_ids=[result.source_id for result in results], audit_source="api",
            )
        except Exception:
            return dependencies.json_error(
                "The sources committed. The summary audit could not be confirmed. Inspect Import-Run History.",
                503, code="systems_import_audit_unconfirmed",
                details={"source_outcomes": [result.outcome() for result in results]},
            )
        try:
            import_runs = [dependencies.get_import_run(result.import_run_id) for result in results]
            if any(run is None for run in import_runs):
                raise RuntimeError("An import-run response is unavailable.")
            return jsonify(
                {
                    "ok": True,
                    "source_outcomes": [result.outcome() for result in results],
                    "import_results": [
                        dependencies.serialize_systems_import_result(result) for result in results
                    ],
                    "import_runs": [
                        dependencies.serialize_systems_import_run(import_run) for import_run in import_runs
                    ],
                }
            )
        except Exception:
            return dependencies.json_error(
                "The sources committed. Import history could not be displayed. Inspect Import-Run History.",
                503, code="systems_import_response_unconfirmed",
                details={"source_outcomes": [result.outcome() for result in results]},
            )

    def systems_source_update(campaign_slug: str):
        user = dependencies.get_current_user()
        if user is None:
            return dependencies.json_error(
                "Authentication required.",
                401,
                code="auth_required",
            )

        try:
            payload = dependencies.load_source_policy_json()
            acknowledge_proprietary = payload.get("acknowledge_proprietary", False)
            updates = parse_source_policy_updates(payload.get("updates", []), acknowledge_proprietary)
        except ValueError as exc:
            return dependencies.json_error(str(exc), 400, code="validation_error")

        try:
            changed_sources = save_campaign_sources(
                dependencies.get_systems_service(), dependencies.get_auth_store(), campaign_slug,
                audit_source="api", updates=updates, actor_user_id=user.id,
                acknowledge_proprietary=acknowledge_proprietary,
            )
        except SystemsSourcePolicyDenied as exc:
            return dependencies.json_error(str(exc), 403, code="forbidden")
        except SystemsPolicyValidationError as exc:
            return dependencies.json_error(str(exc), 400, code="validation_error")

        systems_service = dependencies.get_systems_service()
        # A separate read snapshot authorizes the materialized response. The
        # policy write, when present, has already committed with its audit.
        connection = get_db()
        try:
            with connection:
                connection.execute("BEGIN")
                require_source_policy_manager(campaign_slug, user.id)
                source_rows = read_systems_source_policy_rows(campaign_slug, systems_service)
        except SystemsSourcePolicyDenied as exc:
            if changed_sources:
                return jsonify({"ok": True, "sources": [], "sources_redacted": True})
            return dependencies.json_error(str(exc), 403, code="forbidden")
        return jsonify({
            "ok": True,
            "sources": [
                dependencies.serialize_systems_source_state(campaign_slug, state, entry_count=count)
                for state, count in source_rows
            ],
        })

    def systems_entry_override_update(campaign_slug: str, entry_key: str):
        user = dependencies.get_current_user()
        if user is None:
            return dependencies.json_error(
                "Authentication required.",
                401,
                code="auth_required",
            )

        try:
            payload = dependencies.load_json_object()
            visibility_override = payload.get("visibility_override")
            is_enabled_override = payload.get("is_enabled_override")
            if is_enabled_override is not None:
                is_enabled_override = dependencies.coerce_bool(
                    is_enabled_override,
                    label="is_enabled_override",
                )
        except ValueError as exc:
            return dependencies.json_error(str(exc), 400, code="validation_error")

        try:
            override = (
                save_campaign_override(
                    dependencies.get_systems_service(), dependencies.get_auth_store(), campaign_slug,
                    audit_source="api",
                    entry_key=entry_key,
                    visibility_override=(
                        str(visibility_override).strip()
                        if visibility_override not in (None, "")
                        else None
                    ),
                    is_enabled_override=is_enabled_override,
                    actor_user_id=user.id,
                    can_set_private=bool(user.is_admin),
                )
            )
        except SystemsPolicyValidationError as exc:
            return dependencies.json_error(str(exc), 400, code="validation_error")

        saved_entry = dependencies.get_systems_service().get_management_entry_for_campaign(
            campaign_slug,
            entry_key,
        )
        serialized_entry = None
        if saved_entry is not None:
            entry, source, count = saved_entry
            serialized_entry = dependencies.serialize_systems_entry_record(
                campaign_slug, entry, management_source=source, management_entry_count=count,
            )
        return jsonify(
            {
                "ok": True,
                "override": {
                    "entry_key": override.entry_key,
                    "visibility_override": override.visibility_override,
                    "is_enabled_override": override.is_enabled_override,
                    "updated_at": dependencies.serialize_datetime(override.updated_at),
                    "updated_by_user_id": override.updated_by_user_id,
                },
                "entry": serialized_entry,
            }
        )

    def systems_control(campaign_slug: str):
        return jsonify({"ok": True, **dependencies.build_dm_content_systems_payload(campaign_slug)})

    def custom_entry_receipt(campaign_slug, saved):
        return jsonify({
            "ok": True,
            "entry": dependencies.project_custom_systems_entry(
                campaign_slug, saved.entry, saved.override, saved.visibility, saved.can_view_entry,
            ),
            "systems_url": url_for(".systems_control", campaign_slug=campaign_slug),
        })

    def systems_custom_entry_create(campaign_slug: str):
        user = dependencies.get_current_user()
        if user is None:
            return dependencies.json_error(
                "Authentication required.",
                401,
                code="auth_required",
            )

        try:
            payload = dependencies.load_json_object()
        except ValueError as exc:
            return dependencies.json_error(str(exc), 400, code="invalid_json")

        try:
            if "registered_feature_grant" in payload:
                from .systems_feature_authoring import create_registered_campaign_feature
                # The selected owner includes its required audit and returns only
                # verified no-seed facts; do not run the legacy management builder.
                result = create_registered_campaign_feature(
                    dependencies.get_systems_service(), dependencies.get_auth_store(),
                    campaign_slug, payload,
                )
                return jsonify(result)
            item_mechanics = payload.get("item_mechanics")
            return dependencies.get_systems_service().create_custom_campaign_entry(
                campaign_slug,
                title=str(payload.get("title") or ""),
                entry_type=str(payload.get("entry_type") or ""),
                slug_leaf=str(payload.get("slug_leaf") or ""),
                provenance=str(payload.get("provenance") or ""),
                visibility=str(payload.get("visibility") or ""),
                search_metadata=str(payload.get("search_metadata") or ""),
                body_markdown=str(payload.get("body_markdown") or ""),
                source_page_ref=str(payload.get("source_page_ref") or ""),
                spell_profile=payload.get("spell_profile"),
                spell_higher_level_markdown=payload.get("spell_higher_level_markdown"),
                item_mechanics_review_status=(
                    payload.get("item_mechanics_review_status")
                    or payload.get("mechanics_review_status")
                    or ""
                ),
                item_mechanics=(
                    item_mechanics if isinstance(item_mechanics, dict) else None
                ),
                actor_user_id=user.id,
                can_set_private=bool(user.is_admin),
                audit_source="api",
                prepare_receipt=lambda entry: custom_entry_receipt(campaign_slug, entry),
            )
        except SystemsCustomEntryDenied as exc:
            return dependencies.json_error(str(exc), 403, code="forbidden")
        except SystemsPolicyValidationError as exc:
            return dependencies.json_error(str(exc), 400, code="validation_error")

    def systems_custom_entry_update(campaign_slug: str, entry_slug: str):
        user = dependencies.get_current_user()
        if user is None:
            return dependencies.json_error(
                "Authentication required.",
                401,
                code="auth_required",
            )

        try:
            payload = dependencies.load_json_object()
        except ValueError as exc:
            return dependencies.json_error(str(exc), 400, code="invalid_json")

        try:
            if "registered_feature_grant" in payload:
                raise SystemsPolicyValidationError("Registered feature grants are create-only.")
            if "metadata" in payload or "mechanic_effects" in payload:
                raise SystemsPolicyValidationError("Body edits cannot replace server-owned mechanic metadata.")
            item_mechanics = payload.get("item_mechanics")
            return dependencies.get_systems_service().update_custom_campaign_entry(
                campaign_slug,
                entry_slug,
                title=str(payload.get("title") or ""),
                entry_type=str(payload.get("entry_type") or ""),
                provenance=str(payload.get("provenance") or ""),
                visibility=str(payload.get("visibility") or ""),
                search_metadata=str(payload.get("search_metadata") or ""),
                body_markdown=str(payload.get("body_markdown") or ""),
                source_page_ref=str(payload.get("source_page_ref") or ""),
                spell_profile=payload.get("spell_profile"),
                spell_higher_level_markdown=payload.get("spell_higher_level_markdown"),
                item_mechanics_review_status=(
                    payload.get("item_mechanics_review_status")
                    or payload.get("mechanics_review_status")
                    or ""
                ),
                item_mechanics=(
                    item_mechanics if isinstance(item_mechanics, dict) else None
                ),
                actor_user_id=user.id,
                can_set_private=bool(user.is_admin),
                audit_source="api",
                prepare_receipt=lambda entry: custom_entry_receipt(campaign_slug, entry),
            )
        except SystemsCustomEntryDenied as exc:
            return dependencies.json_error(str(exc), 403, code="forbidden")
        except SystemsPolicyValidationError as exc:
            return dependencies.json_error(str(exc), 400, code="validation_error")

    def systems_custom_entry_archive(campaign_slug: str, entry_slug: str):
        user = dependencies.get_current_user()
        if user is None:
            return dependencies.json_error(
                "Authentication required.",
                401,
                code="auth_required",
            )

        try:
            entry = dependencies.get_systems_service().archive_custom_campaign_entry(
                campaign_slug,
                entry_slug,
                actor_user_id=user.id,
            )
        except SystemsPolicyValidationError as exc:
            return dependencies.json_error(str(exc), 400, code="validation_error")

        dependencies.get_auth_store().write_audit_event(
            event_type="campaign_systems_custom_entry_archived",
            actor_user_id=user.id,
            campaign_slug=campaign_slug,
            metadata={
                "entry_key": entry.entry_key,
                "entry_slug": entry.slug,
                "source": "api",
            },
        )
        refreshed = (
            dependencies.get_systems_service().get_custom_campaign_entry_by_slug(
                campaign_slug,
                entry_slug,
            )
            or entry
        )
        return jsonify(
            {
                "ok": True,
                "entry": dependencies.serialize_custom_systems_entry(
                    campaign_slug,
                    refreshed,
                ),
                "systems": dependencies.build_dm_content_systems_payload(
                    campaign_slug
                ),
            }
        )

    def systems_custom_entry_restore(campaign_slug: str, entry_slug: str):
        user = dependencies.get_current_user()
        if user is None:
            return dependencies.json_error(
                "Authentication required.",
                401,
                code="auth_required",
            )

        try:
            entry = dependencies.get_systems_service().restore_custom_campaign_entry(
                campaign_slug,
                entry_slug,
                actor_user_id=user.id,
            )
        except SystemsPolicyValidationError as exc:
            return dependencies.json_error(str(exc), 400, code="validation_error")

        dependencies.get_auth_store().write_audit_event(
            event_type="campaign_systems_custom_entry_restored",
            actor_user_id=user.id,
            campaign_slug=campaign_slug,
            metadata={
                "entry_key": entry.entry_key,
                "entry_slug": entry.slug,
                "source": "api",
            },
        )
        refreshed = (
            dependencies.get_systems_service().get_custom_campaign_entry_by_slug(
                campaign_slug,
                entry_slug,
            )
            or entry
        )
        return jsonify(
            {
                "ok": True,
                "entry": dependencies.serialize_custom_systems_entry(
                    campaign_slug,
                    refreshed,
                ),
                "systems": dependencies.build_dm_content_systems_payload(
                    campaign_slug
                ),
            }
        )

    def systems_item_mechanics_import(campaign_slug: str):
        user = dependencies.get_current_user()
        if user is None:
            return dependencies.json_error(
                "Authentication required.",
                401,
                code="auth_required",
            )

        try:
            payload = dependencies.load_json_object()
        except ValueError as exc:
            return dependencies.json_error(str(exc), 400, code="invalid_json")

        try:
            item_mechanics = payload.get("item_mechanics")
            entry = (
                dependencies.get_systems_service().upsert_campaign_item_mechanics_entry_from_page(
                    campaign_slug,
                    str(payload.get("page_ref") or ""),
                    visibility=str(payload.get("visibility") or ""),
                    item_mechanics_review_status=(
                        payload.get("item_mechanics_review_status")
                        or payload.get("mechanics_review_status")
                        or ""
                    ),
                    item_mechanics=(
                        item_mechanics if isinstance(item_mechanics, dict) else None
                    ),
                    actor_user_id=user.id,
                    can_set_private=bool(user.is_admin),
                )
            )
        except SystemsPolicyValidationError as exc:
            return dependencies.json_error(str(exc), 400, code="validation_error")

        dependencies.get_auth_store().write_audit_event(
            event_type="campaign_systems_item_mechanics_imported",
            actor_user_id=user.id,
            campaign_slug=campaign_slug,
            metadata={
                "entry_key": entry.entry_key,
                "entry_slug": entry.slug,
                "entry_type": entry.entry_type,
                "page_ref": str(payload.get("page_ref") or ""),
                "source": "api",
            },
        )
        return jsonify(
            {
                "ok": True,
                "entry": dependencies.serialize_custom_systems_entry(
                    campaign_slug,
                    entry,
                ),
                "systems": dependencies.build_dm_content_systems_payload(
                    campaign_slug
                ),
            }
        )

    systems_source_update_view = dependencies.systems_management_required(
        dependencies.login_required(systems_source_update)
    )
    systems_entry_override_update_view = dependencies.systems_management_required(
        dependencies.login_required(systems_entry_override_update)
    )
    systems_custom_entry_create_view = dependencies.systems_management_required(
        dependencies.login_required(systems_custom_entry_create)
    )
    systems_custom_entry_update_view = dependencies.systems_management_required(
        dependencies.login_required(systems_custom_entry_update)
    )
    systems_custom_entry_archive_view = dependencies.systems_management_required(
        dependencies.login_required(systems_custom_entry_archive)
    )
    systems_custom_entry_restore_view = dependencies.systems_management_required(
        dependencies.login_required(systems_custom_entry_restore)
    )
    systems_item_mechanics_import_view = dependencies.systems_management_required(
        dependencies.login_required(systems_item_mechanics_import)
    )
    systems_import_dnd5e_view = dependencies.login_required(
        dependencies.admin_required(systems_import_dnd5e)
    )

    api.add_url_rule(
        "/campaigns/<campaign_slug>/systems/sources",
        endpoint="systems_source_update",
        view_func=systems_source_update_view,
        methods=("PUT",),
    )
    api.add_url_rule(
        "/systems/imports/dnd5e",
        endpoint="systems_import_dnd5e",
        view_func=systems_import_dnd5e_view,
        methods=("POST",),
    )
    register_systems_api_read_routes(api, dependencies=read_dependencies)
    api.add_url_rule(
        "/campaigns/<campaign_slug>/systems/control",
        endpoint="systems_control",
        view_func=dependencies.systems_management_required(dependencies.login_required(systems_control)),
        methods=("GET",),
    )
    api.add_url_rule(
        "/campaigns/<campaign_slug>/systems/overrides/<path:entry_key>",
        endpoint="systems_entry_override_update",
        view_func=systems_entry_override_update_view,
        methods=("PUT",),
    )
    api.add_url_rule(
        "/campaigns/<campaign_slug>/systems/custom-entries",
        endpoint="systems_custom_entry_create",
        view_func=systems_custom_entry_create_view,
        methods=("POST",),
    )
    api.add_url_rule(
        "/campaigns/<campaign_slug>/systems/custom-entries/<entry_slug>",
        endpoint="systems_custom_entry_update",
        view_func=systems_custom_entry_update_view,
        methods=("PUT",),
    )
    api.add_url_rule(
        "/campaigns/<campaign_slug>/systems/custom-entries/<entry_slug>/archive",
        endpoint="systems_custom_entry_archive",
        view_func=systems_custom_entry_archive_view,
        methods=("POST",),
    )
    api.add_url_rule(
        "/campaigns/<campaign_slug>/systems/custom-entries/<entry_slug>/restore",
        endpoint="systems_custom_entry_restore",
        view_func=systems_custom_entry_restore_view,
        methods=("POST",),
    )
    api.add_url_rule(
        "/campaigns/<campaign_slug>/systems/item-mechanics/import",
        endpoint="systems_item_mechanics_import",
        view_func=systems_item_mechanics_import_view,
        methods=("POST",),
    )
