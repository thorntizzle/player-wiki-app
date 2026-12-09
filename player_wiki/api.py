from __future__ import annotations

from .character_ability_inputs import require_resolved_ability_inputs, mechanics_changed, recovery_rows, input_records, AbilityInputRecoveryRequired

from collections import defaultdict
from functools import wraps
from pathlib import Path
from typing import Any

from flask import Blueprint, abort, current_app, g, jsonify, redirect, request, url_for
from flask.json.provider import DefaultJSONProvider

from . import auth as _auth
from ._native_read_policy import _capture_function_recipe, _function_recipe_matches
from .api_errors import API_V1_PREFIX, json_error
from .incident_diagnostics import access_decision

from .admin_audit import (
    build_activity_params,
    build_activity_query_url,
    get_activity_filters,
    list_audit_event_type_choices,
    load_dashboard_audit_context,
    load_user_audit_context,
)
from .admin_context import (
    build_character_assignment_label_lookup,
    build_campaign_lookup,
    build_user_card_summaries,
    build_user_reference_payload,
    get_assignment_character_label,
    get_assignment_form_defaults,
    get_invite_form_defaults,
    get_membership_form_defaults,
    list_campaign_choices,
    list_character_choices,
)
from .admin_api_routes import AdminApiDependencies, register_admin_api_routes
from .campaign_visibility_routes import (
    CampaignVisibilityApiDependencies,
    campaign_control_visibility_row,
    register_campaign_visibility_api_routes,
)
from .asset_delivery import resolve_campaign_asset_file, stream_asset_file_record
from .auth import (
    can_access_campaign_route_scope,
    can_access_campaign_scope,
    campaign_integrity_unavailable_response,
    can_access_own_character,
    can_access_campaign_systems_entry,
    campaign_systems_search_visibilities,
    can_access_campaign_systems_source,
    can_manage_campaign_combat,
    can_manage_campaign_content,
    can_manage_campaign_dm_content,
    can_manage_campaign_visibility,
    can_manage_campaign_session,
    can_manage_campaign_systems,
    can_post_campaign_session_messages,
    clear_requested_view_as_user_id,
    get_accessible_campaign_entries,
    get_campaign_catalog,
    get_authenticated_user,
    get_auth_store,
    get_campaign_default_scope_visibility,
    get_campaign_role,
    get_campaign_scope_visibility,
    get_current_auth_source,
    get_current_user_preferences,
    get_current_memberships,
    get_current_user,
    get_owned_character_slugs,
    get_requested_view_as_user,
    get_effective_campaign_visibility,
    get_public_campaign_entries,
    get_repository,
    get_repository_store,
    has_session_mode_access,
    set_requested_view_as_user_id,
)
from .auth_me_api_routes import (
    AuthMeApiDependencies,
    register_auth_me_api_route,
)
from .auth_me_view_as_update_api_routes import (
    AuthMeViewAsUpdateApiDependencies,
    register_auth_me_view_as_update_api_route,
)
from .auth_me_view_as_clear_api_routes import (
    AuthMeViewAsClearApiDependencies,
    register_auth_me_view_as_clear_api_route,
)
from .auth_me_settings_view_api_routes import (
    AuthMeSettingsViewApiDependencies,
    register_auth_me_settings_view_api_route,
)
from .auth_me_settings_update_api_routes import (
    AuthMeSettingsUpdateApiDependencies,
    register_auth_me_settings_update_api_route,
)
from .auth_store import (
    SESSION_CHAT_ORDER_CHOICES,
    is_valid_session_chat_order,
    normalize_session_chat_order,
    isoformat,
)
from .committed_publication import CommittedSourceConflict
from .campaign_content_service import (
    CampaignContentError,
    delete_campaign_asset_file,
    delete_campaign_character_file,
    get_campaign_asset_file_record,
    get_campaign_character_file,
    get_campaign_config_file,
    get_campaign_page_file,
    guess_campaign_asset_media_type,
    list_campaign_asset_files,
    list_campaign_character_files,
    list_campaign_page_files,
    prepare_campaign_page_write,
    update_campaign_config_file,
    write_campaign_asset_file,
    write_campaign_character_file,
)
from .campaign_item_mechanics import campaign_item_review_for_metadata
from .campaign_wiki_safety import build_dm_player_wiki_removal_safety_index
from .managed_wiki_images import committed_wiki_page_image, is_managed_wiki_asset_target
from .campaign_visibility import (
    CAMPAIGN_VISIBILITY_SCOPES,
    VISIBILITY_LABELS,
    list_visibility_choices,
)
from .character_builder import (
    CAMPAIGN_ITEMS_SECTION,
    CAMPAIGN_MECHANICS_SECTION,
    _build_spell_catalog,
    _list_campaign_enabled_entries,
    build_level_one_builder_context,
    build_level_one_character_definition,
    normalize_definition_to_native_model,
    resolve_weapon_wield_mode,
    weapon_wield_mode_label,
)
from .character_builder_progression import (
    build_imported_progression_repair_context,
    build_native_level_up_character_definition,
    build_native_level_up_context,
    native_level_up_readiness,
)
from .character_assets import (
    build_character_item_catalog as build_shared_character_item_catalog,
    character_portrait_profile,
    prepare_character_portrait_file,
    validate_character_portrait_text,
)
from .character_api_routes import (
    CharacterDetailApiDependencies,
    register_character_detail_api_route,
)
from .character_advanced_editor_api_routes import (
    CharacterAdvancedEditorApiDependencies,
    register_character_advanced_editor_api_routes,
)
from .character_retraining_api_routes import (
    CharacterRetrainingApiDependencies,
    register_character_retraining_api_routes,
)
from .character_level_up_api_routes import (
    CharacterLevelUpApiDependencies,
    register_character_level_up_api_routes,
)
from .character_progression_repair_api_routes import (
    CharacterProgressionRepairApiDependencies,
    register_character_progression_repair_api_routes,
)
from .character_cultivation_api_routes import (
    CharacterCultivationApiDependencies,
    register_character_cultivation_api_routes,
)
from .character_controls_assignment_api_routes import (
    CharacterControlsAssignmentApiDependencies,
    register_character_controls_assignment_api_routes,
)
from .character_controls_delete_api_routes import (
    CharacterControlsDeleteApiDependencies,
    register_character_controls_delete_api_route,
)
from .character_create_context_api_routes import (
    CharacterCreateContextApiDependencies,
    register_character_create_context_api_route,
)
from .character_create_submit_api_routes import (
    CharacterCreateSubmitApiDependencies,
    register_character_create_submit_api_route,
)
from .character_xianxia_manual_import_api_routes import (
    CharacterXianxiaManualImportApiDependencies,
    register_character_xianxia_manual_import_api_routes,
)
from .character_xianxia_active_state_api_routes import (
    CharacterXianxiaActiveStateApiDependencies,
    register_character_xianxia_active_state_api_route,
)
from .character_xianxia_dao_use_request_api_routes import (
    CharacterXianxiaDaoUseRequestApiDependencies,
    register_character_xianxia_dao_use_request_api_route,
)
from .character_xianxia_dao_use_record_api_routes import (
    CharacterXianxiaDaoUseRecordApiDependencies,
    register_character_xianxia_dao_use_record_api_route,
)
from .character_list_api_routes import (
    CharacterListApiDependencies,
    register_character_list_api_route,
)
from .character_item_action_api_routes import (
    CharacterItemActionApiDependencies,
    register_character_item_action_api_route,
)
from .character_inventory_api_routes import (
    CharacterInventoryApiDependencies,
    register_character_inventory_api_route,
)
from .character_xianxia_inventory_add_api_routes import (
    CharacterXianxiaInventoryAddApiDependencies,
    register_character_xianxia_inventory_add_api_route,
)
from .character_xianxia_inventory_item_update_api_routes import (
    CharacterXianxiaInventoryItemUpdateApiDependencies,
    register_character_xianxia_inventory_item_update_api_route,
)
from .character_xianxia_inventory_item_remove_api_routes import (
    CharacterXianxiaInventoryItemRemoveApiDependencies,
    register_character_xianxia_inventory_item_remove_api_route,
)
from .character_xianxia_inventory_equipped_update_api_routes import (
    CharacterXianxiaInventoryEquippedUpdateApiDependencies,
    register_character_xianxia_inventory_equipped_update_api_route,
)
from .character_equipment_state_api_routes import (
    CharacterEquipmentStateApiDependencies,
    register_character_equipment_state_api_route,
)
from .character_artificer_infusions_api_routes import (
    CharacterArtificerInfusionsApiDependencies,
    register_character_artificer_infusions_api_route,
)
from .character_feature_state_api_routes import (
    CharacterFeatureStateApiDependencies,
    register_character_feature_state_api_route,
)
from .character_currency_api_routes import (
    CharacterCurrencyApiDependencies,
    register_character_currency_api_route,
)
from .character_notes_api_routes import (
    CharacterNotesApiDependencies,
    register_character_notes_api_route,
)
from .character_personal_api_routes import (
    CharacterPersonalApiDependencies,
    register_character_personal_api_route,
)
from .character_rest_api_routes import (
    CharacterRestApiDependencies,
    register_character_rest_api_route,
)
from .character_portrait import CharacterPortraitUpload
from .character_portrait_mutation_api_routes import (
    CharacterPortraitMutationApiDependencies,
    register_character_portrait_mutation_api_routes,
)
from .character_rest_preview_api_routes import (
    CharacterRestPreviewApiDependencies,
    register_character_rest_preview_api_route,
)
from .character_resource_api_routes import (
    CharacterResourceApiDependencies,
    register_character_resource_api_route,
)
from .character_sheet_edit_api_routes import (
    CharacterSheetEditApiDependencies,
    register_character_sheet_edit_api_route,
)
from .character_spell_slots_api_routes import (
    CharacterSpellSlotsApiDependencies,
    register_character_spell_slots_api_route,
)
from .character_vitals_api_routes import (
    CharacterVitalsApiDependencies,
    register_character_vitals_api_route,
)
from .character_page_records import (
    list_builder_campaign_page_records as list_builder_campaign_page_records_for_store,
    list_character_source_page_records,
    list_visible_character_page_records as list_visible_character_page_records_for_store,
    native_character_page_source_reader,
)
from .character_editor import (
    CharacterEditValidationError,
    apply_artificer_infusion_state_edit,
    apply_native_character_retraining,
    build_linked_feature_authoring_support,
    build_managed_character_import_metadata,
    build_native_character_edit_context,
    build_native_character_retraining_context,
)
from .character_equipment_state import (
    build_equipment_state_update_result as build_shared_equipment_state_update_result,
    build_record_equipment_support_lookup,
)
from .character_artificer_infusions import (
    ENHANCED_DEFENSE_INFUSION_KEY,
    artificer_infusion_active_capacity,
    artificer_infusion_known_capacity,
    artificer_level_from_definition,
    has_artificer_infusion_feature,
    item_active_infusions,
    known_artificer_infusions,
)
from .character_path_safety import (
    validate_character_slug,
)
from .character_mechanics_projection import (
    build_character_mechanics_projection,
    build_character_inventory_item_ref,
    find_item_use_action,
    parse_item_action_slot_selection,
)
from .character_models import CharacterRecord, CharacterStateRecord
from .character_presenter import (
    build_character_entry_href,
    ordinary_character_detail_formatter,
    present_character_roster,
    present_versioned_character_detail,
    present_xianxia_cultivation_character,
    resolve_item_description_html,
)
from .themes import get_theme_preset, is_valid_theme_key, list_theme_presets
from .character_service import CharacterStateValidationError, build_initial_state, merge_state_with_definition
from .character_store import CharacterStateConflictError
from .character_reconciliation import CharacterPublicationConflict
from .combat_api import register_combat_api
from .character_advancement import prepare_native_level_up_context
from .character_editor import load_native_edit_catalogs
from .character_structured_edit import prepare_native_edit_context
from .character_progression_repair import prepare_progression_repair_context, prepare_progression_repair_display
from .dm_content_api import register_dm_content_api
from .models import section_sort_key, subsection_sort_key
from .player_wiki_reconciliation import (
    PlayerWikiStalePageConflict,
    capture_page_publication_snapshot,
)
from .input_limits import (
    MAX_INGRESS_FILE_BYTES,
    decode_bounded_base64_to_spool,
    decode_bounded_base64,
    read_bounded_file,
    validate_json_markdown_fields,
)
from .player_choices import build_active_player_choices, build_session_message_recipient_player_choices
from .repository import hydrate_campaign, load_campaign_config, normalize_campaign_markdown_hrefs, slugify
from .session_models import (
    session_article_base_token,
    SESSION_ARTICLE_SOURCE_KIND_PAGE,
    SESSION_ARTICLE_SOURCE_KIND_SYSTEMS,
    parse_session_article_source_ref,
)
from .session_article_publisher import list_published_pages_for_session_articles
from .session_presenter import present_session_dm_passive_score_rows
from .session_source_presenter import (
    build_session_article_source_search_results as build_shared_session_article_source_search_results,
    get_pullable_session_systems_entry as get_shared_pullable_session_systems_entry,
    get_pullable_session_wiki_page_record as get_shared_pullable_session_wiki_page_record,
)
from .live_presenter import (
    build_session_live_view_token as build_shared_session_live_view_token,
    should_short_circuit_live_response as should_short_circuit_shared_live_response,
)
from .session_api_routes import (
    SessionApiReadDependencies,
    SessionArticleAuthoringDependencies,
    SessionArticleLifecycleDependencies,
    register_session_article_authoring_routes,
    register_session_article_lifecycle_routes,
    register_session_api_read_routes,
)
from .systems_importer import Dnd5eSystemsImporter, SUPPORTED_ENTRY_TYPES
from .systems_ingest import (
    configured_systems_archive_limits,
    extracted_systems_archive,
)
from .systems_labels import (
    SYSTEMS_ENTRY_TYPE_LABELS,
    systems_entry_type_label,
    systems_entry_type_choice_labels,
    systems_entry_type_sort_key,
)
from .systems_presenter import present_systems_index, read_systems_management_catalog
from .systems_service import LICENSE_CLASS_LABELS
from .systems_import_upload import normalize_import_values
from .systems_api_routes import (
    SystemsApiMutationDependencies,
    SystemsApiReadDependencies,
    register_systems_api_routes,
)
from .system_policy import (
    CHARACTER_ADVANCEMENT_LANE_DND5E_LEVEL_UP,
    CHARACTER_ADVANCEMENT_LANE_XIANXIA_CULTIVATION,
    CHARACTER_ROUTE_LANE_DND5E,
    CHARACTER_ROUTE_LANE_XIANXIA,
    character_advancement_lane,
    character_advancement_unsupported_message,
    character_mechanics_paused,
    native_character_create_lane,
    native_character_create_unsupported_message,
    supports_character_controls_routes,
    supports_dnd5e_systems_import,
    supports_native_character_create,
    supports_native_character_tools,
    is_dnd_5e_system,
    is_xianxia_system,
)
from .version import build_app_metadata, build_public_app_metadata
from .xianxia_advancement import (
    advance_xianxia_martial_art_rank_definition,
    apply_xianxia_divine_realm_rebuild_definition,
    apply_xianxia_immortal_realm_rebuild_definition,
    confirm_xianxia_realm_ascension_definition,
    learn_xianxia_generic_technique_definition,
    list_xianxia_generic_technique_learning_options,
    record_xianxia_dao_immolating_use_definition,
    request_xianxia_dao_immolating_use_definition,
    reset_xianxia_realm_ascension_stats_definition,
    spend_xianxia_conditioning_definition,
    spend_xianxia_cultivation_energy_definition,
    spend_xianxia_meditation_definition,
    spend_xianxia_training_definition,
    start_xianxia_realm_ascension_review_definition,
)
from . import xianxia_cultivation
from .xianxia_character_builder import (
    XIANXIA_GM_GRANTED_GENERIC_TECHNIQUE_INPUT,
    build_xianxia_character_create_context,
    build_xianxia_character_definition,
    build_xianxia_character_initial_state,
)
from .xianxia_character_importer import build_xianxia_manual_import_character
from .xianxia_import_presenter import (
    build_xianxia_manual_import_context,
    build_xianxia_manual_import_payload,
    build_xianxia_manual_import_preview,
)
from .xianxia_character_model import (
    XIANXIA_ATTRIBUTE_KEYS,
    XIANXIA_EFFORT_KEYS,
)



from .repository_store import public_wiki_pages, public_wiki_read
from .manager_content_read import (
    dm_content_summary_providers, manager_content_active, manager_content_document,
    manager_wiki_files, manager_wiki_source_links, native_manager_page_store, native_wiki_removal_builder,
    wiki_removal_providers,
)

_WIKI_API_REPOSITORY = get_repository
_ASSET_DOWNLOAD_PROVIDERS = tuple(
    (name, _capture_function_recipe(globals()[name]))
    for name in ("get_repository", "get_repository_store", "can_manage_campaign_content",
                 "get_campaign_asset_file_record")
)
_MANAGER_CONTENT_API_PROVIDERS = tuple((name, _capture_function_recipe(globals()[name])) for name in (
    "get_repository", "get_repository_store", "get_current_user", "can_access_campaign_scope",
    "can_access_campaign_route_scope", "can_manage_campaign_content", "can_manage_campaign_session",
    "list_campaign_page_files", "get_campaign_page_file", "access_decision", "jsonify",
))
_MANAGER_CONTENT_JSON = tuple((name, _capture_function_recipe(getattr(DefaultJSONProvider, name))) for name in (
    "response", "_prepare_response_obj", "dumps", "default",
))


_NATIVE_CHARACTER_FILE_PROJECTION = build_character_mechanics_projection
_NATIVE_CHARACTER_FILE_PROJECTION_CODE = build_character_mechanics_projection.__code__
_VERSIONED_CHARACTER_PRESENTER = _capture_function_recipe(present_versioned_character_detail)


def _ordinary_asset_download_auth():
    return _auth.native_current_read_authority()


def _manager_asset_preflight(campaign_slug, authorize):
    from .committed_publication import (
        CommittedSourceConflict, _snapshot_connection_supported, active, campaign_asset_read_request, read_snapshot,
    )
    from .db import get_db
    from .repository_store import _ordinary_wiki_store, committed_asset_campaign, reuse_committed_campaign_facts

    if (not campaign_asset_read_request(campaign_slug)
            or _auth.get_repository_store is not get_repository_store or _auth.get_repository is not get_repository
            or not all(_function_recipe_matches(recipe, globals().get(name))
                       for name, recipe in _ASSET_DOWNLOAD_PROVIDERS)
            or not _ordinary_asset_download_auth()):
        return None
    store = get_repository_store()
    connection = get_db()
    if (not _ordinary_wiki_store(store) or connection.in_transaction
            or not _snapshot_connection_supported(connection)):
        return None

    @read_snapshot
    def read():
        try:
            if not active():
                return None
        except CommittedSourceConflict:
            return None
        with reuse_committed_campaign_facts(store, campaign_slug) as admitted:
            campaign = committed_asset_campaign(store, campaign_slug) if admitted else None
            if campaign is None:
                return None
            _auth.clear_campaign_visibility_cache(campaign_slug)
            current = _auth.has_current_request_read_identity()
            return campaign, authorize(campaign_slug, campaign, current=current)

    # End the database observation before opening a streamed file response.
    return read()


def register_api(app) -> None:
    api = Blueprint("api", __name__, url_prefix=API_V1_PREFIX)

    def serialize_datetime(value) -> str | None:
        if value is None:
            return None
        return isoformat(value)

    def unique_json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        payload: dict[str, Any] = {}
        for key, value in pairs:
            if key in payload:
                raise ValueError("Request body must not contain repeated JSON keys.")
            payload[key] = value
        return payload

    def load_json_object(*, reject_duplicate_keys: bool = False) -> dict[str, Any]:
        if not request.data:
            return {}
        if reject_duplicate_keys and request.is_json:
            payload = current_app.json.loads(request.data, object_pairs_hook=unique_json_object)
        else:
            payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            raise ValueError("Request body must be a JSON object.")
        validate_json_markdown_fields(payload)
        return payload

    def decode_embedded_file(
        payload: object,
        *,
        label: str,
        max_decoded_bytes: int,
    ) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError(f"{label} must be an object.")

        filename = str(payload.get("filename") or "").strip()
        data_base64 = payload.get("data_base64")
        media_type = str(payload.get("media_type") or "").strip() or None
        if not filename:
            raise ValueError(f"{label} filename is required.")
        if not data_base64:
            raise ValueError(f"{label} data_base64 is required.")

        data_blob = decode_bounded_base64(
            data_base64,
            max_decoded_bytes=max_decoded_bytes,
            message=f"{label} data_base64 must be valid base64 and stay under 8 MB.",
        )

        return {
            "filename": filename,
            "media_type": media_type,
            "data_blob": data_blob,
        }

    def api_login_required(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            user = get_current_user()
            if user is None:
                access_decision("deny", "authentication_required")
                return json_error("Authentication required.", 401, code="auth_required")
            access_decision("allow", role="admin" if user.is_admin else "member")
            return view(*args, **kwargs)

        return wrapped

    def api_admin_required(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            user = get_current_user()
            if user is None:
                access_decision("deny", "authentication_required", scope="admin")
                return json_error("Authentication required.", 401, code="auth_required")
            if not user.is_admin:
                access_decision("deny", "forbidden", scope="admin")
                return json_error("You do not have permission to use the admin API.", 403, code="forbidden")
            access_decision("allow", scope="admin", role="admin")
            return view(*args, **kwargs)

        return wrapped

    def api_campaign_scope_access_required(
        scope: str, *, own_character: bool = False, pass_campaign: bool = False,
    ):
        def decorator(view):
            @wraps(view)
            def wrapped(*args, **kwargs):
                try:
                    campaign_slug = kwargs.get("campaign_slug")
                    campaign = get_repository().get_campaign(campaign_slug) if isinstance(campaign_slug, str) else None
                    if campaign is None:
                        access_decision("deny", "missing", scope=scope)
                        abort(404)

                    allowed = can_access_campaign_route_scope(
                        campaign_slug, scope, own_character=own_character,
                        character_slug=kwargs.get("character_slug"),
                        scope_access=lambda slug, scope: can_access_campaign_scope(slug, scope),
                        character_access=lambda slug, character: can_access_own_character(slug, character),
                    )
                except CommittedSourceConflict:
                    return campaign_integrity_unavailable_response()

                if allowed:
                    access_decision("allow", scope=scope)
                    if pass_campaign:
                        kwargs["campaign"] = campaign
                    return view(*args, **kwargs)
                if get_current_user() is None:
                    access_decision("deny", "authentication_required", scope=scope)
                    return json_error("Authentication required.", 401, code="auth_required")
                access_decision("deny", "forbidden", scope=scope)
                return json_error("You do not have access to this campaign scope.", 403, code="forbidden")

            return wrapped

        return decorator

    def get_character_api_campaign(campaign_slug, *, linked=True):
        from .auth import _native_catalog_repository, get_repository_store

        if get_repository is _native_catalog_repository:
            store = get_repository_store()
            from .repository_store import RepositoryStore

            if type(store) is RepositoryStore:
                return store.get_character_browser_campaign(campaign_slug, linked=linked)
        return get_repository().get_campaign(campaign_slug)

    def api_campaign_management_required(scope, can_manage, forbidden_message, *, asset_download=False):
        def authorize(campaign_slug, campaign, *, current=True):
            if campaign is None:
                access_decision("deny", "missing", scope=scope)
                abort(404)
            if current and can_manage(campaign_slug):
                access_decision("allow", scope=scope)
                return None
            if get_current_user() is None:
                access_decision("deny", "authentication_required", scope=scope)
                return json_error("Authentication required.", 401, code="auth_required")
            access_decision("deny", "forbidden", scope=scope)
            return json_error(forbidden_message, 403, code="forbidden")

        def decorator(view):
            @wraps(view)
            def wrapped(*args, **kwargs):
                campaign_slug = kwargs.get("campaign_slug")
                from .committed_publication import character_api_campaign_request

                if asset_download:
                    prepared = _manager_asset_preflight(campaign_slug, authorize)
                    if prepared is not None:
                        campaign, denied = prepared
                        return denied if denied is not None else view(*args, campaign=campaign, **kwargs)
                campaign = None
                if isinstance(campaign_slug, str):
                    campaign = (get_character_api_campaign(campaign_slug, linked=False)
                                if character_api_campaign_request(campaign_slug)
                                else get_repository().get_campaign(campaign_slug))
                denied = authorize(campaign_slug, campaign)
                return denied if denied is not None else view(*args, **kwargs)

            return wrapped
        return decorator

    def content_management_required(*, asset_download=False):
        return api_campaign_management_required(
            "content", lambda slug: can_manage_campaign_content(slug),
            "You do not have permission to manage campaign content.", asset_download=asset_download,
        )

    api_campaign_content_management_required = content_management_required()
    api_campaign_systems_management_required = api_campaign_management_required(
        "systems", lambda slug: can_manage_campaign_systems(slug),
        "You do not have permission to manage systems.",
    )
    api_campaign_visibility_management_required = api_campaign_management_required(
        "visibility", lambda slug: can_manage_campaign_visibility(slug),
        "You do not have permission to manage campaign visibility.",
    )

    def api_campaign_systems_source_access_required(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            campaign_slug = kwargs.get("campaign_slug")
            source_id = kwargs.get("source_id")
            if not isinstance(campaign_slug, str) or get_repository().get_campaign(campaign_slug) is None:
                access_decision("deny", "missing", scope="source")
                abort(404)
            if not isinstance(source_id, str):
                access_decision("deny", "missing", scope="source")
                abort(404)

            if can_access_campaign_systems_source(campaign_slug, source_id):
                access_decision("allow", scope="source")
                return view(*args, **kwargs)

            if get_current_user() is None:
                access_decision("deny", "authentication_required", scope="source")
                return json_error("Authentication required.", 401, code="auth_required")
            access_decision("deny", "forbidden", scope="source")
            return json_error("You do not have access to this systems source.", 403, code="forbidden")

        return wrapped

    def api_campaign_systems_entry_access_required(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            campaign_slug = kwargs.get("campaign_slug")
            entry_slug = kwargs.get("entry_slug")
            if not isinstance(campaign_slug, str) or get_repository().get_campaign(campaign_slug) is None:
                access_decision("deny", "missing", scope="entry")
                abort(404)
            if not isinstance(entry_slug, str):
                access_decision("deny", "missing", scope="entry")
                abort(404)

            if can_access_campaign_systems_entry(campaign_slug, entry_slug):
                access_decision("allow", scope="entry")
                return view(*args, **kwargs)

            if get_current_user() is None:
                access_decision("deny", "authentication_required", scope="entry")
                return json_error("Authentication required.", 401, code="auth_required")
            access_decision("deny", "forbidden", scope="entry")
            return json_error("You do not have access to this systems entry.", 403, code="forbidden")

        return wrapped

    def coerce_bool(value: object, *, label: str) -> bool:
        if isinstance(value, bool):
            return value
        if isinstance(value, int) and value in {0, 1}:
            return bool(value)
        normalized = str(value or "").strip().lower()
        if normalized in {"1", "true", "yes", "on"}:
            return True
        if normalized in {"0", "false", "no", "off"}:
            return False
        raise ValueError(f"{label} must be true or false.")

    def serialize_user(user) -> dict[str, Any]:
        return {
            "id": user.id,
            "email": user.email,
            "display_name": user.display_name,
            "is_admin": user.is_admin,
            "status": user.status,
            "created_at": serialize_datetime(user.created_at),
            "updated_at": serialize_datetime(user.updated_at),
        }

    def serialize_membership(membership) -> dict[str, Any]:
        return {
            "id": membership.id,
            "campaign_slug": membership.campaign_slug,
            "role": membership.role,
            "status": membership.status,
            "created_at": serialize_datetime(membership.created_at),
            "updated_at": serialize_datetime(membership.updated_at),
        }

    def serialize_view_as_choice(user) -> dict[str, Any]:
        return {
            "id": user.id,
            "email": user.email,
            "display_name": user.display_name,
            "is_admin": user.is_admin,
            "status": user.status,
        }

    def serialize_view_as_state() -> dict[str, Any]:
        actor = get_authenticated_user()
        can_view_as = bool(actor and actor.is_admin)
        active_user = get_requested_view_as_user() if can_view_as else None
        choices = []
        if can_view_as:
            choices = [
                serialize_view_as_choice(user)
                for user in get_auth_store().list_users()
                if user.is_active and (actor is None or user.id != actor.id)
            ]
        return {
            "can_view_as": can_view_as,
            "active_user": serialize_view_as_choice(active_user) if active_user is not None else None,
            "user_choices": choices,
        }

    def serialize_campaign(campaign) -> dict[str, Any]:
        return {
            "slug": campaign.slug,
            "title": campaign.title,
            "summary": campaign.summary,
            "system": campaign.system,
            "current_session": campaign.current_session,
            "systems_library_slug": campaign.systems_library_slug,
        }

    def serialize_campaign_entry(entry) -> dict[str, Any]:
        return {
            "campaign": serialize_campaign(entry.campaign),
            "role": entry.role,
        }

    def build_admin_local_url(path: str) -> str:
        return f"{current_app.config['BASE_URL'].rstrip('/')}{path}"

    def build_admin_user_reference(
        user_id: int | None,
        display_name: str | None,
        email: str | None,
    ) -> dict[str, str] | None:
        if user_id is None:
            return None
        return build_user_reference_payload(
            user_id,
            display_name,
            email,
            href=url_for("admin_user_detail", user_id=user_id),
            flask_href=url_for("admin_user_detail", user_id=user_id),
        )

    def serialize_admin_membership(membership, campaign_lookup: dict[str, str]) -> dict[str, Any]:
        payload = serialize_membership(membership)
        payload["campaign_title"] = campaign_lookup.get(membership.campaign_slug, membership.campaign_slug)
        return payload

    def serialize_admin_assignment(
        assignment,
        campaign_lookup: dict[str, str],
        assignment_label_lookup: dict[str, str],
    ) -> dict[str, Any]:
        return {
            "id": assignment.id,
            "user_id": assignment.user_id,
            "campaign_slug": assignment.campaign_slug,
            "campaign_title": campaign_lookup.get(assignment.campaign_slug, assignment.campaign_slug),
            "character_slug": assignment.character_slug,
            "character_label": get_assignment_character_label(assignment, assignment_label_lookup),
            "assignment_type": assignment.assignment_type,
            "created_at": serialize_datetime(assignment.created_at),
            "updated_at": serialize_datetime(assignment.updated_at),
        }

    def build_admin_dashboard_context() -> dict[str, Any]:
        store = get_auth_store()
        repository = get_repository()
        users = store.list_users()
        campaign_choices = list_campaign_choices(repository)
        campaign_lookup = build_campaign_lookup(repository)

        dashboard_audit_context = load_dashboard_audit_context(
            store,
            campaign_lookup,
            get_activity_filters(request.args, campaign_choices),
            build_page_url=lambda filters, page: build_activity_query_url("/admin", filters, page=page),
            build_export_url=lambda filters: url_for(
                "admin_activity_export",
                **build_activity_params(filters, page=1),
            ),
            build_user_reference=build_admin_user_reference,
            include_event_id=True,
        )

        current_user = get_current_user()
        return {
            "ok": True,
            "admin_user": serialize_user(current_user) if current_user is not None else None,
            "campaign_choices": campaign_choices,
            "invite_form_defaults": get_invite_form_defaults(campaign_choices),
            "audit_event_type_choices": list_audit_event_type_choices(),
            "user_cards": build_user_card_summaries(
                store,
                users,
                repository,
                get_character_repository(),
                build_links=lambda user: {
                    "href": url_for("admin_user_detail", user_id=user.id),
                    "flask_href": url_for("admin_user_detail", user_id=user.id),
                },
            ),
            "links": {
                "admin_url": url_for("admin_dashboard"),
                "flask_admin_url": url_for("admin_dashboard"),
            },
            **dashboard_audit_context,
        }

    def require_admin_target_user(user_id: int):
        user = get_auth_store().get_user_by_id(user_id)
        if user is None:
            abort(404)
        return user

    def build_admin_user_detail_context(user) -> dict[str, Any]:
        store = get_auth_store()
        repository = get_repository()
        campaigns = list_campaign_choices(repository)
        character_choices = list_character_choices(repository, get_character_repository())
        assignment_label_lookup = build_character_assignment_label_lookup(character_choices)
        campaign_lookup = build_campaign_lookup(repository)
        memberships = store.list_memberships_for_user(
            user.id,
            statuses=("active", "invited", "removed"),
        )
        assignments = store.list_character_assignments_for_user(user.id)
        current_user = get_current_user()
        user_audit_context = load_user_audit_context(
            store,
            campaign_lookup,
            get_activity_filters(request.args, campaigns),
            user_id=user.id,
            build_page_url=lambda filters, page: build_activity_query_url(
                url_for("admin_user_detail", user_id=user.id),
                filters,
                page=page,
            ),
            build_export_url=lambda filters: url_for(
                "admin_user_activity_export",
                user_id=user.id,
                **build_activity_params(filters, page=1),
            ),
            build_user_reference=build_admin_user_reference,
            include_event_id=True,
        )

        return {
            "ok": True,
            "managed_user": serialize_user(user),
            "campaign_choices": campaigns,
            "character_choices": character_choices,
            "memberships": [serialize_admin_membership(membership, campaign_lookup) for membership in memberships],
            "assignments": [
                serialize_admin_assignment(assignment, campaign_lookup, assignment_label_lookup)
                for assignment in assignments
            ],
            "audit_event_type_choices": list_audit_event_type_choices(),
            "membership_form_defaults": get_membership_form_defaults(request.args, store, user.id, campaigns),
            "assignment_form_defaults": get_assignment_form_defaults(request.args, character_choices),
            "can_manage_account": current_user is not None and current_user.id != user.id,
            "links": {
                "admin_url": url_for("admin_dashboard"),
                "flask_admin_url": url_for("admin_dashboard"),
                "user_url": url_for("admin_user_detail", user_id=user.id),
                "flask_user_url": url_for("admin_user_detail", user_id=user.id),
            },
            **user_audit_context,
        }

    def serialize_campaign_help_link(link: object) -> dict[str, str]:
        source = link if isinstance(link, dict) else {}
        return {
            "label": str(source.get("label") or "").strip(),
            "href": str(source.get("href") or "").strip(),
        }

    def serialize_campaign_help_guidance_card(card: object) -> dict[str, Any]:
        source = card if isinstance(card, dict) else {}
        items = source.get("items")
        return {
            "title": str(source.get("title") or "").strip(),
            "body": str(source.get("body") or "").strip(),
            "items": [str(item).strip() for item in items if str(item).strip()] if isinstance(items, list) else [],
            "meta": str(source.get("meta") or "").strip(),
        }

    def serialize_campaign_help_surface(surface: object) -> dict[str, Any]:
        source = surface if isinstance(surface, dict) else {}
        capabilities = source.get("capabilities")
        limits = source.get("limits")
        links = source.get("links")
        guidance_cards = source.get("guidance_cards")
        return {
            "anchor": str(source.get("anchor") or "").strip(),
            "label": str(source.get("label") or "").strip(),
            "summary": str(source.get("summary") or "").strip(),
            "status_label": str(source.get("status_label") or "").strip(),
            "access_note": str(source.get("access_note") or "").strip(),
            "capabilities": [str(item).strip() for item in capabilities if str(item).strip()]
            if isinstance(capabilities, list)
            else [],
            "limits": [str(item).strip() for item in limits if str(item).strip()]
            if isinstance(limits, list)
            else [],
            "links": [serialize_campaign_help_link(link) for link in links] if isinstance(links, list) else [],
            "guidance_cards": [
                serialize_campaign_help_guidance_card(card)
                for card in guidance_cards
            ]
            if isinstance(guidance_cards, list)
            else [],
        }

    def serialize_campaign_help_visibility_row(row: object) -> dict[str, Any]:
        source = row if isinstance(row, dict) else {}
        return {
            "label": str(source.get("label") or "").strip(),
            "visibility_label": str(source.get("visibility_label") or "").strip(),
            "viewer_can_open": bool(source.get("viewer_can_open")),
        }

    def serialize_page(page) -> dict[str, Any]:
        return {
            "title": page.title,
            "route_slug": page.route_slug,
            "section": page.section,
            "subsection": page.subsection,
            "page_type": page.page_type,
            "display_order": page.display_order,
            "published": page.published,
            "aliases": list(page.aliases),
            "summary": page.summary,
            "image_path": page.image_path,
            "image_alt": page.image_alt,
            "image_caption": page.image_caption,
            "reveal_after_session": page.reveal_after_session,
            "source_ref": page.source_ref,
            "is_pinned": page.is_pinned,
        }

    def flask_campaign_href(campaign_slug: str, suffix: str = "") -> str:
        suffix = suffix.strip("/")
        if suffix:
            return f"/campaigns/{campaign_slug}/{suffix}"
        return f"/campaigns/{campaign_slug}"

    def get_public_wiki_page_image(campaign, page) -> dict[str, Any] | None:
        if not page.image_path:
            return None
        committed_image, media_type = committed_wiki_page_image(campaign, page)
        asset_ref = page.image_path
        if committed_image:
            if media_type is None:
                return None
        else:
            try:
                asset_record = get_campaign_asset_file_record(campaign, asset_ref)
            except CampaignContentError:
                return None
            if asset_record is None:
                return None
            asset_ref, media_type = asset_record.asset_ref, asset_record.media_type
        return {
            "asset_ref": asset_ref,
            "url": url_for("campaign_asset", campaign_slug=campaign.slug, asset_path=asset_ref),
            "media_type": media_type,
            "alt_text": page.image_alt or page.title,
            "caption": page.image_caption,
        }

    def serialize_public_wiki_page(
        campaign,
        page,
        *,
        include_image: bool = False,
    ) -> dict[str, Any]:
        payload = {
            "page_ref": page.route_slug,
            "title": page.title,
            "route_slug": page.route_slug,
            "href": flask_campaign_href(
                campaign.slug,
                f"pages/{page.route_slug}",
            ),
            "section": page.section,
            "section_slug": slugify(page.section),
            "section_href": flask_campaign_href(
                campaign.slug,
                f"sections/{slugify(page.section)}",
            ),
            "subsection": page.subsection,
            "page_type": page.page_type,
            "display_type": page.display_type,
            "summary": page.summary,
            "display_order": page.display_order,
            "reveal_after_session": page.reveal_after_session,
            "is_pinned": page.is_pinned,
        }
        if include_image:
            payload["image"] = get_public_wiki_page_image(campaign, page)
        return payload

    def serialize_public_wiki_page_with_body(
        campaign,
        page,
        body_html: str,
    ) -> dict[str, Any]:
        return {
            **serialize_public_wiki_page(
                campaign,
                page,
                include_image=True,
            ),
            "body_html": normalize_campaign_markdown_hrefs(body_html, campaign.slug, prefer_flask=True),
        }

    def serialize_public_wiki_section_group(
        campaign,
        section_name: str,
        pages: list[Any],
    ) -> dict[str, Any]:
        return {
            "section_name": section_name,
            "section_slug": slugify(section_name),
            "href": flask_campaign_href(
                campaign.slug,
                f"sections/{slugify(section_name)}",
            ),
            "page_count": len(pages),
            "pages": [
                serialize_public_wiki_page(campaign, page)
                for page in pages
            ],
        }

    def serialize_public_wiki_section_navigation(
        campaign,
        pages: list[Any],
    ) -> list[dict[str, Any]]:
        grouped_pages_map: dict[str, list[Any]] = defaultdict(list)
        for page in pages:
            grouped_pages_map[page.section].append(page)
        return [
            {
                "section_name": section_name,
                "section_slug": slugify(section_name),
                "href": flask_campaign_href(
                    campaign.slug,
                    f"sections/{slugify(section_name)}",
                ),
                "page_count": len(grouped_pages_map[section_name]),
            }
            for section_name in sorted(grouped_pages_map, key=section_sort_key)
        ]

    def split_public_wiki_pages_by_subsection(
        campaign,
        section_name: str,
        pages: list[Any],
    ) -> dict[str, Any]:
        top_level_pages = [page for page in pages if not page.subsection]
        subsection_groups: dict[str, list[Any]] = defaultdict(list)
        for page in pages:
            if page.subsection:
                subsection_groups[page.subsection].append(page)

        ordered_subsection_groups = [
            {
                "subsection_name": subsection_name,
                "page_count": len(subsection_groups[subsection_name]),
                "pages": [
                    serialize_public_wiki_page(campaign, page)
                    for page in subsection_groups[subsection_name]
                ],
            }
            for subsection_name in sorted(
                subsection_groups,
                key=lambda subsection_name: subsection_sort_key(section_name, subsection_name),
            )
        ]
        return {
            "top_level_pages": [
                serialize_public_wiki_page(campaign, page)
                for page in top_level_pages
            ],
            "subsection_groups": ordered_subsection_groups,
            "show_subsections": bool(ordered_subsection_groups),
        }

    def serialize_page_file_record(campaign_slug: str, record, *, campaign=None) -> dict[str, Any]:
        is_visible = record.committed_visibility
        if is_visible is None:
            if campaign is None:
                campaign = get_repository().get_campaign(campaign_slug)
            is_visible = campaign.is_page_visible(record.page) if campaign is not None else False
        return {
            "page_ref": record.page_ref,
            "relative_path": record.relative_path,
            "updated_at": record.updated_at,
            "metadata": record.metadata,
            "body_markdown": record.body_markdown,
            "page": {
                **serialize_page(record.page),
                "is_visible": is_visible,
            },
        }

    def _campaign_session_service():
        return current_app.extensions.get("campaign_session_service")

    def _character_repository():
        return current_app.extensions.get("character_repository")

    def _build_content_page_removal_safety(
        campaign_slug: str,
        campaign,
        page_records: list[object],
        *,
        source_links=None,
    ) -> dict[str, dict[str, object]]:
        session_service = _campaign_session_service()
        character_repository = _character_repository()
        session_articles = (
            list(session_service.list_article_provenance(campaign_slug) if manager_content_active(campaign_slug)
                 else session_service.list_articles(campaign_slug))
            if session_service is not None
            else []
        )
        character_records = (
            list(character_repository.list_character_page_reference_records(campaign_slug))
            if character_repository is not None
            else []
        )
        return build_dm_player_wiki_removal_safety_index(
            campaign_slug,
            campaign,
            page_records,
            session_articles=session_articles,
            character_records=character_records,
            **({"source_links": source_links} if source_links is not None else {}),
        )

    def _build_content_page_file_payload(
        campaign_slug: str,
        record,
        *,
        campaign=None,
        removal_safety: dict[str, object] | None = None,
        include_body: bool = False,
    ) -> dict[str, Any]:
        payload = serialize_page_file_record(campaign_slug, record, campaign=campaign)
        if not include_body:
            payload.pop("body_markdown", None)
        normalized_safety = dict(removal_safety or {})
        payload["removal_safety"] = normalized_safety
        payload["can_hard_delete"] = bool(normalized_safety.get("can_hard_delete", True))
        payload["hard_delete_blockers"] = list(normalized_safety.get("hard_delete_blockers", []) or [])
        payload["removal_status_label"] = str(
            normalized_safety.get("removal_status_label") or "Hard delete available"
        )
        payload["removal_guidance"] = str(
            normalized_safety.get("removal_guidance")
            or "Hard delete is available after confirmation."
        )
        return payload

    def _parse_force_delete_flag() -> bool:
        raw_force = request.args.get("force")
        if raw_force is not None:
            return str(raw_force).strip().lower() in {"1", "true", "yes", "on"}
        return False

    def _parse_force_delete_payload(payload: dict[str, Any]) -> bool:
        if not payload:
            return False
        raw_force = payload.get("force")
        if isinstance(raw_force, bool):
            return raw_force
        if raw_force is None:
            return False
        return str(raw_force).strip().lower() in {"1", "true", "yes", "on"}

    def serialize_visibility_map(campaign_slug: str) -> dict[str, Any]:
        visibility = {
            scope: {
                "effective": get_effective_campaign_visibility(campaign_slug, scope),
                "can_access": can_access_campaign_scope(campaign_slug, scope),
            }
            for scope in CAMPAIGN_VISIBILITY_SCOPES
        }
        user = get_current_user()
        if user is not None and (user.is_admin or get_campaign_role(campaign_slug) == "dm"):
            for scope in CAMPAIGN_VISIBILITY_SCOPES:
                visibility[scope]["configured"] = get_campaign_scope_visibility(campaign_slug, scope)
        return visibility

    def serialize_campaign_control_visibility_row(campaign_slug: str, scope: str) -> dict[str, Any]:
        user = get_current_user()
        include_private = bool(user and user.is_admin)
        configured_visibility = get_auth_store().get_campaign_visibility_setting(campaign_slug, scope)
        current_visibility = configured_visibility.visibility if configured_visibility is not None else ""
        effective_visibility = get_effective_campaign_visibility(campaign_slug, scope)
        default_visibility = get_campaign_default_scope_visibility(campaign_slug, scope)
        campaign_floor = effective_visibility
        if scope != "campaign" and effective_visibility != current_visibility:
            campaign_floor = get_effective_campaign_visibility(campaign_slug, "campaign")
        return campaign_control_visibility_row(
            scope, current_visibility, default_visibility, effective_visibility, campaign_floor,
            include_private=include_private,
        )

    def read_campaign_visibility_receipt(campaign_slug: str) -> dict[str, Any]:
        # Capture only the compatible campaign metadata within the save reservation.
        config_path = get_repository_store().campaigns_dir / campaign_slug / "campaign.yaml"
        spec = load_campaign_config(config_path)
        return serialize_campaign(hydrate_campaign(config_path, spec, []))

    def serialize_session_record(record) -> dict[str, Any]:
        return {
            "id": record.id,
            "campaign_slug": record.campaign_slug,
            "status": record.status,
            "started_at": serialize_datetime(record.started_at),
            "started_by_user_id": record.started_by_user_id,
            "ended_at": serialize_datetime(record.ended_at),
            "ended_by_user_id": record.ended_by_user_id,
            "is_active": record.is_active,
        }

    def serialize_session_log_summary(summary) -> dict[str, Any]:
        return {
            "session": serialize_session_record(summary.session),
            "message_count": summary.message_count,
            "last_message_at": serialize_datetime(summary.last_message_at),
            "detail_url": url_for(
                ".session_log_detail",
                campaign_slug=summary.session.campaign_slug,
                session_id=summary.session.id,
            ),
        }

    def serialize_session_article_image(campaign_slug: str, article_id: int, image) -> dict[str, Any]:
        return {
            "filename": image.filename,
            "media_type": image.media_type,
            "alt_text": image.alt_text,
            "caption": image.caption,
            "updated_at": serialize_datetime(image.updated_at),
            "url": url_for(".session_article_image", campaign_slug=campaign_slug, article_id=article_id),
        }

    def build_session_article_source_metadata(
        campaign,
        source_kind: str,
        source_ref: str,
    ) -> dict[str, str]:
        metadata: dict[str, str] = {
            "title": "",
            "label": "",
            "action_label": "",
            "missing_message": "",
            "url": "",
        }
        if campaign is None or not source_kind or not source_ref:
            return metadata

        if source_kind == SESSION_ARTICLE_SOURCE_KIND_PAGE:
            try:
                record = get_campaign_page_store().get_page_record(
                    campaign.slug,
                    source_ref,
                    include_body=False,
                )
            except ValueError:
                record = None

            metadata["label"] = "published wiki page"
            metadata["action_label"] = "View published page"
            metadata["missing_message"] = (
                "The original published wiki page is not currently visible in the player wiki."
            )
            if record is not None and campaign.is_page_visible(record.page):
                metadata["title"] = record.page.title
                metadata["url"] = url_for(
                    "page_view",
                    campaign_slug=campaign.slug,
                    page_slug=record.page.route_slug,
                )
            elif record is not None:
                metadata["title"] = record.page.title
            return metadata

        if source_kind == SESSION_ARTICLE_SOURCE_KIND_SYSTEMS:
            systems_service = current_app.extensions["systems_service"]
            entry = systems_service.get_entry_by_slug_for_campaign(campaign.slug, source_ref)
            metadata["label"] = "Systems entry"
            metadata["action_label"] = "View Systems entry"
            metadata["missing_message"] = (
                "The original Systems entry is not currently visible in this campaign."
            )
            if entry is not None and can_access_campaign_systems_entry(campaign.slug, entry.slug):
                metadata["title"] = entry.title
                metadata["url"] = url_for(
                    "campaign_systems_entry_detail",
                    campaign_slug=campaign.slug,
                    entry_slug=entry.slug,
                )
            return metadata

        return metadata

    def build_session_article_links(
        campaign,
        campaign_slug: str | None,
        article,
        source: dict[str, str],
        converted_page=None,
    ) -> dict[str, str]:
        source_kind, _ = parse_session_article_source_ref(article.source_page_ref)
        links = {
            "source_url": source.get("url", ""),
            "published_page_url": "",
            "player_wiki_editor_url": "",
            "convert_url": "",
        }
        converted_page_is_visible = (
            converted_page is not None
            and campaign is not None
            and campaign.is_page_visible(converted_page)
        )

        if converted_page is not None and converted_page_is_visible and campaign_slug:
            links["published_page_url"] = url_for(
                "page_view",
                campaign_slug=campaign_slug,
                page_slug=converted_page.route_slug,
            )

        if source_kind == "" and converted_page is None and campaign_slug:
            links["player_wiki_editor_url"] = url_for(
                "campaign_dm_content_new_player_wiki_page_from_session_article",
                campaign_slug=campaign_slug,
                article_id=article.id,
            )
            links["convert_url"] = url_for(
                "campaign_session_convert_article_view",
                campaign_slug=campaign_slug,
                article_id=article.id,
            )

        return links

    def serialize_session_article(
        campaign_slug: str,
        article,
        article_image=None,
        *,
        campaign=None,
        converted_pages: dict[int, Any] | None = None,
    ) -> dict[str, Any]:
        if campaign is None:
            campaign = get_repository().get_campaign(campaign_slug)
        source_kind, source_ref = parse_session_article_source_ref(article.source_page_ref)
        converted_pages = converted_pages or {}
        converted_page = converted_pages.get(article.id)
        if converted_page is None and campaign is not None:
            converted_page = list_published_pages_for_session_articles(campaign, [article.id]).get(article.id)

        source = build_session_article_source_metadata(
            campaign,
            source_kind,
            source_ref,
        )
        converted_page_is_visible = (
            converted_page is not None
            and campaign is not None
            and campaign.is_page_visible(converted_page)
        )
        return {
            "id": article.id,
            "base_token": session_article_base_token(article, article_image),
            "campaign_slug": article.campaign_slug,
            "title": article.title,
            "body_markdown": article.body_markdown,
            "body_format": "html" if source_kind == SESSION_ARTICLE_SOURCE_KIND_SYSTEMS else "markdown",
            "source_page_ref": article.source_page_ref,
            "source_kind": source_kind,
            "source_ref": source_ref,
            "status": article.status,
            "created_at": serialize_datetime(article.created_at),
            "created_by_user_id": article.created_by_user_id,
            "revealed_at": serialize_datetime(article.revealed_at),
            "revealed_by_user_id": article.revealed_by_user_id,
            "revealed_in_session_id": article.revealed_in_session_id,
            "is_revealed": article.is_revealed,
            "links": build_session_article_links(
                campaign,
                campaign.slug if campaign is not None else None,
                article,
                source,
                converted_page=converted_page,
            ),
            "source": {
                "title": str(source.get("title") or ""),
                "label": str(source.get("label") or ""),
                "action_label": str(source.get("action_label") or ""),
                "missing_message": str(source.get("missing_message") or ""),
            },
            "converted_page": (
                {
                    "title": converted_page.title,
                    "is_visible": converted_page_is_visible,
                    "reveal_after_session": converted_page.reveal_after_session,
                }
                if converted_page is not None
                else None
            ),
            "image": (
                serialize_session_article_image(campaign_slug, article.id, article_image)
                if article_image is not None
                else None
            ),
        }

    def serialize_session_message(
        campaign_slug: str,
        message,
        article_lookup: dict[int, Any],
        article_images: dict[int, Any],
        *,
        campaign=None,
        converted_pages: dict[int, Any] | None = None,
    ) -> dict[str, Any]:
        article = article_lookup.get(message.article_id) if message.article_id is not None else None
        recipient_label = ""
        if message.recipient_scope == "player" and message.recipient_user_id:
            recipient_label = get_auth_store().get_user_display_name_for_history(message.recipient_user_id) or ""
        if not recipient_label and message.recipient_user_id:
            recipient_label = f"User {message.recipient_user_id}"
        if message.recipient_scope == "dm_only":
            recipient_label = "DM"
        elif not recipient_label and message.recipient_scope == "player":
            recipient_label = "Unknown player"
        return {
            "id": message.id,
            "session_id": message.session_id,
            "campaign_slug": message.campaign_slug,
            "message_type": message.message_type,
            "body_text": message.body_text,
            "author_user_id": message.author_user_id,
            "author_display_name": message.author_display_name,
            "article_id": message.article_id,
            "created_at": serialize_datetime(message.created_at),
            "recipient_scope": message.recipient_scope,
            "recipient_user_id": message.recipient_user_id,
            "recipient_label": recipient_label,
            "article": (
                serialize_session_article(
                    campaign_slug,
                    article,
                    article_images.get(article.id),
                    campaign=campaign,
                    converted_pages=converted_pages,
                )
                if article is not None
                else None
            ),
        }

    def serialize_app_state() -> dict[str, Any]:
        return {
            **build_app_metadata(current_app.config),
            "db_path": str(current_app.config["DB_PATH"]),
            "campaigns_dir": str(current_app.config["CAMPAIGNS_DIR"]),
        }

    def get_campaign_page_store():
        return current_app.extensions["campaign_page_store"]

    def get_campaign_asset_file(campaign, asset_path: str) -> Path | None:
        return resolve_campaign_asset_file(campaign, str(asset_path or ""))

    def build_session_payload(campaign_slug: str) -> dict[str, Any]:
        campaign = get_repository().get_campaign(campaign_slug)
        if campaign is None:
            abort(404)

        session_service = current_app.extensions["campaign_session_service"]
        can_manage_session = can_manage_campaign_session(campaign_slug)
        can_post_messages = can_post_campaign_session_messages(campaign_slug)
        active_session = session_service.get_active_session(campaign_slug)

        article_lookup: dict[int, Any] = {}
        article_images: dict[int, Any] = {}
        if can_manage_session:
            articles = session_service.list_articles(campaign_slug)
            article_lookup = {article.id: article for article in articles}
            if article_lookup:
                article_images = session_service.list_article_images(list(article_lookup))
        elif active_session is not None:
            articles = session_service.list_articles(campaign_slug, statuses=("revealed",))
            article_lookup = {article.id: article for article in articles}
            if article_lookup:
                article_images = session_service.list_article_images(list(article_lookup))

        converted_pages = (
            list_published_pages_for_session_articles(campaign, list(article_lookup))
            if article_lookup
            else {}
        )

        messages = []
        if active_session is not None:
            current_user = get_current_user()
            messages = [
                serialize_session_message(
                    campaign_slug,
                    message,
                    article_lookup,
                    article_images,
                    campaign=campaign,
                    converted_pages=converted_pages,
                )
                for message in session_service.list_messages(
                    active_session.id,
                    viewer_user_id=int(current_user.id) if current_user else None,
                    can_manage_session=can_manage_session,
                )
            ]

        payload: dict[str, Any] = {
            "campaign": serialize_campaign(campaign),
            "permissions": {
                "can_manage_session": can_manage_session,
                "can_post_messages": can_post_messages,
            },
            "active_session": serialize_session_record(active_session) if active_session is not None else None,
            "messages": messages,
            "session_message_recipient_player_choices": (
                build_session_message_recipient_player_choices(
                    campaign_slug, get_auth_store(), get_character_repository(),
                )
                if can_post_messages
                else []
            ),
        }

        if can_manage_session:
            payload["staged_articles"] = [
                serialize_session_article(
                    campaign_slug,
                    article,
                    article_images.get(article.id),
                    campaign=campaign,
                    converted_pages=converted_pages,
                )
                for article in article_lookup.values()
                if not article.is_revealed
            ]
            payload["revealed_articles"] = [
                serialize_session_article(
                    campaign_slug,
                    article,
                    article_images.get(article.id),
                    campaign=campaign,
                    converted_pages=converted_pages,
                )
                for article in article_lookup.values()
                if article.is_revealed
            ]
            payload["session_logs"] = [
                serialize_session_log_summary(summary)
                for summary in session_service.list_session_logs(campaign_slug, limit=20)
            ]

        show_session_dm_passive_scores = can_manage_session and is_dnd_5e_system(campaign.system)
        payload["show_session_dm_passive_scores"] = show_session_dm_passive_scores
        if show_session_dm_passive_scores:
            score_page_store = get_campaign_page_store()
            payload["session_dm_passive_scores"] = present_session_dm_passive_score_rows(
                campaign=campaign,
                records=get_character_repository().list_visible_characters(campaign.slug, omit_held=True),
                systems_service=current_app.extensions["systems_service"],
                load_campaign_page_records=lambda: list_character_source_page_records(
                    score_page_store, campaign.slug, campaign,
                    visible_page_reader=list_visible_character_page_records_for_store,
                ),
                page_store=score_page_store if native_character_page_source_reader(
                    score_page_store, source_reader=list_character_source_page_records,
                    visible_reader=list_visible_character_page_records_for_store,
                ) else None,
            )

        return payload

    def serialize_campaign_config_record(record) -> dict[str, Any]:
        return {
            "campaign_slug": record.campaign_slug,
            "updated_at": record.updated_at,
            "config": record.config,
            "editable_fields": sorted(
                [
                    "current_session",
                    "source_wiki_root",
                    "summary",
                    "system",
                    "systems_library",
                    "title",
                ]
            ),
        }

    def serialize_asset_file_summary(campaign_slug: str, record) -> dict[str, Any]:
        return {
            "asset_ref": record.asset_ref,
            "relative_path": record.relative_path,
            "size_bytes": record.size_bytes,
            "media_type": record.media_type,
            "updated_at": record.updated_at,
            "url": url_for("campaign_asset", campaign_slug=campaign_slug, asset_path=record.asset_ref),
        }

    def serialize_systems_library(library) -> dict[str, Any] | None:
        if library is None:
            return None
        return {
            "library_slug": library.library_slug,
            "title": library.title,
            "system_code": library.system_code,
            "status": library.status,
            "created_at": serialize_datetime(library.created_at),
            "updated_at": serialize_datetime(library.updated_at),
        }

    def serialize_systems_source_state(
        campaign_slug: str, state, *, entry_count: int | None = None,
        permissions: dict[str, bool] | None = None,
    ) -> dict[str, Any]:
        systems_service = current_app.extensions["systems_service"]
        return {
            "source_id": state.source.source_id,
            "title": state.source.title,
            "library_slug": state.source.library_slug,
            "license_class": state.source.license_class,
            "license_class_label": LICENSE_CLASS_LABELS.get(
                state.source.license_class,
                state.source.license_class.replace("_", " ").title(),
            ),
            "public_visibility_allowed": state.source.public_visibility_allowed,
            "requires_unofficial_notice": state.source.requires_unofficial_notice,
            "status": state.source.status,
            "is_enabled": state.is_enabled,
            "default_visibility": state.default_visibility,
            "is_configured": state.is_configured,
            "entry_count": (
                entry_count if entry_count is not None else (
                    systems_service.count_entries_for_source(campaign_slug, state.source.source_id)
                    if state.is_enabled else 0
                )
            ),
            "permissions": permissions if permissions is not None else {
                "can_access": can_access_campaign_systems_source(campaign_slug, state.source.source_id),
                "can_manage": can_manage_campaign_systems(campaign_slug),
            },
        }

    def serialize_systems_entry_summary(entry) -> dict[str, Any]:
        return {
            "id": entry.id,
            "library_slug": entry.library_slug,
            "source_id": entry.source_id,
            "entry_key": entry.entry_key,
            "entry_type": entry.entry_type,
            "entry_type_label": systems_entry_type_label(entry.entry_type),
            "slug": entry.slug,
            "title": entry.title,
            "source_page": entry.source_page,
            "source_path": entry.source_path,
            "player_safe_default": entry.player_safe_default,
            "dm_heavy": entry.dm_heavy,
            "created_at": serialize_datetime(entry.created_at),
            "updated_at": serialize_datetime(entry.updated_at),
        }

    def serialize_systems_entry_record(
        campaign_slug: str, entry, *, management_source=None, management_entry_count=None,
    ) -> dict[str, Any]:
        systems_service = current_app.extensions["systems_service"]
        source_state = management_source or systems_service.get_campaign_source_state(campaign_slug, entry.source_id)
        override = systems_service.store.get_campaign_entry_override(campaign_slug, entry.entry_key)
        return {
            **serialize_systems_entry_summary(entry),
            "metadata": entry.metadata,
            "body": entry.body,
            "rendered_html": entry.rendered_html,
            "source_state": (
                serialize_systems_source_state(campaign_slug, source_state, entry_count=management_entry_count)
                if source_state is not None
                else None
            ),
            "override": (
                {
                    "entry_key": override.entry_key,
                    "visibility_override": override.visibility_override,
                    "is_enabled_override": override.is_enabled_override,
                    "updated_at": serialize_datetime(override.updated_at),
                    "updated_by_user_id": override.updated_by_user_id,
                }
                if override is not None
                else None
            ),
        }

    def serialize_systems_import_run(import_run) -> dict[str, Any]:
        return {
            "id": import_run.id,
            "library_slug": import_run.library_slug,
            "source_id": import_run.source_id,
            "status": import_run.status,
            "import_version": import_run.import_version,
            "source_path": import_run.source_path,
            "summary": import_run.summary,
            "started_at": serialize_datetime(import_run.started_at),
            "completed_at": serialize_datetime(import_run.completed_at),
            "started_by_user_id": import_run.started_by_user_id,
        }

    def serialize_systems_import_result(result) -> dict[str, Any]:
        return {
            "source_id": result.source_id,
            "import_run_id": result.import_run_id,
            "import_version": result.import_version,
            "imported_count": result.imported_count,
            "imported_by_type": result.imported_by_type,
            "source_files": result.source_files,
        }

    def serialize_systems_override(override) -> dict[str, Any]:
        return {
            "entry_key": override.entry_key,
            "visibility_override": override.visibility_override,
            "is_enabled_override": override.is_enabled_override,
            "updated_at": serialize_datetime(override.updated_at),
            "updated_by_user_id": override.updated_by_user_id,
        }

    def serialize_systems_override_row(campaign_slug: str, override, entry, source_label: str) -> dict[str, Any]:
        if override.visibility_override:
            visibility_label = VISIBILITY_LABELS.get(override.visibility_override, override.visibility_override)
        else:
            visibility_label = "Inherit source default"
        if override.is_enabled_override is None:
            enablement_label = "Inherit source enablement"
        elif override.is_enabled_override:
            enablement_label = "Enabled"
        else:
            enablement_label = "Disabled"
        return {
            **serialize_systems_override(override),
            "entry_title": entry.title,
            "entry_type": entry.entry_type,
            "entry_type_label": systems_entry_type_label(entry.entry_type),
            "entry_slug": entry.slug,
            "entry_href": (
                url_for(
                    "campaign_systems_entry_detail",
                    campaign_slug=campaign_slug,
                    entry_slug=entry.slug,
                )
                if can_access_campaign_systems_entry(campaign_slug, entry.slug)
                else ""
            ),
            "source_id": entry.source_id,
            "source_label": source_label,
            "visibility_label": visibility_label,
            "enablement_label": enablement_label,
        }

    def serialize_custom_systems_entry(campaign_slug: str, entry) -> dict[str, Any]:
        systems_service = current_app.extensions["systems_service"]
        override = systems_service.store.get_campaign_entry_override(campaign_slug, entry.entry_key)
        visibility = (
            override.visibility_override
            if override is not None and override.visibility_override
            else systems_service.get_default_entry_visibility_for_campaign(campaign_slug, entry)
        )
        return project_custom_systems_entry(
            campaign_slug, entry, override, visibility, can_access_campaign_systems_entry(campaign_slug, entry.slug),
        )

    def project_custom_systems_entry(campaign_slug, entry, override, visibility, can_view_entry):
        from .systems_spell_authoring import spell_profile_for_editor

        is_archived = bool(override is not None and override.is_enabled_override is False)
        metadata = dict(entry.metadata or {})
        body = dict(entry.body or {})
        item_mechanics_review = campaign_item_review_for_metadata(metadata)
        linked_published_page_ref = str(
            metadata.get("linked_published_page_ref")
            or metadata.get("page_ref")
            or ""
        ).strip()
        return {
            **serialize_systems_entry_summary(entry),
            "visibility": visibility,
            "visibility_label": VISIBILITY_LABELS.get(visibility, visibility),
            "status_label": "Archived" if is_archived else "Active",
            "is_archived": is_archived,
            "provenance": str(metadata.get("provenance") or entry.source_path or ""),
            "search_metadata": str(metadata.get("search_metadata") or ""),
            "body_markdown": str(body.get("markdown") or metadata.get("body_markdown") or ""),
            "spell_profile": spell_profile_for_editor(entry),
            "spell_higher_level_markdown": str(metadata.get("spell_higher_level_markdown") or ""),
            "linked_published_page_ref": linked_published_page_ref,
            "source_page_ref": linked_published_page_ref,
            "item_mechanics": item_mechanics_review,
            "rendered_html": entry.rendered_html,
            "href": (
                url_for(
                    "campaign_systems_entry_detail",
                    campaign_slug=campaign_slug,
                    entry_slug=entry.slug,
                )
                if can_view_entry
                else ""
            ),
            "override": serialize_systems_override(override) if override is not None else None,
        }

    def serialize_systems_import_run_review(import_run) -> dict[str, Any]:
        summary = dict(import_run.summary or {})
        imported_by_type = summary.get("imported_by_type")
        type_summary = []
        if isinstance(imported_by_type, dict):
            for entry_type, count in sorted(imported_by_type.items()):
                type_summary.append(
                    {
                        "entry_type": str(entry_type),
                        "entry_type_label": SYSTEMS_ENTRY_TYPE_LABELS.get(
                            str(entry_type),
                            str(entry_type).replace("_", " ").title(),
                        ),
                        "count": count,
                    }
                )
        source_files = summary.get("source_files")
        return {
            "id": import_run.id,
            "library_slug": import_run.library_slug,
            "source_id": import_run.source_id,
            "status": import_run.status,
            "import_version": import_run.import_version,
            "imported_count": summary.get("imported_count"),
            "type_summary": type_summary,
            "source_files": source_files if isinstance(source_files, list) else [],
            "source_file_count": len(source_files) if isinstance(source_files, list) else None,
            "error": str(summary.get("error") or ""),
            "started_at": serialize_datetime(import_run.started_at),
            "completed_at": serialize_datetime(import_run.completed_at),
            "started_by_user_id": import_run.started_by_user_id,
        }

    def build_dm_content_systems_payload(campaign_slug: str) -> dict[str, Any]:
        repository = get_repository()
        campaign = repository.get_campaign(campaign_slug)
        if campaign is None:
            abort(404)
        if not can_manage_campaign_systems(campaign_slug):
            if get_current_user() is None:
                raise PermissionError("Authentication required.")
            raise RuntimeError("You do not have permission to manage systems.")

        user = get_current_user()
        include_private = bool(user and user.is_admin)
        systems_service = current_app.extensions["systems_service"]
        policy = systems_service.get_campaign_policy(campaign_slug)
        library = systems_service.get_campaign_library(campaign_slug)
        library_slug = policy.library_slug if policy is not None else systems_service.get_campaign_library_slug(campaign_slug)
        catalog = read_systems_management_catalog(campaign_slug, systems_service)
        systems_scope_visibility = get_effective_campaign_visibility(campaign_slug, "systems")

        visibility_choices = list_visibility_choices(include_private=include_private)
        source_rows = []
        for state in catalog.source_states:
            source_id = state.source.source_id
            entry_count = catalog.source_entry_counts[source_id]
            source_rows.append(
                {
                    **serialize_systems_source_state(campaign_slug, state, entry_count=entry_count),
                    "selected_visibility": state.default_visibility,
                    "choices": [
                        {
                            **choice,
                            "disabled": choice["value"] == "public" and not state.source.public_visibility_allowed,
                        }
                        for choice in visibility_choices
                    ],
                }
            )

        entry_override_rows = [
            serialize_systems_override_row(campaign_slug, override, entry, source_label)
            for override, entry, source_label in catalog.entry_overrides
        ]

        custom_entry_source_rows = []
        custom_entry_count = 0
        for state, title, entries in catalog.custom_sources:
            custom_entries = [serialize_custom_systems_entry(campaign_slug, entry) for entry in entries]
            active_entry_count = sum(1 for entry in custom_entries if not entry["is_archived"])
            custom_entry_count += len(custom_entries)
            custom_entry_source_rows.append(
                {
                    "source_id": state.source.source_id,
                    "title": title,
                    "is_enabled": state.is_enabled,
                    "default_visibility": state.default_visibility,
                    "default_visibility_label": VISIBILITY_LABELS.get(
                        state.default_visibility,
                        state.default_visibility,
                    ),
                    "entry_count": len(custom_entries),
                    "active_entry_count": active_entry_count,
                    "archived_entry_count": len(custom_entries) - active_entry_count,
                    "entries": custom_entries,
                }
            )

        import_run_rows = [serialize_systems_import_run_review(run) for run in catalog.import_runs]

        entry_type_labels = systems_entry_type_choice_labels(library_slug)
        import_source_choices = [
            {
                "source_id": state.source.source_id,
                "title": state.source.title,
                "license_class_label": LICENSE_CLASS_LABELS.get(
                    state.source.license_class,
                    state.source.license_class.replace("_", " ").title(),
                ),
                "entry_count": catalog.source_entry_counts[state.source.source_id],
            }
            for state in catalog.import_sources
        ]

        return {
            "campaign": serialize_campaign(campaign),
            "library": serialize_systems_library(library),
            "systems_library": library_slug or "",
            "systems_scope_visibility_label": VISIBILITY_LABELS.get(
                systems_scope_visibility,
                systems_scope_visibility,
            ),
            "policy": {
                "allow_dm_shared_core_entry_edits": bool(policy and policy.allow_dm_shared_core_entry_edits),
                "proprietary_acknowledged": bool(policy and policy.proprietary_acknowledged_at is not None),
            },
            "source_rows": source_rows,
            "source_count": len(source_rows),
            "has_proprietary_sources": any(row["license_class"] == "proprietary_private" for row in source_rows),
            "entry_override_rows": entry_override_rows,
            "entry_override_count": len(entry_override_rows),
            "campaign_item_page_rows": systems_service.list_campaign_item_page_rows(
                campaign_slug, entries_by_page=catalog.item_entries_by_page,
            ),
            "custom_entry_source_rows": custom_entry_source_rows,
            "custom_entry_count": custom_entry_count,
            "custom_entry_default_visibility": systems_service.get_custom_campaign_entry_default_visibility(campaign_slug),
            "custom_entry_type_choices": [
                {
                    "value": entry_type,
                    "label": entry_type_labels.get(entry_type, systems_entry_type_label(entry_type)),
                }
                for entry_type in sorted(entry_type_labels, key=systems_entry_type_sort_key)
            ],
            "custom_entry_visibility_choices": visibility_choices,
            "import_source_choices": import_source_choices,
            "import_entry_type_choices": [
                {
                    "value": entry_type,
                    "label": SYSTEMS_ENTRY_TYPE_LABELS.get(entry_type, entry_type.replace("_", " ").title()),
                }
                for entry_type in sorted(SUPPORTED_ENTRY_TYPES, key=systems_entry_type_sort_key)
            ],
            "import_run_rows": import_run_rows,
            "import_run_count": len(import_run_rows),
            "supports_dnd5e_import": supports_dnd5e_systems_import(library_slug),
            "permissions": {
                "can_manage_systems": can_manage_campaign_systems(campaign_slug),
                "can_import_shared_systems": bool(user and user.is_admin),
                "can_set_private_visibility": include_private,
                "can_manage_shared_core_entry_edit_permission": bool(user and user.is_admin),
            },
            "links": {
                "flask_systems_lane_url": url_for(
                    "campaign_dm_content_subpage_view",
                    campaign_slug=campaign_slug,
                    dm_content_subpage="systems",
                ),
                "flask_systems_control_url": url_for(
                    "campaign_systems_control_panel_view",
                    campaign_slug=campaign_slug,
                ),
            },
        }

    def normalize_source_ids(value: object) -> list[str]:
        if not isinstance(value, list):
            raise ValueError("source_ids must be an array of source IDs.")
        source_ids = normalize_import_values(value, case=str.upper)
        if not source_ids:
            raise ValueError("At least one source ID is required.")
        return source_ids

    def build_systems_index_payload(
        campaign_slug: str,
        *,
        query: str = "",
        reference_query: str = "",
    ) -> dict[str, Any]:
        campaign = get_repository().get_campaign(campaign_slug)
        if campaign is None:
            abort(404)

        systems_service = current_app.extensions["systems_service"]
        index = present_systems_index(
            campaign_slug, systems_service=systems_service,
            query=query, reference_query=reference_query, api_source_cards=True,
        )
        can_manage = index.can_manage
        def serialize_card(card):
            return {
                **serialize_systems_source_state(
                    campaign_slug, card.state, entry_count=card.enabled_entry_count,
                    permissions={"can_access": True, "can_manage": can_manage},
                ),
                "has_rules_reference_entries": card.has_reference_entries,
                "rules_reference_search_scope": card.reference_scope,
            }

        return {
            "campaign": serialize_campaign(campaign),
            "library": serialize_systems_library(systems_service.get_campaign_library(campaign_slug)),
            "query": index.query,
            "reference_query": index.reference_query,
            "sources": [serialize_card(card) for card in index.cards],
            "search_results": [serialize_systems_entry_summary(entry) for entry in index.search_results],
            "has_rules_reference_search": index.has_global_reference_search,
            "rules_reference_results": index.reference_results,
            "source_scoped_rules_reference_sources": [
                serialize_card(card) for card in index.source_only_cards
            ],
            "permissions": {"can_manage_systems": can_manage},
        }

    def serialize_character_state(state_record: CharacterStateRecord) -> dict[str, Any]:
        return {
            "campaign_slug": state_record.campaign_slug,
            "character_slug": state_record.character_slug,
            "revision": state_record.revision,
            "state": state_record.state,
            "updated_at": serialize_datetime(state_record.updated_at),
            "updated_by_user_id": state_record.updated_by_user_id,
        }

    def validate_character_portrait_payload(payload: dict[str, Any]) -> CharacterPortraitUpload:
        portrait_file = decode_embedded_file(
            payload.get("portrait_file"),
            label="portrait_file",
            max_decoded_bytes=MAX_INGRESS_FILE_BYTES,
        )
        filename, data_blob = prepare_character_portrait_file(
            str(portrait_file["filename"] or ""),
            portrait_file["data_blob"],
        )
        alt_text, caption = validate_character_portrait_text(
            payload.get("alt_text", ""),
            payload.get("caption", ""),
        )
        return CharacterPortraitUpload(filename, data_blob, alt_text, caption)

    def build_character_portrait_payload(campaign, record: CharacterRecord) -> dict[str, Any] | None:
        portrait = character_portrait_profile(record.definition)
        asset_ref = str(portrait["asset_ref"])
        if not asset_ref:
            return None
        try:
            asset_record = get_campaign_asset_file_record(campaign, asset_ref)
        except CampaignContentError:
            return None
        if asset_record is None:
            return None
        return {
            "asset_ref": asset_record.asset_ref,
            "url": url_for(
                "character_portrait_asset",
                campaign_slug=campaign.slug,
                character_slug=record.definition.character_slug,
            ),
            "media_type": asset_record.media_type,
            "alt_text": str(portrait["alt_text"]),
            "caption": str(portrait["caption"]),
        }

    def serialize_character_roster_tools(campaign_slug: str, campaign) -> dict[str, Any]:
        campaign_system = getattr(campaign, "system", "")
        can_manage = can_manage_campaign_session(campaign_slug)
        create_lane = native_character_create_lane(campaign_system)
        can_create = can_manage and supports_native_character_create(campaign_system)
        return {
            "can_create_characters": can_create,
            "can_import_xianxia_characters": can_create and create_lane == CHARACTER_ROUTE_LANE_XIANXIA,
            "native_character_tools_supported": supports_native_character_tools(campaign_system),
            "native_character_create_supported": supports_native_character_create(campaign_system),
            "character_create_lane": create_lane,
        }

    def serialize_character_roster_links(campaign_slug: str, campaign) -> dict[str, str]:
        tools = serialize_character_roster_tools(campaign_slug, campaign)
        links = {}
        if can_access_campaign_scope(campaign_slug, "characters"):
            links["flask_roster_url"] = url_for("character_roster_view", campaign_slug=campaign_slug)
            links["roster_url"] = flask_campaign_href(campaign_slug, "characters")
        if tools["can_create_characters"]:
            links["flask_create_character_url"] = url_for("character_create_view", campaign_slug=campaign_slug)
            links["create_character_url"] = flask_campaign_href(campaign_slug, "characters/new")
        if tools["can_import_xianxia_characters"]:
            links["flask_import_xianxia_url"] = url_for(
                "character_import_xianxia_manual_view",
                campaign_slug=campaign_slug,
            )
            links["import_xianxia_url"] = flask_campaign_href(campaign_slug, "characters/import/xianxia-manual")
        return links

    def list_builder_campaign_page_records(campaign_slug: str, campaign) -> list[object]:
        return list_builder_campaign_page_records_for_store(
            get_campaign_page_store(),
            campaign_slug,
            campaign,
            relevant_sections={CAMPAIGN_MECHANICS_SECTION, CAMPAIGN_ITEMS_SECTION},
        )

    def make_json_safe(value: object) -> object:
        if value is None or isinstance(value, (str, int, float, bool)):
            return value
        if isinstance(value, dict):
            return {str(key): make_json_safe(item) for key, item in value.items()}
        if isinstance(value, (list, tuple, set)):
            return [make_json_safe(item) for item in value]
        if hasattr(value, "to_dict"):
            return make_json_safe(value.to_dict())
        if hasattr(value, "__dict__"):
            return make_json_safe(
                {
                    key: item
                    for key, item in vars(value).items()
                    if not str(key).startswith("_")
                }
            )
        return str(value)

    def normalize_character_authoring_values(payload: dict[str, Any]) -> dict[str, Any]:
        raw_values = payload.get("values") if isinstance(payload.get("values"), dict) else payload
        values: dict[str, Any] = {}
        for key, value in dict(raw_values or {}).items():
            if isinstance(value, list):
                values[str(key)] = [str(item or "") for item in value]
            elif value is None:
                values[str(key)] = ""
            else:
                values[str(key)] = str(value)
        return values

    def serialize_character_authoring_links(campaign_slug: str, campaign) -> dict[str, str]:
        links = serialize_character_roster_links(campaign_slug, campaign)
        links["flask_create_url"] = url_for("character_create_view", campaign_slug=campaign_slug)
        links["create_url"] = flask_campaign_href(campaign_slug, "characters/new")
        if native_character_create_lane(getattr(campaign, "system", "")) == CHARACTER_ROUTE_LANE_XIANXIA:
            links["flask_import_xianxia_url"] = url_for(
                "character_import_xianxia_manual_view",
                campaign_slug=campaign_slug,
            )
            links["import_xianxia_url"] = flask_campaign_href(campaign_slug, "characters/import/xianxia-manual")
        return links

    def ensure_character_authoring_access(campaign_slug: str):
        campaign = get_repository().get_campaign(campaign_slug)
        if campaign is None:
            abort(404)
        if get_current_user() is None:
            return campaign, json_error("Authentication required.", 401, code="auth_required")
        if not can_access_campaign_scope(campaign_slug, "characters") or not can_manage_campaign_session(
            campaign_slug
        ):
            return campaign, json_error(
                "You do not have permission to create characters in this campaign.",
                403,
                code="forbidden",
            )
        if not supports_native_character_create(getattr(campaign, "system", "")):
            return campaign, json_error(
                native_character_create_unsupported_message(getattr(campaign, "system", "")),
                400,
                code="unsupported_campaign_system",
            )
        return campaign, None

    def serialize_dnd_character_create_context(
        campaign_slug: str,
        campaign,
        values: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        builder_context = build_level_one_builder_context(
            current_app.extensions["systems_service"],
            campaign_slug,
            values or {},
            campaign_page_records=list_builder_campaign_page_records(campaign_slug, campaign),
        )
        builder_ready = bool(
            builder_context.get("class_options")
            and builder_context.get("species_options")
            and builder_context.get("background_options")
        )
        return {
            "lane": CHARACTER_ROUTE_LANE_DND5E,
            "builder_ready": builder_ready,
            "values": make_json_safe(builder_context.get("values") or {}),
            "class_options": make_json_safe(builder_context.get("class_options") or []),
            "species_options": make_json_safe(builder_context.get("species_options") or []),
            "background_options": make_json_safe(builder_context.get("background_options") or []),
            "subclass_options": make_json_safe(builder_context.get("subclass_options") or []),
            "requires_subclass": bool(builder_context.get("requires_subclass")),
            "choice_sections": make_json_safe(builder_context.get("choice_sections") or []),
            "preview": make_json_safe(builder_context.get("preview") or {}),
            "limitations": make_json_safe(builder_context.get("limitations") or []),
        }

    def serialize_xianxia_character_create_context(
        campaign_slug: str,
        values: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        create_context = build_xianxia_character_create_context(
            values or {},
            systems_service=current_app.extensions["systems_service"],
            campaign_slug=campaign_slug,
        )
        return {
            "lane": CHARACTER_ROUTE_LANE_XIANXIA,
            "values": make_json_safe(create_context.get("values") or {}),
            "attribute_fields": make_json_safe(create_context.get("attribute_fields") or []),
            "effort_fields": make_json_safe(create_context.get("effort_fields") or []),
            "energy_fields": make_json_safe(create_context.get("energy_fields") or []),
            "trained_skill_fields": make_json_safe(create_context.get("trained_skill_fields") or []),
            "martial_art_fields": make_json_safe(create_context.get("martial_art_fields") or []),
            "martial_art_options": make_json_safe(create_context.get("martial_art_options") or []),
            "martial_art_rank_choices": make_json_safe(create_context.get("martial_art_rank_choices") or []),
            "manual_armor_field": make_json_safe(create_context.get("manual_armor_field") or {}),
            "dao_field": make_json_safe(create_context.get("dao_field") or {}),
            "generic_technique_options": make_json_safe(create_context.get("generic_technique_options") or []),
            "gm_granted_generic_technique_input": XIANXIA_GM_GRANTED_GENERIC_TECHNIQUE_INPUT,
            "defaults": make_json_safe(create_context.get("defaults") or {}),
        }

    def build_character_create_payload(
        campaign_slug: str,
        campaign,
        values: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        lane = native_character_create_lane(getattr(campaign, "system", ""))
        if lane == CHARACTER_ROUTE_LANE_DND5E:
            create_context = serialize_dnd_character_create_context(campaign_slug, campaign, values)
        elif lane == CHARACTER_ROUTE_LANE_XIANXIA:
            create_context = serialize_xianxia_character_create_context(campaign_slug, values)
        else:
            create_context = {"lane": lane, "builder_ready": False}
        return {
            "ok": True,
            "campaign": serialize_campaign(campaign),
            "lane": lane,
            "tools": serialize_character_roster_tools(campaign_slug, campaign),
            "links": serialize_character_authoring_links(campaign_slug, campaign),
            "create": create_context,
        }

    def write_new_character_record(
        campaign_slug: str,
        definition,
        import_metadata,
        initial_state: dict[str, Any],
        *,
        operation_kind: str,
        updated_by_user_id: int | None = None,
    ):
        validate_character_slug(definition.character_slug)
        return current_app.extensions["character_publication_coordinator"].create(
            definition,
            import_metadata,
            initial_state,
            operation_kind=operation_kind,
            updated_by_user_id=updated_by_user_id,
        )

    def serialize_character_links(
        campaign_slug: str,
        campaign,
        record: CharacterRecord,
        *,
        level_up_readiness: dict[str, Any] | None = None,
    ) -> dict[str, str]:
        character_slug = record.definition.character_slug
        campaign_system = getattr(campaign, "system", "")
        links = {
            "flask_character_url": url_for(
                "character_read_view",
                campaign_slug=campaign_slug,
                character_slug=character_slug,
            ),
        }
        if can_access_campaign_scope(campaign_slug, "characters"):
            links["flask_roster_url"] = url_for("character_roster_view", campaign_slug=campaign_slug)
        if (
            (
                can_access_campaign_scope(campaign_slug, "characters")
                or can_access_own_character(campaign_slug, character_slug)
            )
            and has_session_mode_access(campaign_slug, character_slug)
            and supports_native_character_tools(campaign_system)
            and supports_native_character_tools(getattr(record.definition, "system", ""))
        ):
            links["advanced_editor_url"] = flask_campaign_href(
                campaign_slug,
                f"characters/{character_slug}/edit",
            )
            links["flask_advanced_editor_url"] = url_for(
                "character_edit_view",
                campaign_slug=campaign_slug,
                character_slug=character_slug,
            )
            retraining_availability = character_retraining_availability(
                campaign_slug, campaign, record, level_up_readiness=level_up_readiness,
            )
            if str(retraining_availability.get("status") or "").strip() == "ready":
                links["retraining_url"] = flask_campaign_href(
                    campaign_slug,
                    f"characters/{character_slug}/retraining",
                )
                links["flask_retraining_url"] = url_for(
                    "character_retraining_view",
                    campaign_slug=campaign_slug,
                    character_slug=character_slug,
                )
        can_level_up_character = has_session_mode_access(campaign_slug, character_slug)
        can_manage_character = can_manage_campaign_session(campaign_slug)
        if (
            can_level_up_character
            and character_advancement_lane(campaign_system) == CHARACTER_ADVANCEMENT_LANE_DND5E_LEVEL_UP
            and supports_native_character_tools(getattr(record.definition, "system", ""))
        ):
            if level_up_readiness is None:
                level_up_readiness = native_level_up_readiness(
                    current_app.extensions["systems_service"],
                    campaign_slug,
                    record.definition,
                    campaign_page_records=list_builder_campaign_page_records(campaign_slug, campaign),
                )
            readiness_status = str(level_up_readiness.get("status") or "").strip()
            if readiness_status == "ready":
                links["level_up_url"] = flask_campaign_href(
                    campaign_slug,
                    f"characters/{character_slug}/level-up",
                )
                links["flask_level_up_url"] = url_for(
                    "character_level_up_view",
                    campaign_slug=campaign_slug,
                    character_slug=character_slug,
                )
            elif readiness_status == "repairable" and can_manage_character:
                links["progression_repair_url"] = flask_campaign_href(
                    campaign_slug,
                    f"characters/{character_slug}/progression-repair",
                )
                links["flask_progression_repair_url"] = url_for(
                    "character_progression_repair_view",
                    campaign_slug=campaign_slug,
                    character_slug=character_slug,
                )
        if (
            can_access_campaign_scope(campaign_slug, "characters")
            and can_manage_campaign_session(campaign_slug)
            and character_advancement_lane(campaign_system) == CHARACTER_ADVANCEMENT_LANE_XIANXIA_CULTIVATION
        ):
            links["cultivation_url"] = flask_campaign_href(
                campaign_slug,
                f"characters/{character_slug}/cultivation",
            )
            links["flask_cultivation_url"] = url_for(
                "character_xianxia_cultivation_view",
                campaign_slug=campaign_slug,
                character_slug=character_slug,
            )
        return links

    def normalize_character_editor_values(payload: dict[str, Any]) -> dict[str, str]:
        raw_values = payload.get("values")
        if type(raw_values) is not dict or not raw_values:
            raise ValueError("Supply a nonempty editor values object.")
        if any(not field or field.strip() != field or type(value) not in (str, int)
               for field, value in raw_values.items()):
            raise ValueError("Editor values must be named form fields with text or integer values.")
        return {field: str(value) for field, value in raw_values.items()}

    def character_advanced_editor_is_supported(campaign, record: CharacterRecord) -> bool:
        return bool(
            supports_native_character_tools(getattr(campaign, "system", ""))
            and supports_native_character_tools(getattr(record.definition, "system", ""))
        )

    def build_character_advanced_editor_parts(
        campaign_slug: str,
        campaign,
        record: CharacterRecord,
        *,
        form_values: dict[str, str] | None = None,
    ) -> tuple[dict[str, Any], list[object], dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]:
        level_up_readiness = native_level_up_readiness(
            current_app.extensions["systems_service"],
            campaign_slug,
            record.definition,
            campaign_page_records=list_builder_campaign_page_records(campaign_slug, campaign),
        )
        linked_feature_authoring = build_linked_feature_authoring_support(
            record.definition,
            readiness=level_up_readiness,
        )
        campaign_page_records, optionalfeature_catalog, spell_catalog, item_catalog = load_native_edit_catalogs(
            campaign_slug, campaign, page_store=get_campaign_page_store(),
            get_systems_service=lambda: current_app.extensions["systems_service"],
            list_enabled_entries=_list_campaign_enabled_entries,
            build_spell_catalog=_build_spell_catalog, build_item_catalog=build_character_item_catalog,
        )
        edit_context = prepare_native_edit_context(
            record, build_context=build_native_character_edit_context,
            campaign_page_records=campaign_page_records, form_values=form_values,
            optionalfeature_catalog=optionalfeature_catalog, spell_catalog=spell_catalog,
            item_catalog=item_catalog, systems_service=current_app.extensions["systems_service"],
            linked_feature_authoring=linked_feature_authoring,
        )
        return (
            edit_context,
            campaign_page_records,
            optionalfeature_catalog,
            spell_catalog,
            item_catalog,
            linked_feature_authoring,
        )

    def serialize_character_advanced_editor_response(
        campaign_slug: str,
        campaign,
        record: CharacterRecord,
        *,
        edit_context: dict[str, Any] | None = None,
        message: str | None = None,
    ):
        supported = character_advanced_editor_is_supported(campaign, record)
        return jsonify(
            {
                "ok": True,
                "campaign": serialize_campaign(campaign),
                "character": serialize_character_record(campaign_slug, record),
                "lane": "dnd5e" if supported else "unsupported",
                "supported": supported,
                "message": message,
                "unsupported_message": (
                    ""
                    if supported
                    else "Advanced Editor is currently available only for DND-5E native character tools."
                ),
                "editor": make_json_safe(edit_context) if edit_context is not None else None,
                "links": {
                    **serialize_character_links(campaign_slug, campaign, record),
                    "character_url": flask_campaign_href(
                        campaign_slug,
                        f"characters/{record.definition.character_slug}",
                    ),
                    "flask_character_url": url_for(
                        "character_read_view",
                        campaign_slug=campaign_slug,
                        character_slug=record.definition.character_slug,
                    ),
                },
            }
        )

    def load_character_advanced_editor_target(campaign_slug: str, character_slug: str):
        campaign = get_repository().get_campaign(campaign_slug)
        if campaign is None:
            abort(404)
        record = load_character_record(campaign_slug, character_slug)
        if not has_session_mode_access(campaign_slug, character_slug):
            return campaign, record, json_error(
                "You do not have permission to edit this character.",
                403,
                code="forbidden",
            )
        return campaign, record, None

    register_character_advanced_editor_api_routes(
        api,
        dependencies=CharacterAdvancedEditorApiDependencies(
            api_campaign_scope_access_required=api_campaign_scope_access_required,
            api_login_required=api_login_required,
            load_character_advanced_editor_target=load_character_advanced_editor_target,
            character_advanced_editor_is_supported=character_advanced_editor_is_supported,
            build_character_advanced_editor_parts=build_character_advanced_editor_parts,
            serialize_character_advanced_editor_response=serialize_character_advanced_editor_response,
            json_error=json_error,
            load_json_object=load_json_object,
            normalize_character_editor_values=normalize_character_editor_values,
            load_character_record=lambda campaign_slug, character_slug: load_character_record(
                campaign_slug, character_slug
            ),
            finalize_character_definition_for_write=lambda campaign_slug, definition: (
                finalize_character_definition_for_write(campaign_slug, definition)
            ),
            get_current_user=lambda: get_current_user(),
            character_publication_coordinator=app.extensions[
                "character_publication_coordinator"
            ],
        ),
    )

    def normalize_character_retraining_values(payload: dict[str, Any]) -> dict[str, str]:
        raw_values = payload.get("values") if isinstance(payload.get("values"), dict) else payload
        values: dict[str, str] = {}
        for key, value in dict(raw_values or {}).items():
            field_name = str(key or "").strip()
            if not field_name:
                continue
            if isinstance(value, list):
                values[field_name] = str(value[-1] if value else "")
            elif value is None:
                values[field_name] = ""
            else:
                values[field_name] = str(value)
        return values

    def character_retraining_base_readiness(
        campaign_slug: str,
        campaign,
        record: CharacterRecord,
        *,
        level_up_readiness: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        campaign_system = getattr(campaign, "system", "")
        if not supports_native_character_tools(campaign_system):
            return {
                "status": "unsupported",
                "message": character_advancement_unsupported_message(campaign_system),
            }
        if not supports_native_character_tools(getattr(record.definition, "system", "")):
            return {
                "status": "unsupported",
                "message": "Retraining is currently available only for DND-5E native character tools.",
            }
        if level_up_readiness is None:
            level_up_readiness = native_level_up_readiness(
                current_app.extensions["systems_service"],
                campaign_slug,
                record.definition,
                campaign_page_records=list_builder_campaign_page_records(campaign_slug, campaign),
            )
        linked_feature_authoring = build_linked_feature_authoring_support(
            record.definition,
            readiness=level_up_readiness,
        )
        if not bool(linked_feature_authoring.get("supported")):
            readiness_status = str(level_up_readiness.get("status") or "").strip()
            return {
                "status": "repairable" if readiness_status == "repairable" else "unsupported",
                "message": str(linked_feature_authoring.get("message") or "This character cannot use retraining yet."),
                "level_up_readiness": level_up_readiness,
                "linked_feature_authoring": linked_feature_authoring,
            }
        return {
            "status": "candidate",
            "message": "",
            "level_up_readiness": level_up_readiness,
            "linked_feature_authoring": linked_feature_authoring,
        }

    def character_retraining_catalog_parts(campaign_slug: str, campaign) -> tuple[list[object], dict[str, Any], dict[str, Any], dict[str, Any]]:
        return load_native_edit_catalogs(
            campaign_slug, campaign, page_store=get_campaign_page_store(),
            get_systems_service=lambda: current_app.extensions["systems_service"],
            list_enabled_entries=_list_campaign_enabled_entries,
            build_spell_catalog=_build_spell_catalog, build_item_catalog=build_character_item_catalog,
        )

    def build_character_retraining_context_parts(
        campaign_slug: str,
        campaign,
        record: CharacterRecord,
        *,
        form_values: dict[str, str] | None = None,
    ) -> tuple[dict[str, Any], list[object], dict[str, Any], dict[str, Any], dict[str, Any]]:
        campaign_page_records, optionalfeature_catalog, spell_catalog, item_catalog = character_retraining_catalog_parts(
            campaign_slug,
            campaign,
        )
        retraining_context = build_native_character_retraining_context(
            record.definition,
            campaign_page_records=campaign_page_records,
            form_values=form_values,
            optionalfeature_catalog=optionalfeature_catalog,
            spell_catalog=spell_catalog,
            item_catalog=item_catalog,
            systems_service=current_app.extensions["systems_service"],
        )
        retraining_context["state_revision"] = record.state_record.revision
        return retraining_context, campaign_page_records, optionalfeature_catalog, spell_catalog, item_catalog

    def character_retraining_availability(
        campaign_slug: str,
        campaign,
        record: CharacterRecord,
        *,
        form_values: dict[str, str] | None = None,
        level_up_readiness: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        readiness = character_retraining_base_readiness(
            campaign_slug, campaign, record, level_up_readiness=level_up_readiness,
        )
        if str(readiness.get("status") or "").strip() != "candidate":
            return readiness
        try:
            retraining_context, *_ = build_character_retraining_context_parts(
                campaign_slug,
                campaign,
                record,
                form_values=form_values,
            )
        except (CharacterEditValidationError, ValueError) as exc:
            return {
                **readiness,
                "status": "unsupported",
                "message": str(exc),
            }
        if not list(retraining_context.get("feature_rows") or []):
            return {
                **readiness,
                "status": "empty",
                "message": "This character does not currently have any supported structured retraining options.",
                "retraining_context": retraining_context,
            }
        return {
            **readiness,
            "status": "ready",
            "message": "",
            "retraining_context": retraining_context,
        }

    def character_retraining_is_supported(readiness: dict[str, Any]) -> bool:
        return str(readiness.get("status") or "").strip() == "ready"

    def serialize_character_retraining_context(retraining_context: dict[str, Any]) -> dict[str, Any]:
        keys = (
            "state_revision",
            "values",
            "feature_rows",
            "supported_scope",
        )
        return {key: make_json_safe(retraining_context.get(key)) for key in keys}

    def character_retraining_links(
        campaign_slug: str,
        campaign,
        record: CharacterRecord,
        readiness: dict[str, Any],
    ) -> dict[str, str]:
        character_slug = record.definition.character_slug
        links = {
            **serialize_character_links(campaign_slug, campaign, record),
            "character_url": flask_campaign_href(campaign_slug, f"characters/{character_slug}"),
            "flask_character_url": url_for(
                "character_read_view",
                campaign_slug=campaign_slug,
                character_slug=character_slug,
            ),
        }
        if character_advanced_editor_is_supported(campaign, record):
            links["advanced_editor_url"] = flask_campaign_href(campaign_slug, f"characters/{character_slug}/edit")
            links["flask_advanced_editor_url"] = url_for(
                "character_edit_view",
                campaign_slug=campaign_slug,
                character_slug=character_slug,
            )
        readiness_status = str(readiness.get("status") or "").strip()
        nested_level_up_status = str(
            dict(readiness.get("level_up_readiness") or {}).get("status") or ""
        ).strip()
        if readiness_status != "repairable" and nested_level_up_status == "repairable":
            readiness_status = "repairable"
        if readiness_status == "ready":
            links["retraining_url"] = flask_campaign_href(
                campaign_slug,
                f"characters/{character_slug}/retraining",
            )
            links["flask_retraining_url"] = url_for(
                "character_retraining_view",
                campaign_slug=campaign_slug,
                character_slug=character_slug,
            )
        elif readiness_status == "repairable":
            links["progression_repair_url"] = flask_campaign_href(
                campaign_slug,
                f"characters/{character_slug}/progression-repair",
            )
            links["flask_progression_repair_url"] = url_for(
                "character_progression_repair_view",
                campaign_slug=campaign_slug,
                character_slug=character_slug,
            )
        return links

    def serialize_character_retraining_response(
        campaign_slug: str,
        campaign,
        record: CharacterRecord,
        *,
        readiness: dict[str, Any] | None = None,
        retraining_context: dict[str, Any] | None = None,
        message: str | None = None,
    ):
        readiness = readiness or character_retraining_availability(campaign_slug, campaign, record)
        if retraining_context is None:
            retraining_context = dict(readiness.get("retraining_context") or {}) or None
        readiness_status = str(readiness.get("status") or "").strip() or "unsupported"
        nested_level_up_status = str(
            dict(readiness.get("level_up_readiness") or {}).get("status") or ""
        ).strip()
        if readiness_status != "repairable" and nested_level_up_status == "repairable":
            readiness_status = "repairable"
        supported = character_retraining_is_supported(readiness)
        lane = "dnd5e" if supported else ("repairable" if readiness_status == "repairable" else "unsupported")
        unsupported_message = "" if supported else str(
            readiness.get("message") or "This character is not ready for retraining."
        )
        serialized_readiness = {
            key: value
            for key, value in dict(readiness or {}).items()
            if key != "retraining_context"
        }
        return jsonify(
            {
                "ok": True,
                "campaign": serialize_campaign(campaign),
                "character": serialize_character_record(campaign_slug, record),
                "lane": lane,
                "supported": supported,
                "message": message,
                "unsupported_message": unsupported_message,
                "readiness": make_json_safe(serialized_readiness),
                "retraining": (
                    serialize_character_retraining_context(retraining_context)
                    if retraining_context is not None and supported
                    else None
                ),
                "links": character_retraining_links(campaign_slug, campaign, record, readiness),
            }
        )

    def load_character_retraining_target(campaign_slug: str, character_slug: str):
        campaign = get_repository().get_campaign(campaign_slug)
        if campaign is None:
            abort(404)
        record = load_character_record(campaign_slug, character_slug)
        if not has_session_mode_access(campaign_slug, character_slug):
            return campaign, record, json_error(
                "You do not have permission to retrain this character.",
                403,
                code="forbidden",
            )
        return campaign, record, None

    register_character_retraining_api_routes(
        api,
        dependencies=CharacterRetrainingApiDependencies(
            api_campaign_scope_access_required=api_campaign_scope_access_required,
            api_login_required=api_login_required,
            load_character_retraining_target=load_character_retraining_target,
            normalize_character_retraining_values=normalize_character_retraining_values,
            character_retraining_availability=character_retraining_availability,
            serialize_character_retraining_response=serialize_character_retraining_response,
            character_retraining_is_supported=character_retraining_is_supported,
            json_error=json_error,
            load_json_object=load_json_object,
            build_character_retraining_context_parts=build_character_retraining_context_parts,
            load_character_record=lambda campaign_slug, character_slug: load_character_record(
                campaign_slug, character_slug
            ),
            finalize_character_definition_for_write=lambda campaign_slug, definition: (
                finalize_character_definition_for_write(campaign_slug, definition)
            ),
            get_current_user=lambda: get_current_user(),
            apply_native_character_retraining=lambda *args, **kwargs: (
                apply_native_character_retraining(*args, **kwargs)
            ),
            merge_state_with_definition=lambda *args, **kwargs: merge_state_with_definition(
                *args, **kwargs
            ),
            character_publication_coordinator=app.extensions[
                "character_publication_coordinator"
            ],
        ),
    )

    def normalize_character_level_up_values(payload: dict[str, Any]) -> dict[str, str]:
        raw_values = payload.get("values") if isinstance(payload.get("values"), dict) else payload
        values: dict[str, str] = {}
        for key, value in dict(raw_values or {}).items():
            field_name = str(key or "").strip()
            if not field_name:
                continue
            if isinstance(value, list):
                values[field_name] = str(value[-1] if value else "")
            elif value is None:
                values[field_name] = ""
            else:
                values[field_name] = str(value)
        return values

    def character_level_up_read_inputs(campaign_slug: str, campaign, record: CharacterRecord) -> tuple[dict[str, Any], list[Any]]:
        campaign_system = getattr(campaign, "system", "")
        if character_advancement_lane(campaign_system) != CHARACTER_ADVANCEMENT_LANE_DND5E_LEVEL_UP:
            return {
                "status": "unsupported",
                "message": character_advancement_unsupported_message(campaign_system),
            }, []
        if not supports_native_character_tools(getattr(record.definition, "system", "")):
            return {
                "status": "unsupported",
                "message": "Level-up is currently available only for DND-5E native character tools.",
            }, []
        campaign_page_records = list_builder_campaign_page_records(campaign_slug, campaign)
        readiness = native_level_up_readiness(
            current_app.extensions["systems_service"],
            campaign_slug,
            record.definition,
            campaign_page_records=campaign_page_records,
        )
        return readiness, campaign_page_records

    def character_level_up_readiness(campaign_slug: str, campaign, record: CharacterRecord) -> dict[str, Any]:
        readiness, _ = character_level_up_read_inputs(campaign_slug, campaign, record)
        return readiness

    def character_level_up_is_supported(readiness: dict[str, Any]) -> bool:
        return str(readiness.get("status") or "").strip() == "ready"

    def serialize_character_level_up_context(level_up_context: dict[str, Any]) -> dict[str, Any]:
        keys = (
            "state_revision",
            "physical_hp_input",
            "recorded_adoption_allowed",
            "completed_advancement",
            "recorded_slot_fields",
            "values",
            "character_name",
            "current_level",
            "next_level",
            "advancement_mode",
            "mode_options",
            "can_add_class",
            "current_class_rows",
            "target_row_options",
            "target_class_row_id",
            "row_current_level",
            "row_target_level",
            "new_class_options",
            "new_subclass_options",
            "multiclass_requirement_text",
            "multiclass_requirements_met",
            "subclass_options",
            "requires_subclass",
            "choice_sections",
            "restored_resource_fields",
            "limitations",
            "preview",
            "field_live_preview",
            "preview_region_ids",
            "live_region_ids",
        )
        return {key: make_json_safe(level_up_context.get(key)) for key in keys}

    def build_character_level_up_context_parts(
        campaign_slug: str,
        campaign,
        record: CharacterRecord,
        *,
        form_values: dict[str, str] | None = None,
        campaign_page_records: list[Any] | None = None,
        preview_readiness: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if campaign_page_records is None:
            campaign_page_records = list_builder_campaign_page_records(campaign_slug, campaign)
        return prepare_native_level_up_context(
            campaign_slug, record.definition.character_slug, record, form_values or {},
            systems_service=current_app.extensions["systems_service"],
            campaign_page_records=campaign_page_records,
            authority_page_records=list_visible_character_page_records(campaign_slug, campaign),
            build_context=build_native_level_up_context,
            preview_readiness=preview_readiness,
        )

    def character_level_up_links(
        campaign_slug: str,
        campaign,
        record: CharacterRecord,
        readiness: dict[str, Any],
        *,
        link_readiness: dict[str, Any] | None = None,
    ) -> dict[str, str]:
        character_slug = record.definition.character_slug
        links = {
            **serialize_character_links(
                campaign_slug, campaign, record, level_up_readiness=link_readiness,
            ),
            "character_url": flask_campaign_href(campaign_slug, f"characters/{character_slug}"),
            "flask_character_url": url_for(
                "character_read_view",
                campaign_slug=campaign_slug,
                character_slug=character_slug,
            ),
        }
        readiness_status = str(readiness.get("status") or "").strip()
        if readiness_status == "ready":
            links["level_up_url"] = flask_campaign_href(
                campaign_slug,
                f"characters/{character_slug}/level-up",
            )
            links["flask_level_up_url"] = url_for(
                "character_level_up_view",
                campaign_slug=campaign_slug,
                character_slug=character_slug,
            )
        elif readiness_status == "repairable" and can_manage_campaign_session(campaign_slug):
            links["progression_repair_url"] = flask_campaign_href(
                campaign_slug,
                f"characters/{character_slug}/progression-repair",
            )
            links["flask_progression_repair_url"] = url_for(
                "character_progression_repair_view",
                campaign_slug=campaign_slug,
                character_slug=character_slug,
            )
        return links

    def serialize_character_level_up_response(
        campaign_slug: str,
        campaign,
        record: CharacterRecord,
        *,
        readiness: dict[str, Any] | None = None,
        level_up_context: dict[str, Any] | None = None,
        message: str | None = None,
        preview_error: str | None = None,
    ):
        readiness = readiness or character_level_up_readiness(campaign_slug, campaign, record)
        link_readiness = readiness if request.method in {"GET", "HEAD"} else None
        response_readiness = readiness if preview_error is None else {"status": "unsupported", "message": preview_error}
        readiness_status = str(response_readiness.get("status") or "").strip() or "unsupported"
        supported = character_level_up_is_supported(response_readiness)
        lane = "dnd5e" if supported else ("repairable" if readiness_status == "repairable" else "unsupported")
        unsupported_message = "" if supported else str(
            response_readiness.get("message") or "This character is not ready for level-up."
        )
        return jsonify(
            {
                "ok": True,
                "campaign": serialize_campaign(campaign),
                "character": serialize_character_record(campaign_slug, record),
                "lane": lane,
                "supported": supported,
                "message": message,
                "unsupported_message": unsupported_message,
                "readiness": make_json_safe(response_readiness),
                "level_up": (
                    serialize_character_level_up_context(level_up_context)
                    if level_up_context is not None
                    else None
                ),
                "links": character_level_up_links(
                    campaign_slug, campaign, record, response_readiness, link_readiness=link_readiness,
                ),
            }
        )

    def load_character_level_up_target(campaign_slug: str, character_slug: str):
        campaign = get_repository().get_campaign(campaign_slug)
        if campaign is None:
            abort(404)
        if not has_session_mode_access(campaign_slug, character_slug):
            return campaign, None, json_error(
                "You do not have permission to level up this character.",
                403,
                code="forbidden",
            )
        record = load_character_record(campaign_slug, character_slug)
        return campaign, record, None

    register_character_level_up_api_routes(
        api,
        dependencies=CharacterLevelUpApiDependencies(
            api_login_required=api_login_required,
            load_character_level_up_target=load_character_level_up_target,
            character_level_up_readiness=character_level_up_readiness,
            character_level_up_read_inputs=character_level_up_read_inputs,
            character_level_up_is_supported=character_level_up_is_supported,
            serialize_character_level_up_response=serialize_character_level_up_response,
            normalize_character_level_up_values=normalize_character_level_up_values,
            build_character_level_up_context_parts=build_character_level_up_context_parts,
            list_visible_character_page_records=lambda campaign_slug, campaign: (
                list_visible_character_page_records(campaign_slug, campaign)
            ),
            json_error=json_error,
            load_json_object=load_json_object,
            load_character_record=lambda campaign_slug, character_slug: load_character_record(
                campaign_slug, character_slug
            ),
            finalize_character_definition_for_write=lambda campaign_slug, definition: (
                finalize_character_definition_for_write(campaign_slug, definition)
            ),
            get_current_user=lambda: get_current_user(),
            build_native_level_up_character_definition=lambda *args, **kwargs: (
                build_native_level_up_character_definition(*args, **kwargs)
            ),
            merge_state_with_definition=lambda *args, **kwargs: merge_state_with_definition(
                *args, **kwargs
            ),
            character_publication_coordinator=app.extensions[
                "character_publication_coordinator"
            ],
            get_auth_store=get_auth_store,
        ),
    )

    def normalize_character_progression_repair_values(payload: dict[str, Any]) -> dict[str, str]:
        raw_values = payload.get("values") if isinstance(payload.get("values"), dict) else payload
        values: dict[str, str] = {}
        for key, value in dict(raw_values or {}).items():
            field_name = str(key or "").strip()
            if not field_name:
                continue
            if isinstance(value, list):
                values[field_name] = str(value[-1] if value else "")
            elif value is None:
                values[field_name] = ""
            else:
                values[field_name] = str(value)
        return values

    def character_progression_repair_unsupported(campaign, record: CharacterRecord) -> dict[str, Any] | None:
        campaign_system = getattr(campaign, "system", "")
        if character_advancement_lane(campaign_system) != CHARACTER_ADVANCEMENT_LANE_DND5E_LEVEL_UP:
            return {
                "status": "unsupported",
                "message": character_advancement_unsupported_message(campaign_system),
            }
        if not supports_native_character_tools(getattr(record.definition, "system", "")):
            return {
                "status": "unsupported",
                "message": "Progression repair is currently available only for DND-5E imported character sheets.",
            }

    def character_progression_repair_readiness(
        campaign_slug: str, campaign, record: CharacterRecord,
    ) -> dict[str, Any]:
        unsupported = character_progression_repair_unsupported(campaign, record)
        if unsupported is not None:
            return unsupported
        return native_level_up_readiness(
            current_app.extensions["systems_service"],
            campaign_slug,
            record.definition,
            campaign_page_records=list_builder_campaign_page_records(campaign_slug, campaign),
        )

    def character_progression_repair_is_supported(readiness: dict[str, Any]) -> bool:
        return str(readiness.get("status") or "").strip() == "repairable"

    def build_character_progression_repair_display(
        campaign_slug: str, campaign, record: CharacterRecord, *, form_values: dict[str, str] | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        unsupported = character_progression_repair_unsupported(campaign, record)
        if unsupported is not None:
            return unsupported, None
        return prepare_progression_repair_display(
            campaign_slug, record, systems_service=current_app.extensions["systems_service"],
            form_values=form_values, campaign_page_records=list_builder_campaign_page_records(campaign_slug, campaign),
            read_readiness=native_level_up_readiness, build_context=build_imported_progression_repair_context,
        )

    def build_character_progression_repair_context_parts(
        campaign_slug: str,
        campaign,
        record: CharacterRecord,
        *,
        form_values: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        return prepare_progression_repair_context(
            campaign_slug, record, systems_service=current_app.extensions["systems_service"],
            form_values=form_values,
            campaign_page_records=list_builder_campaign_page_records(campaign_slug, campaign),
            build_context=build_imported_progression_repair_context,
        )

    def serialize_character_progression_repair_context(repair_context: dict[str, Any]) -> dict[str, Any]:
        keys = (
            "state_revision",
            "values",
            "character_name",
            "current_level",
            "readiness",
            "class_rows",
            "species_options",
            "background_options",
            "feat_rows",
            "optionalfeature_rows",
            "spell_rows",
        )
        return {key: make_json_safe(repair_context.get(key)) for key in keys}

    def character_progression_repair_links(
        campaign_slug: str,
        campaign,
        record: CharacterRecord,
        readiness: dict[str, Any],
        *,
        navigation_readiness: dict[str, Any] | None = None,
    ) -> dict[str, str]:
        character_slug = record.definition.character_slug
        links = {
            **serialize_character_links(
                campaign_slug, campaign, record,
                level_up_readiness=readiness if navigation_readiness is None else navigation_readiness,
            ),
            "character_url": flask_campaign_href(campaign_slug, f"characters/{character_slug}"),
            "flask_character_url": url_for(
                "character_read_view",
                campaign_slug=campaign_slug,
                character_slug=character_slug,
            ),
        }
        readiness_status = str(readiness.get("status") or "").strip()
        if readiness_status == "repairable":
            links["progression_repair_url"] = flask_campaign_href(
                campaign_slug,
                f"characters/{character_slug}/progression-repair",
            )
            links["flask_progression_repair_url"] = url_for(
                "character_progression_repair_view",
                campaign_slug=campaign_slug,
                character_slug=character_slug,
            )
        elif readiness_status == "ready":
            links["level_up_url"] = flask_campaign_href(
                campaign_slug,
                f"characters/{character_slug}/level-up",
            )
            links["flask_level_up_url"] = url_for(
                "character_level_up_view",
                campaign_slug=campaign_slug,
                character_slug=character_slug,
            )
        return links

    def serialize_character_progression_repair_response(
        campaign_slug: str,
        campaign,
        record: CharacterRecord,
        *,
        readiness: dict[str, Any] | None = None,
        navigation_readiness: dict[str, Any] | None = None,
        repair_context: dict[str, Any] | None = None,
        message: str | None = None,
    ):
        readiness = readiness or character_progression_repair_readiness(campaign_slug, campaign, record)
        readiness_status = str(readiness.get("status") or "").strip() or "unsupported"
        supported = character_progression_repair_is_supported(readiness)
        if supported:
            lane = "repairable"
            unsupported_message = ""
        elif readiness_status == "ready":
            lane = "ready"
            unsupported_message = "This character is already ready for native level-up."
        else:
            lane = "unsupported"
            unsupported_message = str(
                readiness.get("message") or "This character cannot use the current native progression flow."
            )
        return jsonify(
            {
                "ok": True,
                "campaign": serialize_campaign(campaign),
                "character": serialize_character_record(campaign_slug, record),
                "lane": lane,
                "supported": supported,
                "message": message,
                "unsupported_message": unsupported_message,
                "readiness": make_json_safe(readiness),
                "repair": (
                    serialize_character_progression_repair_context(repair_context)
                    if repair_context is not None and supported
                    else None
                ),
                "links": character_progression_repair_links(
                    campaign_slug, campaign, record, readiness, navigation_readiness=navigation_readiness,
                ),
            }
        )

    def load_character_progression_repair_target(campaign_slug: str, character_slug: str):
        campaign = get_repository().get_campaign(campaign_slug)
        if campaign is None:
            abort(404)
        record = load_character_record(campaign_slug, character_slug)
        if not can_manage_campaign_session(campaign_slug):
            return campaign, record, json_error(
                "You do not have permission to repair progression for this character.",
                403,
                code="forbidden",
            )
        return campaign, record, None

    register_character_progression_repair_api_routes(
        api,
        dependencies=CharacterProgressionRepairApiDependencies(
            api_campaign_scope_access_required=api_campaign_scope_access_required,
            api_login_required=api_login_required,
            load_character_progression_repair_target=load_character_progression_repair_target,
            character_progression_repair_readiness=character_progression_repair_readiness,
            character_progression_repair_is_supported=character_progression_repair_is_supported,
            build_character_progression_repair_display=build_character_progression_repair_display,
            serialize_character_progression_repair_response=serialize_character_progression_repair_response,
            normalize_character_progression_repair_values=normalize_character_progression_repair_values,
            build_character_progression_repair_context_parts=build_character_progression_repair_context_parts,
            json_error=json_error,
            load_json_object=load_json_object,
            load_character_record=lambda campaign_slug, character_slug: load_character_record(
                campaign_slug, character_slug
            ),
            finalize_character_definition_for_write=lambda campaign_slug, definition: (
                finalize_character_definition_for_write(campaign_slug, definition)
            ),
            get_current_user=lambda: get_current_user(),
            character_publication_coordinator=app.extensions[
                "character_publication_coordinator"
            ],
        ),
    )

    def normalize_cultivation_values(payload: dict[str, Any]) -> dict[str, str]:
        raw_values = payload.get("values") if isinstance(payload.get("values"), dict) else payload
        values: dict[str, str] = {}
        for key, value in dict(raw_values or {}).items():
            field_name = str(key or "").strip()
            if not field_name:
                continue
            values[field_name] = "" if value is None else str(value)
        return values

    def normalize_cultivation_int(value: object, *, field_label: str, default: int = 0) -> int:
        raw_value = str(value or "").strip()
        if not raw_value:
            return default
        try:
            normalized_value = int(raw_value)
        except ValueError as exc:
            raise ValueError(f"{field_label} must be a whole number.") from exc
        if normalized_value < 0:
            raise ValueError(f"{field_label} must be zero or greater.")
        return normalized_value

    def character_cultivation_is_supported(campaign, record: CharacterRecord) -> bool:
        return bool(
            character_advancement_lane(getattr(campaign, "system", ""))
            == CHARACTER_ADVANCEMENT_LANE_XIANXIA_CULTIVATION
            and is_xianxia_system(getattr(record.definition, "system", ""))
        )

    def build_xianxia_cultivation_parts(campaign_slug: str, campaign, record: CharacterRecord) -> dict[str, Any]:
        character = present_xianxia_cultivation_character(
            campaign,
            record,
            systems_service=current_app.extensions["systems_service"],
            campaign_page_records=list_visible_character_page_records(campaign_slug, campaign),
        )
        xianxia_read = character.get("xianxia_read")
        if not isinstance(xianxia_read, dict):
            abort(404)
        generic_technique_options = []
        for option in list_xianxia_generic_technique_learning_options(
            record.definition,
            campaign_slug=campaign_slug,
            systems_service=current_app.extensions["systems_service"],
        ):
            systems_ref = dict(option.get("systems_ref") or {})
            generic_technique_options.append(
                {
                    **option,
                    "href": build_character_entry_href(
                        campaign_slug,
                        systems_ref=systems_ref,
                    ),
                }
            )
        return xianxia_cultivation.present_xianxia_cultivation_context(
            character,
            record.definition.xianxia,
            generic_technique_learning_options=generic_technique_options,
        )

    def serialize_character_cultivation_response(
        campaign_slug: str,
        campaign,
        record: CharacterRecord,
        *,
        message: str | None = None,
        anchor: str | None = None,
    ):
        supported = character_cultivation_is_supported(campaign, record)
        character_slug = record.definition.character_slug
        return jsonify(
            {
                "ok": True,
                "campaign": serialize_campaign(campaign),
                "character": serialize_character_record(campaign_slug, record),
                "lane": "xianxia" if supported else "unsupported",
                "supported": supported,
                "message": message,
                "anchor": anchor,
                "unsupported_message": (
                    ""
                    if supported
                    else "Cultivation is only available for Xianxia character sheets."
                ),
                "cultivation": (
                    make_json_safe(build_xianxia_cultivation_parts(campaign_slug, campaign, record))
                    if supported
                    else None
                ),
                "links": {
                    **serialize_character_links(campaign_slug, campaign, record),
                    "character_url": flask_campaign_href(campaign_slug, f"characters/{character_slug}"),
                    "flask_character_url": url_for(
                        "character_read_view",
                        campaign_slug=campaign_slug,
                        character_slug=character_slug,
                    ),
                    "cultivation_url": flask_campaign_href(
                        campaign_slug,
                        f"characters/{character_slug}/cultivation",
                    ),
                    "flask_cultivation_url": url_for(
                        "character_xianxia_cultivation_view",
                        campaign_slug=campaign_slug,
                        character_slug=character_slug,
                    ),
                },
            }
        )

    def load_character_cultivation_target(campaign_slug: str, character_slug: str):
        campaign = get_repository().get_campaign(campaign_slug)
        if campaign is None:
            abort(404)
        record = load_character_record(campaign_slug, character_slug)
        if not can_manage_campaign_session(campaign_slug):
            return campaign, record, json_error(
                "You do not have permission to manage cultivation for this character.",
                403,
                code="forbidden",
            )
        return campaign, record, None

    def apply_xianxia_cultivation_action(
        campaign_slug: str,
        record: CharacterRecord,
        payload: dict[str, Any],
    ) -> tuple[object, str, str]:
        values = normalize_cultivation_values(payload)
        action = str(payload.get("action") or values.get("cultivation_action") or "save_insight").strip()
        redirect_anchor = "xianxia-cultivation-insight"
        if action == "save_insight":
            definition = xianxia_cultivation.update_xianxia_insight_definition(
                record.definition,
                available=normalize_cultivation_int(
                    values.get("insight_available", ""),
                    field_label="Insight available",
                ),
                spent=normalize_cultivation_int(
                    values.get("insight_spent", ""),
                    field_label="Insight spent",
                ),
            )
            return definition, "Insight counters saved.", redirect_anchor
        if action == "record_gathering_insight":
            redirect_anchor = "xianxia-cultivation-gathering-insight"
            definition = xianxia_cultivation.update_xianxia_gathering_insight_definition(
                record.definition,
                amount=normalize_cultivation_int(
                    values.get("insight_gain_amount", ""),
                    field_label="Gathered Insight",
                ),
                downtime=values.get("gathering_insight_downtime", ""),
                notes=values.get("gathering_insight_notes", ""),
            )
            return definition, "Gathering Insight recorded.", redirect_anchor
        if action == "spend_cultivation_energy":
            redirect_anchor = "xianxia-cultivation-energy"
            energy_result = spend_xianxia_cultivation_energy_definition(
                record.definition,
                energy_key=values.get("energy_key", ""),
                notes=values.get("cultivation_energy_notes", ""),
            )
            return (
                energy_result.definition,
                f"Spent {energy_result.insight_cost} Insight on Cultivation to increase {energy_result.energy_name}.",
                redirect_anchor,
            )
        if action == "spend_meditation_yin_yang":
            redirect_anchor = "xianxia-cultivation-meditation"
            meditation_result = spend_xianxia_meditation_definition(
                record.definition,
                yin_yang_key=values.get("yin_yang_key", ""),
                notes=values.get("meditation_notes", ""),
            )
            return (
                meditation_result.definition,
                f"Spent {meditation_result.insight_cost} Insight on Meditation to increase {meditation_result.yin_yang_name}.",
                redirect_anchor,
            )
        if action == "spend_conditioning":
            redirect_anchor = "xianxia-cultivation-conditioning"
            conditioning_result = spend_xianxia_conditioning_definition(
                record.definition,
                conditioning_target=values.get("conditioning_target", ""),
                effort_key=values.get("effort_key", ""),
                notes=values.get("conditioning_notes", ""),
            )
            return (
                conditioning_result.definition,
                f"Spent {conditioning_result.insight_cost} Insight on Conditioning to increase {conditioning_result.target_name}.",
                redirect_anchor,
            )
        if action == "spend_training":
            redirect_anchor = "xianxia-cultivation-training"
            training_result = spend_xianxia_training_definition(
                record.definition,
                training_target=values.get("training_target", ""),
                attribute_key=values.get("attribute_key", ""),
                notes=values.get("training_notes", ""),
            )
            return (
                training_result.definition,
                f"Spent {training_result.insight_cost} Insight on Training to increase {training_result.target_name}.",
                redirect_anchor,
            )
        if action == "advance_martial_art_rank":
            redirect_anchor = "xianxia-cultivation-martial-arts"
            raw_martial_art_index = values.get("martial_art_index", "")
            if not str(raw_martial_art_index or "").strip():
                raise ValueError("Martial Art selection is required.")
            rank_result = advance_xianxia_martial_art_rank_definition(
                record.definition,
                campaign_slug=campaign_slug,
                systems_service=current_app.extensions["systems_service"],
                martial_art_index=normalize_cultivation_int(
                    raw_martial_art_index,
                    field_label="Martial Art selection",
                ),
                target_rank_key=values.get("target_rank_key", ""),
                legendary_quest_note=values.get("legendary_quest_note", ""),
            )
            return (
                rank_result.definition,
                f"Spent {rank_result.insight_cost} Insight to advance {rank_result.martial_art_name} to {rank_result.rank_name}.",
                redirect_anchor,
            )
        if action == "learn_generic_technique":
            redirect_anchor = "xianxia-cultivation-techniques"
            technique_result = learn_xianxia_generic_technique_definition(
                record.definition,
                campaign_slug=campaign_slug,
                systems_service=current_app.extensions["systems_service"],
                generic_technique_entry_key=values.get("generic_technique_entry_key", ""),
                notes=values.get("generic_technique_notes", ""),
            )
            return (
                technique_result.definition,
                f"Spent {technique_result.insight_cost} Insight to learn {technique_result.technique_name}.",
                redirect_anchor,
            )
        if action == "start_realm_ascension_review":
            redirect_anchor = "xianxia-cultivation-realm-ascension"
            realm_result = start_xianxia_realm_ascension_review_definition(
                record.definition,
                target_realm=values.get("target_realm", ""),
                gm_review_note=values.get("realm_ascension_gm_review_note", ""),
                seclusion_notes=values.get("realm_ascension_seclusion_notes", ""),
                hp_stance_trade_notes=values.get("realm_ascension_hp_stance_trade_notes", ""),
            )
            return (
                realm_result.definition,
                f"Started Realm ascension review from {realm_result.current_realm} to {realm_result.target_realm}.",
                redirect_anchor,
            )
        if action == "reset_realm_ascension_stats":
            redirect_anchor = "xianxia-cultivation-realm-ascension"
            reset_result = reset_xianxia_realm_ascension_stats_definition(
                record.definition,
                target_realm=values.get("target_realm", ""),
                notes=values.get("realm_ascension_reset_notes", ""),
            )
            return (
                reset_result.definition,
                f"Reset Attributes and Efforts for {reset_result.current_realm} to {reset_result.target_realm} Realm ascension.",
                redirect_anchor,
            )
        if action == "apply_immortal_realm_rebuild":
            redirect_anchor = "xianxia-cultivation-realm-ascension"
            rebuild_result = apply_xianxia_immortal_realm_rebuild_definition(
                record.definition,
                target_realm=values.get("target_realm", ""),
                attribute_scores={
                    key: values.get(f"realm_rebuild_attribute_{key}", "")
                    for key in XIANXIA_ATTRIBUTE_KEYS
                },
                effort_scores={
                    key: values.get(f"realm_rebuild_effort_{key}", "")
                    for key in XIANXIA_EFFORT_KEYS
                },
                hp_maximum_trade=values.get("realm_ascension_trade_hp", ""),
                stance_maximum_trade=values.get("realm_ascension_trade_stance", ""),
                notes=values.get("realm_ascension_rebuild_notes", ""),
            )
            return (
                rebuild_result.definition,
                f"Applied the Immortal rebuild budget for {rebuild_result.total_rebuild_points} points and {rebuild_result.actions_per_turn} actions.",
                redirect_anchor,
            )
        if action == "apply_divine_realm_rebuild":
            redirect_anchor = "xianxia-cultivation-realm-ascension"
            rebuild_result = apply_xianxia_divine_realm_rebuild_definition(
                record.definition,
                target_realm=values.get("target_realm", ""),
                attribute_scores={
                    key: values.get(f"realm_rebuild_attribute_{key}", "")
                    for key in XIANXIA_ATTRIBUTE_KEYS
                },
                effort_scores={
                    key: values.get(f"realm_rebuild_effort_{key}", "")
                    for key in XIANXIA_EFFORT_KEYS
                },
                hp_maximum_trade=values.get("realm_ascension_trade_hp", ""),
                stance_maximum_trade=values.get("realm_ascension_trade_stance", ""),
                notes=values.get("realm_ascension_rebuild_notes", ""),
            )
            return (
                rebuild_result.definition,
                f"Applied the Divine rebuild budget for {rebuild_result.total_rebuild_points} points and {rebuild_result.actions_per_turn} actions.",
                redirect_anchor,
            )
        if action == "confirm_realm_ascension":
            redirect_anchor = "xianxia-cultivation-realm-ascension"
            confirmation_result = confirm_xianxia_realm_ascension_definition(
                record.definition,
                target_realm=values.get("target_realm", ""),
                gm_confirmation_note=values.get("realm_ascension_gm_confirmation_note", ""),
            )
            return (
                confirmation_result.definition,
                f"Recorded GM confirmation for the {confirmation_result.target_realm} Realm ascension.",
                redirect_anchor,
            )
        raise ValueError("Unsupported cultivation action. Refresh the page and try again.")

    register_character_cultivation_api_routes(
        api,
        dependencies=CharacterCultivationApiDependencies(
            api_campaign_scope_access_required=api_campaign_scope_access_required,
            api_login_required=api_login_required,
            load_character_cultivation_target=load_character_cultivation_target,
            serialize_character_cultivation_response=serialize_character_cultivation_response,
            character_cultivation_is_supported=character_cultivation_is_supported,
            json_error=json_error,
            load_json_object=load_json_object,
            apply_xianxia_cultivation_action=apply_xianxia_cultivation_action,
            load_character_record=lambda campaign_slug, character_slug: load_character_record(
                campaign_slug, character_slug
            ),
            finalize_character_definition_for_write=lambda campaign_slug, definition: (
                finalize_character_definition_for_write(campaign_slug, definition)
            ),
            get_current_user=lambda: get_current_user(),
            build_managed_character_import_metadata=lambda *args, **kwargs: (
                build_managed_character_import_metadata(*args, **kwargs)
            ),
            merge_state_with_definition=lambda *args, **kwargs: merge_state_with_definition(
                *args, **kwargs
            ),
            character_publication_coordinator=app.extensions[
                "character_publication_coordinator"
            ],
        ),
    )

    def serialize_character_controls(campaign_slug: str, campaign, record: CharacterRecord) -> dict[str, Any] | None:
        character_slug = record.definition.character_slug
        if not supports_character_controls_routes(getattr(campaign, "system", "")):
            return None
        if not has_session_mode_access(campaign_slug, character_slug):
            return None

        store = get_auth_store()
        user = get_current_user()
        assignment = store.get_character_assignment(campaign_slug, character_slug)
        can_assign_owner = bool(user and user.is_admin)
        can_view_assignment_details = can_assign_owner or can_manage_campaign_content(campaign_slug)
        assigned_user = (
            store.get_user_by_id(assignment.user_id)
            if assignment is not None and can_view_assignment_details else None
        )

        player_choices = (
            build_active_player_choices(
                store,
                campaign_slug,
                current_user_id=assignment.user_id if assignment is not None else None,
                include_current=True,
            )
            if can_assign_owner
            else []
        )

        return {
            "available": True,
            "assignment": (
                {
                    "user_id": assignment.user_id,
                    "assignment_type": assignment.assignment_type,
                    "display_name": assigned_user.display_name if assigned_user is not None else "Unknown user",
                    "email": assigned_user.email if assigned_user is not None else None,
                    "admin_href": (
                        url_for("admin_user_detail", user_id=assigned_user.id)
                        if can_assign_owner and assigned_user is not None
                        else None
                    ),
                }
                if assignment is not None and can_view_assignment_details
                else None
            ),
            "can_assign_owner": can_assign_owner,
            "can_delete_character": (
                not character_mechanics_paused(campaign.system)
                and can_manage_campaign_content(campaign_slug)
            ),
            "current_user_is_owner": bool(user and assignment and assignment.user_id == user.id),
            "player_choices": player_choices,
            "links": {
                "flask_controls_url": url_for(
                    "character_read_view",
                    campaign_slug=campaign_slug,
                    character_slug=character_slug,
                    page="controls",
                ),
                **(
                    {"roster_url": flask_campaign_href(campaign_slug, "characters")}
                    if can_access_campaign_scope(campaign_slug, "characters") else {}
                ),
            },
        }

    def serialize_character_summary(campaign, record: CharacterRecord) -> dict[str, Any]:
        from .committed_publication import active

        context: dict[str, Any] = {}
        if active() and is_dnd_5e_system(record.definition.system):
            page_context = getattr(g, "character_roster_page_context", None)
            if page_context is None or page_context[0] != campaign.slug:
                page_context = (
                    campaign.slug,
                    list_visible_character_page_records(campaign.slug, campaign),
                )
                g.character_roster_page_context = page_context
            context = {
                "campaign": campaign,
                "systems_service": current_app.extensions["systems_service"],
                "campaign_page_records": page_context[1],
                "use_source_phases": request.method in {"GET", "HEAD"},
            }
        presented = present_character_roster(
            [record], **context,
        )[0]
        return {
            **presented,
            "system": record.definition.system,
            "href": flask_campaign_href(campaign.slug, f"characters/{record.definition.character_slug}"),
            "flask_href": url_for(
                "character_read_view",
                campaign_slug=campaign.slug,
                character_slug=record.definition.character_slug,
            ),
            "portrait": build_character_portrait_payload(campaign, record),
            "revision": record.state_record.revision,
        }

    def build_character_item_catalog(campaign_slug: str) -> dict[str, object]:
        from .committed_publication import active

        page_store = get_campaign_page_store()
        if active():
            visible_records = list_visible_character_page_records_for_store(
                page_store, campaign_slug, None, include_body=True,
                excluded_sections={"Sessions"},
            )

            class _VisiblePageStore:
                def list_page_records(self, requested_campaign_slug, *, include_body=False):
                    del include_body
                    return visible_records if requested_campaign_slug == campaign_slug else []

            page_store = _VisiblePageStore()
        return build_shared_character_item_catalog(
            current_app.extensions["systems_service"],
            page_store,
            campaign_slug,
        )

    def build_projected_item_use_actions(campaign_slug: str, record: CharacterRecord) -> list[dict[str, Any]]:
        campaign = get_repository().get_campaign(campaign_slug)
        if campaign is None:
            abort(404)
        projection = build_character_mechanics_projection(
            campaign=campaign,
            definition=record.definition,
            state=record.state_record.state,
            state_revision=record.state_record.revision,
            systems_service=current_app.extensions["systems_service"],
            campaign_page_records=list_visible_character_page_records(campaign_slug, campaign),
        )
        return [
            dict(action or {})
            for action in list(projection.get("item_use_actions") or [])
            if isinstance(action, dict)
        ]

    def resolve_projected_item_use_action(
        campaign_slug: str,
        record: CharacterRecord,
        action_id: str,
    ) -> dict[str, Any]:
        action = find_item_use_action(build_projected_item_use_actions(campaign_slug, record), action_id)
        if action is None:
            raise ValueError("Choose a modeled item action for this character.")
        return action

    def list_visible_character_page_records(campaign_slug: str, campaign) -> list[object]:
        return list_character_source_page_records(
            get_campaign_page_store(), campaign_slug, campaign,
            visible_page_reader=list_visible_character_page_records_for_store,
        )

    def build_artificer_infusions_state_payload(
        record: CharacterRecord,
        *,
        inventory_lookup: dict[str, dict[str, Any]],
        support_lookup: dict[str, dict[str, Any]],
        recipe_view: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        artificer_level = artificer_level_from_definition(record.definition)
        known_capacity = artificer_infusion_known_capacity(artificer_level)
        active_capacity = artificer_infusion_active_capacity(artificer_level)
        known_infusions = known_artificer_infusions(record.definition)
        from .character_infusion_recipes import typed_mode
        typed = typed_mode(record.definition)
        if typed:
            recipe_view = recipe_view or {}
            known_infusions = list(recipe_view.get("known", [])) if recipe_view.get("available") else []
            artificer_level = recipe_view.get("class_level")
            known_capacity = recipe_view.get("known_capacity")
            active_capacity = recipe_view.get("active_capacity")
        known_by_key = {str(entry.get("infusion_key") or "").strip(): dict(entry) for entry in known_infusions}
        has_feature = has_artificer_infusion_feature(record.definition)
        active_rows: list[dict[str, Any]] = []
        active_target_by_key: dict[str, str] = {}

        for item_ref, inventory_item in inventory_lookup.items():
            for active_infusion in item_active_infusions(inventory_item):
                infusion_key = str(active_infusion.get("infusion_key") or "").strip()
                if not infusion_key:
                    continue
                known_entry = dict(known_by_key.get(infusion_key) or {})
                name = str(active_infusion.get("name") or known_entry.get("name") or "Infusion").strip()
                active_target_by_key[infusion_key] = item_ref
                active_rows.append(
                    {
                        "infusion_key": infusion_key,
                        "name": name,
                        "target_item_ref": item_ref,
                        "target_item_name": str(inventory_item.get("name") or item_ref).strip(),
                        "supported_effect": infusion_key == ENHANCED_DEFENSE_INFUSION_KEY,
                        "automation_status": (
                            "automated" if infusion_key == ENHANCED_DEFENSE_INFUSION_KEY else "note_only"
                        ),
                        "effect_summary": (
                            "Adds +1 Armor Class while the infused armor or shield is equipped."
                            if infusion_key == ENHANCED_DEFENSE_INFUSION_KEY
                            else "Active note only; this infusion does not have automated effects yet."
                        ),
                    }
                )

        known_payloads: list[dict[str, Any]] = []
        for known_entry in known_infusions:
            infusion_key = str(known_entry.get("infusion_key") or "").strip()
            if not infusion_key:
                continue
            target_options = [
                {
                    "value": item_ref,
                    "label": str(inventory_item.get("name") or item_ref).strip(),
                }
                for item_ref, inventory_item in inventory_lookup.items()
                if _artificer_infusion_target_eligible(
                    infusion_key,
                    support_lookup.get(item_ref, {}),
                )
            ]
            known_payloads.append(
                {
                    **known_entry,
                    "supported_effect": infusion_key == ENHANCED_DEFENSE_INFUSION_KEY,
                    "automation_status": (
                        "automated" if infusion_key == ENHANCED_DEFENSE_INFUSION_KEY else "note_only"
                    ),
                    "effect_summary": (
                        "Known recipe only; active assignments require separate supported reconciliation." if typed else
                        "Adds +1 Armor Class to the targeted armor or shield while equipped."
                        if infusion_key == ENHANCED_DEFENSE_INFUSION_KEY
                        else "Can be tracked as active; no automated effect is applied yet."
                    ),
                    "selected_target_item_ref": active_target_by_key.get(infusion_key, ""),
                    "target_options": [] if typed else target_options,
                }
            )

        return {
            "available": False if typed else bool((known_payloads or has_feature) and active_capacity),
            "knowledge_status": ("verified" if recipe_view.get("available") else "unavailable") if typed else "legacy_observation",
            "assignment_status": "historical_observations" if typed else "legacy_tracking",
            "artificer_level": artificer_level,
            "known_capacity": known_capacity,
            "known_count": len(known_payloads),
            "active_capacity": active_capacity,
            "active_count": len(active_rows),
            "known": known_payloads,
            "active": active_rows,
        }

    def _artificer_infusion_target_eligible(
        infusion_key: str,
        support: dict[str, Any],
    ) -> bool:
        if bool(dict(support or {}).get("is_magic_item")):
            return False
        if str(infusion_key or "").strip() == ENHANCED_DEFENSE_INFUSION_KEY:
            return bool(dict(support or {}).get("is_armor"))
        return True

    def build_character_equipment_state_payload(
        campaign_slug: str,
        record: CharacterRecord,
        *,
        campaign=None,
        campaign_page_records: list[object] | None = None,
        presented_armor_state: dict[str, Any] | None = None,
        presented_recipe_view: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        resolved_campaign = campaign or get_repository().get_campaign(campaign_slug)
        resolved_campaign_page_records = (
            campaign_page_records
            if campaign_page_records is not None
            else list_visible_character_page_records(campaign_slug, resolved_campaign)
            if resolved_campaign is not None
            else []
        )
        systems_service = current_app.extensions["systems_service"]
        item_catalog = build_character_item_catalog(campaign_slug)
        definition_item_lookup, support_lookup = build_record_equipment_support_lookup(
            record,
            item_catalog=item_catalog,
            systems_service=systems_service,
            campaign_page_records=resolved_campaign_page_records,
        )
        equipment_items: list[dict[str, Any]] = []
        state = dict(record.state_record.state or {})
        from .character_equipment_activation import effective_inventory_rows
        inventory_lookup = {
            build_character_inventory_item_ref(item): dict(item)
            for item in effective_inventory_rows(record.definition, state)
            if build_character_inventory_item_ref(item)
        }
        for item_ref, inventory_item in inventory_lookup.items():
            definition_item = dict(definition_item_lookup.get(item_ref) or {})
            support = dict(support_lookup.get(item_ref) or {})
            if not bool(support.get("supports_equipped_state")):
                continue
            support_item = {
                **definition_item,
                **inventory_item,
            }
            requires_attunement = bool(support.get("requires_attunement"))
            supports_weapon_wield_mode = bool(support.get("supports_weapon_wield_mode"))
            resolved_weapon_wield_mode = resolve_weapon_wield_mode(
                support_item,
                item_catalog=item_catalog,
                support=support,
            )
            is_equipped = (
                bool(resolved_weapon_wield_mode)
                if supports_weapon_wield_mode
                else bool(inventory_item.get("is_equipped", False))
            )
            equipped_label = (
                weapon_wield_mode_label(resolved_weapon_wield_mode)
                if supports_weapon_wield_mode and is_equipped
                else "Equipped"
                if is_equipped
                else "Not equipped"
            )
            href = build_character_entry_href(
                campaign_slug,
                systems_ref=definition_item.get("systems_ref"),
                page_ref=definition_item.get("page_ref"),
            )
            description_html = (
                resolve_item_description_html(
                    resolved_campaign,
                    definition_item,
                    systems_service=systems_service,
                    campaign_page_records=resolved_campaign_page_records,
                )
                if resolved_campaign is not None and href
                else ""
            )
            equipment_items.append(
                {
                    "id": item_ref,
                    "name": str(inventory_item.get("name") or definition_item.get("name") or "Item").strip(),
                    "quantity": int(inventory_item["quantity"] if "quantity" in inventory_item else definition_item.get("default_quantity") or 0),
                    "weight": str(inventory_item.get("weight") or definition_item.get("weight") or "").strip(),
                    "notes": str(inventory_item.get("notes") or definition_item.get("notes") or "").strip(),
                    "tags": [
                        str(tag).strip()
                        for tag in list(inventory_item.get("tags") or definition_item.get("tags") or [])
                        if str(tag).strip()
                    ],
                    "href": href,
                    "description_html": description_html,
                    "is_equipped": is_equipped,
                    "equipped_label": equipped_label,
                    "is_attuned": bool(inventory_item.get("is_attuned", False)) if requires_attunement else False,
                    "requires_attunement": requires_attunement,
                    "supports_attunement": requires_attunement,
                    "supports_weapon_wield_mode": supports_weapon_wield_mode,
                    "weapon_wield_mode": resolved_weapon_wield_mode,
                    "weapon_wield_options": [
                        {
                            "value": value,
                            "label": weapon_wield_mode_label(value),
                        }
                        for value in list(support.get("weapon_wield_modes") or [])
                        if weapon_wield_mode_label(value)
                    ],
                    "attunement_hint": "Requires attunement" if requires_attunement else "",
                    "source_label": (
                        f"Systems item ({dict(definition_item.get('systems_ref') or {}).get('source_id') or 'Unknown source'})"
                        if dict(definition_item.get("systems_ref") or {})
                        else "Campaign item"
                        if str(definition_item.get("page_ref") or "").strip()
                        else "Custom item"
                        if str(definition_item.get("source_kind") or "").strip() == "manual_edit"
                        else "Sheet item"
                    ),
                }
            )

        max_attuned_items = int((state.get("attunement") or {}).get("max_attuned_items") or 3)
        attuned_count = sum(1 for item in equipment_items if bool(item.get("is_attuned")))
        equipped_count = sum(1 for item in equipment_items if bool(item.get("is_equipped")))
        if presented_armor_state is not None:
            # Full serialization already projected this exact record below.
            arcane_armor_state = dict(presented_armor_state)
        else:
            armor_projection = build_character_mechanics_projection(
                campaign=resolved_campaign, definition=record.definition, state=state,
                state_revision=record.state_record.revision, systems_service=systems_service,
                campaign_page_records=resolved_campaign_page_records,
                components=frozenset({"arcane_armor", "divine_avatar", "equipment", "inventory"}),
                catalog_components=frozenset(),
                derivation_components=frozenset({"item_ability_minimums"}),
            ) if resolved_campaign is not None else {}
            arcane_armor_state = dict(armor_projection.get("arcane_armor_state") or {})
            presented_recipe_view = dict(armor_projection.get("artificer_recipe_view") or {})
        artificer_infusions_state = build_artificer_infusions_state_payload(
            record,
            inventory_lookup=inventory_lookup,
            support_lookup=support_lookup,
            recipe_view=presented_recipe_view,
        )
        return {
            "rows": equipment_items,
            "attuned_count": attuned_count,
            "equipped_count": equipped_count,
            "max_attuned_items": max_attuned_items,
            "equipment_item_refs": [
                str(item.get("id") or "").strip()
                for item in equipment_items
                if str(item.get("id") or "").strip()
            ],
            "attunable_item_refs": [
                str(item.get("id") or "").strip()
                for item in equipment_items
                if bool(item.get("requires_attunement")) and str(item.get("id") or "").strip()
            ],
            "at_attunement_limit": attuned_count >= max_attuned_items if max_attuned_items > 0 else True,
            "over_attunement_limit": attuned_count > max_attuned_items,
            "arcane_armor_state": arcane_armor_state,
            "artificer_infusions_state": artificer_infusions_state,
        }

    def serialize_character_record(campaign_slug: str, record: CharacterRecord) -> dict[str, Any]:
        from .character_equipment_activation import update_safe_definition
        from .character_request_context import selected_character_read_context
        from .committed_publication import character_api_campaign_request

        selected_read = request.endpoint == "api.character_detail" and character_api_campaign_request(campaign_slug)
        campaign = (get_character_api_campaign(campaign_slug) if selected_read
                    else get_repository().get_campaign(campaign_slug))
        can_view_manager_metadata = can_manage_campaign_content(campaign_slug)
        definition_payload = record.definition.to_dict()
        if not can_view_manager_metadata:
            definition_payload.pop("source", None)
            spellcasting_payload = definition_payload.get("spellcasting")
            if isinstance(spellcasting_payload, dict):
                spellcasting_payload = dict(spellcasting_payload)
                spellcasting_payload.pop("manual_authorizations", None)
                definition_payload["spellcasting"] = spellcasting_payload
        campaign_page_records = []
        presented_character = {}
        if campaign is not None:
            systems_service = current_app.extensions["systems_service"]
            page_store = get_campaign_page_store() if selected_read else None
            with selected_character_read_context(
                record, campaign=campaign, systems_service=systems_service, page_store=page_store,
                enabled=(selected_read and is_dnd_5e_system(campaign.system)
                         and is_dnd_5e_system(record.definition.system)),
                can_open=lambda: (
                    ordinary_character_detail_formatter()
                    and _function_recipe_matches(_VERSIONED_CHARACTER_PRESENTER, present_versioned_character_detail)
                    and native_character_page_source_reader(
                        page_store, source_reader=list_character_source_page_records,
                        visible_reader=list_visible_character_page_records_for_store,
                    )
                ),
                retry_on_basis_change=True,
            ) as (read_systems, read_pages):
                campaign_page_records = (
                    list_visible_character_page_records(campaign_slug, campaign) if read_pages is page_store
                    else list_character_source_page_records(
                        read_pages, campaign_slug, campaign,
                        visible_page_reader=list_visible_character_page_records_for_store,
                    )
                )
                presented_character = present_versioned_character_detail(
                    campaign, record, systems_service=read_systems,
                    campaign_page_records=campaign_page_records,
                )
        equipment_state = build_character_equipment_state_payload(
            campaign_slug,
            record,
            campaign=campaign,
            campaign_page_records=campaign_page_records,
            presented_armor_state=dict(presented_character.get("arcane_armor_state") or {}),
            presented_recipe_view=dict(presented_character.get("artificer_recipe_view") or {}),
        )
        return {
            "definition": definition_payload,
            "definition_label": "historical_raw",
            "update_safe_definition": update_safe_definition(definition_payload),
            "effective_equipment_activation": [
                {"id": row.get("id"), "is_equipped": bool(row.get("is_equipped")),
                 "is_attuned": bool(row.get("is_attuned")),
                 "weapon_wield_mode": str(row.get("weapon_wield_mode") or "")}
                for row in list(equipment_state.get("rows") or [])
            ],
            "import_metadata": (
                record.import_metadata.to_dict() if can_view_manager_metadata else None
            ),
            "state_record": {
                key: value for key, value in serialize_character_state(record.state_record).items()
                if key != "updated_by_user_id" or can_view_manager_metadata
            },
            "equipment_state": equipment_state,
            "arcane_armor_state": equipment_state.get("arcane_armor_state"),
            "presented_spellcasting": dict(presented_character.get("spellcasting") or {}),
            "presented_inventory": list(presented_character.get("inventory") or []),
            "presented_item_use_actions": list(presented_character.get("item_use_actions") or []),
            "projection_warnings": list(presented_character.get("projection_warnings") or []),
            "presented_xianxia": dict(presented_character.get("xianxia_read") or {}),
            "overview_stats": [dict(stat) for stat in list(presented_character.get("overview_stats") or []) if isinstance(stat, dict)],
            "overview_stat_rows": [
                [dict(stat) for stat in list(row) if isinstance(stat, dict)]
                for row in list(presented_character.get("overview_stat_rows") or [])
                if isinstance(row, list)
            ],
            "player_notes_markdown": str(presented_character.get("player_notes_markdown") or ""),
            "player_notes_html": str(presented_character.get("player_notes_html") or ""),
            "reference_sections": [
                dict(section) for section in list(presented_character.get("reference_sections") or []) if isinstance(section, dict)
            ],
            "physical_description_markdown": str(presented_character.get("physical_description_markdown") or ""),
            "physical_description_html": str(presented_character.get("physical_description_html") or ""),
            "personal_background_markdown": str(presented_character.get("personal_background_markdown") or ""),
            "personal_background_html": str(presented_character.get("personal_background_html") or ""),
            "abilities": [dict(ability) for ability in list(presented_character.get("abilities") or []) if isinstance(ability, dict)],
            "skills": [dict(skill) for skill in list(presented_character.get("skills") or []) if isinstance(skill, dict)],
            "proficiency_groups": [
                dict(group) for group in list(presented_character.get("proficiency_groups") or []) if isinstance(group, dict)
            ],
            "portrait": build_character_portrait_payload(campaign, record) if campaign is not None else None,
            "controls": serialize_character_controls(campaign_slug, campaign, record) if campaign is not None else None,
            "permissions": {
                "can_edit_session": (
                    not character_mechanics_paused(record.definition.system)
                    and has_session_mode_access(campaign_slug, record.definition.character_slug)
                ),
                "can_manage_session": can_manage_campaign_session(campaign_slug),
                "can_use_controls": (
                    campaign is not None
                    and supports_character_controls_routes(getattr(campaign, "system", ""))
                    and has_session_mode_access(campaign_slug, record.definition.character_slug)
                ),
                "can_record_xianxia_dao_immolating_use": (
                    not character_mechanics_paused(record.definition.system)
                    and can_manage_campaign_session(campaign_slug)
                ),
            },
        }

    def serialize_character_file_record(record) -> dict[str, Any]:
        from .character_equipment_activation import (
            analyze_activation, suppress_unresolved_linked_sources, update_safe_definition,
        )

        exact_state = current_app.extensions["character_state_store"].get_exact_state(
            record.definition.campaign_slug, record.definition.character_slug
        )
        state = exact_state.state if exact_state is not None else {}
        activation = analyze_activation(record.definition, state)
        campaign = get_repository().get_campaign(record.definition.campaign_slug)
        campaign_page_records = (
            list_visible_character_page_records(record.definition.campaign_slug, campaign)
            if campaign is not None else []
        )
        from .committed_publication import active
        source_authority_identity = ""
        if active() and campaign is not None and is_dnd_5e_system(record.definition.system):
            from contextlib import nullcontext
            from .campaign_rules_settings import catalog_ready
            from .character_mechanics_projection import ordinary_qualified_prefix
            from .committed_publication import reconstruction_source_snapshot
            from .db import SourceReadConnectionFatal, get_db
            from .systems_access import _uses_native_index_providers
            from .systems_service import ordinary_reconstruction_systems_service

            systems_service = current_app.extensions["systems_service"]
            connection = get_db()
            try:
                share_source_reads = False
                if (request.endpoint == "api.content_character_detail" and request.method in {"GET", "HEAD"}
                        and connection.in_transaction
                        and build_character_mechanics_projection is _NATIVE_CHARACTER_FILE_PROJECTION
                        and build_character_mechanics_projection.__code__ is _NATIVE_CHARACTER_FILE_PROJECTION_CODE
                        and ordinary_qualified_prefix()
                        and _uses_native_index_providers(systems_service)
                        and ordinary_reconstruction_systems_service(systems_service)):
                    try:
                        share_source_reads = catalog_ready(
                            connection, systems_service.get_campaign_library_slug(campaign.slug), campaign.system,
                        )
                    except SourceReadConnectionFatal:
                        raise
                    except (RuntimeError, TypeError, ValueError):
                        # Only the ordinary projection supplies repair diagnostics.
                        pass
                with reconstruction_source_snapshot(campaign.slug) if share_source_reads else nullcontext():
                    projection = build_character_mechanics_projection(
                        campaign=campaign, definition=record.definition,
                        state=state,
                        state_revision=exact_state.revision if exact_state is not None else None,
                        systems_service=systems_service,
                        campaign_page_records=campaign_page_records,
                    )
                source_authority_identity = str(projection.get("source_authority_identity") or "")
                source_warnings = list(projection.get("projection_warnings") or [])
            except SourceReadConnectionFatal:
                raise
            except (RuntimeError, TypeError, ValueError):
                source_warnings = [{
                    "code": "source_authority_unavailable",
                    "message": "Current Character source authority is unavailable; manager repair is required.",
                }]
        else:
            _, source_warnings = suppress_unresolved_linked_sources(
                record.definition, record.definition.campaign_slug,
                current_app.extensions["systems_service"],
                campaign_page_records,
            )
        return {
            "character_slug": record.character_slug,
            "updated_at": record.updated_at,
            "definition": record.definition.to_dict(),
            "definition_label": "historical_raw",
            "definition_basis": "committed_generation" if active() else "mirror_file",
            "source_authority_identity": source_authority_identity,
            "update_safe_definition": update_safe_definition(record.definition),
            "state_revision": exact_state.revision if exact_state is not None else None,
            "effective_equipment_activation": [
                {"id": row["id"], "is_equipped": bool(row["state"].get("is_equipped")),
                 "is_attuned": bool(row["state"].get("is_attuned")),
                 "weapon_wield_mode": str(row["state"].get("weapon_wield_mode") or "")}
                for row in activation["rows"] if row["source"] == "sqlite" and row["status"] == "exact"
            ],
            "activation_warnings": activation["warnings"],
            "source_warnings": source_warnings,
            "import_metadata": record.import_metadata.to_dict(),
            "state_created": record.state_created,
        }

    def serialize_character_file_summary(record) -> dict[str, Any]:
        return {
            "character_slug": record.character_slug,
            "updated_at": record.updated_at,
            "name": record.definition.name,
            "status": record.definition.status,
            "import_status": record.import_metadata.import_status,
        }

    def get_character_repository():
        return current_app.extensions["character_repository"]

    def get_character_state_service():
        return current_app.extensions["character_state_service"]

    def load_character_record(campaign_slug: str, character_slug: str) -> CharacterRecord:
        record = get_character_repository().get_visible_character(campaign_slug, character_slug)
        if record is None:
            abort(404)
        return record

    def serialize_updated_character(campaign_slug: str, character_slug: str):
        updated_record = get_character_repository().get_visible_character(campaign_slug, character_slug)
        if updated_record is None:
            abort(404)
        return jsonify(
            {
                "ok": True,
                "character": serialize_character_record(campaign_slug, updated_record),
            }
        )

    def serialize_theme_preset(preset) -> dict[str, Any]:
        return {
            "key": preset.key,
            "label": preset.label,
            "description": preset.description,
            "preview_colors": list(preset.preview_colors),
        }

    register_auth_me_api_route(
        api,
        dependencies=AuthMeApiDependencies(
            api_login_required=api_login_required,
            get_authenticated_user=lambda: get_authenticated_user(),
            json_error=json_error,
            serialize_app_state=serialize_app_state,
            get_current_auth_source=lambda: get_current_auth_source(),
            serialize_user=serialize_user,
            get_current_memberships=lambda: get_current_memberships(),
            serialize_membership=serialize_membership,
            get_current_user_preferences=lambda: get_current_user_preferences(),
            serialize_view_as_state=serialize_view_as_state,
        ),
    )

    register_auth_me_view_as_update_api_route(
        api,
        dependencies=AuthMeViewAsUpdateApiDependencies(
            api_login_required=api_login_required,
            get_authenticated_user=lambda: get_authenticated_user(),
            json_error=json_error,
            load_json_object=load_json_object,
            clear_requested_view_as_user_id=lambda: clear_requested_view_as_user_id(),
            serialize_view_as_state=serialize_view_as_state,
            get_auth_store=lambda: get_auth_store(),
            set_requested_view_as_user_id=lambda user_id: set_requested_view_as_user_id(
                user_id
            ),
        ),
    )

    register_auth_me_view_as_clear_api_route(
        api,
        dependencies=AuthMeViewAsClearApiDependencies(
            api_login_required=api_login_required,
            get_authenticated_user=lambda: get_authenticated_user(),
            json_error=json_error,
            clear_requested_view_as_user_id=lambda: clear_requested_view_as_user_id(),
            serialize_view_as_state=serialize_view_as_state,
        ),
    )

    register_auth_me_settings_view_api_route(
        api,
        dependencies=AuthMeSettingsViewApiDependencies(
            api_login_required=api_login_required,
            get_current_user=lambda: get_current_user(),
            json_error=json_error,
            get_current_user_preferences=lambda: get_current_user_preferences(),
            serialize_theme_preset=serialize_theme_preset,
            list_theme_presets=lambda: list_theme_presets(),
            session_chat_order_choices=SESSION_CHAT_ORDER_CHOICES,
            serialize_user=serialize_user,
        ),
    )

    register_auth_me_settings_update_api_route(
        api,
        dependencies=AuthMeSettingsUpdateApiDependencies(
            api_login_required=api_login_required,
            get_current_user=lambda: get_current_user(),
            json_error=json_error,
            load_json_object=load_json_object,
            is_valid_theme_key=lambda value: is_valid_theme_key(value),
            is_valid_session_chat_order=lambda value: is_valid_session_chat_order(
                value
            ),
            get_auth_store=lambda: get_auth_store(),
            get_theme_preset=lambda value: get_theme_preset(value),
            normalize_session_chat_order=lambda value: normalize_session_chat_order(
                value
            ),
            serialize_user=serialize_user,
        ),
    )

    register_admin_api_routes(
        api,
        dependencies=AdminApiDependencies(
            api_login_required=api_login_required,
            api_admin_required=api_admin_required,
            jsonify=lambda *args, **kwargs: jsonify(*args, **kwargs),
            abort=lambda *args, **kwargs: abort(*args, **kwargs),
            build_admin_dashboard_context=lambda: build_admin_dashboard_context(),
            require_admin_target_user=lambda user_id: require_admin_target_user(user_id),
            build_admin_user_detail_context=lambda user: build_admin_user_detail_context(
                user
            ),
            get_auth_store=lambda: get_auth_store(),
            load_json_object=load_json_object,
            json_error=json_error,
            get_repository=lambda: get_repository(),
            get_current_user=lambda: get_current_user(),
            build_admin_local_url=build_admin_local_url,
            build_campaign_lookup=build_campaign_lookup,
            get_character_repository=lambda: get_character_repository(),
            serialize_user=serialize_user,
        ),
    )

    @api.get("/app")
    def app_state():
        return jsonify({"ok": True, "app": build_public_app_metadata(current_app.config)})

    @api.get("/campaigns")
    def campaigns():
        catalog = get_campaign_catalog()
        entries = (
            get_accessible_campaign_entries(catalog)
            if get_current_user() is not None
            else get_public_campaign_entries(catalog)
        )
        return jsonify(
            {
                "ok": True,
                "campaigns": [serialize_campaign_entry(entry) for entry in entries],
            }
        )

    @api.get("/campaigns/<campaign_slug>")
    @api_campaign_scope_access_required("campaign", pass_campaign=True)
    def campaign_detail(campaign_slug: str, *, campaign):
        return jsonify(
            {
                "ok": True,
                "campaign": serialize_campaign(campaign),
                "role": get_campaign_role(campaign_slug),
                "auth_source": get_current_auth_source(),
                "visibility": serialize_visibility_map(campaign_slug),
                "permissions": {
                    "can_manage_content": can_manage_campaign_content(campaign_slug),
                    "can_manage_systems": can_manage_campaign_systems(campaign_slug),
                    "can_manage_combat": can_manage_campaign_combat(campaign_slug),
                    "can_manage_session": can_manage_campaign_session(campaign_slug),
                    "can_manage_dm_content": can_manage_campaign_dm_content(campaign_slug),
                    "can_manage_visibility": can_manage_campaign_visibility(campaign_slug),
                    "can_post_session_messages": can_post_campaign_session_messages(campaign_slug),
                },
            }
        )

    register_campaign_visibility_api_routes(
        api,
        dependencies=CampaignVisibilityApiDependencies(
            api_campaign_visibility_management_required=api_campaign_visibility_management_required,
            get_repository=get_repository,
            get_current_user=get_current_user,
            serialize_campaign=serialize_campaign,
            read_campaign_receipt=read_campaign_visibility_receipt,
            serialize_campaign_control_visibility_row=serialize_campaign_control_visibility_row,
            flask_campaign_href=flask_campaign_href,
            load_json_object=load_json_object,
            json_error=json_error,
            campaign_visibility_scopes=CAMPAIGN_VISIBILITY_SCOPES,
        ),
    )

    @api.get("/campaigns/<campaign_slug>/help")
    @api_campaign_scope_access_required("campaign")
    def campaign_help(campaign_slug: str):
        builder = current_app.extensions.get("campaign_help_context_builder")
        if not callable(builder):
            return json_error("Campaign Help is not available.", 500, code="server_error")

        context = builder(campaign_slug)
        campaign = context.get("campaign")
        if campaign is None:
            abort(404)
        available_labels = context.get("help_available_surface_labels")
        cross_cutting_limits = context.get("help_cross_cutting_limits")
        visibility_rows = context.get("help_visibility_rows")
        help_surfaces = context.get("help_surfaces")
        return jsonify(
            {
                "ok": True,
                "campaign": serialize_campaign(campaign),
                "viewer_role_label": str(context.get("help_viewer_role_label") or ""),
                "viewer_role_summary": str(context.get("help_viewer_role_summary") or ""),
                "campaign_system_label": str(context.get("help_campaign_system_label") or ""),
                "is_authenticated": get_current_user() is not None,
                "available_surface_labels": [
                    str(label).strip()
                    for label in available_labels
                    if str(label).strip()
                ]
                if isinstance(available_labels, list)
                else [],
                "cross_cutting_limits": [
                    str(item).strip()
                    for item in cross_cutting_limits
                    if str(item).strip()
                ]
                if isinstance(cross_cutting_limits, list)
                else [],
                "visibility_rows": [
                    serialize_campaign_help_visibility_row(row)
                    for row in visibility_rows
                ]
                if isinstance(visibility_rows, list)
                else [],
                "surfaces": [
                    serialize_campaign_help_surface(surface)
                    for surface in help_surfaces
                ]
                if isinstance(help_surfaces, list)
                else [],
                "account_note": str(context.get("help_account_note") or ""),
                "links": {
                    "flask_help_url": url_for("campaign_help_view", campaign_slug=campaign_slug),
                    "help_url": flask_campaign_href(campaign_slug, "help"),
                    "account_url": url_for("account_settings_view"),
                    "flask_account_url": url_for("account_settings_view"),
                    "sign_in_url": url_for("sign_in", next=url_for("campaign_help_view", campaign_slug=campaign_slug)),
                },
            }
        )

    @api.get("/campaigns/<campaign_slug>/wiki")
    @public_wiki_read(lambda: get_repository is _WIKI_API_REPOSITORY)
    @api_campaign_scope_access_required("campaign")
    def campaign_wiki_home(campaign_slug: str):
        repository = get_repository()
        campaign = repository.get_campaign(campaign_slug)
        if campaign is None:
            abort(404)

        wiki_visibility = get_effective_campaign_visibility(campaign_slug, "wiki")
        wiki_visibility_label = VISIBILITY_LABELS.get(wiki_visibility, wiki_visibility)
        can_view_wiki = can_access_campaign_scope(campaign_slug, "wiki")
        frontend_mode = get_current_user_preferences().frontend_mode
        query = request.args.get("q", "").strip() if can_view_wiki else ""
        grouped_sections: list[dict[str, Any]] = []
        navigation_pages: list[Any] = []
        latest_session_summary = None
        result_count = 0

        if can_view_wiki:
            navigation_pages = public_wiki_pages(repository, campaign_slug, "")
            pages = navigation_pages if not query else public_wiki_pages(repository, campaign_slug, query)
            grouped_pages_map: dict[str, list[Any]] = defaultdict(list)
            for page in pages:
                grouped_pages_map[page.section].append(page)
            grouped_sections = [
                serialize_public_wiki_section_group(
                    campaign,
                    section_name,
                    grouped_pages_map[section_name],
                )
                for section_name in sorted(grouped_pages_map, key=section_sort_key)
            ]
            result_count = len(pages)
            if not query:
                latest_session_summary_page = repository.get_latest_session_summary_page(campaign_slug)
                latest_session_summary = (
                    serialize_public_wiki_page(
                        campaign,
                        latest_session_summary_page,
                    )
                    if latest_session_summary_page is not None
                    else None
                )

        return jsonify(
            {
                "ok": True,
                "campaign": serialize_campaign(campaign),
                "frontend_mode": frontend_mode,
                "can_view_wiki": can_view_wiki,
                "wiki_visibility_label": wiki_visibility_label,
                "query": query,
                "result_count": result_count,
                "grouped_sections": grouped_sections,
                "overview_page": None,
                "latest_session_summary": latest_session_summary,
                "message": (
                    f"The player wiki for this campaign currently requires {wiki_visibility_label} access."
                    if not can_view_wiki
                    else ""
                ),
                "section_navigation": (
                    serialize_public_wiki_section_navigation(
                        campaign,
                        navigation_pages,
                    )
                    if can_view_wiki
                    else []
                ),
                "links": {
                    "flask_campaign_url": url_for("campaign_view", campaign_slug=campaign.slug),
                    "campaign_url": flask_campaign_href(campaign.slug),
                },
            }
        )

    @api.get("/campaigns/<campaign_slug>/wiki/sections/<section_slug>")
    @public_wiki_read(lambda: get_repository is _WIKI_API_REPOSITORY)
    @api_campaign_scope_access_required("wiki")
    def campaign_wiki_section(campaign_slug: str, section_slug: str):
        repository = get_repository()
        campaign = repository.get_campaign(campaign_slug)
        if campaign is None:
            abort(404)

        pages = repository.get_section_pages(campaign_slug, section_slug)
        if not pages:
            abort(404)

        frontend_mode = get_current_user_preferences().frontend_mode
        section_name = pages[0].section
        navigation_pages = public_wiki_pages(repository, campaign_slug, "")
        split_pages = split_public_wiki_pages_by_subsection(
            campaign,
            section_name,
            pages,
        )
        return jsonify(
            {
                "ok": True,
                "campaign": serialize_campaign(campaign),
                "frontend_mode": frontend_mode,
                "section_name": section_name,
                "section_slug": section_slug,
                "page_count": len(pages),
                "pages": [
                    serialize_public_wiki_page(campaign, page)
                    for page in pages
                ],
                **split_pages,
                "section_navigation": serialize_public_wiki_section_navigation(
                    campaign,
                    navigation_pages,
                ),
                "links": {
                    "flask_section_url": url_for(
                        "section_view",
                        campaign_slug=campaign.slug,
                        section_slug=section_slug,
                    ),
                    "campaign_url": flask_campaign_href(campaign.slug),
                },
            }
        )

    @api.get("/campaigns/<campaign_slug>/wiki/pages/<path:page_slug>")
    @public_wiki_read(lambda: get_repository is _WIKI_API_REPOSITORY)
    @api_campaign_scope_access_required("wiki")
    def campaign_wiki_page(campaign_slug: str, page_slug: str):
        repository = get_repository()
        campaign = repository.get_campaign(campaign_slug)
        if campaign is None:
            abort(404)

        redirect_slug = repository.get_page_redirect(campaign_slug, page_slug)
        if redirect_slug is not None:
            return redirect(
                url_for(
                    "api.campaign_wiki_page",
                    campaign_slug=campaign_slug,
                    page_slug=redirect_slug,
                ),
                code=308,
            )

        page = repository.get_page(campaign_slug, page_slug)
        if page is None:
            abort(404)

        body_html = repository.get_page_body_html(campaign_slug, page_slug)
        if body_html is None:
            abort(404)

        backlinks = repository.get_backlinks(campaign_slug, page_slug)
        frontend_mode = get_current_user_preferences().frontend_mode
        navigation_pages = public_wiki_pages(repository, campaign_slug, "")
        return jsonify(
            {
                "ok": True,
                "campaign": serialize_campaign(campaign),
                "frontend_mode": frontend_mode,
                "page": serialize_public_wiki_page_with_body(
                    campaign,
                    page,
                    body_html,
                ),
                "backlinks": [
                    serialize_public_wiki_page(campaign, backlink)
                    for backlink in backlinks
                ],
                "section_navigation": serialize_public_wiki_section_navigation(
                    campaign,
                    navigation_pages,
                ),
                "links": {
                    "flask_page_url": url_for(
                        "page_view",
                        campaign_slug=campaign.slug,
                        page_slug=page.route_slug,
                    ),
                    "campaign_url": flask_campaign_href(campaign.slug),
                    "section_url": flask_campaign_href(
                        campaign.slug,
                        f"sections/{slugify(page.section)}",
                    ),
                },
            }
        )

    @api.get("/campaigns/<campaign_slug>/content/config")
    @api_campaign_content_management_required
    def content_config_detail(campaign_slug: str):
        try:
            record = get_campaign_config_file(current_app.config["CAMPAIGNS_DIR"], campaign_slug)
        except (CampaignContentError, FileNotFoundError, ValueError) as exc:
            return json_error(str(exc), 400, code="validation_error")

        return jsonify({"ok": True, "config_file": serialize_campaign_config_record(record)})

    @api.patch("/campaigns/<campaign_slug>/content/config")
    @api_campaign_content_management_required
    def content_config_update(campaign_slug: str):
        try:
            payload = load_json_object()
            updates = payload.get("config", payload)
            record = update_campaign_config_file(
                current_app.config["CAMPAIGNS_DIR"],
                campaign_slug,
                updates=updates,
            )
        except (CampaignContentError, FileNotFoundError, ValueError) as exc:
            return json_error(str(exc), 400, code="validation_error")

        return jsonify({"ok": True, "config_file": serialize_campaign_config_record(record)})

    @api.get("/campaigns/<campaign_slug>/content/assets")
    @api_campaign_content_management_required
    def content_asset_list(campaign_slug: str):
        campaign = get_repository().get_campaign(campaign_slug)
        if campaign is None:
            abort(404)

        return jsonify(
            {
                "ok": True,
                "assets": [
                    serialize_asset_file_summary(campaign_slug, record)
                    for record in list_campaign_asset_files(campaign)
                ],
            }
        )

    @api.get("/campaigns/<campaign_slug>/content/assets/<path:asset_ref>")
    @content_management_required(asset_download=True)
    def content_asset_detail(campaign_slug: str, asset_ref: str, *, campaign=None):
        if campaign is None:
            campaign = get_repository().get_campaign(campaign_slug)
        if campaign is None:
            abort(404)

        try:
            record = get_campaign_asset_file_record(campaign, asset_ref)
        except CampaignContentError as exc:
            return json_error(str(exc), 400, code="validation_error")
        if record is None:
            abort(404)

        try:
            return stream_asset_file_record(record.file_path, serialize_asset_file_summary(campaign_slug, record))
        except (OSError, RuntimeError):
            abort(404)

    @api.put("/campaigns/<campaign_slug>/content/assets/<path:asset_ref>")
    @api_campaign_content_management_required
    def content_asset_upsert(campaign_slug: str, asset_ref: str):
        campaign = get_repository().get_campaign(campaign_slug)
        if campaign is None:
            abort(404)
        if is_managed_wiki_asset_target(campaign.assets_dir, asset_ref):
            return json_error("Managed wiki images cannot be changed through the asset API.", 400, code="validation_error")

        try:
            payload = load_json_object()
            asset_file = decode_embedded_file(
                payload.get("asset_file"),
                label="asset_file",
                max_decoded_bytes=MAX_INGRESS_FILE_BYTES,
            )
            record = write_campaign_asset_file(
                campaign,
                asset_ref,
                data_blob=asset_file["data_blob"],
            )
        except (CampaignContentError, ValueError) as exc:
            return json_error(str(exc), 400, code="validation_error")

        return jsonify({"ok": True, "asset_file": serialize_asset_file_summary(campaign_slug, record)})

    @api.delete("/campaigns/<campaign_slug>/content/assets/<path:asset_ref>")
    @api_campaign_content_management_required
    def content_asset_delete(campaign_slug: str, asset_ref: str):
        campaign = get_repository().get_campaign(campaign_slug)
        if campaign is None:
            abort(404)
        if is_managed_wiki_asset_target(campaign.assets_dir, asset_ref):
            return json_error("Managed wiki images cannot be changed through the asset API.", 400, code="validation_error")

        try:
            deleted = delete_campaign_asset_file(campaign, asset_ref)
        except CampaignContentError as exc:
            return json_error(str(exc), 400, code="validation_error")
        if deleted is None:
            abort(404)

        return jsonify(
            {
                "ok": True,
                "deleted": {
                    "asset_ref": deleted.asset_ref,
                    "relative_path": deleted.relative_path,
                },
            }
        )

    def read_manager_content(view):
        from .committed_publication import native_manager_page_repairs
        from .dm_content_api import native_dm_content_summary_renderers
        from .session_api_routes import native_session_api_image_renderer
        from .session_staged_read import native_session_article_connection

        def qualified():
            provider = current_app.json
            if (type(provider) is not DefaultJSONProvider
                    or not all(name not in vars(provider)
                               and _function_recipe_matches(recipe, getattr(DefaultJSONProvider, name, None))
                               for name, recipe in _MANAGER_CONTENT_JSON)
                    or not all(_function_recipe_matches(recipe, globals().get(name))
                               for name, recipe in _MANAGER_CONTENT_API_PROVIDERS)):
                return False
            if request.endpoint == "api.dm_content_state":
                return native_dm_content_summary_renderers() and dm_content_summary_providers()
            if request.endpoint == "api.session_article_image":
                return (native_session_api_image_renderer()
                        and native_session_article_connection(_campaign_session_service()) is not None)
            return (native_manager_page_store(get_campaign_page_store()) and wiki_removal_providers()
                    and native_wiki_removal_builder(build_dm_player_wiki_removal_safety_index)
                    and native_session_article_connection(_campaign_session_service()) is not None
                    and (request.endpoint != "api.content_page_list" or native_manager_page_repairs()))

        def deny_identity():
            message = ("You do not have permission to manage campaign content."
                       if request.endpoint in {"api.content_page_list", "api.content_page_detail"}
                       else "You do not have access to this campaign scope.")
            return json_error(message, 403, code="forbidden")

        return manager_content_document(view, qualified=qualified, identity_denied=deny_identity)

    @api.get("/campaigns/<campaign_slug>/content/pages")
    @read_manager_content
    @api_campaign_content_management_required
    def content_page_list(campaign_slug: str):
        campaign = get_repository().get_campaign(campaign_slug)
        if campaign is None:
            abort(404)

        page_store = get_campaign_page_store()
        page_records = manager_wiki_files(campaign, page_store)
        if page_records is None:
            page_records = list_campaign_page_files(campaign, page_store=page_store)
        removal_safety = _build_content_page_removal_safety(
            campaign_slug,
            campaign,
            page_records,
        )
        from .committed_publication import active, page_repairs
        source_repairs = page_repairs(campaign_slug, campaign.assets_dir) if active() else []
        if active():
            from .db import get_db
            source_repairs.extend(
                {"object_kind": "character", **repair}
                for repair in manager_character_repairs(campaign_slug, get_db())
            )
        response = jsonify(
            {
                "ok": True,
                **({"source_repairs": source_repairs} if active() else {}),
                "pages": [
                    _build_content_page_file_payload(
                        campaign_slug,
                        record,
                        campaign=campaign,
                        removal_safety=removal_safety.get(record.page_ref),
                    )
                    for record in page_records
                ],
            }
        )
        response.headers["Cache-Control"] = "private, no-store"
        return response

    @api.get("/campaigns/<campaign_slug>/content/pages/<path:page_ref>")
    @read_manager_content
    @api_campaign_content_management_required
    def content_page_detail(campaign_slug: str, page_ref: str):
        campaign = get_repository().get_campaign(campaign_slug)
        if campaign is None:
            abort(404)

        try:
            record = get_campaign_page_file(
                campaign,
                page_ref,
                page_store=get_campaign_page_store(),
            )
        except CampaignContentError as exc:
            return json_error(str(exc), 400, code="validation_error")
        if record is None:
            abort(404)

        source_links = manager_wiki_source_links(campaign)
        page_records = ([record] if source_links is not None else
                        list_campaign_page_files(campaign, page_store=get_campaign_page_store()))
        removal_safety = _build_content_page_removal_safety(
            campaign_slug,
            campaign,
            page_records,
            source_links=source_links,
        )
        return jsonify(
            {
                "ok": True,
                "page_file": _build_content_page_file_payload(
                    campaign_slug,
                    record,
                    campaign=campaign if source_links is not None else None,
                    removal_safety=removal_safety.get(record.page_ref),
                    include_body=True,
                ),
            }
        )

    @api.put("/campaigns/<campaign_slug>/content/pages/<path:page_ref>")
    @api_campaign_content_management_required
    def content_page_upsert(campaign_slug: str, page_ref: str):
        campaign = get_repository().get_campaign(campaign_slug)
        if campaign is None:
            abort(404)

        try:
            payload = load_json_object()
            metadata = payload.get("metadata", {})
            if (isinstance(metadata, dict) and "published" in metadata
                    and type(metadata["published"]) is not bool):
                raise CampaignContentError("metadata.published must be a JSON boolean.")
            guard_page_snapshot = False
            expected_page_snapshot = None
            if isinstance(metadata, dict) and "published" not in metadata:
                page_store = get_campaign_page_store()
                normalized_page_ref = page_store.normalize_page_ref(page_ref)
                # Seed legacy mirrored pages before observing their SQLite state.
                get_campaign_page_file(
                    campaign,
                    page_ref,
                    page_store=page_store,
                )
                expected_page_snapshot = capture_page_publication_snapshot(
                    campaign.slug, normalized_page_ref
                )
                guard_page_snapshot = True
                metadata = dict(metadata)
                metadata["published"] = (
                    expected_page_snapshot.published if expected_page_snapshot is not None else False
                )
            prepared_page = prepare_campaign_page_write(
                campaign,
                page_ref,
                metadata=metadata,
                body_markdown=payload.get("body_markdown", ""),
                page_store=get_campaign_page_store(),
            )
            if guard_page_snapshot and prepared_page.page_ref != normalized_page_ref:
                raise CampaignContentError("The wiki page reference changed during preparation.")
            record = current_app.extensions["player_wiki_reconciler"].mutate(
                campaign,
                prepared_page,
                operation_kind="api_upsert",
                expected_page_snapshot=expected_page_snapshot,
                guard_page_snapshot=guard_page_snapshot,
            )
        except PlayerWikiStalePageConflict as exc:
            return json_error(str(exc), 409, code="page_conflict")
        except (CampaignContentError, ValueError) as exc:
            return json_error(str(exc), 400, code="validation_error")

        from .committed_publication import read_snapshot, revision

        committed = record.committed_revision is not None
        if not committed:
            record = get_campaign_page_file(
                campaign, page_ref, page_store=get_campaign_page_store(),
            ) or record
        def read_removal_safety():
            if committed and revision(campaign_slug, "page", record.page_ref) != record.committed_revision:
                return None
            page_records = list_campaign_page_files(campaign, page_store=get_campaign_page_store())
            return _build_content_page_removal_safety(
                campaign_slug, campaign, page_records,
            ).get(record.page_ref)

        try:
            removal_safety = read_snapshot(read_removal_safety)() if committed else read_removal_safety()
        except Exception as exc:
            if not committed:
                raise
            current_app.logger.warning(
                "postcommit_wiki_removal_safety_failed exception_type=%s", type(exc).__name__,
            )
            removal_safety = None
        if committed and removal_safety is None:
            removal_safety = {
                "can_hard_delete": False,
                "hard_delete_blockers": ["Page reference proof is unavailable."],
                "removal_status_label": "Hard-delete safety unavailable",
                "removal_guidance": "Reload the page details to check references before deleting.",
            }
        return jsonify(
            {
                "ok": True,
                "page_file": _build_content_page_file_payload(
                    campaign_slug,
                    record,
                    removal_safety=removal_safety,
                    include_body=True,
                ),
            }
        )

    @api.delete("/campaigns/<campaign_slug>/content/pages/<path:page_ref>")
    @api_campaign_content_management_required
    def content_page_delete(campaign_slug: str, page_ref: str):
        campaign = get_repository().get_campaign(campaign_slug)
        if campaign is None:
            abort(404)

        try:
            existing_record = get_campaign_page_file(
                campaign,
                page_ref,
                page_store=get_campaign_page_store(),
            )
        except CampaignContentError as exc:
            return json_error(str(exc), 400, code="validation_error")
        if existing_record is None:
            abort(404)

        page_records = list_campaign_page_files(
            campaign,
            page_store=get_campaign_page_store(),
        )
        removal_safety = _build_content_page_removal_safety(
            campaign_slug,
            campaign,
            page_records,
        )
        page_safety = removal_safety.get(existing_record.page_ref, {})

        try:
            request_payload = load_json_object()
        except ValueError as exc:
            return json_error(str(exc), 400, code="validation_error")
        force = _parse_force_delete_flag() or _parse_force_delete_payload(request_payload)

        if page_safety and not force and not page_safety.get("can_hard_delete", True):
            return json_error(
                "Hard delete blocked for this content page.",
                409,
                code="hard_delete_blocked",
                details={
                    "page_ref": existing_record.page_ref,
                    "removal_safety": page_safety,
                    "force_query_param": "force",
                    "force_required": True,
                },
            )

        from .committed_publication import CommittedHardDeleteBlocked
        try:
            deleted = current_app.extensions["player_wiki_reconciler"].delete(
                campaign,
                existing_record,
                operation_kind="api_delete",
                force_delete=force,
            )
        except CommittedHardDeleteBlocked as exc:
            return json_error(str(exc), 409, code="hard_delete_blocked", details={
                "page_ref": existing_record.page_ref,
                "hard_delete_blockers": list(exc.blockers),
                "force_query_param": "force", "force_required": True,
            })
        except CampaignContentError as exc:
            return json_error(str(exc), 400, code="validation_error")
        if deleted is None:
            abort(404)

        return jsonify(
            {
                "ok": True,
                "deleted": {
                    "page_ref": deleted.page_ref,
                    "relative_path": deleted.relative_path,
                },
            }
        )

    def describe_character_repair(repair: dict[str, Any]) -> dict[str, Any]:
        """Manager guidance with no committed or mirror payload bytes."""
        reason = str(repair.get("reason") or "")
        mirror_drift = reason in {
            "unadmitted_file_only_draft",
            "character_pair_mirror_missing_or_modified",
            "character_pair_mirror_conflict",
            "character_pair_mirror_unavailable",
            "character_mirror_root_unsafe",
            "character_portrait_mirror_missing_or_modified",
            "character_portrait_mirror_not_retired",
        }
        if reason == "unadmitted_file_only_draft":
            action = "review_import_choice"
        elif reason == "character_pair_last_replay_conflict":
            action = "inspect_last_replay_status"
        elif mirror_drift:
            action = "resolve_mirror_or_import_choice"
        elif "journal" in reason or "blocked" in reason:
            action = "repair_blocked_operation"
        else:
            action = "repair_committed_proof"
        return {
            **repair,
            "affected_action": action,
            "safe_retry": "inspect_and_refresh_before_retry",
            "import_choice_required": mirror_drift,
            "import_choices": (
                ["retain_committed_generation", "review_mirror_as_explicit_import"]
                if mirror_drift else []
            ),
        }

    def manager_character_repairs(campaign_slug: str, connection, *, character_slug=None) -> list[dict[str, Any]]:
        from .committed_character_publication import _NATIVE_CHARACTER_REPAIRS, character_repairs

        if character_slug is not None and character_repairs is _NATIVE_CHARACTER_REPAIRS:
            rows = character_repairs(campaign_slug, character_slug=character_slug)
        else:
            rows = character_repairs(campaign_slug)
        return [describe_character_repair(row) for row in rows
                if character_slug is None or row.get("character_slug") == character_slug]

    @api.get("/campaigns/<campaign_slug>/content/characters")
    @api_campaign_content_management_required
    def content_character_list(campaign_slug: str):
        committed_versions: dict[str, dict[str, Any]] = {}
        try:
            from .committed_publication import active
            if active():
                # The file inventory is a mirror and can contain unadmitted
                # drafts or omit a committed generation. Enumerate pointers
                # first, then let the exact-pair loader validate each member.
                from .db import get_db
                from .committed_publication import CommittedSourceConflict
                from .committed_character_publication import character_mirror_comparison
                connection = get_db()
                owned = not connection.in_transaction
                if owned:
                    connection.execute("BEGIN")
                try:
                    pointers = connection.execute(
                        "SELECT object_ref,revision FROM committed_source_current WHERE "
                        "campaign_slug=? AND object_kind='character' ORDER BY object_ref",
                        (campaign_slug,),
                    ).fetchall()
                    if len(pointers) > 1000:
                        raise ValueError("Committed Character inventory exceeds its bound.")
                    mirrors = {
                        row["object_ref"]: row
                        for row in connection.execute(
                            "SELECT object_ref,state,mirrored_revision FROM committed_source_mirrors "
                            "WHERE campaign_slug=? AND object_kind='character'",
                            (campaign_slug,),
                        ).fetchall()
                    }
                    if len(mirrors) > 1000:
                        raise ValueError("Committed Character mirror inventory exceeds its bound.")
                    records = []
                    for pointer in pointers:
                        mirror = mirrors.get(pointer["object_ref"])
                        mirror_health = character_mirror_comparison(
                            campaign_slug, pointer["object_ref"], connection=connection)
                        committed_versions[pointer["object_ref"]] = {
                            "committed_revision": pointer["revision"],
                            "mirror_last_replay_state": mirror["state"] if mirror is not None else "missing",
                            "mirrored_revision": mirror["mirrored_revision"] if mirror is not None else None,
                            "mirror_state": mirror_health["mirror_current_state"],
                            **mirror_health,
                        }
                        try:
                            record = get_campaign_character_file(
                                current_app.config["CAMPAIGNS_DIR"], campaign_slug,
                                pointer["object_ref"],
                            )
                        except CommittedSourceConflict:
                            # The repair inventory below identifies the blocked
                            # pointer without disclosing its protected payload.
                            continue
                        if record is not None:
                            records.append(record)
                    source_repairs = manager_character_repairs(campaign_slug, connection)
                finally:
                    if owned:
                        connection.rollback()
            else:
                records = list_campaign_character_files(current_app.config["CAMPAIGNS_DIR"], campaign_slug)
        except (CampaignContentError, FileNotFoundError, ValueError) as exc:
            return json_error(str(exc), 400, code="validation_error")

        if not active():
            source_repairs = []

        response = jsonify(
            {
                "ok": True,
                **({"source_repairs": source_repairs} if active() else {}),
                "characters": [
                    {**serialize_character_file_summary(record),
                     **({"basis": "committed_generation",
                         **committed_versions[record.character_slug]} if active() else {})}
                    for record in records
                ],
            }
        )
        response.headers["Cache-Control"] = "private, no-store"
        return response

    @api.get("/campaigns/<campaign_slug>/content/characters/<character_slug>")
    @api_campaign_content_management_required
    def content_character_detail(campaign_slug: str, character_slug: str):
        from .committed_publication import CommittedSourceConflict, active
        activated = active()
        if activated:
            from .db import get_db
            connection = get_db()
            owned = not connection.in_transaction
            if owned:
                connection.execute("BEGIN")
        try:
            record = get_campaign_character_file(current_app.config["CAMPAIGNS_DIR"], campaign_slug, character_slug)
            if record is None:
                if activated:
                    repairs = manager_character_repairs(campaign_slug, connection, character_slug=character_slug)
                    if repairs:
                        response = jsonify({"ok": False, "code": "character_repair_required",
                                            "source_repairs": repairs})
                        response.status_code = 409
                        response.headers["Cache-Control"] = "private, no-store"
                        return response
                abort(404)
            payload = serialize_character_file_record(record)
            if activated:
                from .committed_character_publication import exact_character, character_mirror_comparison
                source = exact_character(campaign_slug, character_slug, connection=connection)
                if source is None:
                    abort(404)
                payload["committed_revision"] = source["revision"]
                mirror = connection.execute(
                    "SELECT state,mirrored_revision FROM committed_source_mirrors WHERE "
                    "campaign_slug=? AND object_kind='character' AND object_ref=?",
                    (campaign_slug, character_slug),
                ).fetchone()
                payload["mirror_last_replay_state"] = mirror["state"] if mirror is not None else "missing"
                payload["mirrored_revision"] = mirror["mirrored_revision"] if mirror is not None else None
                mirror_health = character_mirror_comparison(
                    campaign_slug, character_slug, connection=connection)
                payload["mirror_state"] = mirror_health["mirror_current_state"]
                payload.update(mirror_health)
                payload["source_repairs"] = manager_character_repairs(campaign_slug, connection, character_slug=character_slug)
        except CommittedSourceConflict:
            if not activated:
                raise
            repairs = manager_character_repairs(campaign_slug, connection, character_slug=character_slug)
            response = jsonify({"ok": False, "code": "character_repair_required",
                                "source_repairs": repairs or [describe_character_repair({
                                    "character_slug": character_slug,
                                    "reason": "committed_pair_or_portrait_invalid",
                                })]})
            response.status_code = 409
            response.headers["Cache-Control"] = "private, no-store"
            return response
        except (CampaignContentError, FileNotFoundError, ValueError) as exc:
            return json_error(str(exc), 400, code="validation_error")
        finally:
            if activated and owned:
                connection.rollback()
        response = jsonify({"ok": True, "character_file": payload})
        response.headers["Cache-Control"] = "private, no-store"
        return response

    @api.put("/campaigns/<campaign_slug>/content/characters/<character_slug>")
    @api_campaign_content_management_required
    def content_character_upsert(campaign_slug: str, character_slug: str):
        try:
            payload = load_json_object()
            submitted = payload.get("definition")
            existing_file = get_campaign_character_file(current_app.config["CAMPAIGNS_DIR"], campaign_slug, character_slug)
            if isinstance(submitted, dict) and existing_file is not None:
                from .character_models import CharacterDefinition
                desired_payload = dict(submitted)
                desired_payload.setdefault("system", existing_file.definition.system)
                desired_payload["campaign_slug"] = campaign_slug
                desired_payload["character_slug"] = character_slug
                desired_payload.setdefault("name", existing_file.definition.name)
                desired = CharacterDefinition.from_dict(desired_payload)
                if supports_native_character_tools(existing_file.definition.system) and mechanics_changed(existing_file.definition, desired):
                    previous = normalize_definition_to_native_model(
                        existing_file.definition, item_catalog=build_character_item_catalog(campaign_slug),
                        systems_service=current_app.extensions["systems_service"],
                    )
                    supplied_inputs = input_records(desired.stats)
                    if any(supplied_inputs.get(row["key"], {}).get("stage") not in {"base", "pre_penalty"} for row in recovery_rows(previous)):
                        raise AbilityInputRecoveryRequired("Recover original ability scores in Advanced Edit before changing this character's mechanics.")
                    finalize_character_definition_for_write(campaign_slug, desired)
            record = write_campaign_character_file(
                current_app.config["CAMPAIGNS_DIR"],
                campaign_slug,
                character_slug,
                definition_payload=payload.get("definition"),
                import_metadata_payload=payload.get("import_metadata"),
                state_store=current_app.extensions["character_state_store"],
                coordinator=current_app.extensions[
                    "character_publication_coordinator"
                ],
            )
        except (CampaignContentError, FileNotFoundError, ValueError) as exc:
            return json_error(str(exc), 400, code="validation_error")

        return jsonify({"ok": True, "character_file": serialize_character_file_record(record)})

    @api.delete("/campaigns/<campaign_slug>/content/characters/<character_slug>")
    @api_campaign_content_management_required
    def content_character_delete(campaign_slug: str, character_slug: str):
        from .committed_publication import active
        activated = active()
        expected_definition_revision = expected_state_revision = None
        if activated:
            observed = get_character_repository().get_character(campaign_slug, character_slug)
            if observed is None:
                abort(404)
            expected_definition_revision = observed.committed_revision
            expected_state_revision = observed.state_record.revision
            if (type(expected_definition_revision) is not int or expected_definition_revision < 1
                    or type(expected_state_revision) is not int or expected_state_revision < 1):
                return json_error("Character committed proof needs manager repair.", 400,
                                  code="validation_error")
        try:
            deleted = delete_campaign_character_file(
                current_app.config["CAMPAIGNS_DIR"],
                campaign_slug,
                character_slug,
                state_store=current_app.extensions["character_state_store"],
                auth_store=current_app.extensions["auth_store"],
                coordinator=current_app.extensions["character_deletion_coordinator"],
                operation_kind="content_api",
                expected_definition_revision=expected_definition_revision,
                expected_state_revision=expected_state_revision,
            )
        except (CampaignContentError, FileNotFoundError, ValueError) as exc:
            return json_error(str(exc), 400, code="validation_error")
        if deleted is None:
            abort(404)

        return jsonify(
            {
                "ok": True,
                "deleted": {
                    "character_slug": deleted.character_slug,
                    "deleted_files": deleted.deleted_files,
                    "deleted_state": deleted.deleted_state,
                    "deleted_assignment": deleted.deleted_assignment,
                    "deleted_assets": deleted.deleted_assets,
                },
            }
        )

    register_systems_api_routes(
        api,
        read_dependencies=SystemsApiReadDependencies(
            login_required=api_login_required,
            admin_required=api_admin_required,
            systems_scope_access_required=api_campaign_scope_access_required("systems"),
            systems_source_access_required=api_campaign_systems_source_access_required,
            systems_entry_access_required=api_campaign_systems_entry_access_required,
            build_systems_index_payload=build_systems_index_payload,
            get_repository=get_repository,
            get_systems_service=lambda: current_app.extensions["systems_service"],
            get_systems_store=lambda: current_app.extensions["systems_store"],
            can_access_systems_source=can_access_campaign_systems_source,
            can_access_systems_entry=can_access_campaign_systems_entry,
            can_manage_systems=can_manage_campaign_systems,
            serialize_campaign=serialize_campaign,
            serialize_systems_library=serialize_systems_library,
            serialize_systems_source_state=serialize_systems_source_state,
            serialize_systems_entry_summary=serialize_systems_entry_summary,
            serialize_systems_entry_record=serialize_systems_entry_record,
            serialize_systems_import_run=serialize_systems_import_run,
            json_error=json_error,
        ),
        mutation_dependencies=SystemsApiMutationDependencies(
            systems_management_required=api_campaign_systems_management_required,
            login_required=api_login_required,
            admin_required=api_admin_required,
            load_source_policy_json=lambda: load_json_object(reject_duplicate_keys=True),
            get_current_user=get_current_user,
            load_json_object=load_json_object,
            get_systems_service=lambda: current_app.extensions["systems_service"],
            get_auth_store=get_auth_store,
            coerce_bool=coerce_bool,
            serialize_datetime=serialize_datetime,
            serialize_systems_source_state=serialize_systems_source_state,
            serialize_systems_entry_record=serialize_systems_entry_record,
            serialize_custom_systems_entry=serialize_custom_systems_entry,
            project_custom_systems_entry=project_custom_systems_entry,
            normalize_source_ids=normalize_source_ids,
            supported_entry_types=frozenset(SUPPORTED_ENTRY_TYPES),
            get_archive_limits=lambda: configured_systems_archive_limits(
                current_app.config.get("SYSTEMS_ARCHIVE_LIMITS")
            ),
            decode_archive_base64_to_spool=decode_bounded_base64_to_spool,
            extract_archive=extracted_systems_archive,
            build_importer=lambda data_root: Dnd5eSystemsImporter(
                store=current_app.extensions["systems_store"],
                systems_service=current_app.extensions["systems_service"],
                data_root=data_root,
            ),
            get_import_run=lambda import_run_id: current_app.extensions[
                "systems_store"
            ].get_import_run(import_run_id),
            serialize_systems_import_result=serialize_systems_import_result,
            serialize_systems_import_run=serialize_systems_import_run,
            build_dm_content_systems_payload=build_dm_content_systems_payload,
            json_error=json_error,
        ),
    )

    register_session_api_read_routes(
        api,
        read_image=read_manager_content,
        dependencies=SessionApiReadDependencies(
            session_scope_access_required=api_campaign_scope_access_required("session"),
            login_required=api_login_required,
            get_session_service=lambda: current_app.extensions["campaign_session_service"],
            get_current_user=lambda: get_current_user(),
            load_json_object=lambda: load_json_object(),
            get_current_user_preferences=get_current_user_preferences,
            build_session_live_view_token=lambda *args, **kwargs: (
                build_shared_session_live_view_token(*args, **kwargs)
            ),
            can_manage_session=can_manage_campaign_session,
            can_post_session_messages=lambda campaign_slug: (
                can_post_campaign_session_messages(campaign_slug)
            ),
            should_short_circuit_live_response=should_short_circuit_shared_live_response,
            build_session_payload=build_session_payload,
            json_error=json_error,
            get_repository=get_repository,
            build_session_article_source_search_results=lambda **kwargs: (
                build_shared_session_article_source_search_results(
                    **kwargs,
                    systems_search_visibilities=campaign_systems_search_visibilities(kwargs["campaign_slug"]),
                )
            ),
            get_campaign_page_store=get_campaign_page_store,
            get_systems_service=lambda: current_app.extensions["systems_service"],
            can_access_campaign_scope=can_access_campaign_scope,
            can_access_campaign_systems_entry=can_access_campaign_systems_entry,
            serialize_session_record=serialize_session_record,
            serialize_session_message=serialize_session_message,
        ),
    )

    register_session_article_authoring_routes(
        api,
        dependencies=SessionArticleAuthoringDependencies(
            session_scope_access_required=api_campaign_scope_access_required("session"),
            login_required=api_login_required,
            can_manage_session=can_manage_campaign_session,
            get_current_user=lambda: get_current_user(),
            load_json_object=lambda: load_json_object(),
            get_session_service=lambda: current_app.extensions["campaign_session_service"],
            get_repository=get_repository,
            get_campaign_page_store=get_campaign_page_store,
            get_systems_service=lambda: current_app.extensions["systems_service"],
            can_access_campaign_scope=can_access_campaign_scope,
            can_access_campaign_systems_entry=can_access_campaign_systems_entry,
            get_pullable_session_systems_entry=(
                get_shared_pullable_session_systems_entry
            ),
            get_pullable_session_wiki_page_record=(
                get_shared_pullable_session_wiki_page_record
            ),
            get_campaign_asset_file=get_campaign_asset_file,
            guess_campaign_asset_media_type=guess_campaign_asset_media_type,
            read_bounded_file=read_bounded_file,
            decode_embedded_file=decode_embedded_file,
            get_max_ingress_file_bytes=lambda: MAX_INGRESS_FILE_BYTES,
            serialize_session_article=serialize_session_article,
            json_error=json_error,
        ),
    )

    register_session_article_lifecycle_routes(
        api,
        dependencies=SessionArticleLifecycleDependencies(
            session_scope_access_required=api_campaign_scope_access_required("session"),
            login_required=api_login_required,
            can_manage_session=can_manage_campaign_session,
            get_current_user=lambda: get_current_user(),
            get_session_service=lambda: current_app.extensions["campaign_session_service"],
            serialize_session_article=serialize_session_article,
            serialize_datetime=serialize_datetime,
            json_error=json_error,
        ),
    )

    register_dm_content_api(
        api,
        read_content=read_manager_content,
        api_campaign_scope_access_required=api_campaign_scope_access_required,
        api_login_required=api_login_required,
        json_error=json_error,
        load_json_object=load_json_object,
        serialize_campaign=serialize_campaign,
        serialize_datetime=serialize_datetime,
        _campaign_session_service=_campaign_session_service,
        build_dm_content_systems_payload=build_dm_content_systems_payload,
    )

    register_combat_api(
        api,
        api_campaign_scope_access_required=api_campaign_scope_access_required,
        api_login_required=api_login_required,
        json_error=json_error,
        load_json_object=load_json_object,
        coerce_bool=coerce_bool,
        get_owned_character_slugs=get_owned_character_slugs,
        get_character_repository=get_character_repository,
        list_visible_character_page_records=list_visible_character_page_records,
        serialize_campaign=serialize_campaign,
        flask_campaign_href=flask_campaign_href,
        can_reuse_poll_page_reader=lambda: native_character_page_source_reader(
            get_campaign_page_store(),
            source_reader=list_character_source_page_records,
            visible_reader=list_visible_character_page_records_for_store,
        ),
    )

    def get_character_roster_repository():
        return get_repository()

    def get_character_roster_campaign(campaign_slug, repository_provider):
        if repository_provider is get_character_roster_repository:
            return get_character_api_campaign(campaign_slug)
        return repository_provider().get_campaign(campaign_slug)

    register_character_list_api_route(
        api,
        dependencies=CharacterListApiDependencies(
            get_repository=get_character_roster_repository,
            get_campaign=get_character_roster_campaign,
            can_access_campaign_scope=lambda campaign_slug, scope: can_access_campaign_scope(
                campaign_slug, scope
            ),
            get_owned_character_slugs=get_owned_character_slugs,
            get_current_user=lambda: get_current_user(),
            json_error=json_error,
            get_character_repository=get_character_repository,
            serialize_character_summary=serialize_character_summary,
            serialize_campaign=serialize_campaign,
            serialize_character_roster_tools=serialize_character_roster_tools,
            serialize_character_roster_links=serialize_character_roster_links,
            native_definition_search=True,
        ),
    )

    register_character_create_context_api_route(
        api,
        dependencies=CharacterCreateContextApiDependencies(
            ensure_character_authoring_access=ensure_character_authoring_access,
            build_character_create_payload=build_character_create_payload,
        ),
    )

    register_character_create_submit_api_route(
        api,
        dependencies=CharacterCreateSubmitApiDependencies(
            ensure_character_authoring_access=ensure_character_authoring_access,
            load_json_object=load_json_object,
            json_error=json_error,
            normalize_character_authoring_values=normalize_character_authoring_values,
            list_builder_campaign_page_records=list_builder_campaign_page_records,
            list_visible_character_page_records=list_visible_character_page_records,
            write_new_character_record=lambda *args, **kwargs: write_new_character_record(
                *args,
                operation_kind="native_create",
                **kwargs,
            ),
            serialize_character_record=serialize_character_record,
            serialize_character_authoring_links=serialize_character_authoring_links,
            flask_campaign_href=flask_campaign_href,
            finalize_character_definition_for_write=lambda campaign_slug, definition, **kwargs: finalize_character_definition_for_write(
                campaign_slug, definition, **kwargs
            ),
            native_character_create_lane=lambda system: native_character_create_lane(system),
            build_xianxia_character_create_context=lambda *args, **kwargs: build_xianxia_character_create_context(
                *args, **kwargs
            ),
            build_xianxia_character_definition=lambda *args, **kwargs: build_xianxia_character_definition(
                *args, **kwargs
            ),
            build_xianxia_character_initial_state=lambda *args, **kwargs: build_xianxia_character_initial_state(
                *args, **kwargs
            ),
            build_level_one_builder_context=lambda *args, **kwargs: build_level_one_builder_context(
                *args, **kwargs
            ),
            build_level_one_character_definition=lambda *args, **kwargs: build_level_one_character_definition(
                *args, **kwargs
            ),
            build_initial_state=lambda definition: build_initial_state(definition),
            get_authenticated_user=get_authenticated_user,
            get_current_auth_source=get_current_auth_source,
            get_auth_store=get_auth_store,
            native_character_create_unsupported_message=lambda system: native_character_create_unsupported_message(
                system
            ),
        ),
    )

    register_character_xianxia_manual_import_api_routes(
        api,
        dependencies=CharacterXianxiaManualImportApiDependencies(
            ensure_character_authoring_access=ensure_character_authoring_access,
            json_error=json_error,
            normalize_character_authoring_values=normalize_character_authoring_values,
            serialize_campaign=serialize_campaign,
            serialize_character_authoring_links=serialize_character_authoring_links,
            make_json_safe=make_json_safe,
            load_json_object=load_json_object,
            write_new_character_record=lambda *args, **kwargs: write_new_character_record(
                *args,
                operation_kind="manual_import",
                **kwargs,
            ),
            serialize_character_record=serialize_character_record,
            flask_campaign_href=flask_campaign_href,
            native_character_create_lane=lambda system: native_character_create_lane(
                system
            ),
            build_xianxia_manual_import_context=lambda *args, **kwargs: build_xianxia_manual_import_context(
                *args, **kwargs
            ),
            build_xianxia_manual_import_payload=lambda values: build_xianxia_manual_import_payload(
                values
            ),
            build_xianxia_manual_import_character=lambda *args, **kwargs: build_xianxia_manual_import_character(
                *args, **kwargs
            ),
            validate_character_slug=lambda character_slug: validate_character_slug(
                character_slug
            ),
            build_xianxia_manual_import_preview=lambda *args, **kwargs: build_xianxia_manual_import_preview(
                *args, **kwargs
            ),
        ),
    )

    register_character_detail_api_route(
        api,
        dependencies=CharacterDetailApiDependencies(
            can_access_campaign_scope=lambda campaign_slug, scope: can_access_campaign_scope(
                campaign_slug, scope
            ),
            has_session_mode_access=lambda campaign_slug, character_slug: has_session_mode_access(
                campaign_slug, character_slug
            ),
            get_current_user=lambda: get_current_user(),
            json_error=json_error,
            load_character_record=load_character_record,
            get_repository=lambda: get_repository(),
            get_campaign=get_character_api_campaign,
            serialize_character_record=serialize_character_record,
            serialize_character_links=serialize_character_links,
        ),
    )

    def load_character_controls_target(campaign_slug: str, character_slug: str):
        campaign = get_repository().get_campaign(campaign_slug)
        if campaign is None:
            abort(404)
        if not supports_character_controls_routes(getattr(campaign, "system", "")):
            abort(404)
        record = load_character_record(campaign_slug, character_slug)
        return campaign, record

    def serialize_character_controls_response(
        campaign_slug: str,
        campaign,
        record: CharacterRecord,
        *,
        message: str,
    ):
        return jsonify(
            {
                "ok": True,
                "message": message,
                "character": serialize_character_record(campaign_slug, record),
                "links": serialize_character_links(campaign_slug, campaign, record),
            }
        )

    register_character_controls_assignment_api_routes(
        api,
        dependencies=CharacterControlsAssignmentApiDependencies(
            api_login_required=api_login_required,
            load_campaign=lambda campaign_slug: get_repository().get_campaign(campaign_slug),
            get_character_repository=get_character_repository,
            get_current_user=lambda: get_current_user(),
            json_error=json_error,
            load_json_object=load_json_object,
            get_auth_store=lambda: get_auth_store(),
            serialize_character_controls_response=serialize_character_controls_response,
        ),
    )

    register_character_controls_delete_api_route(
        api,
        dependencies=CharacterControlsDeleteApiDependencies(
            api_login_required=api_login_required,
            load_character_controls_target=load_character_controls_target,
            json_error=json_error,
            load_json_object=load_json_object,
            flask_campaign_href=flask_campaign_href,
            can_manage_campaign_content=lambda campaign_slug: can_manage_campaign_content(
                campaign_slug
            ),
            get_auth_store=lambda: get_auth_store(),
            get_current_user=lambda: get_current_user(),
            delete_campaign_character_file=lambda *args, **kwargs: delete_campaign_character_file(
                *args, **kwargs
            ),
        ),
    )

    register_character_portrait_mutation_api_routes(
        api,
        dependencies=CharacterPortraitMutationApiDependencies(
            load_character_record=load_character_record,
            json_error=json_error,
            load_json_object=load_json_object,
            validate_character_portrait_payload=validate_character_portrait_payload,
            serialize_updated_character=serialize_updated_character,
            build_item_catalog=build_character_item_catalog,
            has_session_mode_access=lambda campaign_slug, character_slug: has_session_mode_access(
                campaign_slug, character_slug
            ),
            get_current_user=lambda: get_current_user(),
            get_repository=lambda: get_repository(),
        ),
    )
    register_character_rest_preview_api_route(
        api,
        dependencies=CharacterRestPreviewApiDependencies(
            api_login_required=api_login_required,
            load_character_record=load_character_record,
            has_session_mode_access=lambda *args, **kwargs: has_session_mode_access(
                *args, **kwargs
            ),
            get_character_state_service=get_character_state_service,
            json_error=json_error,
        ),
    )

    def run_character_mutation(
        campaign_slug: str,
        character_slug: str,
        action,
        *,
        forbidden_message: str = "You do not have permission to update this character from this view.",
        conflict_message: str = "This sheet changed in another session. Refresh and try again.",
        reject_duplicate_keys: bool = False,
    ):
        record = load_character_record(campaign_slug, character_slug)
        if not has_session_mode_access(campaign_slug, character_slug):
            return json_error(forbidden_message, 403, code="forbidden")

        user = get_current_user()
        if user is None:
            return json_error("Authentication required.", 401, code="auth_required")

        try:
            payload = load_json_object(reject_duplicate_keys=reject_duplicate_keys)
        except ValueError as exc:
            return json_error(str(exc), 400, code="invalid_json")

        from .db import get_db

        connection = get_db()
        if connection.in_transaction:
            raise RuntimeError("Character API actions require their own write transaction.")
        try:
            saved = action(record, payload, user.id)
        except CharacterStateConflictError:
            return json_error(conflict_message, 409, code="state_conflict")
        except (CharacterStateValidationError, TypeError, ValueError) as exc:
            return json_error(str(exc), 400, code="validation_error")

        if connection.in_transaction:
            raise RuntimeError("Character API action returned before closing its transaction.")
        # The action has completed its state write. A fresh sheet is a second
        # observation and cannot replace the receipt for this action.
        revision = saved.revision
        refresh_status = "not_requested"
        response = None
        if request.headers.get("X-Character-Save-Ack") != "state-v1":
            try:
                response = serialize_updated_character(campaign_slug, character_slug)
            except Exception as exc:
                current_app.logger.warning("Character sheet refresh after save failed (%s).", type(exc).__name__)
                refresh_status = "unavailable"
        if response is None:
            response = jsonify(ok=True, saved_revision=revision, character_refresh=refresh_status)
            response.headers["X-Character-Save-Ack"] = "state-v1"
        response.headers["X-Character-Saved-Revision"] = str(revision)
        return response

    def finalize_character_definition_for_write(campaign_slug: str, definition, *, mode: str = "historical"):
        campaign = get_repository().get_campaign(campaign_slug)
        if campaign is None:
            abort(404)
        if not supports_native_character_tools(getattr(campaign, "system", "")):
            return definition
        normalized = normalize_definition_to_native_model(
            definition,
            item_catalog=build_character_item_catalog(campaign_slug),
            systems_service=current_app.extensions["systems_service"],
            mode=mode,
        )
        if mode == "native_create":
            require_resolved_ability_inputs(normalized)
        return normalized

    def run_character_definition_mutation(
        campaign_slug: str,
        character_slug: str,
        action,
        *,
        forbidden_message: str = "You do not have permission to update this character from this view.",
        conflict_message: str = "This sheet changed in another session. Refresh and try again.",
        equipment_activation: bool = False,
        equipment_item_id: str | None = None,
    ):
        record = load_character_record(campaign_slug, character_slug)
        if not has_session_mode_access(campaign_slug, character_slug):
            return json_error(forbidden_message, 403, code="forbidden")

        user = get_current_user()
        if user is None:
            return json_error("Authentication required.", 401, code="auth_required")

        try:
            payload = load_json_object()
        except ValueError as exc:
            return json_error(str(exc), 400, code="invalid_json")

        try:
            expected_revision = int(payload.get("expected_revision"))
            if equipment_activation:
                values = {field: payload[field] for field in
                          ("is_equipped", "is_attuned", "weapon_wield_mode") if field in payload}
                if not values:
                    raise ValueError("Supply an Equipment field to edit.")
                if "weapon_wield_mode" in values:
                    mode = values["weapon_wield_mode"]
                    if not isinstance(mode, str):
                        raise ValueError("Equipment wielding intent must be text.")
                    if mode.strip() and values.get("is_equipped") is False:
                        raise ValueError("An unequipped weapon cannot have a wielding mode.")
                current_app.extensions["character_publication_coordinator"].update_equipment_activation(
                    record,
                    lambda current: action(current, values, user.id),
                    expected_revision=expected_revision,
                    updated_by_user_id=user.id,
                    item_id=equipment_item_id,
                    values=values,
                )
                return serialize_updated_character(campaign_slug, character_slug)
            finalize_character_definition_for_write(campaign_slug, record.definition)
            result = action(record, payload, user.id)
            inventory_state_overrides = None
            if isinstance(result, tuple) and len(result) == 4:
                definition, import_metadata, inventory_quantity_overrides, inventory_state_overrides = result
            else:
                definition, import_metadata, inventory_quantity_overrides = result
            definition = finalize_character_definition_for_write(campaign_slug, definition)
            from .committed_publication import active
            prospective_authority = None
            if active() and is_dnd_5e_system(definition.system):
                from .character_source_authority import build_reconciled_source_authority
                from .character_source_repair import load_verified_manual_actions, load_verified_numeric_actions

                campaign = get_repository().get_campaign(campaign_slug)
                if campaign is None:
                    raise ValueError("Campaign source policy is unavailable")
                prospective_authority = build_reconciled_source_authority(
                    definition=definition, state=record.state_record.state or {},
                    state_revision=record.state_record.revision,
                    systems_service=current_app.extensions["systems_service"],
                    campaign_page_records=list_visible_character_page_records(campaign_slug, campaign),
                    verified_manual_actions=load_verified_manual_actions(campaign_slug, character_slug),
                    verified_numeric_actions=load_verified_numeric_actions(campaign_slug, character_slug),
                )
            merged_state = merge_state_with_definition(
                definition,
                record.state_record.state,
                source_authority=prospective_authority,
                inventory_quantity_overrides=inventory_quantity_overrides,
                inventory_state_overrides=inventory_state_overrides,
            )
            current_app.extensions["character_publication_coordinator"].update(
                record,
                definition,
                import_metadata,
                merged_state,
                expected_revision=expected_revision,
                updated_by_user_id=user.id,
            )
        except CharacterPublicationConflict:
            return json_error(
                "The Character update needs reconciliation. Its saved outcome is uncertain. Inspect the current Character before submitting again.",
                409,
                code="publication_conflict",
            )
        except CharacterStateConflictError:
            return json_error(conflict_message, 409, code="state_conflict")
        except (CharacterEditValidationError, CharacterStateValidationError, TypeError, ValueError) as exc:
            return json_error(str(exc), 400, code="validation_error")

        return serialize_updated_character(campaign_slug, character_slug)

    register_character_sheet_edit_api_route(
        api,
        dependencies=CharacterSheetEditApiDependencies(
            api_campaign_scope_access_required=api_campaign_scope_access_required,
            api_login_required=api_login_required,
            run_character_mutation=run_character_mutation,
            get_character_state_service=get_character_state_service,
        ),
    )

    register_character_vitals_api_route(
        api,
        dependencies=CharacterVitalsApiDependencies(
            api_login_required=api_login_required,
            run_character_mutation=run_character_mutation,
            get_character_state_service=get_character_state_service,
            optional_json_hit_dice_current=lambda *args, **kwargs: optional_json_hit_dice_current(
                *args, **kwargs
            ),
        ),
    )

    register_character_resource_api_route(
        api,
        dependencies=CharacterResourceApiDependencies(
            api_login_required=api_login_required,
            run_character_mutation=run_character_mutation,
            get_character_state_service=get_character_state_service,
        ),
    )

    register_character_spell_slots_api_route(
        api,
        dependencies=CharacterSpellSlotsApiDependencies(
            api_login_required=api_login_required,
            run_character_mutation=run_character_mutation,
            get_character_state_service=get_character_state_service,
        ),
    )

    register_character_item_action_api_route(
        api,
        dependencies=CharacterItemActionApiDependencies(
            api_login_required=api_login_required,
            run_character_mutation=run_character_mutation,
            parse_item_action_slot_selection=lambda *args, **kwargs: parse_item_action_slot_selection(
                *args, **kwargs
            ),
            get_character_state_service=get_character_state_service,
            resolve_projected_item_use_action=resolve_projected_item_use_action,
        ),
    )

    register_character_inventory_api_route(
        api,
        dependencies=CharacterInventoryApiDependencies(
            can_manage_campaign_content=can_manage_campaign_content,
            api_login_required=api_login_required,
            run_character_mutation=run_character_mutation,
            is_xianxia_system=lambda *args, **kwargs: is_xianxia_system(
                *args, **kwargs
            ),
            get_character_state_service=get_character_state_service,
        ),
    )

    def xianxia_inventory_item_payload(payload: dict[str, Any]) -> dict[str, Any]:
        item = payload.get("item")
        if isinstance(item, dict):
            source = item
        else:
            source = payload
        item_payload: dict[str, Any] = {
            "id": str(source.get("id") or source.get("item_id") or "").strip(),
            "name": str(source.get("name") or "").strip(),
            "quantity": source.get("quantity", 1),
            "item_nature": str(source.get("item_nature") or "").strip(),
            "item_type": str(source.get("item_type") or "").strip(),
            "notes": str(source.get("notes") or "").strip(),
            "tags": source.get("tags", []),
            "catalog_ref": str(source.get("catalog_ref") or "").strip(),
            "systems_ref": source.get("systems_ref"),
            "equippable": source.get("equippable"),
            "is_equipped": source.get("is_equipped"),
        }
        return {key: value for key, value in item_payload.items() if value not in ("", None)}

    def json_payload_value(payload: dict[str, Any], *keys: str) -> Any:
        for key in keys:
            if key in payload:
                return payload.get(key)
        return None

    def optional_json_int(payload: dict[str, Any], *keys: str, field_label: str) -> int | None:
        raw_value = json_payload_value(payload, *keys)
        if raw_value is None or str(raw_value).strip() == "":
            return None
        try:
            value = int(raw_value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{field_label} must be an integer.") from exc
        if value < 0:
            raise ValueError(f"{field_label} must be 0 or greater.")
        return value

    def optional_json_hit_dice_current(payload: dict[str, Any]) -> dict[int, Any] | None:
        raw_value = json_payload_value(payload, "hit_dice_current", "hit_dice")
        if raw_value in (None, ""):
            return None
        if not isinstance(raw_value, dict):
            raise ValueError("Hit Dice must be submitted as an object keyed by die size.")
        values: dict[int, Any] = {}
        for raw_faces, current in raw_value.items():
            if current is None or str(current).strip() == "":
                continue
            try:
                faces = int(str(raw_faces).removeprefix("d"))
            except (TypeError, ValueError) as exc:
                raise ValueError("Hit Dice keys must be die sizes such as 6, 8, or d10.") from exc
            values[faces] = current
        return values or None

    def required_json_int(payload: dict[str, Any], *keys: str, field_label: str) -> int:
        value = optional_json_int(payload, *keys, field_label=field_label)
        if value is None:
            raise ValueError(f"{field_label} is required.")
        return value

    def ensure_xianxia_character_definition(record: CharacterRecord, message: str) -> None:
        if not is_xianxia_system(getattr(record.definition, "system", "")):
            raise ValueError(message)

    def managed_character_import_metadata(campaign_slug: str, record: CharacterRecord):
        return build_managed_character_import_metadata(
            campaign_slug,
            record.definition.character_slug,
            record.import_metadata,
        )

    register_character_xianxia_active_state_api_route(
        api,
        dependencies=CharacterXianxiaActiveStateApiDependencies(
            api_login_required=api_login_required,
            run_character_mutation=run_character_mutation,
            get_character_state_service=get_character_state_service,
        ),
    )

    register_character_xianxia_dao_use_request_api_route(
        api,
        dependencies=CharacterXianxiaDaoUseRequestApiDependencies(
            api_login_required=api_login_required,
            run_character_definition_mutation=run_character_definition_mutation,
            ensure_xianxia_character_definition=ensure_xianxia_character_definition,
            json_payload_value=json_payload_value,
            optional_json_int=optional_json_int,
            managed_character_import_metadata=managed_character_import_metadata,
            request_xianxia_dao_immolating_use_definition=lambda *args, **kwargs: request_xianxia_dao_immolating_use_definition(
                *args, **kwargs
            ),
        ),
    )

    register_character_xianxia_dao_use_record_api_route(
        api,
        dependencies=CharacterXianxiaDaoUseRecordApiDependencies(
            api_login_required=api_login_required,
            can_manage_campaign_session=lambda *args, **kwargs: can_manage_campaign_session(
                *args, **kwargs
            ),
            json_error=json_error,
            run_character_definition_mutation=run_character_definition_mutation,
            ensure_xianxia_character_definition=ensure_xianxia_character_definition,
            required_json_int=required_json_int,
            json_payload_value=json_payload_value,
            managed_character_import_metadata=managed_character_import_metadata,
            record_xianxia_dao_immolating_use_definition=lambda *args, **kwargs: record_xianxia_dao_immolating_use_definition(
                *args, **kwargs
            ),
        ),
    )

    register_character_xianxia_inventory_add_api_route(
        api,
        dependencies=CharacterXianxiaInventoryAddApiDependencies(
            api_login_required=api_login_required,
            run_character_mutation=run_character_mutation,
            xianxia_inventory_item_payload=xianxia_inventory_item_payload,
            get_character_state_service=get_character_state_service,
        ),
    )

    register_character_xianxia_inventory_item_update_api_route(
        api,
        dependencies=CharacterXianxiaInventoryItemUpdateApiDependencies(
            api_login_required=api_login_required,
            run_character_mutation=run_character_mutation,
            xianxia_inventory_item_payload=xianxia_inventory_item_payload,
            get_character_state_service=get_character_state_service,
        ),
    )

    register_character_xianxia_inventory_item_remove_api_route(
        api,
        dependencies=CharacterXianxiaInventoryItemRemoveApiDependencies(
            api_login_required=api_login_required,
            run_character_mutation=run_character_mutation,
            get_character_state_service=get_character_state_service,
        ),
    )

    register_character_xianxia_inventory_equipped_update_api_route(
        api,
        dependencies=CharacterXianxiaInventoryEquippedUpdateApiDependencies(
            api_login_required=api_login_required,
            run_character_mutation=run_character_mutation,
            get_character_state_service=get_character_state_service,
        ),
    )

    def build_api_equipment_state_update(*args, **kwargs):
        campaign_slug = args[0]
        campaign = get_repository().get_campaign(campaign_slug)
        campaign_page_records = (
            list_visible_character_page_records(campaign_slug, campaign)
            if campaign is not None else []
        )
        return build_shared_equipment_state_update_result(
            *args, campaign_page_records=campaign_page_records, **kwargs
        )

    register_character_equipment_state_api_route(
        api,
        dependencies=CharacterEquipmentStateApiDependencies(
            api_login_required=api_login_required,
            build_character_item_catalog=build_character_item_catalog,
            run_character_definition_mutation=run_character_definition_mutation,
            build_shared_equipment_state_update_result=build_api_equipment_state_update,
        ),
    )

    from .character_artificer_assignment_routes import register_assignment_api
    register_assignment_api(api, login_required=api_login_required,
        load_character_record=load_character_record, has_session_mode_access=has_session_mode_access,
        get_character_state_service=get_character_state_service,
        present_assignment_read=lambda record: current_app.extensions["character_assignment_read_projection"](record),
        run_character_mutation=run_character_mutation, json_error=json_error)

    register_character_artificer_infusions_api_route(
        api,
        dependencies=CharacterArtificerInfusionsApiDependencies(
            api_login_required=api_login_required,
            build_character_item_catalog=build_character_item_catalog,
            run_character_definition_mutation=run_character_definition_mutation,
            apply_artificer_infusion_state_edit=lambda *args, **kwargs: apply_artificer_infusion_state_edit(
                *args, **kwargs
            ),
        ),
    )

    register_character_feature_state_api_route(
        api,
        dependencies=CharacterFeatureStateApiDependencies(
            api_login_required=api_login_required,
            run_character_mutation=run_character_mutation,
            get_character_state_service=get_character_state_service,
        ),
    )

    register_character_currency_api_route(
        api,
        dependencies=CharacterCurrencyApiDependencies(
            api_login_required=api_login_required,
            run_character_mutation=run_character_mutation,
            get_character_state_service=get_character_state_service,
        ),
    )

    register_character_notes_api_route(
        api,
        dependencies=CharacterNotesApiDependencies(
            api_login_required=api_login_required,
            run_character_mutation=run_character_mutation,
            get_character_state_service=get_character_state_service,
        ),
    )

    register_character_personal_api_route(
        api,
        dependencies=CharacterPersonalApiDependencies(
            api_campaign_scope_access_required=api_campaign_scope_access_required,
            api_login_required=api_login_required,
            run_character_mutation=run_character_mutation,
            get_character_state_service=get_character_state_service,
        ),
    )

    register_character_rest_api_route(
        api,
        dependencies=CharacterRestApiDependencies(
            api_login_required=api_login_required,
            run_character_mutation=run_character_mutation,
            get_character_state_service=get_character_state_service,
            optional_json_hit_dice_current=optional_json_hit_dice_current,
        ),
    )

    app.register_blueprint(api)
