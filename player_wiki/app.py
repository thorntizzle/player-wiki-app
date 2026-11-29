from __future__ import annotations

from .play_navigation import is_play_character_request, combat_navigation_href

from .character_ability_inputs import require_resolved_ability_inputs
from .character_session_admission import (
    CharacterSessionAdmission, CharacterSessionAdmissionError,
    LoadedCharacterSessionContext, issue_session_admission,
    validate_loaded_context, validate_session_admission as validate_issued_session_admission,
)
from .character_session_mutations import execute_character_session_mutation
from .session_projection import SessionProjectionDependencies, build_session_projection

from collections import OrderedDict, defaultdict
from contextlib import contextmanager
from html import unescape
import hashlib
import hmac
import json
import logging
from pathlib import Path
import re
import secrets
import time
from threading import Lock
from types import CodeType, FunctionType
from urllib.parse import unquote_to_bytes
from weakref import WeakKeyDictionary

from flask import (
    Flask,
    abort,
    flash,
    g,
    has_request_context,
    jsonify,
    make_response,
    redirect,
    render_template,
    request,
    url_for,
)
from werkzeug.exceptions import RequestEntityTooLarge
from werkzeug.middleware.proxy_fix import ProxyFix

from .admin import register_admin
from .incident_diagnostics import emit_incident
from .api import register_api
from .committed_publication import CommittedSourceConflict
from .campaign_visibility_routes import (
    CampaignVisibilityBrowserDependencies,
    register_campaign_visibility_browser_routes,
)
from .auth import (
    can_access_campaign_scope,
    can_access_own_character,
    can_access_campaign_systems_entry,
    prepare_campaign_systems_entry_access,
    campaign_systems_search_visibilities,
    can_access_campaign_systems_source,
    can_edit_character,
    can_manage_campaign_combat,
    can_manage_campaign_content,
    can_manage_campaign_dm_content,
    can_manage_campaign_systems,
    can_manage_campaign_visibility,
    can_manage_campaign_session,
    can_post_campaign_session_messages,
    campaign_scope_access_required,
    campaign_integrity_unavailable_response,
    clear_campaign_visibility_cache,
    get_accessible_campaign_entries,
    get_auth_store,
    get_campaign_default_scope_visibility,
    get_campaign_role,
    get_authenticated_user,
    get_current_auth_source,
    get_current_theme,
    get_current_user,
    get_current_user_preferences,
    get_effective_campaign_visibility,
    get_public_campaign_entries,
    get_view_as_user,
    has_session_mode_access,
    login_required,
    register_auth,
    role_satisfies_visibility,
)
from .character_builder import (
    CAMPAIGN_ITEMS_SECTION,
    CAMPAIGN_MECHANICS_SECTION,
    _build_targeted_item_support_catalog,
    _normalize_equipment_payloads,
    _build_scoped_spell_catalog,
    _build_spell_catalog,
    _list_campaign_enabled_entries,
    CharacterBuildError,
    apply_imported_progression_repairs,
    build_native_level_up_context,
    build_native_level_up_character_definition,
    build_imported_progression_repair_context,
    build_level_one_builder_context,
    build_level_one_character_definition,
    normalize_definition_to_native_model,
    normalize_definition_with_prepared_native_foundation,
    native_level_up_readiness,
    prepare_native_derivation_foundation,
    resolve_weapon_wield_mode,
    supports_native_level_up,
    weapon_wield_mode_label,
)
from .character_assets import (
    build_character_item_catalog as build_shared_character_item_catalog,
    build_character_portrait_asset_ref,
    character_portrait_profile,
    prepare_character_portrait_file,
    update_character_portrait_profile,
    validate_character_portrait_text,
)
from .character_editor import (
    CharacterEditValidationError,
    apply_character_spell_management_edit,
    apply_equipment_catalog_edit,
    apply_native_character_retraining,
    build_character_spell_management_context,
    apply_native_character_edits,
    build_linked_feature_authoring_support,
    build_managed_character_import_metadata,
    build_native_character_edit_context,
    build_native_character_retraining_context,
    search_character_spell_management_options,
)
from .character_importer import write_yaml
from .character_path_safety import (
    CharacterPathSafetyError,
    resolve_character_path,
    validate_character_slug,
)
from .character_equipment_state import (
    build_equipment_state_update_result as build_shared_equipment_state_update_result,
    build_record_equipment_support_lookup,
)
from .character_equipment_activation_repair_routes import (
    register_character_equipment_activation_repair_route,
)
from .character_workspace_sections import (
    SESSION_CHARACTER_SECTION_LABELS,
    build_combat_character_workspace_sections,
    build_dnd_session_section_navigation,
    build_session_character_sections,
)
from .character_page_records import (
    list_builder_campaign_page_records as list_builder_campaign_page_records_for_store,
    list_visible_character_page_records as list_visible_character_page_records_for_store,
    materialize_dnd_character_read_page_records,
)
from .character_request_context import selected_character_read_context
from .character_read_projection import (
    _build_session_equipment_shell_counts,
    _ordinary_session_equipment_shell_counts,
    build_character_read_projection_cache_key,
    build_dnd_character_read_shell_projection,
    load_cached_character_read_projection,
)
from .character_profile import ensure_profile_class_rows, profile_class_level_text, profile_class_rows, profile_primary_class_ref
from .character_service import CharacterStateValidationError, build_initial_state, merge_state_with_definition
from .loading_presenter import select_campaign_loading_image_urls
from .login_throttle import LoginThrottle
from .runtime_security import sanitize_request_path, validate_production_secret
from .runtime_health import liveness_payload, readiness_payload
from .runtime_lease import acquire_runtime_state_lease
from .fly_sync_gate import acquire_request_capture_lease
from .runtime_lease import RuntimeStateLeaseError
from .help_presenter import (
    COMBAT_AND_SESSION_COMBAT_SCOPE,
    COMBAT_AND_SESSION_SESSION_SCOPE,
    build_campaign_help_context as build_shared_campaign_help_context,
)
from .input_limits import (
    MAX_INGRESS_FILE_BYTES,
    MAX_MARKDOWN_BYTES,
    buffer_terminated_request_body,
    read_bounded_file,
    read_bounded_upload,
    validate_markdown_value,
)
from .csrf import register_csrf
from .security_headers import register_security_headers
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
from .xianxia_character_model import (
    XIANXIA_ATTRIBUTE_KEYS,
    XIANXIA_ATTRIBUTE_LABELS,
    XIANXIA_EFFORT_KEYS,
    XIANXIA_EFFORT_LABELS,
    XIANXIA_ENERGY_KEYS,
    XIANXIA_ITEM_NATURES,
    XIANXIA_ITEM_TYPES,
)
from .xianxia_character_builder import (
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
from .combat_presenter import DND_5E_CONDITION_OPTIONS, present_combat_tracker
from .combat_npc_resources import (
    build_npc_resource_seeds_from_markdown,
    build_npc_resource_seeds_from_systems_entry,
)
from .character_presenter import (
    XIANXIA_READ_SUBPAGE_LABELS,
    build_character_entry_href,
    cleanup_request_campaign_markdown_resources,
    format_signed,
    present_character_detail,
    present_dnd_character_section,
    present_dnd_character_section_counts,
    present_character_directory,
    present_character_roster,
    render_campaign_markdown,
    resolve_item_description_html,
)
from .character_mechanics_projection import (
    build_character_mechanics_projection,
    build_character_inventory_item_ref,
    find_item_use_action,
    parse_item_action_slot_selection,
    validate_divine_avatar_proposed_state_projection,
)
from .mechanics_impact import (
    MechanicsImpactAccessContext,
    MechanicsImpactCursorCodec,
    MechanicsImpactKernel,
    MechanicsImpactOverlaySystemsService,
)
from .mechanics_impact_presenter import MechanicsImpactPresenter
from .auth_store import AuthStore
from .campaign_combat_service import (
    CampaignCombatRevisionConflictError,
    CampaignCombatService,
    CampaignCombatValidationError,
    PlayerCharacterSnapshotSyncMetrics,
)
from .campaign_combat_store import CampaignCombatStore
from .campaign_combat_preset_service import (
    CampaignCombatPresetAuthorizationContext,
    CampaignCombatPresetService,
)
from .campaign_combat_preset_sources import CampaignCombatPresetSourceResolver
from .campaign_combat_preset_store import CampaignCombatPresetStore
from .manager_tools_routes import (
    ManagerToolsRouteDependencies,
    register_manager_tools_routes,
)
from .campaign_item_mechanics import (
    campaign_item_mechanics_is_approved,
    is_campaign_item_mechanics_metadata,
)
from .campaign_content_service import (
    CampaignContentError,
    delete_campaign_asset_file,
    delete_campaign_character_file,
    get_campaign_page_file,
    guess_campaign_asset_media_type,
    list_campaign_page_files,
    write_campaign_asset_file,
)
from .campaign_dm_content_service import CampaignDMContentService
from .campaign_dm_content_store import CampaignDMContentStore
from .campaign_page_store import CampaignPageStore
from .player_wiki_reconciliation import PlayerWikiReconciler
from .campaign_session_service import (
    ALLOWED_SESSION_ARTICLE_IMAGE_EXTENSIONS,
    CampaignSessionCloseoutAuthorizationContext,
    CampaignSessionCloseoutService,
    CampaignSessionService,
    CampaignSessionValidationError,
    SessionArticleEditConflictError,
    validate_session_article_base_token,
)
from .campaign_session_store import CampaignSessionStore
from .character_controls_routes import register_character_controls_assignment_routes
from .character_create_routes import (
    CharacterCreateRouteDependencies,
    register_character_create_route,
)
from .character_edit_routes import (
    CharacterEditRouteDependencies,
    register_character_edit_route,
)
from .character_update_adapters import (
    _campaign_option_is_choice_bearing,
    prepare_character_update_adapters,
)
from .character_update_planner import plan_character_update
from .character_update_apply import CharacterUpdateApplyEngine
from .character_update_preview_routes import (
    CharacterUpdatePreviewRouteDependencies,
    register_character_update_preview_route,
)
from .character_level_up_routes import (
    CharacterLevelUpRouteDependencies,
    register_character_level_up_route,
)
from .character_xianxia_cultivation_routes import (
    CharacterXianxiaCultivationRouteDependencies,
    register_character_xianxia_cultivation_route,
)
from .character_progression_repair_routes import (
    CharacterProgressionRepairRouteDependencies,
    register_character_progression_repair_route,
)
from .character_retraining_routes import (
    CharacterRetrainingRouteDependencies,
    register_character_retraining_route,
)
from .character_controls_delete_routes import register_character_controls_delete_route
from .character_equipment_search_routes import (
    CharacterEquipmentSearchRouteDependencies,
    register_character_equipment_search_route,
)
from .character_equipment_definition_routes import (
    CharacterEquipmentDefinitionRouteDependencies,
    register_character_equipment_definition_routes,
)
from .character_equipment_state_routes import (
    CharacterEquipmentStateRouteDependencies,
    register_character_equipment_state_route,
)
from .character_feature_state_routes import (
    CharacterFeatureStateRouteDependencies,
    register_character_feature_state_route,
)
from .character_divine_avatar_routes import (
    CharacterDivineAvatarRouteDependencies,
    register_character_divine_avatar_route,
)
from .divine_avatar_forms import divine_avatar_action_success_message
from .character_equipment_remove_routes import (
    CharacterEquipmentRemoveRouteDependencies,
    register_character_equipment_remove_route,
)
from .character_xianxia_dao_use_request_routes import (
    CharacterXianxiaDaoUseRequestRouteDependencies,
    register_character_xianxia_dao_use_request_route,
)
from .character_xianxia_dao_use_record_routes import (
    CharacterXianxiaDaoUseRecordRouteDependencies,
    register_character_xianxia_dao_use_record_route,
)
from .character_session_vitals_routes import (
    CharacterSessionVitalsRouteDependencies,
    register_character_session_vitals_route,
)
from .character_xianxia_dying_rounds_routes import (
    CharacterXianxiaDyingRoundsRouteDependencies,
    register_character_xianxia_dying_rounds_route,
)
from .character_session_xianxia_active_state_routes import (
    CharacterSessionXianxiaActiveStateRouteDependencies,
    register_character_session_xianxia_active_state_route,
)
from .character_session_resource_routes import (
    CharacterSessionResourceRouteDependencies,
    register_character_session_resource_route,
)
from .character_session_spell_slots_routes import (
    CharacterSessionSpellSlotsRouteDependencies,
    register_character_session_spell_slots_route,
)
from .character_session_item_action_routes import (
    CharacterSessionItemActionRouteDependencies,
    register_character_session_item_action_route,
)
from .character_session_inventory_routes import (
    CharacterSessionInventoryRouteDependencies,
    register_character_session_inventory_route,
)
from .character_session_xianxia_inventory_routes import (
    CharacterSessionXianxiaInventoryRouteDependencies,
    register_character_session_xianxia_inventory_routes,
)
from .character_session_currency_routes import (
    CharacterSessionCurrencyRouteDependencies,
    register_character_session_currency_route,
)
from .character_session_notes_routes import (
    CharacterSessionNotesRouteDependencies,
    register_character_session_notes_route,
)
from .character_session_personal_routes import (
    CharacterSessionPersonalRouteDependencies,
    register_character_session_personal_route,
)
from .character_session_rest_routes import (
    CharacterSessionRestRouteDependencies,
    register_character_session_rest_route,
)
from .character_spell_search_routes import (
    CharacterSpellSearchRouteDependencies,
    register_character_spell_search_route,
)
from .character_spell_mutation_routes import (
    CharacterSpellMutationRouteDependencies,
    register_character_spell_mutation_routes,
)
from .character_builder_equipment import recover_character_equipment_links
from .character_portrait_mutation_routes import register_character_portrait_mutation_routes
from .character_repository import CharacterRepository, load_campaign_character_config
from .character_models import CharacterDefinition, CharacterStateRecord
from .character_campaign_options import build_campaign_page_character_option
from .character_builder_static_bundle import (
    _campaign_page_option_allowed_for_linked_field,
)
from .character_reconciliation import (
    CharacterDeletionCoordinator,
    CharacterPublicationConflict,
    CharacterPublicationCoordinator,
    is_character_reconciliation_protected,
)
from .character_xianxia_manual_import_routes import (
    CharacterXianxiaManualImportRouteDependencies,
    register_character_xianxia_manual_import_route,
)
from .character_routes import (
    QUICK_FRAGMENT_HEADER,
    QUICK_FRAGMENT_VERSION,
    wants_quick_fragment,
    register_character_portrait_asset_route,
    register_character_read_route,
    register_character_roster_route,
    register_character_routes,
)
from .character_read_diagnostics import (
    attach_character_read_diagnostics,
    initialize_character_read_diagnostics,
    measure_character_read_component,
)
from .character_state_service import CharacterStateService
from ._native_read_policy import _capture_function_recipe, _function_recipe_matches
# Bind the opt-in write contract to native declarations before app extensions.
from . import prepared_character_writes as _prepared_character_writes
from .character_store import CharacterStateConflictError, CharacterStateStore, CharacterStateUnavailableError
from .campaign_visibility import (
    CAMPAIGN_VISIBILITY_SCOPE_LABELS,
    CAMPAIGN_VISIBILITY_SCOPES,
    VISIBILITY_LABELS,
    VISIBILITY_PRIVATE,
    is_valid_visibility,
    list_visibility_choices,
    normalize_visibility_choice,
)
from .combat_routes import (
    register_combat_advance_turn_route,
    register_combat_basic_seeding_routes,
    register_combat_clear_route,
    register_combat_condition_routes,
    register_combat_delete_combatant_route,
    register_combat_routes,
    register_combat_set_current_turn_route,
    register_combat_update_player_detail_visibility_route,
    register_combat_update_turn_value_route,
)
from .config import Config
from .combat_models import (
    COMBAT_SOURCE_KIND_CHARACTER,
    COMBAT_SOURCE_KIND_DM_STATBLOCK,
    COMBAT_SOURCE_KIND_MANUAL_NPC,
    COMBAT_SOURCE_KIND_SYSTEMS_MONSTER,
)
from .campaign_wiki_safety import (
    build_dm_player_wiki_page_summary,
    build_dm_player_wiki_removal_safety_index,
)
from .db import get_db_query_metrics, register_db, reset_db_query_metrics
from .dm_content_routes import register_dm_content_routes
from .models import section_sort_key, subsection_sort_key
from .publishing_mutations import build_dm_player_wiki_form
from .publishing_routes import register_publishing_routes, resolve_campaign_asset_file
from .session_routes import (
    register_session_routes,
    render_campaign_session_log_detail,
)
from .session_closeout_routes import (
    SessionCloseoutRouteDependencies,
    register_session_closeout_routes,
)
from .systems_routes import register_systems_routes
from .player_choices import build_active_player_choices
from .session_article_publisher import (
    SESSION_ARTICLE_SECTION_TARGETS,
    SESSION_ARTICLE_SOURCE_REF_PREFIX,
    SessionArticlePublishError,
    build_default_publish_options,
    find_published_page_for_session_article,
    list_published_pages_for_session_articles,
    list_section_choices,
    normalize_publish_options,
    publish_session_article,
)
from .repository import Repository, normalize_lookup, slugify
from .rich_text import cleanup_request_rich_text_resources, safe_rich_html
from .repository_store import RepositoryStore, play_linked_repository_active

# The hybrid chooser is compiled from these native presentation recipes. A
# replacement keeps the ordinary native call, including custom labels/output.
# Capture before app construction, rather than on the reader's lazy import.
from . import character_presenter as _native_session_roster_presenter
from .prepared_character_inventory import native_policy as _native_inventory_read_policy
from .prepared_character_inventory_full import native_policy as _native_full_inventory_read_policy
# Eager original modules: optional full Equipment never adopts lazy custom data.
from . import prepared_character_equipment_full as _native_full_equipment_module
from . import prepared_character_compiler as _native_full_equipment_compiler
from . import prepared_character_reader as _native_full_equipment_reader
from ._native_read_policy import (
    _capture_function_recipe as _capture_full_equipment_recipe,
    _function_recipe_matches as _full_equipment_recipe_matches,
)
# Capture the finite quantity interpretation at stock import, before extensions.
from .prepared_character_inventory_dependency import native_policy as _native_inventory_quantity_dependency_policy
# Bind the optional write dispatcher before extensions; late replacements decline.
from . import prepared_character_inventory_writes as _native_inventory_quantity_write_module
from types import ModuleType as _InventoryModuleType, FunctionType as _InventoryFunctionType
import sys as _inventory_bootstrap_sys
# Only the first top-level pass may install ownership. This existing bootstrap
# name is assigned below even if unavailable; reload never resets cleared slots.
if "_inventory_quantity_namespace" not in globals():
    _inventory_bootstrap_namespace = (vars(_native_inventory_quantity_write_module)
        if type(_native_inventory_quantity_write_module) is _InventoryModuleType else None)
    _inventory_bootstrap_app = _inventory_bootstrap_sys.modules.get("player_wiki.app")
    _inventory_bootstrap_package = _inventory_bootstrap_sys.modules.get("player_wiki")
    _inventory_bootstrap_package_namespace = (vars(_inventory_bootstrap_package)
        if type(_inventory_bootstrap_package) is _InventoryModuleType else None)
    _inventory_service_module = (_inventory_bootstrap_namespace.get("_state_service")
        if _inventory_bootstrap_namespace is not None else None)
    _inventory_writes_module = (_inventory_bootstrap_namespace.get("_writes")
        if _inventory_bootstrap_namespace is not None else None)
    _inventory_compiler_module = (_inventory_bootstrap_namespace.get("_compiler")
        if _inventory_bootstrap_namespace is not None else None)
    _inventory_service_namespace = (vars(_inventory_service_module)
        if type(_inventory_service_module) is _InventoryModuleType else None)
    _inventory_writes_namespace = (vars(_inventory_writes_module)
        if type(_inventory_writes_module) is _InventoryModuleType else None)
    _inventory_compiler_namespace = (vars(_inventory_compiler_module)
        if type(_inventory_compiler_module) is _InventoryModuleType else None)
    # Precheck ALL destinations before the first assignment. Never overwrite a
    # foreign nonempty anchor; identical installed ownership needs no assignment.
    if (_inventory_bootstrap_namespace is not None
            and _inventory_bootstrap_namespace.get("_OWN_MODULE") is _native_inventory_quantity_write_module
            and _inventory_bootstrap_namespace.get("_OWN_NAMESPACE") is _inventory_bootstrap_namespace
            and type(_inventory_bootstrap_app) is _InventoryModuleType
            and vars(_inventory_bootstrap_app) is globals()
            and _inventory_bootstrap_package_namespace is not None
            and _inventory_service_namespace is not None and _inventory_writes_namespace is not None
            and _inventory_compiler_namespace is not None
            and _inventory_bootstrap_sys.modules.get("player_wiki.character_state_service") is _inventory_service_module
            and _inventory_bootstrap_sys.modules.get("player_wiki.prepared_character_writes") is _inventory_writes_module
            and _inventory_bootstrap_sys.modules.get("player_wiki.prepared_character_compiler") is _inventory_compiler_module
            and _inventory_bootstrap_package_namespace.get("character_state_service") is _inventory_service_module
            and _inventory_bootstrap_package_namespace.get("prepared_character_writes") is _inventory_writes_module
            and _inventory_bootstrap_package_namespace.get("prepared_character_compiler") is _inventory_compiler_module
            and _inventory_service_namespace.get("_INVENTORY_APP_NAMESPACE") is globals()
            and _inventory_writes_namespace.get("_INVENTORY_APP_NAMESPACE") is globals()
            and _inventory_compiler_namespace.get("_INVENTORY_APP_NAMESPACE") is globals()
            and _inventory_service_namespace.get("_INVENTORY_APP") is _inventory_bootstrap_app
            and _inventory_writes_namespace.get("_INVENTORY_APP") is _inventory_bootstrap_app
            and _inventory_compiler_namespace.get("_INVENTORY_APP") is _inventory_bootstrap_app
            and _inventory_service_namespace.get("_INVENTORY_SYS_MODULES") is _inventory_bootstrap_sys.modules
            and _inventory_writes_namespace.get("_INVENTORY_SYS_MODULES") is _inventory_bootstrap_sys.modules
            and _inventory_compiler_namespace.get("_INVENTORY_SYS_MODULES") is _inventory_bootstrap_sys.modules
            and (_inventory_service_namespace.get("_INVENTORY_ORIGINAL_QUANTITY_MODULE") is None
                 or _inventory_service_namespace.get("_INVENTORY_ORIGINAL_QUANTITY_MODULE") is _native_inventory_quantity_write_module)
            and (_inventory_writes_namespace.get("_INVENTORY_ORIGINAL_QUANTITY_MODULE") is None
                 or _inventory_writes_namespace.get("_INVENTORY_ORIGINAL_QUANTITY_MODULE") is _native_inventory_quantity_write_module)
            and (_inventory_compiler_namespace.get("_INVENTORY_ORIGINAL_QUANTITY_MODULE") is None
                 or _inventory_compiler_namespace.get("_INVENTORY_ORIGINAL_QUANTITY_MODULE") is _native_inventory_quantity_write_module)):
        if _inventory_service_namespace.get("_INVENTORY_ORIGINAL_QUANTITY_MODULE") is None:
            _inventory_service_namespace["_INVENTORY_ORIGINAL_QUANTITY_MODULE"] = _native_inventory_quantity_write_module
        if _inventory_writes_namespace.get("_INVENTORY_ORIGINAL_QUANTITY_MODULE") is None:
            _inventory_writes_namespace["_INVENTORY_ORIGINAL_QUANTITY_MODULE"] = _native_inventory_quantity_write_module
        if _inventory_compiler_namespace.get("_INVENTORY_ORIGINAL_QUANTITY_MODULE") is None:
            _inventory_compiler_namespace["_INVENTORY_ORIGINAL_QUANTITY_MODULE"] = _native_inventory_quantity_write_module
# References to the helper's independent original records, never new recipes
# around whichever callback an extension currently exposes.
_inventory_quantity_namespace = (vars(_native_inventory_quantity_write_module)
    if type(_native_inventory_quantity_write_module) is _InventoryModuleType else None)
_inventory_quantity_records = (_inventory_quantity_namespace.get("_ORIGINAL_SELF_RECIPES")
    if _inventory_quantity_namespace is not None else None)
_inventory_quantity_policy = (_inventory_quantity_namespace.get("_ORIGINAL_POLICY_RECIPE")
    if _inventory_quantity_namespace is not None else None)
_NATIVE_INVENTORY_QUANTITY_POLICY = None
if (type(_inventory_quantity_policy) is tuple and len(_inventory_quantity_policy) == 8
        and _inventory_quantity_policy[5] is _inventory_quantity_namespace
        and type(_inventory_quantity_policy[0]) is _InventoryFunctionType
        and _inventory_quantity_namespace.get("native_policy") is _inventory_quantity_policy[0]):
    _NATIVE_INVENTORY_QUANTITY_POLICY = (
        _native_inventory_quantity_write_module, _inventory_quantity_policy[0], _inventory_quantity_policy)
_NATIVE_INVENTORY_QUANTITY_WRITE = None
_NATIVE_INVENTORY_QUANTITY_BUILD = None
_NATIVE_INVENTORY_QUANTITY_PERSIST = None
if (type(_inventory_quantity_records) is tuple
        and _inventory_quantity_records is _inventory_quantity_namespace.get("_SELF_RECIPES")):
    _inventory_quantity_original = next((row[1] for row in _inventory_quantity_records
        if type(row) is tuple and len(row) == 2 and type(row[0]) is str
        and row[0] == "try_write_quantity"), None)
    if (type(_inventory_quantity_original) is tuple and len(_inventory_quantity_original) == 8
            and _inventory_quantity_original[5] is _inventory_quantity_namespace
            and type(_inventory_quantity_original[0]) is _InventoryFunctionType
            and _inventory_quantity_namespace.get("try_write_quantity") is _inventory_quantity_original[0]):
        _NATIVE_INVENTORY_QUANTITY_WRITE = (
            _native_inventory_quantity_write_module, _inventory_quantity_original[0],
            _inventory_quantity_original[1], _inventory_quantity_original[2],
            _inventory_quantity_original[3], _inventory_quantity_original)
    _inventory_quantity_original = next((row[1] for row in _inventory_quantity_records
        if type(row) is tuple and len(row) == 2 and type(row[0]) is str
        and row[0] == "build_plan"), None)
    if (type(_inventory_quantity_original) is tuple and len(_inventory_quantity_original) == 8
            and _inventory_quantity_original[5] is _inventory_quantity_namespace
            and type(_inventory_quantity_original[0]) is _InventoryFunctionType
            and _inventory_quantity_namespace.get("build_plan") is _inventory_quantity_original[0]):
        _NATIVE_INVENTORY_QUANTITY_BUILD = (
            _native_inventory_quantity_write_module, _inventory_quantity_original[0],
            _inventory_quantity_original[1], _inventory_quantity_original[2],
            _inventory_quantity_original[3], _inventory_quantity_original)
    _inventory_quantity_original = next((row[1] for row in _inventory_quantity_records
        if type(row) is tuple and len(row) == 2 and type(row[0]) is str
        and row[0] == "check_persistence"), None)
    if (type(_inventory_quantity_original) is tuple and len(_inventory_quantity_original) == 8
            and _inventory_quantity_original[5] is _inventory_quantity_namespace
            and type(_inventory_quantity_original[0]) is _InventoryFunctionType
            and _inventory_quantity_namespace.get("check_persistence") is _inventory_quantity_original[0]):
        _NATIVE_INVENTORY_QUANTITY_PERSIST = (
            _native_inventory_quantity_write_module, _inventory_quantity_original[0],
            _inventory_quantity_original[1], _inventory_quantity_original[2],
            _inventory_quantity_original[3], _inventory_quantity_original)
_NATIVE_SESSION_INVENTORY_ALIASES = tuple((name, globals()[name]) for name in (
    "present_dnd_character_section", "build_character_mechanics_projection",
    "present_character_roster", "present_character_directory",
    "build_dnd_character_read_shell_projection", "present_dnd_character_section_counts",
))
_NATIVE_FULL_INVENTORY_ALIASES = _NATIVE_SESSION_INVENTORY_ALIASES + tuple(
    (name, globals()[name]) for name in (
        "_normalize_equipment_payloads", "build_character_entry_href",
        "build_character_inventory_item_ref", "build_shared_character_item_catalog",
        "list_visible_character_page_records_for_store",
    ))
# This records stock callable identity only, never data or positive authority.
# Keep the original outside extensions so replacing a manager cannot grant
# itself preparation/read admission by replacing a companion callback too.
_NATIVE_FULL_INVENTORY_MANAGERS = WeakKeyDictionary()
_FULL_INVENTORY_MISSING = object()


def _capture_full_inventory_manager_function(function):
    if type(function) is not FunctionType:
        return None
    namespace, builtins = function.__globals__, function.__builtins__
    if type(namespace) is not dict or type(builtins) is not dict:
        return None
    names, pending = set(), [function.__code__]
    while pending:
        code = pending.pop()
        names.update(code.co_names)
        pending.extend(value for value in code.co_consts if type(value) is CodeType)
    try:
        cells = tuple((cell, cell.cell_contents) for cell in function.__closure__ or ())
    except ValueError:
        return None
    return (function, function.__code__, function.__defaults__, function.__kwdefaults__,
        tuple((function.__kwdefaults__ or {}).items()), function.__closure__, cells,
        namespace, builtins, tuple((name, name in namespace,
            namespace[name] if name in namespace else builtins.get(name, _FULL_INVENTORY_MISSING))
            for name in sorted(names)))


def _native_full_inventory_manager_builder(app):
    binding = _NATIVE_FULL_INVENTORY_MANAGERS.get(app)
    if (binding is None or not _native_full_inventory_read_policy()
            or app.extensions.get("prepared_character_inventory_manager_builder") is not binding[0]
            or any(globals().get(name) is not value for name, value in _NATIVE_FULL_INVENTORY_ALIASES)):
        return None
    for recipe in binding[1]:
        if recipe is None:
            return None
        function, code, defaults, keywords, values, closure, cells, namespace, builtins, names = recipe
        if (type(function) is not FunctionType or function.__code__ is not code
                or function.__defaults__ is not defaults or function.__kwdefaults__ is not keywords
                or function.__closure__ is not closure or function.__globals__ is not namespace
                or function.__builtins__ is not builtins):
            return None
        if keywords is not None and (len(keywords) != len(values)
                or any(key not in keywords or keywords[key] is not value for key, value in values)):
            return None
        try:
            if any(cell.cell_contents is not value for cell, value in cells):
                return None
        except ValueError:
            return None
        if any((name in namespace) is not local
               or (namespace[name] if local else builtins.get(name, _FULL_INVENTORY_MISSING)) is not value
               for name, local, value in names):
            return None
    return binding[0]


_FULL_EQUIPMENT_NAMESPACE = vars(_native_full_equipment_module)
_FULL_EQUIPMENT_SELF_RECIPES = _FULL_EQUIPMENT_NAMESPACE["_ORIGINAL_SELF_RECIPES"]
_FULL_EQUIPMENT_POLICY_RECIPE = _FULL_EQUIPMENT_NAMESPACE["_ORIGINAL_POLICY_RECIPE"]
_NATIVE_FULL_EQUIPMENT_MANAGERS = WeakKeyDictionary()
_NATIVE_FULL_EQUIPMENT_ALIASES = _NATIVE_FULL_INVENTORY_ALIASES + tuple(
    (name, globals()[name]) for name in (
        "build_record_equipment_support_lookup", "resolve_weapon_wield_mode",
        "weapon_wield_mode_label",
    ))
_FULL_EQUIPMENT_CAPTURE_RECIPE = _capture_full_equipment_recipe(_capture_full_inventory_manager_function)
_FULL_EQUIPMENT_COMPILER_RECIPES = tuple(
    (name, _capture_full_equipment_recipe(vars(_native_full_equipment_compiler).get(name)))
    for name in ("_compile_equipment", "_selected_dto", "_json_value", "_avatar_numeric_patches"))


def _native_full_equipment_manager_builder(app):
    namespace = _FULL_EQUIPMENT_NAMESPACE
    binding = _NATIVE_FULL_EQUIPMENT_MANAGERS.get(app)
    if (binding is None or vars(_native_full_equipment_module) is not namespace
            or namespace.get("_OWN_MODULE") is not _native_full_equipment_module
            or namespace.get("_OWN_NAMESPACE") is not namespace
            or _inventory_bootstrap_sys.modules.get("player_wiki.prepared_character_equipment_full") is not _native_full_equipment_module
            or vars(_inventory_bootstrap_sys.modules["player_wiki"]).get("prepared_character_equipment_full") is not _native_full_equipment_module
            or not _full_equipment_recipe_matches(_FULL_EQUIPMENT_POLICY_RECIPE, namespace.get("native_policy"))
            or any(not _full_equipment_recipe_matches(recipe, namespace.get(name))
                   for name, recipe in _FULL_EQUIPMENT_SELF_RECIPES)
            or any(not _full_equipment_recipe_matches(recipe, vars(_native_full_equipment_compiler).get(name))
                   for name, recipe in _FULL_EQUIPMENT_COMPILER_RECIPES)
            or not _full_equipment_recipe_matches(_FULL_EQUIPMENT_CAPTURE_RECIPE, _capture_full_inventory_manager_function)
            or app.extensions.get("prepared_character_equipment_manager_builder") is not binding[1]
            or any(globals().get(name) is not value for name, value in _NATIVE_FULL_EQUIPMENT_ALIASES)):
        return None
    # Compare captured closures directly; never recapture replacement callbacks.
    for recipe in binding[2]:
        if recipe is None:
            return None
        function, code, defaults, keywords, values, closure, cells, namespace, builtins, names = recipe
        if (type(function) is not FunctionType or function.__code__ is not code
                or function.__defaults__ is not defaults or function.__kwdefaults__ is not keywords
                or function.__closure__ is not closure or function.__globals__ is not namespace
                or function.__builtins__ is not builtins):
            return None
        if keywords is not None and (len(keywords) != len(values)
                or any(key not in keywords or keywords[key] is not value for key, value in values)):
            return None
        try:
            if any(cell.cell_contents is not value for cell, value in cells):
                return None
        except ValueError:
            return None
        if any((name in namespace) is not local
               or (namespace[name] if local else builtins.get(name, _FULL_INVENTORY_MISSING)) is not value
               for name, local, value in names):
            return None
    return binding[0] if _FULL_EQUIPMENT_NAMESPACE["native_policy"]() else None


# One bootstrap handoff to the actual early compiler. Missing/foreign slots or
# reloads decline instead of installing a new claim of native ownership.
if "_FULL_EQUIPMENT_HANDOFF_SEEN" not in globals():
    _FULL_EQUIPMENT_HANDOFF_SEEN = True
    _FULL_EQUIPMENT_HANDOFF = None
    _full_equipment_compiler_namespace = vars(_native_full_equipment_compiler)
    if (_inventory_bootstrap_sys.modules.get("player_wiki.prepared_character_compiler") is _native_full_equipment_compiler
            and _full_equipment_compiler_namespace.get("_INVENTORY_APP_NAMESPACE") is globals()
            and _full_equipment_compiler_namespace.get("_FULL_EQUIPMENT_APP_BINDING") is None
            and _full_equipment_compiler_namespace.get("_FULL_EQUIPMENT_HELPER_NAMESPACE") is _FULL_EQUIPMENT_NAMESPACE
            and _full_equipment_compiler_namespace.get("_FULL_EQUIPMENT_MODULE") is _native_full_equipment_compiler):
        _FULL_EQUIPMENT_HANDOFF = (_native_full_equipment_manager_builder,
            _capture_full_equipment_recipe(_native_full_equipment_manager_builder))
        _full_equipment_compiler_namespace["_FULL_EQUIPMENT_APP_BINDING"] = _FULL_EQUIPMENT_HANDOFF


_NATIVE_SESSION_ROSTER_RECIPES = tuple(
    (name, getattr(_native_session_roster_presenter, name))
    for name in (
        "present_character_roster", "_present_character_roster_card",
        "present_character_directory", "present_character_definition_directory",
        "profile_class_level_text", "summarize_resource_value",
        "hit_dice_summary_from_state", "build_character_mechanics_projection",
        "is_dnd_5e_system",
    )
)

# Session shell/count sharing must retain both app and module-local aliases.
_NATIVE_SESSION_SHELL_COUNTS_ALIASES = tuple((name, globals()[name]) for name in (
    "build_dnd_character_read_shell_projection", "present_dnd_character_section_counts",
    "build_character_mechanics_projection", "_build_session_equipment_shell_counts",
    "_ordinary_session_equipment_shell_counts", "selected_character_read_context",
))

# Fixed provider aliases captured at module import, before a caller can amend
# native classes and then construct an app. No receiver or callback runs here.
_NATIVE_CHECKED_HP_PROVIDER_METHODS = tuple(
    (kind, name, declaration, function, function.__code__, function.__defaults__,
     function.__kwdefaults__, tuple((function.__kwdefaults__ or {}).items()),
     function.__closure__, tuple((cell, cell.cell_contents) for cell in function.__closure__ or ()))
    for kind, names in ((CharacterRepository,
                        ("get_combat_seed_character", "_load_character", "is_character_visible")),
                       (RepositoryStore, ("get", "refresh_from_database")))
    for name in names for declaration in (vars(kind)[name],)
    for function in (declaration.__func__ if type(declaration) is staticmethod else declaration,)
)
_NATIVE_PLAY_LINKED_SEED_RECIPE = _capture_function_recipe(
    CharacterRepository.get_committed_play_combat_seed_character,
)
_NATIVE_PLAY_STATE_READ_RECIPES = tuple(
    (name, _capture_function_recipe(vars(CharacterStateStore)[name]))
    for name in ("get_state", "_map_state")
)


from .session_models import (
    SESSION_ARTICLE_SOURCE_KIND_PAGE,
    SESSION_ARTICLE_SOURCE_KIND_SYSTEMS,
    build_session_article_page_source_ref,
    build_session_article_systems_source_ref,
    parse_session_article_source_ref,
)
from .session_presenter import (
    retain_session_article_draft,
    present_session_dm_passive_score_rows,
    present_session_articles,
    present_session_log_summaries,
    present_session_messages,
    present_session_record,
)
from .session_source_presenter import (
    LEGACY_WIKI_IMAGE_OMISSION_NOTICE,
    get_pullable_session_wiki_article_payload,
    get_pullable_session_systems_entry as get_shared_pullable_session_systems_entry,
    get_pullable_session_wiki_page_record as get_shared_pullable_session_wiki_page_record,
)
from .systems_importer import SUPPORTED_ENTRY_TYPES
from .systems_labels import (
    SYSTEMS_ENTRY_TYPE_LABELS,
    SYSTEMS_SOURCE_INDEX_HIDDEN_ENTRY_TYPES,
    systems_entry_type_choice_labels,
    systems_entry_type_label,
    systems_entry_type_sort_key,
    systems_source_browse_intro,
)
from .systems_access import (
    filter_accessible_systems_entries as filter_shared_accessible_systems_entries,
    list_accessible_campaign_source_entries as list_shared_accessible_campaign_source_entries,
)
from .systems_service import LICENSE_CLASS_LABELS, SystemsPolicyValidationError, SystemsService
from .systems_store import SystemsStore
from .source_health import (
    SOURCE_HEALTH_BROWSER_ADAPTER_ROSTER,
    SOURCE_HEALTH_BROWSER_ERROR_MAX_BYTES,
    SOURCE_HEALTH_BROWSER_REQUEST_TARGET_MAX_BYTES,
    SOURCE_HEALTH_BROWSER_SUCCESS_MAX_BYTES,
    SourceHealthBrowserCursorCodec,
    SourceHealthCursorError,
    SourceHealthDenied,
    SourceHealthService,
)
from .source_health_snapshots import (
    SourceHealthSnapshotContext,
    SourceHealthSnapshotService,
    SourceHealthSnapshotUnavailable,
    unavailable_source_health_view,
    validate_source_health_view,
)
from .live_presenter import (
    build_combat_live_view_token as build_shared_combat_live_view_token,
    build_combat_poll_settings,
    build_session_live_view_token as build_shared_session_live_view_token,
    build_session_poll_settings,
    build_unchanged_live_payload,
    normalize_session_subpage,
    parse_live_detail_state_token_header as parse_shared_live_detail_state_token_header,
    should_short_circuit_live_response as should_short_circuit_shared_live_response,
    should_skip_selected_combatant_detail_render,
)
from .system_policy import (
    CHARACTER_ADVANCEMENT_LANE_XIANXIA_CULTIVATION,
    CHARACTER_ROUTE_LANE_DND5E,
    CHARACTER_ROUTE_LANE_XIANXIA,
    DND5E_CHARACTER_SPELLCASTING_TOOLS_UNSUPPORTED_MESSAGE,
    NATIVE_CHARACTER_TOOLS_UNSUPPORTED_MESSAGE,
    character_advancement_lane,
    character_advancement_unsupported_message,
    native_character_create_lane,
    native_character_create_unsupported_message,
    supports_character_controls_routes,
    supports_character_read_routes,
    supports_character_session_routes,
    supports_combat_tracker,
    supports_dnd5e_character_spellcasting_tools,
    supports_dnd5e_statblock_upload,
    is_dnd_5e_system,
    is_xianxia_system,
    supports_native_character_advancement,
    supports_native_character_create,
    supports_native_character_tools,
)
from .version import build_app_metadata

SESSION_ARTICLE_FORM_MODES = {"manual", "upload", "wiki"}
DM_CONTENT_SUBPAGE_LABELS = {
    "statblocks": "Statblocks",
    "player-wiki": "Player Wiki",
    "systems": "Systems",
    "staged-articles": "Staged Articles",
    "conditions": "Conditions",
}
CHARACTER_READ_SUBPAGE_LABELS = {
    "quick": "Quick Reference",
    "spellcasting": "Spellcasting",
    "features": "Features",
    "equipment": "Equipment",
    "inventory": "Inventory",
    "personal": "Personal",
    "portrait": "Portrait",
    "notes": "Notes",
}
CHARACTER_CONTROLS_SUBPAGE_LABELS = {
    "controls": "Controls",
}
SESSION_CHARACTER_SECTION_ALIASES = {
    normalize_lookup("overview"): "overview",
    normalize_lookup("quick"): "overview",
    normalize_lookup("quick reference"): "overview",
    normalize_lookup("spells"): "spells",
    normalize_lookup("spell"): "spells",
    normalize_lookup("spellcasting"): "spells",
    normalize_lookup("resources"): "resources",
    normalize_lookup("resource"): "resources",
    normalize_lookup("features"): "features",
    normalize_lookup("feature"): "features",
    normalize_lookup("equipment"): "equipment",
    normalize_lookup("inventory"): "inventory",
    normalize_lookup("abilities and skills"): "abilities_skills",
    normalize_lookup("abilities & skills"): "abilities_skills",
    normalize_lookup("abilities_skills"): "abilities_skills",
    normalize_lookup("ability scores"): "abilities_skills",
    normalize_lookup("skills"): "abilities_skills",
    normalize_lookup("notes"): "notes",
    normalize_lookup("personal"): "personal",
}
XIANXIA_SESSION_CHARACTER_SECTION_ALIASES = {
    normalize_lookup("overview"): "quick",
    normalize_lookup("quick"): "quick",
    normalize_lookup("quick reference"): "quick",
    normalize_lookup("martial arts"): "martial_arts",
    normalize_lookup("martial_arts"): "martial_arts",
    normalize_lookup("techniques"): "techniques",
    normalize_lookup("technique"): "techniques",
    normalize_lookup("resources"): "resources",
    normalize_lookup("resource"): "resources",
    normalize_lookup("skills"): "skills",
    normalize_lookup("abilities and skills"): "skills",
    normalize_lookup("abilities & skills"): "skills",
    normalize_lookup("abilities_skills"): "skills",
    normalize_lookup("equipment"): "equipment",
    normalize_lookup("inventory"): "inventory",
    normalize_lookup("notes"): "notes",
    normalize_lookup("personal"): "personal",
}
SESSION_CHARACTER_FULL_SHEET_PAGE_MAP = {
    "overview": ("quick", "#character-quick-overview"),
    "spells": ("spellcasting", ""),
    "resources": ("quick", "#character-quick-resources"),
    "features": ("features", ""),
    "equipment": ("equipment", ""),
    "inventory": ("inventory", ""),
    "abilities_skills": ("quick", "#character-quick-abilities-skills"),
    "notes": ("notes", ""),
    "personal": ("personal", ""),
}
CHARACTER_READ_TO_SESSION_CHARACTER_PAGE_MAP = {
    "quick": "overview",
    "spellcasting": "spells",
    "features": "features",
    "equipment": "equipment",
    "inventory": "inventory",
    "personal": "personal",
    "notes": "notes",
    "controls": "overview",
}
COMBAT_AND_SESSION_COMBAT_SUMMARY = (
    "turn-by-turn movement, action economy, conditions, and turn order while the combat encounter is active"
)
SESSION_CHARACTER_PERSONAL_EDIT_BLOCK_MESSAGE = "Personal details are edited outside Session Character."
SESSION_CHARACTER_ADVANCED_PERSONAL_EDIT_BLOCK_MESSAGE = (
    "Physical description and background are edited in Advanced Editor."
)
COMBAT_SUBPAGE_LABELS = {
    "combat": "Combat",
    "character": "Character",
    "status": "DM status",
    "dm": "Encounter controls",
}
COMBAT_SOURCE_LABELS = {
    COMBAT_SOURCE_KIND_CHARACTER: "Character",
    COMBAT_SOURCE_KIND_MANUAL_NPC: "Manual NPC",
    COMBAT_SOURCE_KIND_DM_STATBLOCK: "DM Content",
    COMBAT_SOURCE_KIND_SYSTEMS_MONSTER: "Systems",
}
COMBAT_NPC_WORKSPACE_SECTION_LABELS = {
    "reference": "Reference",
    "actions": "Actions",
    "bonus_actions": "Bonus Actions",
    "reactions": "Reactions",
    "legendary_actions": "Legendary Actions",
    "lair_actions": "Lair Actions",
    "traits": "Traits",
    "resources": "Resources",
    "abilities_skills": "Abilities and Skills",
}
COMBAT_NPC_WORKSPACE_SECTION_ORDER = tuple(COMBAT_NPC_WORKSPACE_SECTION_LABELS.keys())
COMBAT_NPC_WORKSPACE_SECTION_EMPTY_MESSAGES = {
    "reference": "No source-backed reference detail is recorded for this combatant.",
    "actions": "No source-backed actions are recorded for this combatant.",
    "bonus_actions": "No bonus actions are recorded for this combatant.",
    "reactions": "No reactions are recorded for this combatant.",
    "legendary_actions": "No legendary actions are recorded for this combatant.",
    "lair_actions": "No lair actions are recorded for this combatant.",
    "traits": "No source-backed traits are recorded for this combatant.",
    "resources": "No source-backed resources are recorded for this combatant.",
    "abilities_skills": "No ability or skill detail is recorded for this combatant.",
}
COMBAT_NPC_WORKSPACE_SECTION_HEADING_ALIASES = {
    normalize_lookup("reference"): "reference",
    normalize_lookup("action"): "actions",
    normalize_lookup("actions"): "actions",
    normalize_lookup("bonus action"): "bonus_actions",
    normalize_lookup("bonus actions"): "bonus_actions",
    normalize_lookup("reaction"): "reactions",
    normalize_lookup("reactions"): "reactions",
    normalize_lookup("legendary action"): "legendary_actions",
    normalize_lookup("legendary actions"): "legendary_actions",
    normalize_lookup("lair action"): "lair_actions",
    normalize_lookup("lair actions"): "lair_actions",
    normalize_lookup("trait"): "traits",
    normalize_lookup("traits"): "traits",
    normalize_lookup("resource"): "resources",
    normalize_lookup("resources"): "resources",
    normalize_lookup("abilities and skills"): "abilities_skills",
    normalize_lookup("abilities & skills"): "abilities_skills",
    normalize_lookup("ability scores"): "abilities_skills",
    normalize_lookup("skills"): "abilities_skills",
    normalize_lookup("saving throws"): "abilities_skills",
}
COMBAT_NPC_WORKSPACE_SECTION_ENTRY_ALIASES = {
    normalize_lookup("at-a-glance"): "reference",
    normalize_lookup("statblock"): "reference",
    normalize_lookup("tactics"): "reference",
    normalize_lookup("scaling notes"): "reference",
    normalize_lookup("scaling note"): "reference",
    normalize_lookup("notes"): "reference",
    normalize_lookup("note"): "reference",
    normalize_lookup("changeling"): "reference",
}
COMBAT_NPC_ABILITY_LABELS = {
    "str": "Strength",
    "dex": "Dexterity",
    "con": "Constitution",
    "int": "Intelligence",
    "wis": "Wisdom",
    "cha": "Charisma",
}
COMBAT_NPC_ABILITY_ORDER = tuple(COMBAT_NPC_ABILITY_LABELS.keys())
COMBAT_NPC_HTML_HEADING_PATTERN = re.compile(
    r"<h(?P<level>[1-6])\b[^>]*>(?P<title>.*?)</h(?P=level)>",
    re.IGNORECASE | re.DOTALL,
)
COMBAT_NPC_HTML_TAG_PATTERN = re.compile(r"<[^>]+>")
COMBAT_NPC_STATBLOCK_ABILITY_PATTERN = re.compile(
    r"(?i)\b(?P<key>STR|DEX|CON|INT|WIS|CHA)\s+(?P<score>\d+)(?:\s*\((?P<modifier>[+-]?\d+)\))?"
)
COMBAT_NPC_WORKSPACE_ENTRY_HEADING_WITH_SUFFIX_PATTERN = re.compile(
    r"(?i)^(?P<name>.+?)\s*\(.*\)\s*$"
)
BUILDER_RELEVANT_CAMPAIGN_SECTIONS = frozenset(
    {
        CAMPAIGN_MECHANICS_SECTION,
        CAMPAIGN_ITEMS_SECTION,
    }
)
@contextmanager
def _combat_live_fragment_scope():
    """Omit document-only loading media while assembling Combat fragments."""
    missing = object()
    previous = getattr(g, "_combat_live_fragment_rendering", missing)
    g._combat_live_fragment_rendering = True
    try:
        yield
    finally:
        if previous is missing:
            g.pop("_combat_live_fragment_rendering", None)
        else:
            g._combat_live_fragment_rendering = previous


def normalize_session_article_form_mode(value: str) -> str:
    normalized = (value or "").strip().lower()
    if normalized in SESSION_ARTICLE_FORM_MODES:
        return normalized
    return "manual"


def normalize_dm_content_subpage(value: str, *, allow_default: bool = False) -> str:
    normalized = (value or "").strip().lower().replace("_", "-")
    if not normalized:
        return "statblocks" if allow_default else ""

    aliases = {
        "player-wiki": "player-wiki",
        "playerwiki": "player-wiki",
        "wiki": "player-wiki",
        "wiki-pages": "player-wiki",
        "player-wiki-pages": "player-wiki",
        "pages": "player-wiki",
        "system": "systems",
        "systems": "systems",
        "systems-management": "systems",
        "systems-settings": "systems",
        "source-management": "systems",
        "statblock": "statblocks",
        "statblocks": "statblocks",
        "staged-article": "staged-articles",
        "staged-articles": "staged-articles",
        "stagedarticles": "staged-articles",
        "condition": "conditions",
        "conditions": "conditions",
    }
    return aliases.get(normalized, "")


def build_dm_statblock_subsection_groups(statblocks) -> tuple[list[object], list[dict[str, object]]]:
    top_level_statblocks = []
    subsection_map = defaultdict(list)
    for statblock in statblocks:
        normalized_subsection = str(getattr(statblock, "subsection", "") or "").strip()
        if normalized_subsection:
            subsection_map[normalized_subsection].append(statblock)
            continue
        top_level_statblocks.append(statblock)

    top_level_statblocks.sort(key=lambda statblock: (statblock.title.lower(), statblock.id))
    subsection_groups = []
    for subsection_name in sorted(
        subsection_map,
        key=lambda subsection_name: subsection_sort_key("Statblocks", subsection_name),
    ):
        subsection_groups.append(
            {
                "name": subsection_name,
                "statblocks": sorted(
                    subsection_map[subsection_name],
                    key=lambda statblock: (statblock.title.lower(), statblock.id),
                ),
            }
        )
    return top_level_statblocks, subsection_groups


def normalize_dm_player_wiki_int(value: str, *, field_label: str, default: int = 0) -> int:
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


def build_dm_custom_systems_entry_type_choices(*, library_slug: str = "") -> list[dict[str, str]]:
    entry_type_labels = systems_entry_type_choice_labels(library_slug)
    return [
        {
            "value": entry_type,
            "label": entry_type_labels.get(entry_type, systems_entry_type_label(entry_type)),
        }
        for entry_type in sorted(entry_type_labels, key=systems_entry_type_sort_key)
    ]


def build_systems_import_entry_type_choices() -> list[dict[str, str]]:
    return [
        {
            "value": entry_type,
            "label": SYSTEMS_ENTRY_TYPE_LABELS.get(entry_type, entry_type.replace("_", " ").title()),
        }
        for entry_type in sorted(SUPPORTED_ENTRY_TYPES, key=systems_entry_type_sort_key)
    ]


def build_systems_import_form(form_data=None) -> dict[str, object]:
    selected_source_ids: list[str] = []
    selected_entry_types: list[str] = []
    import_version = ""
    if form_data is not None:
        if hasattr(form_data, "getlist"):
            selected_source_ids = [
                str(value or "").strip().upper()
                for value in form_data.getlist("source_ids")
                if str(value or "").strip()
            ]
            selected_entry_types = [
                str(value or "").strip().lower()
                for value in form_data.getlist("entry_types")
                if str(value or "").strip()
            ]
        import_version = str(form_data.get("import_version") or "").strip()

    return {
        "source_ids": selected_source_ids,
        "entry_types": selected_entry_types,
        "import_version": import_version,
    }


def build_dm_custom_systems_entry_form(
    *,
    entry=None,
    form_data=None,
    visibility: str = "players",
) -> dict[str, str]:
    from .systems_spell_authoring import spell_profile_for_editor
    data = form_data if form_data is not None else {}
    if data:
        higher = data.get("custom_entry_spell_higher_level_markdown")
        if higher is None and entry is not None:
            higher = dict(entry.metadata or {}).get("spell_higher_level_markdown", "")
        return {
            "title": str(data.get("custom_entry_title") or ""),
            "slug_leaf": str(data.get("custom_entry_slug") or ""),
            "entry_type": str(data.get("custom_entry_type") or "rule"),
            "visibility": str(data.get("custom_entry_visibility") or "players"),
            "provenance": str(data.get("custom_entry_provenance") or ""),
            "search_metadata": str(data.get("custom_entry_search_metadata") or ""),
            "body_markdown": str(data.get("custom_entry_body_markdown") or ""),
            "spell_profile_json": str(data.get("custom_entry_spell_profile") or ""),
            "spell_higher_level_markdown": str(higher or ""),
        }
    if entry is not None:
        metadata = dict(entry.metadata or {})
        body = dict(entry.body or {})
        return {
            "title": entry.title,
            "slug_leaf": entry.slug,
            "entry_type": entry.entry_type,
            "visibility": visibility,
            "provenance": str(metadata.get("provenance") or entry.source_path or ""),
            "search_metadata": str(metadata.get("search_metadata") or ""),
            "body_markdown": str(body.get("markdown") or metadata.get("body_markdown") or ""),
            "spell_profile_json": json.dumps(spell_profile_for_editor(entry), indent=2, sort_keys=True) if spell_profile_for_editor(entry) else "",
            "spell_higher_level_markdown": str(metadata.get("spell_higher_level_markdown") or ""),
        }
    return {
        "title": "",
        "slug_leaf": "",
        "entry_type": "rule",
        "visibility": visibility,
        "provenance": "",
        "search_metadata": "",
        "body_markdown": "",
        "spell_profile_json": "",
        "spell_higher_level_markdown": "",
    }


def custom_systems_entry_dom_id(entry) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]+", "-", str(entry.slug or entry.id)).strip("-") or "custom-entry"


def get_character_read_subpage_labels(
    *,
    include_spellcasting: bool = False,
    include_controls: bool = False,
    xianxia_read: dict[str, object] | None = None,
) -> dict[str, str]:
    if xianxia_read:
        xianxia_labels: dict[str, str] = {}
        for subpage in list(xianxia_read.get("subpages") or []):
            if not isinstance(subpage, dict):
                continue
            slug = str(subpage.get("slug") or "").strip()
            label = str(subpage.get("label") or "").strip()
            if not slug or not label:
                continue
            if slug == "controls" and not include_controls:
                continue
            xianxia_labels[slug] = label
        if xianxia_labels:
            return xianxia_labels

    labels = {
        "quick": CHARACTER_READ_SUBPAGE_LABELS["quick"],
    }
    if include_spellcasting:
        labels["spellcasting"] = CHARACTER_READ_SUBPAGE_LABELS["spellcasting"]
    labels.update(
        {
            "features": CHARACTER_READ_SUBPAGE_LABELS["features"],
            "equipment": CHARACTER_READ_SUBPAGE_LABELS["equipment"],
            "inventory": CHARACTER_READ_SUBPAGE_LABELS["inventory"],
            "personal": CHARACTER_READ_SUBPAGE_LABELS["personal"],
            "portrait": CHARACTER_READ_SUBPAGE_LABELS["portrait"],
            "notes": CHARACTER_READ_SUBPAGE_LABELS["notes"],
        }
    )
    if include_controls:
        labels.update(CHARACTER_CONTROLS_SUBPAGE_LABELS)
    return labels


def normalize_character_read_subpage(
    value: str,
    *,
    include_spellcasting: bool = False,
    include_controls: bool = False,
    xianxia_read: dict[str, object] | None = None,
) -> str:
    normalized = (value or "").strip().lower()
    if normalized in get_character_read_subpage_labels(
        include_spellcasting=include_spellcasting,
        include_controls=include_controls,
        xianxia_read=xianxia_read,
    ):
        return normalized
    return "quick"


def get_session_character_subpage_labels(
    *,
    include_spellcasting: bool = False,
    xianxia_read: dict[str, object] | None = None,
) -> dict[str, str]:
    if xianxia_read:
        return get_character_read_subpage_labels(
            include_spellcasting=False,
            include_controls=False,
            xianxia_read=xianxia_read,
        )

    labels = {
        "overview": SESSION_CHARACTER_SECTION_LABELS["overview"],
    }
    if include_spellcasting:
        labels["spells"] = SESSION_CHARACTER_SECTION_LABELS["spells"]
    labels.update(
        {
            "resources": SESSION_CHARACTER_SECTION_LABELS["resources"],
            "features": SESSION_CHARACTER_SECTION_LABELS["features"],
            "equipment": SESSION_CHARACTER_SECTION_LABELS["equipment"],
            "inventory": SESSION_CHARACTER_SECTION_LABELS["inventory"],
            "abilities_skills": SESSION_CHARACTER_SECTION_LABELS["abilities_skills"],
            "notes": SESSION_CHARACTER_SECTION_LABELS["notes"],
            "personal": SESSION_CHARACTER_SECTION_LABELS["personal"],
        }
    )
    return labels


def normalize_session_character_subpage(
    value: str,
    *,
    include_spellcasting: bool = False,
    xianxia_read: dict[str, object] | None = None,
) -> str:
    allowed_labels = get_session_character_subpage_labels(
        include_spellcasting=include_spellcasting,
        xianxia_read=xianxia_read,
    )
    normalized = normalize_lookup(value)
    if xianxia_read:
        direct_candidate = (value or "").strip().lower()
        if direct_candidate in allowed_labels:
            return direct_candidate
        candidate = XIANXIA_SESSION_CHARACTER_SECTION_ALIASES.get(normalized, "")
        if candidate in allowed_labels:
            return candidate
        return "quick"

    candidate = SESSION_CHARACTER_SECTION_ALIASES.get(normalized, "")
    if candidate in allowed_labels:
        return candidate
    return "overview"


def xianxia_read_subpage_context_for_redirect(definition) -> dict[str, object] | None:
    if not is_xianxia_system(getattr(definition, "system", "")):
        return None
    return {
        "subpages": [
            {"slug": slug, "label": label}
            for slug, label in XIANXIA_READ_SUBPAGE_LABELS
        ]
    }


def normalize_combat_return_view(value: str) -> str:
    normalized = (value or "").strip().lower()
    if normalized in {"character", "dm", "status"}:
        return normalized
    return "combat"


def normalize_combat_dm_view(value: str) -> str:
    normalized = (value or "").strip().lower()
    return "controls" if normalized == "controls" else "status"


_COMBAT_STATUS_DETAIL_HTML_CACHE_MAX_ENTRIES = 48
_COMBAT_STATUS_DETAIL_HTML_CACHE_TTL_SECONDS = 2.0
_COMBAT_STATUS_DETAIL_HTML_CACHE: OrderedDict[str, tuple[float, str]] = OrderedDict()
_COMBAT_STATUS_DETAIL_HTML_CACHE_LOCK = Lock()


def _build_combat_status_detail_cache_key(*, campaign_slug: str, detail_view: str, token: str) -> str:
    return f"{campaign_slug}|{detail_view}|{token}"


def _get_cached_combat_status_detail_html(*, campaign_slug: str, detail_view: str, token: str) -> str | None:
    if not token:
        return None
    key = _build_combat_status_detail_cache_key(
        campaign_slug=campaign_slug,
        detail_view=detail_view,
        token=token,
    )
    now = time.monotonic()
    with _COMBAT_STATUS_DETAIL_HTML_CACHE_LOCK:
        cached = _COMBAT_STATUS_DETAIL_HTML_CACHE.get(key)
        if cached is None:
            return None
        expires_at, html = cached
        if expires_at <= now:
            _COMBAT_STATUS_DETAIL_HTML_CACHE.pop(key, None)
            return None
        _COMBAT_STATUS_DETAIL_HTML_CACHE.move_to_end(key)
        return html


def _set_cached_combat_status_detail_html(*, campaign_slug: str, detail_view: str, token: str, html: str) -> None:
    if not token:
        return
    key = _build_combat_status_detail_cache_key(
        campaign_slug=campaign_slug,
        detail_view=detail_view,
        token=token,
    )
    expires_at = time.monotonic() + _COMBAT_STATUS_DETAIL_HTML_CACHE_TTL_SECONDS
    with _COMBAT_STATUS_DETAIL_HTML_CACHE_LOCK:
        _COMBAT_STATUS_DETAIL_HTML_CACHE[key] = (expires_at, html)
        _COMBAT_STATUS_DETAIL_HTML_CACHE.move_to_end(key)
        while len(_COMBAT_STATUS_DETAIL_HTML_CACHE) > _COMBAT_STATUS_DETAIL_HTML_CACHE_MAX_ENTRIES:
            _COMBAT_STATUS_DETAIL_HTML_CACHE.popitem(last=False)


def _clear_combat_status_detail_html_cache() -> None:
    with _COMBAT_STATUS_DETAIL_HTML_CACHE_LOCK:
        _COMBAT_STATUS_DETAIL_HTML_CACHE.clear()


def _build_targeted_spell_manager_catalog(
    definition,
    enabled_entries: list[object],
) -> dict[str, object]:
    """Resolve stored spells from one policy-filtered batch, failing closed on ambiguity."""
    spell_entries = [
        entry
        for entry in list(enabled_entries or [])
        if str(getattr(entry, "entry_type", "") or "").strip() == "spell"
    ]

    def _unique_index(key_builder):
        candidates_by_key: dict[str, list[object]] = defaultdict(list)
        for entry in spell_entries:
            key = str(key_builder(entry) or "").strip()
            if key:
                candidates_by_key[key].append(entry)
        return {
            key: candidates[0]
            for key, candidates in candidates_by_key.items()
            if len(candidates) == 1
        }

    by_slug = _unique_index(lambda entry: getattr(entry, "slug", ""))
    by_entry_key = _unique_index(lambda entry: getattr(entry, "entry_key", ""))
    enabled_by_title: dict[str, list[object]] = defaultdict(list)
    for entry in spell_entries:
        title_key = normalize_lookup(str(getattr(entry, "title", "") or ""))
        if title_key:
            enabled_by_title[title_key].append(entry)

    stored_spells = [
        dict(spell or {})
        for spell in list((getattr(definition, "spellcasting", {}) or {}).get("spells") or [])
        if isinstance(spell, dict)
    ]
    selected_entries: list[object] = []
    selected_keys: set[str] = set()
    for spell in stored_spells:
        systems_ref = dict(spell.get("systems_ref") or {})
        entry = None
        entry_key = str(systems_ref.get("entry_key") or "").strip()
        if entry_key:
            entry = by_entry_key.get(entry_key)
        entry_slug = str(systems_ref.get("slug") or "").strip()
        if entry is None and entry_slug:
            entry = by_slug.get(entry_slug)
        title_key = normalize_lookup(
            str(systems_ref.get("title") or spell.get("name") or "")
        )
        if entry is None and title_key:
            title_candidates = enabled_by_title.get(title_key, [])
            if len(title_candidates) == 1:
                entry = title_candidates[0]
        if entry is None:
            continue
        selected_key = str(
            getattr(entry, "entry_key", "") or getattr(entry, "slug", "") or ""
        ).strip()
        if selected_key and selected_key not in selected_keys:
            selected_keys.add(selected_key)
            selected_entries.append(entry)

    if not stored_spells and spell_entries:
        selected_entries.append(spell_entries[0])

    catalog = _build_spell_catalog(selected_entries)
    catalog["by_entry_key"] = {
        entry_key: entry
        for entry_key, entry in by_entry_key.items()
        if entry in selected_entries
    }
    catalog["by_slug"] = {
        slug: entry
        for slug, entry in by_slug.items()
        if entry in selected_entries
    }
    catalog["by_title"] = {
        title_key: candidates[0]
        for title_key, candidates in enabled_by_title.items()
        if len(candidates) == 1 and candidates[0] in selected_entries
    }
    return catalog


def _build_cached_combat_status_detail_html(
    *,
    campaign_slug: str,
    detail_view: str,
    selected_combatant_state_token: str,
    context: dict[str, object],
) -> str:
    if not selected_combatant_state_token:
        return render_template("_combat_status_detail.html", **context)

    cached_html = _get_cached_combat_status_detail_html(
        campaign_slug=campaign_slug,
        detail_view=detail_view,
        token=selected_combatant_state_token,
    )
    if cached_html is not None:
        return cached_html

    rendered_html = render_template("_combat_status_detail.html", **context)
    _set_cached_combat_status_detail_html(
        campaign_slug=campaign_slug,
        detail_view=detail_view,
        token=selected_combatant_state_token,
        html=rendered_html,
    )
    return rendered_html



def create_app() -> Flask:
    app = Flask(__name__)
    app.config.from_object(Config)
    validate_production_secret(app.config["APP_ENV"], app.config.get("SECRET_KEY"))
    app.jinja_env.filters["safe_rich_html"] = safe_rich_html

    campaign_page_store = CampaignPageStore(
        reload_enabled=app.config["RELOAD_CONTENT"],
        scan_interval_seconds=app.config["CONTENT_SCAN_INTERVAL_SECONDS"],
    )
    repository_store = RepositoryStore(
        app.config["CAMPAIGNS_DIR"],
        page_store=campaign_page_store,
        reload_enabled=app.config["RELOAD_CONTENT"],
        scan_interval_seconds=app.config["CONTENT_SCAN_INTERVAL_SECONDS"],
    )
    auth_store = AuthStore()
    character_state_store = CharacterStateStore()
    campaign_session_store = CampaignSessionStore()
    campaign_combat_store = CampaignCombatStore()
    campaign_combat_preset_store = CampaignCombatPresetStore()
    campaign_dm_content_store = CampaignDMContentStore()
    systems_store = SystemsStore()
    character_repository = CharacterRepository(app.config["CAMPAIGNS_DIR"], character_state_store)
    character_state_service = CharacterStateService(character_state_store)
    campaign_session_service = CampaignSessionService(campaign_session_store)

    def build_campaign_session_closeout_authorization_context(
        requested_campaign_slug: str,
    ) -> CampaignSessionCloseoutAuthorizationContext:
        campaign = repository_store.get().get_campaign(requested_campaign_slug)
        actor = get_authenticated_user()
        return CampaignSessionCloseoutAuthorizationContext(
            campaign_slug=campaign.slug if campaign is not None else "",
            actor_user_id=actor.id if actor is not None else None,
            can_manage_campaign_content=can_manage_campaign_content(
                requested_campaign_slug
            ),
            can_manage_session=can_manage_campaign_session(requested_campaign_slug),
            is_view_as=get_view_as_user() is not None,
            is_read_only=get_current_auth_source() == "view_as",
        )

    campaign_session_closeout_service = CampaignSessionCloseoutService(
        campaign_session_store,
        auth_store,
        authorization_adapter=build_campaign_session_closeout_authorization_context,
    )
    campaign_combat_service = CampaignCombatService(
        campaign_combat_store,
        character_repository,
        character_state_service,
        session_revision_callback=campaign_session_service.bump_live_state_revision,
        player_snapshot_sync_interval_seconds=app.config[
            "COMBAT_PLAYER_SNAPSHOT_SYNC_INTERVAL_SECONDS"
        ],
    )
    campaign_dm_content_service = CampaignDMContentService(campaign_dm_content_store)
    systems_service = SystemsService(systems_store, repository_store)
    campaign_combat_preset_source_resolver = CampaignCombatPresetSourceResolver(
        character_repository,
        campaign_dm_content_service,
        systems_service,
        character_authority_provider=character_state_service.current_authority,
    )
    campaign_combat_service.source_resolver = campaign_combat_preset_source_resolver

    def build_campaign_combat_preset_authorization_context(
        requested_campaign_slug: str,
    ) -> CampaignCombatPresetAuthorizationContext:
        campaign = repository_store.get().get_campaign(requested_campaign_slug)
        actor = get_authenticated_user()
        return CampaignCombatPresetAuthorizationContext(
            campaign_slug=campaign.slug if campaign is not None else "",
            actor_user_id=actor.id if actor is not None else None,
            can_manage_combat=can_manage_campaign_combat(requested_campaign_slug),
            combat_supported=bool(
                campaign is not None and supports_combat_tracker(campaign.system)
            ),
            can_access_systems=can_manage_campaign_systems(requested_campaign_slug),
            can_access_dm_content=can_manage_campaign_dm_content(
                requested_campaign_slug
            ),
            is_view_as=get_view_as_user() is not None,
            is_read_only=get_current_auth_source() == "view_as",
        )

    campaign_combat_preset_service = CampaignCombatPresetService(
        campaign_combat_preset_store,
        auth_store,
        combat_store=campaign_combat_store,
        authorization_adapter=build_campaign_combat_preset_authorization_context,
        source_resolver=campaign_combat_preset_source_resolver,
    )

    mechanics_impact_cursor_key = hmac.new(
        str(app.config["SECRET_KEY"]).encode("utf-8"),
        b"campaign-player-wiki/mechanics-impact-cursor/v1",
        hashlib.sha256,
    ).digest()
    mechanics_impact_browser_endpoints = frozenset(
        {
            "campaign_systems_mechanics_impact_queue",
            "campaign_systems_mechanics_impact_detail",
        }
    )

    def build_mechanics_impact_access_context(
        requested_campaign_slug: str,
    ) -> MechanicsImpactAccessContext | None:
        campaign = repository_store.get().get_campaign(requested_campaign_slug)
        if campaign is None or not can_manage_campaign_systems(requested_campaign_slug):
            return None
        effective_user = get_current_user()
        existing_systems_policy = (
            systems_store.get_campaign_policy(campaign.slug)
            if not has_request_context()
            or request.endpoint == "campaign_systems_mechanics_impact_detail"
            else None
        )
        effective_campaign_role = get_campaign_role(campaign.slug)
        library_slug = str(
            campaign.systems_library_slug or campaign.system or ""
        ).strip()
        return MechanicsImpactAccessContext(
            campaign_slug=campaign.slug,
            system_code=campaign.system,
            library_slug=library_slug,
            can_manage_systems=True,
            owner_capabilities=(
                (
                    "characters",
                    can_access_campaign_scope(requested_campaign_slug, "characters"),
                ),
                (
                    "mechanics",
                    can_manage_campaign_content(requested_campaign_slug),
                ),
                (
                    "combat",
                    can_manage_campaign_combat(requested_campaign_slug),
                ),
                (
                    "presets",
                    can_manage_campaign_combat(requested_campaign_slug)
                    and can_manage_campaign_dm_content(requested_campaign_slug),
                ),
            ),
            can_view_private=bool(
                effective_user is not None and effective_user.is_admin
            ),
            can_edit_shared_systems=bool(
                effective_user is not None
                and (
                    effective_user.is_admin
                    or (
                        effective_campaign_role == "dm"
                        and existing_systems_policy is not None
                        and existing_systems_policy.allow_dm_shared_core_entry_edits
                    )
                )
            ),
            can_manage_dm_content=can_manage_campaign_dm_content(
                requested_campaign_slug
            ),
            source_policy_defaults=tuple(
                (
                    str(source.get("source_id") or "").strip(),
                    bool(source.get("enabled")) if "enabled" in source else None,
                    str(source.get("default_visibility") or "").strip(),
                )
                for source in campaign.systems_source_defaults
                if isinstance(source, dict)
                and str(source.get("source_id") or "").strip()
            ),
        )

    def build_mechanics_impact_character_preview(
        campaign_slug: str,
        character_slug: str,
        current_entry,
        proposed_entry,
    ) -> tuple[str, str]:
        campaign = repository_store.get().get_campaign(campaign_slug)
        record = character_repository.get_combat_seed_character(
            campaign_slug, character_slug
        )
        if campaign is None or record is None:
            raise ValueError("The selected Character is unavailable for preview.")
        if systems_store.get_library(current_entry.library_slug) is None:
            raise ValueError("Systems preview data is not initialized.")
        exact_item_refs: set[tuple[str, str]] = set()
        for item in list(record.definition.equipment_catalog or []):
            if not isinstance(item, dict):
                continue
            systems_ref = item.get("systems_ref")
            if not isinstance(systems_ref, dict):
                continue
            exact_item_refs.add(
                (
                    str(systems_ref.get("entry_key") or "").strip(),
                    str(systems_ref.get("source_id") or "").strip(),
                )
            )
        if (
            current_entry.entry_key,
            current_entry.source_id,
        ) not in exact_item_refs:
            raise ValueError(
                "The selected Character does not carry this exact Systems item ref."
            )
        visible_page_records = list_visible_character_page_records_for_store(
            campaign_page_store, campaign_slug, campaign,
            include_body=True, excluded_sections={"Sessions"},
        )

        def projection_digest(entry) -> str:
            projection = build_character_mechanics_projection(
                campaign=campaign,
                definition=record.definition,
                state=record.state_record.state,
                state_revision=record.state_record.revision,
                systems_service=MechanicsImpactOverlaySystemsService(
                    systems_service, entry
                ),
                campaign_page_records=visible_page_records,
            )
            from .committed_publication import active
            if active() and is_dnd_5e_system(record.definition.system) and (
                not projection.get("source_authority_identity")
                or any(
                    warning.get("code") in {
                        "read_time_projection_failed", "transient_mechanics_projection_failed"
                    }
                    for warning in projection.get("projection_warnings") or []
                    if isinstance(warning, dict)
                )
            ):
                raise ValueError("Current Character source authority is unavailable for impact preview.")
            projected_definition = projection.get("definition")
            definition_payload = (
                projected_definition.to_dict()
                if hasattr(projected_definition, "to_dict")
                else {}
            )
            digest_payload = {
                "definition": definition_payload,
                "state": projection.get("state") or {},
                "visible_attacks": projection.get("visible_attacks") or [],
                "attack_reminders": projection.get("attack_reminders") or [],
                "defensive_rules": projection.get("defensive_rules") or [],
                "item_use_actions": projection.get("item_use_actions") or [],
                "source_authority_identity": projection.get("source_authority_identity") or "",
                "projection_warnings": projection.get("projection_warnings") or [],
            }
            return hashlib.sha256(
                json.dumps(
                    digest_payload,
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                    default=str,
                ).encode("utf-8")
            ).hexdigest()

        return projection_digest(current_entry), projection_digest(proposed_entry)

    mechanics_impact_kernel = MechanicsImpactKernel(
        store=systems_store,
        systems_service=systems_service,
        authorize=build_mechanics_impact_access_context,
        inventory_adapters={
            "characters": lambda context, continuation: (
                character_repository.list_source_health_consumers(
                    context.campaign_slug,
                    continuation=continuation,
                    limit=1,
                )
            ),
            "mechanics": lambda context, continuation: (
                campaign_page_store.list_source_health_mechanics_consumers(
                    context.campaign_slug,
                    continuation=continuation,
                    limit=1,
                )
            ),
            "combat": lambda context, continuation: (
                campaign_combat_store.list_source_health_consumers(
                    context.campaign_slug,
                    continuation=continuation,
                    limit=50,
                )
            ),
            "presets": lambda context, continuation: (
                campaign_combat_preset_store.list_source_health_consumers(
                    context.campaign_slug,
                    continuation=continuation,
                    limit=50,
                    library_slug=context.library_slug,
                    system_code=context.system_code,
                )
            ),
        },
        cursor_codec=MechanicsImpactCursorCodec(mechanics_impact_cursor_key),
        character_preview=build_mechanics_impact_character_preview,
        character_authorize=lambda campaign_slug, character_slug: (
            can_edit_character(campaign_slug, character_slug)
        ),
    )
    mechanics_impact_presenter = MechanicsImpactPresenter(mechanics_impact_kernel)
    player_wiki_reconciler = PlayerWikiReconciler(
        page_store=campaign_page_store,
        repository_store=repository_store,
        auth_store=auth_store,
    )
    character_publication_coordinator = CharacterPublicationCoordinator(
        campaigns_dir=app.config["CAMPAIGNS_DIR"],
        database_path=app.config["DB_PATH"],
        state_store=character_state_store,
        repository=character_repository,
        auth_store=auth_store,
    )
    character_update_apply_engine = CharacterUpdateApplyEngine(
        campaigns_dir=app.config["CAMPAIGNS_DIR"],
        state_store=character_state_store,
        coordinator=character_publication_coordinator,
        secret=app.config["SECRET_KEY"],
    )
    character_deletion_coordinator = CharacterDeletionCoordinator(
        campaigns_dir=app.config["CAMPAIGNS_DIR"],
        database_path=app.config["DB_PATH"],
        state_store=character_state_store,
        repository=character_repository,
        auth_store=auth_store,
    )

    app.extensions["repository_store"] = repository_store
    app.extensions["campaign_page_store"] = campaign_page_store
    app.extensions["auth_store"] = auth_store
    app.extensions["character_state_store"] = character_state_store
    app.extensions["campaign_session_store"] = campaign_session_store
    app.extensions["campaign_combat_store"] = campaign_combat_store
    app.extensions["campaign_combat_preset_store"] = campaign_combat_preset_store
    app.extensions["campaign_dm_content_store"] = campaign_dm_content_store
    app.extensions["systems_store"] = systems_store
    app.extensions["character_repository"] = character_repository
    app.extensions["character_update_apply_engine"] = character_update_apply_engine
    app.extensions["character_state_service"] = character_state_service
    app.extensions["campaign_session_service"] = campaign_session_service
    app.extensions["campaign_session_closeout_service"] = (
        campaign_session_closeout_service
    )
    app.extensions["campaign_combat_service"] = campaign_combat_service
    app.extensions["campaign_combat_preset_service"] = campaign_combat_preset_service
    app.extensions["campaign_combat_preset_source_resolver"] = (
        campaign_combat_preset_source_resolver
    )
    app.extensions["campaign_dm_content_service"] = campaign_dm_content_service
    app.extensions["systems_service"] = systems_service
    app.extensions["mechanics_impact_kernel"] = mechanics_impact_kernel
    app.extensions["mechanics_impact_presenter"] = mechanics_impact_presenter
    app.extensions["player_wiki_reconciler"] = player_wiki_reconciler
    app.extensions["character_publication_coordinator"] = (
        character_publication_coordinator
    )
    app.extensions["character_deletion_coordinator"] = character_deletion_coordinator
    app.extensions["login_throttle"] = LoginThrottle()
    register_db(app)
    register_csrf(app)

    @app.after_request
    def protect_manager_diagnostic_responses(response):
        if request.endpoint in mechanics_impact_browser_endpoints or request.endpoint in {
            "campaign_manager_tools_view",
            "campaign_session_readiness_view",
            "campaign_session_closeouts_view",
            "campaign_session_closeout_view",
            "campaign_session_closeout_open",
            "campaign_session_closeout_item_update",
            "campaign_session_closeout_complete",
            "campaign_session_closeout_reopen",
            "campaign_session_closeout_delete_session_history",
            "campaign_source_health_view",
            "character_update_preview_view",
        } or re.fullmatch(
            r"/campaigns/[^/]+/(?:manager-tools(?:/session-readiness|/session-closeouts(?:/.*)?)?|source-health|systems/mechanics-impact(?:/review)?)",
            request.path,
        ):
            response.headers["Cache-Control"] = "private, no-store"
            response.headers["Referrer-Policy"] = "no-referrer"
        return response

    register_security_headers(app)
    register_auth(app)
    register_admin(app)
    register_api(app)

    def _build_campaign_loading_media_urls(campaign_slug: str) -> list[str]:
        campaign_slug = str(campaign_slug or "").strip()
        if not campaign_slug:
            return []

        campaign = get_repository().get_campaign(campaign_slug)
        if campaign is None:
            return []

        return select_campaign_loading_image_urls(
            campaign,
            can_access_wiki=can_access_campaign_scope(campaign_slug, "wiki"),
            build_image_url=lambda _campaign, image_path: url_for(
                "campaign_asset",
                campaign_slug=_campaign.slug,
                asset_path=image_path,
            ),
            image_exists=lambda _campaign, image_path: get_campaign_asset_file(_campaign, image_path) is not None,
            max_loading_images=4,
        )

    if app.config["TRUST_PROXY"]:
        hops = app.config["PROXY_FIX_HOPS"]
        app.wsgi_app = ProxyFix(  # type: ignore[assignment]
            app.wsgi_app,
            x_for=hops,
            x_proto=hops,
            x_host=hops,
            x_port=hops,
            x_prefix=hops,
        )

    if app.config["REQUEST_TRAIL_ENABLED"] or app.config["LIVE_DIAGNOSTICS"]:
        app.logger.setLevel(logging.INFO)

    REQUEST_TRAIL_IGNORED_ENDPOINTS = {
        "campaign_asset",
        "campaign_session_article_image",
        "character_portrait_asset",
        "static",
    }
    REQUEST_TRAIL_IGNORED_PATHS = {
        "/favicon.ico",
        "/healthz",
        "/livez",
        "/readyz",
    }

    def _read_proc_status_kb(field_name: str) -> int | None:
        status_path = Path("/proc/self/status")
        if not status_path.is_file():
            return None
        try:
            for line in status_path.read_text(encoding="utf-8", errors="ignore").splitlines():
                if not line.startswith(f"{field_name}:"):
                    continue
                parts = line.split()
                if len(parts) < 2:
                    return None
                try:
                    return int(parts[1])
                except ValueError:
                    return None
        except OSError:
            return None
        return None

    _STATIC_ASSET_VERSION_CACHE: dict[
        str | tuple[int, int], tuple[tuple[int, ...], str]
    ] = {}

    def _resolve_static_asset_version(filename: str) -> str | None:
        if not filename:
            return None

        static_root = app.static_folder
        if not static_root:
            return None

        static_file = Path(static_root) / filename
        try:
            stat = static_file.stat()
        except OSError:
            return None

        device = getattr(stat, "st_dev", None)
        inode = getattr(stat, "st_ino", None)
        change_time = getattr(stat, "st_ctime_ns", None)
        modified_time = getattr(stat, "st_mtime_ns", None)
        size = getattr(stat, "st_size", None)
        if (
            type(device) is int and device > 0
            and type(inode) is int and inode > 0
            and type(change_time) is int and change_time > 0
            and type(modified_time) is int
            and type(size) is int and size >= 0
        ):
            cache_key = (device, inode)
            signature = (modified_time, size, change_time)
        else:
            cache_key = str(static_file.resolve())
            signature = None

        cached = _STATIC_ASSET_VERSION_CACHE.get(cache_key)
        if cached is not None:
            if signature is None:
                signature = (int(stat.st_mtime_ns), stat.st_size)
            cached_signature, cached_version = cached
            if cached_signature == signature:
                return cached_version

        try:
            payload = static_file.read_bytes()
        except OSError:
            return None

        digest = hashlib.sha1(payload).hexdigest()[:16]
        if signature is None:
            signature = (int(stat.st_mtime_ns), stat.st_size)
        _STATIC_ASSET_VERSION_CACHE[cache_key] = (signature, digest)
        if len(_STATIC_ASSET_VERSION_CACHE) > 16:
            _STATIC_ASSET_VERSION_CACHE.clear()
        return digest

    def _build_static_asset_url(filename: str) -> str:
        version = _resolve_static_asset_version(filename)
        if version:
            return url_for("static", filename=filename, v=version)
        return url_for("static", filename=filename)

    def _build_stylesheet_url(filename: str = "styles.css") -> str:
        return _build_static_asset_url(filename)

    def _is_versioned_static_asset_request() -> bool:
        if request.endpoint != "static":
            return False
        filename = str((request.view_args or {}).get("filename") or "")
        if not filename or Path(filename).suffix.lower() not in {".css", ".js"}:
            return False
        supplied_versions = request.args.getlist("v")
        if len(supplied_versions) != 1 or not supplied_versions[0]:
            return False
        current_version = _resolve_static_asset_version(filename)
        return current_version is not None and supplied_versions[0] == current_version

    def _strip_cookie_vary_header(response):
        vary_header = response.headers.get("Vary")
        if not vary_header:
            return
        vary_headers = [
            token.strip()
            for token in vary_header.split(",")
            if token.strip().lower() != "cookie"
        ]
        if vary_headers:
            response.headers["Vary"] = ", ".join(vary_headers)
            return
        response.headers.pop("Vary", None)

    def current_request_duration_ms() -> float:
        request_started_at = getattr(g, "request_started_at", None)
        if not isinstance(request_started_at, float):
            return 0.0
        return max(0.0, (time.perf_counter() - request_started_at) * 1000)

    def should_log_request_trail() -> bool:
        if not app.config["REQUEST_TRAIL_ENABLED"]:
            return False
        if request.method == "OPTIONS":
            return False
        path = str(request.path or "").strip()
        if not path or path in REQUEST_TRAIL_IGNORED_PATHS or path.startswith("/static/"):
            return False
        endpoint = str(request.endpoint or "").strip()
        if endpoint in REQUEST_TRAIL_IGNORED_ENDPOINTS:
            return False
        return True

    def build_request_trail_payload(
        *,
        response=None,
        request_time_ms: float | None = None,
        exception: BaseException | None = None,
    ) -> dict[str, object]:
        query_metrics = get_db_query_metrics()
        payload: dict[str, object] = {
            "request_id": str(getattr(g, "request_trail_id", "") or ""),
            "method": request.method,
            "endpoint": str(request.endpoint or ""),
            # Admission/completion of the dedicated writer, not a commit claim:
            # interpret alongside status, write/commit and rollback metrics.
            "prepared_character_write": getattr(g, "prepared_character_write", False) is True,
            # Bounded branch diagnosis, not a commit or authority claim.
            "prepared_inventory_quantity_reason": (
                getattr(g, "prepared_inventory_quantity_reason", "")
                if getattr(g, "prepared_inventory_quantity_reason", "") in {
                    "request_unsupported", "current_constraints_unavailable", "plan_unavailable",
                    "revision_changed", "state_changed", "target_unsupported", "entered", "consumed"}
                else ""),
            # Branch admission only; status and the closing freshness result
            # distinguish a delivered display from a concurrent refusal.
            "prepared_equipment_dependency": getattr(g, "prepared_equipment_dependency_admitted", False) is True,
            "prepared_full_equipment": getattr(g, "prepared_full_equipment_admitted", False) is True,
            "session_equipment_shell_counts_combined": getattr(g, "session_equipment_shell_counts_combined", False) is True,
            "session_inventory_shell_counts_combined": getattr(g, "session_inventory_shell_counts_combined", False) is True,
            "session_roster_prepared_cards": int(getattr(g, "session_roster_prepared_cards", 0)),
            "session_roster_native_cards": int(getattr(g, "session_roster_native_cards", 0)),
            "query_count": int(query_metrics["query_count"] or 0),
            "query_time_ms": round(float(query_metrics["query_time_ms"] or 0.0), 2),
            "write_count": int(query_metrics["write_count"] or 0),
            "write_time_ms": round(float(query_metrics["write_time_ms"] or 0.0), 2),
            "commit_count": int(query_metrics["commit_count"] or 0),
            "commit_time_ms": round(float(query_metrics["commit_time_ms"] or 0.0), 2),
            "rollback_count": int(query_metrics["rollback_count"] or 0),
            "rollback_time_ms": round(float(query_metrics["rollback_time_ms"] or 0.0), 2),
        }
        if request.content_length is not None:
            payload["content_length"] = int(request.content_length)
        if request_time_ms is not None:
            payload["request_time_ms"] = round(max(0.0, request_time_ms), 2)
        if response is not None:
            payload["status_code"] = int(response.status_code or 0)
            response_bytes = response.calculate_content_length()
            if response_bytes is not None:
                payload["response_bytes"] = int(response_bytes)
        process_rss_kb = _read_proc_status_kb("VmRSS")
        if process_rss_kb is not None:
            payload["process_rss_kb"] = process_rss_kb
        process_hwm_kb = _read_proc_status_kb("VmHWM")
        if process_hwm_kb is not None:
            payload["process_hwm_kb"] = process_hwm_kb
        if exception is not None:
            payload["exception_type"] = type(exception).__name__
        return payload

    @app.before_request
    def initialize_request_diagnostics():
        reset_db_query_metrics()
        request_started_at = time.perf_counter()
        g.incident_started_at = request_started_at
        try:
            g.incident_request_id = secrets.token_hex(12)
        except Exception:
            pass
        g.request_started_at = request_started_at
        g.live_request_started_at = request_started_at
        initialize_character_read_diagnostics(request_started_at=request_started_at)
        g.request_trail_id = secrets.token_hex(6)
        g.request_trail_should_log = should_log_request_trail()
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            emit_incident("request_start", operation="http_mutation")
        if getattr(g, "request_trail_should_log", False):
            app.logger.info(
                "request_trail_start %s",
                json.dumps(build_request_trail_payload(), sort_keys=True),
            )
        return None

    @app.before_request
    def enforce_request_content_envelope():
        if (
            "CONTENT_LENGTH" not in request.environ
            and request.environ.get("wsgi.input_terminated") is True
        ):
            request_body_spool = buffer_terminated_request_body(
                request.environ,
                max_content_length=int(app.config["MAX_CONTENT_LENGTH"]),
            )
            g.request_body_spool = request_body_spool
            request.__dict__.pop("content_length", None)

        # Declared bodies stay streaming. Accessing the guarded Werkzeug stream
        # performs their Content-Length check without consuming valid data.
        _ = request.stream
        return None

    def should_skip_request_recovery() -> bool:
        return (
            request.path in REQUEST_TRAIL_IGNORED_PATHS
            or request.endpoint in mechanics_impact_browser_endpoints
            or request.endpoint == "static"
        )

    @app.before_request
    def recover_player_wiki_publications():
        if should_skip_request_recovery():
            return None
        try:
            outcome = player_wiki_reconciler.recover_pending(limit=8)
        except Exception as exc:
            emit_incident(
                "operation_outcome", operation="wiki_recovery",
                decision="uncertain", reason="error",
            )
            app.logger.warning(
                "player_wiki_recovery_failed exception_type=%s",
                type(exc).__name__,
            )
            return None
        if outcome["conflict"] or outcome["pending"]:
            app.logger.warning(
                "player_wiki_recovery_attention conflict=%d pending=%d",
                outcome["conflict"],
                outcome["pending"],
            )
        return None

    def request_character_recovery_runtime_state_lease():
        retained_runtime_state_lease = app.extensions.get("runtime_state_lease")
        if retained_runtime_state_lease is not None:
            return retained_runtime_state_lease
        if getattr(g, "_character_recovery_runtime_state_lease_failed", False):
            return None
        request_runtime_state_lease = getattr(
            g,
            "_character_recovery_runtime_state_lease",
            None,
        )
        if request_runtime_state_lease is None:
            try:
                request_runtime_state_lease = acquire_runtime_state_lease(
                    Path(app.config["DB_PATH"])
                )
            except Exception as exc:
                g._character_recovery_runtime_state_lease_failed = True
                app.logger.warning(
                    "character_recovery_lease_acquire_failed exception_type=%s",
                    type(exc).__name__,
                )
                return None
            g._character_recovery_runtime_state_lease = request_runtime_state_lease
        return request_runtime_state_lease

    def release_request_character_recovery_runtime_state_lease() -> None:
        request_runtime_state_lease = g.pop(
            "_character_recovery_runtime_state_lease",
            None,
        )
        if request_runtime_state_lease is None:
            return
        try:
            request_runtime_state_lease.close()
        except Exception as exc:
            app.logger.warning(
                "character_recovery_lease_close_failed exception_type=%s",
                type(exc).__name__,
            )

    @app.before_request
    def recover_character_publications():
        if should_skip_request_recovery():
            return None
        try:
            outcome = character_publication_coordinator.recover_pending(
                limit=8,
                runtime_state_lease_provider=(
                    request_character_recovery_runtime_state_lease
                ),
            )
        except Exception as exc:
            app.logger.warning(
                "character_publication_recovery_failed exception_type=%s",
                type(exc).__name__,
            )
            return None
        if outcome["conflict"] or outcome["pending"]:
            app.logger.warning(
                "character_publication_recovery_attention conflict=%d pending=%d",
                outcome["conflict"],
                outcome["pending"],
            )
        return None

    @app.before_request
    def recover_character_deletions():
        if should_skip_request_recovery():
            return None
        try:
            try:
                outcome = character_deletion_coordinator.recover_pending(
                    limit=8,
                    runtime_state_lease_provider=(
                        request_character_recovery_runtime_state_lease
                    ),
                )
            except Exception as exc:
                app.logger.warning(
                    "character_deletion_recovery_failed exception_type=%s",
                    type(exc).__name__,
                )
                return None
            if outcome["conflict"] or outcome["pending"]:
                app.logger.warning(
                    "character_deletion_recovery_attention conflict=%d pending=%d",
                    outcome["conflict"],
                    outcome["pending"],
                )
        finally:
            release_request_character_recovery_runtime_state_lease()
        return None

    @app.teardown_request
    def close_request_character_recovery_runtime_state_lease(_error):
        release_request_character_recovery_runtime_state_lease()
        return None

    @app.teardown_request
    def cleanup_request_rich_text_state(_error):
        for cleanup in (
            cleanup_request_campaign_markdown_resources,
            cleanup_request_rich_text_resources,
        ):
            try:
                cleanup()
            except Exception as exc:
                app.logger.warning(
                    "rich_text_request_cleanup_failed exception_type=%s",
                    type(exc).__name__,
                )
        return None

    def close_request_body_spool() -> None:
        request_body_spool = g.pop("request_body_spool", None)
        if request_body_spool is not None:
            request_body_spool.close()

    before_request_chain = app.before_request_funcs.setdefault(None, [])
    @app.before_request
    def acquire_fly_sync_request_gate():
        # Fly's health checks are read-only and must stay available during capture.
        if request.method in {"GET", "HEAD"} and request.path in {
            "/livez", "/readyz", "/healthz"
        }:
            return None
        try:
            g.fly_sync_capture_lease = acquire_request_capture_lease(
                Path(app.config["DB_PATH"])
            )
        except RuntimeStateLeaseError:
            response = make_response("App state is briefly unavailable. Retry shortly.", 503)
            response.headers["Retry-After"] = "5"
            return response
        return None

    @app.teardown_request
    def release_fly_sync_request_gate(_error):
        lease = g.pop("fly_sync_capture_lease", None)
        if lease is not None:
            lease.close()

    before_request_chain.remove(acquire_fly_sync_request_gate)
    for request_guard in (
        initialize_request_diagnostics,
        enforce_request_content_envelope,
    ):
        before_request_chain.remove(request_guard)
    before_request_chain[0:0] = [
        acquire_fly_sync_request_gate,
        initialize_request_diagnostics,
        enforce_request_content_envelope,
    ]

    @app.after_request
    def close_request_body_spool_after_response(response):
        close_request_body_spool()
        return response

    @app.after_request
    def add_character_read_diagnostics(response):
        query_metrics = get_db_query_metrics()
        return attach_character_read_diagnostics(
            response,
            query_count=int(query_metrics["query_count"] or 0),
            db_time_ms=float(query_metrics["query_time_ms"] or 0.0),
        )

    @app.teardown_request
    def close_request_body_spool_after_exception(_: BaseException | None):
        close_request_body_spool()

    @app.after_request
    def log_incident_request_outcome(response):
        try:
            if app.config["INCIDENT_DIAGNOSTICS_ENABLED"]:
                response.headers["X-Incident-Request-ID"] = g.incident_request_id
            if request.method not in {"GET", "HEAD", "OPTIONS"}:
                emit_incident(
                    "request_outcome", operation="http_mutation",
                    status=response.status_code,
                )
        except Exception:
            pass
        return response

    @app.after_request
    def log_slow_request_trail(response):
        if not getattr(g, "request_trail_should_log", False):
            return response
        slow_log_threshold_ms = float(app.config.get("REQUEST_SLOW_LOG_THRESHOLD_MS") or 0.0)
        request_time_ms = current_request_duration_ms()
        if slow_log_threshold_ms > 0 and request_time_ms >= slow_log_threshold_ms:
            app.logger.warning(
                "slow_request %s",
                json.dumps(
                    build_request_trail_payload(
                        response=response,
                        request_time_ms=request_time_ms,
                    ),
                    sort_keys=True,
                ),
            )
        return response

    @app.after_request
    def tune_versioned_static_asset_caching(response):
        if not _is_versioned_static_asset_request():
            return response

        if app.config["APP_ENV"] == "production":
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"

        _strip_cookie_vary_header(response)
        return response

    @app.teardown_request
    def log_incident_request_exception(exc: BaseException | None):
        if exc is not None and request.method not in {"GET", "HEAD", "OPTIONS"}:
            emit_incident("request_exception", operation="http_mutation", decision="uncertain", reason="error")

    @app.teardown_request
    def log_request_trail_exception(exc: BaseException | None):
        if exc is None or not getattr(g, "request_trail_should_log", False):
            return None
        app.logger.error(
            "request_exception %s",
            json.dumps(
                build_request_trail_payload(
                    request_time_ms=current_request_duration_ms(),
                    exception=exc,
                ),
                sort_keys=True,
            ),
        )
        return None

    def get_repository() -> Repository:
        return repository_store.get()

    def get_campaign_page_store() -> CampaignPageStore:
        return campaign_page_store

    def list_builder_campaign_page_records(campaign_slug: str, campaign) -> list[object]:
        return list_builder_campaign_page_records_for_store(
            get_campaign_page_store(),
            campaign_slug,
            campaign,
            relevant_sections=BUILDER_RELEVANT_CAMPAIGN_SECTIONS,
        )

    def get_character_repository() -> CharacterRepository:
        return character_repository

    def get_character_state_service() -> CharacterStateService:
        return character_state_service

    def get_campaign_session_service() -> CampaignSessionService:
        return campaign_session_service

    def get_campaign_combat_service() -> CampaignCombatService:
        return campaign_combat_service

    def get_campaign_dm_content_service() -> CampaignDMContentService:
        return campaign_dm_content_service

    def get_systems_service() -> SystemsService:
        return systems_service

    def build_source_health_access_context(campaign_slug: str):
        campaign = get_repository().get_campaign(campaign_slug)
        if campaign is None or not can_manage_campaign_content(campaign_slug):
            return None
        effective_user = get_current_user()
        return systems_service.build_source_health_access_context(
            campaign_slug,
            system_code=campaign.system,
            systems_library_slug=campaign.systems_library_slug or campaign.system,
            source_policy_defaults=(),
            can_view_private=bool(effective_user is not None and effective_user.is_admin),
        )

    def resolve_source_health_targets(context, references):
        resolutions = systems_service.resolve_source_health_targets(context, references)
        resolutions.update(
            campaign_page_store.resolve_source_health_page_targets(
                context.campaign_slug,
                references,
            )
        )
        resolutions.update(
            campaign_dm_content_store.resolve_source_health_statblock_targets(
                context.campaign_slug,
                references,
            )
        )
        return resolutions

    def resolve_source_health_character_fingerprints(
        context,
        references,
        resolutions,
        definitions,
        definition_bytes,
    ):
        return character_repository.overlay_source_health_character_fingerprints(
            context.campaign_slug,
            references,
            resolutions,
            definitions,
            definition_bytes,
            target_version_adapter=(
                campaign_combat_preset_source_resolver.build_character_source_version
            ),
        )

    source_health_cursor_key = hmac.new(
        str(app.config["SECRET_KEY"]).encode("utf-8"),
        b"campaign-player-wiki/source-health-cursor/v1",
        hashlib.sha256,
    ).digest()
    source_health_browser_cursor_codec = SourceHealthBrowserCursorCodec(
        source_health_cursor_key
    )
    source_health_service = SourceHealthService(
        authorize=build_source_health_access_context,
        inventory_adapters=(
            (
                SOURCE_HEALTH_BROWSER_ADAPTER_ROSTER[0],
                lambda context, continuation: character_repository.list_source_health_consumers(
                    context.campaign_slug,
                    continuation=continuation,
                ),
            ),
            (
                SOURCE_HEALTH_BROWSER_ADAPTER_ROSTER[1],
                lambda context, continuation: campaign_page_store.list_source_health_mechanics_consumers(
                    context.campaign_slug,
                    continuation=continuation,
                ),
            ),
            (
                SOURCE_HEALTH_BROWSER_ADAPTER_ROSTER[2],
                lambda context, continuation: campaign_combat_store.list_source_health_consumers(
                    context.campaign_slug,
                    continuation=continuation,
                ),
            ),
            (
                SOURCE_HEALTH_BROWSER_ADAPTER_ROSTER[3],
                lambda context, continuation: campaign_combat_preset_store.list_source_health_consumers(
                    context.campaign_slug,
                    continuation=continuation,
                    library_slug=context.library_slug,
                    system_code=context.system_code,
                ),
            ),
        ),
        resolver=resolve_source_health_targets,
        character_resolver=lambda context, references: character_repository.resolve_source_health_character_targets(
            context.campaign_slug,
            references,
        ),
        character_fingerprint_resolver=resolve_source_health_character_fingerprints,
        fingerprint_resolver=campaign_combat_preset_source_resolver.overlay_source_health_fingerprints,
        cursor_codec=source_health_browser_cursor_codec,
        character_epoch_reader=character_repository.source_health_inventory_epoch,
    )
    app.extensions["source_health_service"] = source_health_service

    def build_source_health_snapshot_context(campaign_slug: str):
        # The middleware identity is request-local. Re-read the narrow account
        # and membership rows so collection cannot publish after access loss.
        real = get_authenticated_user()
        effective = get_current_user()
        viewed = get_view_as_user()
        campaign = get_repository().get_campaign(campaign_slug)
        if real is None or effective is None or campaign is None:
            return None
        store = get_auth_store()
        fresh_real = store.get_user_by_id(real.id)
        fresh_effective = fresh_real if real.id == effective.id else store.get_user_by_id(effective.id)
        for current, fresh in ((real, fresh_real), (effective, fresh_effective)):
            if (fresh is None or not fresh.is_active or fresh.auth_version != current.auth_version
                    or fresh.is_admin != current.is_admin):
                return None
        if viewed is not None and (not fresh_real.is_admin or viewed.id != effective.id):
            return None
        real_membership = store.get_membership(real.id, campaign_slug, statuses=None)
        effective_membership = real_membership if real.id == effective.id else store.get_membership(effective.id, campaign_slug, statuses=None)
        if not fresh_effective.is_admin and (
            effective_membership is None or effective_membership.status != "active"
            or effective_membership.role != "dm" or get_campaign_role(campaign_slug) != "dm"
        ):
            return None
        clear_campaign_visibility_cache(campaign_slug)
        if not can_manage_campaign_content(campaign_slug):
            return None
        access = build_source_health_access_context(campaign_slug)
        revision = systems_service.get_durable_revision()
        if access is None or not isinstance(revision, str) or not revision:
            raise SourceHealthSnapshotUnavailable()

        def actor_policy(user, membership):
            return (user.id, user.is_admin, user.status, user.auth_version,
                    (membership.id, membership.role, membership.status) if membership else None)

        actor_identity = (real.id, effective.id, viewed.id if viewed else None)
        binding = (
            actor_identity, actor_policy(fresh_real, real_membership),
            actor_policy(fresh_effective, effective_membership), get_current_auth_source(),
            campaign_slug, campaign.system, campaign.systems_library_slug,
            (access.campaign_slug, access.system_code, access.library_slug,
             access.can_view_private, access.source_policy_defaults),
            tuple((scope, get_effective_campaign_visibility(campaign_slug, scope))
                  for scope in CAMPAIGN_VISIBILITY_SCOPES),
            (can_manage_campaign_content(campaign_slug), can_manage_campaign_systems(campaign_slug),
             can_manage_campaign_dm_content(campaign_slug), can_manage_campaign_combat(campaign_slug)),
            revision,
        )
        return SourceHealthSnapshotContext(
            binding=source_health_snapshot_service.identity("binding", binding),
            actor=source_health_snapshot_service.identity("actor", actor_identity),
            campaign=source_health_snapshot_service.identity("campaign", campaign_slug),
        )

    source_health_snapshot_service = SourceHealthSnapshotService(
        signing_key=hmac.new(
            str(app.config["SECRET_KEY"]).encode("utf-8"),
            b"campaign-player-wiki/source-health-snapshot/v1", hashlib.sha256,
        ).digest(),
        authorize=build_source_health_snapshot_context,
        build_report=source_health_service.build_report,
        validate_continuation=source_health_browser_cursor_codec.decode_for_campaign,
        query_count=lambda: int(get_db_query_metrics()["query_count"]),
        character_epoch_reader=character_repository.source_health_inventory_epoch,
    )
    app.extensions["source_health_snapshot_service"] = source_health_snapshot_service

    def parse_source_health_continuation() -> str:
        raw_query = bytes(request.query_string)
        target_bytes = len(request.path.encode("utf-8")) + (
            1 + len(raw_query) if raw_query else 0
        )
        if target_bytes > SOURCE_HEALTH_BROWSER_REQUEST_TARGET_MAX_BYTES:
            raise SourceHealthCursorError("Source Health request target exceeds its cap.")
        if not raw_query:
            return ""
        if raw_query.count(b"&") or raw_query.count(b"=") != 1:
            raise SourceHealthCursorError("Invalid Source Health query grammar.")
        raw_key, raw_value = raw_query.split(b"=", 1)

        def decode_component(value: bytes) -> str:
            index = 0
            while index < len(value):
                if value[index] == ord("%"):
                    if (
                        index + 2 >= len(value)
                        or value[index + 1] not in b"0123456789abcdefABCDEF"
                        or value[index + 2] not in b"0123456789abcdefABCDEF"
                    ):
                        raise SourceHealthCursorError(
                            "Invalid Source Health percent encoding."
                        )
                    index += 3
                    continue
                index += 1
            try:
                return unquote_to_bytes(value).decode("utf-8")
            except UnicodeDecodeError as exc:
                raise SourceHealthCursorError(
                    "Invalid Source Health query encoding."
                ) from exc

        key = decode_component(raw_key)
        continuation = decode_component(raw_value)
        if key != "continuation" or not continuation.strip():
            raise SourceHealthCursorError("Invalid Source Health query grammar.")
        return continuation

    def render_source_health_response(
        campaign,
        report: dict[str, object],
        *,
        status_code: int = 200,
    ):
        try:
            presented_report = validate_source_health_view(report, campaign.slug)
        except (TypeError, ValueError, KeyError):
            presented_report = unavailable_source_health_view()
        response = make_response(
            render_template(
                "source_health.html",
                campaign=campaign,
                report=presented_report,
                active_nav="manager_tools",
            ),
            status_code,
        )
        ceiling = (
            SOURCE_HEALTH_BROWSER_ERROR_MAX_BYTES
            if presented_report["state"] == "error" or status_code >= 400
            else SOURCE_HEALTH_BROWSER_SUCCESS_MAX_BYTES
        )
        if len(response.get_data()) <= ceiling:
            return response

        fallback_response = make_response(
            render_template(
                "source_health.html",
                campaign=campaign,
                report=unavailable_source_health_view(),
                active_nav="manager_tools",
            ),
            500,
        )
        if len(fallback_response.get_data()) > SOURCE_HEALTH_BROWSER_ERROR_MAX_BYTES:
            raise RuntimeError("Source Health error response exceeds its byte ceiling.")
        return fallback_response

    def get_campaign_asset_file(campaign, asset_path: str) -> Path | None:
        return resolve_campaign_asset_file(campaign, asset_path)

    def can_player_access_campaign_scope(campaign_slug: str, scope: str) -> bool:
        if get_repository().get_campaign(campaign_slug) is None:
            return False
        return role_satisfies_visibility(
            "player",
            get_effective_campaign_visibility(campaign_slug, scope),
        )

    def get_player_visible_session_wiki_page_record(
        campaign_slug: str,
        page_ref: str,
    ):
        campaign = load_campaign_context(campaign_slug)
        if not can_player_access_campaign_scope(campaign_slug, "wiki"):
            return None
        return get_shared_pullable_session_wiki_page_record(
            campaign,
            page_ref,
            page_store=get_campaign_page_store(),
        )

    def build_player_session_wiki_search_results(
        campaign_slug: str,
        query: str,
        *,
        limit: int = 30,
    ) -> list[dict[str, str]]:
        campaign = load_campaign_context(campaign_slug)
        normalized_query = query.strip()
        if len(normalized_query) < 2 or not can_player_access_campaign_scope(campaign_slug, "wiki"):
            return []

        results: list[dict[str, str]] = []
        page_records = get_campaign_page_store().search_page_records(
            campaign.slug,
            normalized_query,
            limit=max(limit, 1),
            include_body=False,
            current_session=campaign.current_session,
        )
        for record in page_records:
            if not campaign.is_page_visible(record.page):
                continue
            context_parts = [record.page.section]
            if record.page.subsection:
                context_parts.append(record.page.subsection)
            subtitle = " / ".join(part for part in context_parts if part)
            results.append(
                {
                    "page_ref": record.page_ref,
                    "title": record.page.title,
                    "subtitle": subtitle,
                    "select_label": f"{record.page.title} - {subtitle}" if subtitle else record.page.title,
                }
            )
            if len(results) >= limit:
                break
        return results

    def build_player_session_wiki_lookup_preview_context(
        campaign_slug: str,
        page_ref: str,
    ) -> dict[str, object] | None:
        campaign = load_campaign_context(campaign_slug)
        page_record = get_player_visible_session_wiki_page_record(campaign_slug, page_ref)
        if page_record is None:
            return None

        body_html = get_repository().get_page_body_html(campaign.slug, page_record.page.route_slug)
        if body_html is None:
            return None
        body_html = body_html.replace(
            "/campaigns/{campaign_slug}/",
            f"/campaigns/{campaign.slug}/",
        )

        page_image_url = None
        if (
            page_record.page.image_path
            and get_campaign_asset_file(campaign, page_record.page.image_path) is not None
        ):
            page_image_url = url_for(
                "campaign_asset",
                campaign_slug=campaign.slug,
                asset_path=page_record.page.image_path,
            )

        return {
            "lookup_page": page_record.page,
            "lookup_page_url": url_for(
                "page_view",
                campaign_slug=campaign.slug,
                page_slug=page_record.page.route_slug,
            ),
            "lookup_page_image_url": page_image_url,
            "lookup_body_html": body_html,
        }

    def build_campaign_global_search_results(
        campaign_slug: str,
        query: str,
        *,
        limit: int = 30,
    ) -> list[dict[str, str]]:
        campaign = load_campaign_context(campaign_slug)
        normalized_query = query.strip()
        if len(normalized_query) < 2:
            return []

        results: list[dict[str, str]] = []
        if can_access_campaign_scope(campaign_slug, "wiki"):
            page_records = get_campaign_page_store().search_page_records(
                campaign.slug,
                normalized_query,
                limit=max(limit, 1),
                include_body=False,
                current_session=campaign.current_session,
            )
            for record in page_records:
                if not campaign.is_page_visible(record.page):
                    continue
                context_parts = [record.page.section]
                if record.page.subsection:
                    context_parts.append(record.page.subsection)
                subtitle = " / ".join(part for part in context_parts if part)
                results.append(
                    {
                        "result_id": f"wiki:{record.page_ref}",
                        "kind": "wiki",
                        "kind_label": "Wiki",
                        "title": record.page.title,
                        "subtitle": subtitle,
                        "select_label": (
                            f"{record.page.title} - Wiki - {subtitle}"
                            if subtitle
                            else f"{record.page.title} - Wiki"
                        ),
                    }
                )
                if len(results) >= limit:
                    return results

        if can_access_campaign_scope(campaign_slug, "systems"):
            systems_service = get_systems_service()
            systems_entries = systems_service.search_entries_for_campaign(
                campaign_slug,
                query=normalized_query,
                limit=max(limit - len(results), 1),
                visible_to=campaign_systems_search_visibilities(campaign_slug),
            )
            seeded_library_slug = systems_service.get_campaign_library_slug(campaign_slug)
            reuse_seeded_library = bool(
                seeded_library_slug
                and systems_entries
                and all(entry.library_slug == seeded_library_slug for entry in systems_entries)
            )
            prior_seed_marker_present = hasattr(g, "_systems_search_seeded_library")
            prior_seed_marker = getattr(g, "_systems_search_seeded_library", None)
            if reuse_seeded_library:
                g._systems_search_seeded_library = (
                    id(systems_service), campaign_slug, seeded_library_slug,
                )
            try:
                for entry in systems_entries:
                    if not can_access_campaign_systems_entry(campaign_slug, entry.slug):
                        continue
                    entry_type_label = SYSTEMS_ENTRY_TYPE_LABELS.get(
                        entry.entry_type,
                        entry.entry_type.replace("_", " ").title(),
                    )
                    results.append(
                        {
                            "result_id": f"systems:{entry.slug}",
                            "kind": "systems",
                            "kind_label": "Systems",
                            "title": entry.title,
                            "subtitle": f"{entry_type_label} / {entry.source_id}",
                            "select_label": f"{entry.title} - Systems - {entry_type_label} - {entry.source_id}",
                        }
                    )
                    if len(results) >= limit:
                        break
            finally:
                if reuse_seeded_library:
                    if prior_seed_marker_present:
                        g._systems_search_seeded_library = prior_seed_marker
                    else:
                        del g._systems_search_seeded_library

        return results

    def build_campaign_global_search_preview_context(
        campaign_slug: str,
        result_id: str,
    ) -> dict[str, object] | None:
        campaign = load_campaign_context(campaign_slug)
        kind, separator, raw_ref = result_id.partition(":")
        ref = raw_ref.strip()
        if not separator or not ref:
            return None

        if kind == "wiki":
            if not can_access_campaign_scope(campaign_slug, "wiki"):
                return None
            page_record = get_campaign_page_store().get_page_record(
                campaign.slug,
                ref,
                include_body=False,
            )
            if page_record is None or not campaign.is_page_visible(page_record.page):
                return None
            body_html = get_repository().get_page_body_html(campaign.slug, page_record.page.route_slug)
            if body_html is None:
                return None
            body_html = body_html.replace(
                "/campaigns/{campaign_slug}/",
                f"/campaigns/{campaign.slug}/",
            )
            page_image_url = None
            if (
                page_record.page.image_path
                and get_campaign_asset_file(campaign, page_record.page.image_path) is not None
            ):
                page_image_url = url_for(
                    "campaign_asset",
                    campaign_slug=campaign.slug,
                    asset_path=page_record.page.image_path,
                )
            return {
                "campaign": campaign,
                "result_kind": "wiki",
                "result_kind_label": "Wiki article",
                "result_title": page_record.page.title,
                "result_meta": " / ".join(
                    part
                    for part in [
                        page_record.page.section,
                        page_record.page.subsection,
                        page_record.page.display_type.title(),
                    ]
                    if part
                ),
                "result_summary": (
                    page_record.page.summary
                    if page_record.page.page_type not in ["item", "spell", "mechanic"]
                    else ""
                ),
                "result_body_html": body_html,
                "result_url": url_for(
                    "page_view",
                    campaign_slug=campaign.slug,
                    page_slug=page_record.page.route_slug,
                ),
                "result_image_url": page_image_url,
                "result_image_alt": page_record.page.image_alt or page_record.page.title,
                "result_image_caption": page_record.page.image_caption,
            }

        if kind == "systems":
            if not can_access_campaign_scope(campaign_slug, "systems"):
                return None
            entry = get_systems_service().get_entry_by_slug_for_campaign(campaign_slug, ref)
            if entry is None or not can_access_campaign_systems_entry(campaign_slug, entry.slug):
                return None
            entry_type_label = SYSTEMS_ENTRY_TYPE_LABELS.get(
                entry.entry_type,
                entry.entry_type.replace("_", " ").title(),
            )
            body_html = str(entry.rendered_html or "").strip()
            if not body_html:
                body_html = (
                    "<p class=\"meta\">This Systems entry does not have rendered article content yet.</p>"
                )
            return {
                "campaign": campaign,
                "result_kind": "systems",
                "result_kind_label": "Systems entry",
                "result_title": entry.title,
                "result_meta": f"{entry_type_label} / {entry.source_id}",
                "result_summary": "",
                "result_body_html": body_html,
                "result_url": url_for(
                    "campaign_systems_entry_detail",
                    campaign_slug=campaign.slug,
                    entry_slug=entry.slug,
                ),
                "result_image_url": "",
                "result_image_alt": "",
                "result_image_caption": "",
            }

        return None

    def load_character_campaign_context(campaign_slug: str, character_slug: str):
        from .prepared_character_runtime import mutation_campaign
        try:
            prepared, campaign = mutation_campaign(campaign_slug, character_slug)
        except CommittedSourceConflict:
            abort(campaign_integrity_unavailable_response())
        if not prepared:
            campaign = get_repository().get_campaign(campaign_slug)
        if not campaign:
            abort(404)
        return campaign

    def load_character_context(campaign_slug: str, character_slug: str):
        campaign = load_character_campaign_context(campaign_slug, character_slug)

        record = get_character_repository().get_visible_character(campaign_slug, character_slug)
        if record is None:
            abort(404)
        return campaign, record

    def load_character_apply_context(campaign_slug: str, character_slug: str):
        campaign = get_repository().get_campaign(campaign_slug)
        if campaign is None:
            return None
        record = get_character_repository().get_combat_seed_character(
            campaign_slug,
            character_slug,
        )
        if record is None:
            return None
        return campaign, record

    def load_session_character_context(campaign_slug: str, character_slug: str):
        campaign, record = load_character_context(campaign_slug, character_slug)
        context = LoadedCharacterSessionContext(campaign_slug, character_slug, campaign, record)
        validate_session_loaded_context(context, campaign_slug, character_slug)
        return context

    def validate_session_loaded_context(context, campaign_slug: str, character_slug: str):
        try:
            return validate_loaded_context(context, campaign_slug, character_slug)
        except CharacterSessionAdmissionError:
            abort(403)

    def issue_request_session_admission(context, user):
        try:
            admission = issue_session_admission(
                context, request_identity=request._get_current_object(),
                user_id=user.id if user is not None else None,
                previous_admission=getattr(g, "character_session_admission", None),
            )
        except CharacterSessionAdmissionError:
            abort(403)
        g.character_session_admission = admission
        g.character_session_mutation_started = False
        validate_session_admission(admission, context.campaign_slug, context.character_slug)
        return admission

    def admit_session_mutation(campaign_slug: str, character_slug: str):
        request_identity = request._get_current_object()
        previous = getattr(g, "character_session_admission", None)
        if previous is not None and previous.request_identity is request_identity:
            abort(403)
        campaign = load_character_campaign_context(campaign_slug, character_slug)
        record = get_character_repository().get_combat_seed_character(
            campaign_slug, character_slug,
        )
        if record is None:
            abort(404)
        if not has_session_mode_access(campaign_slug, character_slug):
            abort(403)
        user = get_current_user()
        if user is None:
            abort(403)
        return issue_request_session_admission(
            LoadedCharacterSessionContext(campaign_slug, character_slug, campaign, record), user,
        )

    def validate_session_admission(
        admission: CharacterSessionAdmission,
        campaign_slug: str,
        character_slug: str,
        *,
        consume: bool = False,
    ):
        user = get_current_user()
        try:
            return validate_issued_session_admission(
                admission, campaign_slug, character_slug,
                request_identity=request._get_current_object(),
                user_id=user.id if user is not None else None,
                issuance_state=g, consume=consume,
            )
        except CharacterSessionAdmissionError:
            abort(403)

    def load_campaign_context(campaign_slug: str):
        campaign = get_repository().get_campaign(campaign_slug)
        if not campaign:
            abort(404)
        return campaign

    def build_character_controls_context(campaign_slug: str, character_slug: str):
        store = get_auth_store()
        user = get_current_user()
        assignment = store.get_character_assignment(campaign_slug, character_slug)
        can_assign_owner = bool(user and user.is_admin)
        can_delete_character = can_manage_campaign_content(campaign_slug)
        can_view_assignment_details = can_assign_owner or can_delete_character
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
            "can_view_assignment_details": can_view_assignment_details,
            "can_assign_owner": can_assign_owner,
            "can_delete_character": can_delete_character,
            "current_user_is_owner": bool(user and assignment and assignment.user_id == user.id),
            "player_choices": player_choices,
        }

    def build_session_message_recipient_player_choices(campaign_slug: str) -> list[dict[str, object]]:
        store = get_auth_store()
        character_names_by_user_id: dict[int, list[str]] = {}
        character_names_by_slug = {
            record.definition.character_slug: record.definition.name
            for record in get_character_repository().list_visible_characters(campaign_slug)
        }
        for user, _membership in store.list_campaign_user_memberships(
            campaign_slug,
            statuses=("active",),
            roles=("player",),
            user_statuses=("active",),
        ):
            character_names = [
                character_names_by_slug.get(assignment.character_slug, assignment.character_slug)
                for assignment in store.list_character_assignments_for_user(
                    int(user.id),
                    campaign_slug=campaign_slug,
                )
            ]
            if character_names:
                character_names_by_user_id[int(user.id)] = character_names
        return build_active_player_choices(
            store,
            campaign_slug,
            label_mode="character_with_display_name",
            character_names_by_user_id=character_names_by_user_id,
        )

    def normalize_character_page_ref(value: object) -> str:
        if isinstance(value, dict):
            slug = str(value.get("slug") or value.get("page_slug") or "").strip()
            if slug:
                return slug
        return str(value or "").strip()

    CHARACTER_ITEMS_SECTION = "Items"

    def filter_character_page_records(
        campaign_page_records: list[object],
        *,
        section: str | None = None,
        include_page_refs: set[str] | None = None,
    ) -> list[object]:
        normalized_section = str(section or "").strip()
        normalized_include_page_refs = {
            normalize_character_page_ref(value)
            for value in set(include_page_refs or set())
            if normalize_character_page_ref(value)
        }
        filtered_records: list[object] = []
        for page_record in list(campaign_page_records or []):
            page_ref = str(getattr(page_record, "page_ref", "") or "").strip()
            page = getattr(page_record, "page", None)
            if not page_ref or page is None:
                continue
            if normalized_section:
                page_section = str(getattr(page, "section", "") or "").strip()
                if page_section != normalized_section and page_ref not in normalized_include_page_refs:
                    continue
            filtered_records.append(page_record)
        return filtered_records

    def build_character_page_link_options(
        campaign_page_records: list[object],
        *,
        section: str | None = None,
        include_page_refs: set[str] | None = None,
    ) -> list[dict[str, str]]:
        options: list[dict[str, str]] = []
        for page_record in filter_character_page_records(
            campaign_page_records,
            section=section,
            include_page_refs=include_page_refs,
        ):
            page_ref = str(getattr(page_record, "page_ref", "") or "").strip()
            page = getattr(page_record, "page", None)
            if not page_ref or page is None:
                continue
            context_parts = [
                str(getattr(page, "section", "") or "").strip(),
                str(getattr(page, "subsection", "") or "").strip(),
            ]
            context_label = " / ".join(part for part in context_parts if part)
            title = str(getattr(page, "title", "") or page_ref).strip()
            options.append(
                {
                    "value": page_ref,
                    "label": f"{title} - {context_label}" if context_label else title,
                }
            )
        return options

    def list_visible_character_page_records(campaign_slug: str, campaign) -> list[object]:
        return list_visible_character_page_records_for_store(
            get_campaign_page_store(),
            campaign_slug,
            campaign,
            include_body=True,
            excluded_sections={"Sessions"},
        )

    def present_roster_with_current_context(records, campaign):
        from .committed_publication import active
        from flask import has_request_context

        if not active() or not any(is_dnd_5e_system(row.definition.system) for row in records):
            return present_character_roster(records)
        return present_character_roster(
            records, campaign=campaign,
            systems_service=get_systems_service(),
            campaign_page_records=list_visible_character_page_records(campaign.slug, campaign),
            use_source_phases=has_request_context() and request.method in {"GET", "HEAD"},
        )

    def prospective_character_numeric_authority(campaign, definition, state, state_revision, *, source_read_phase=None, state_action_record=None):
        from .committed_publication import active
        from .character_mechanics_projection import (
            CharacterNumericProjectionError, _CharacterProjectionDiagnostics,
            build_character_numeric_projection,
        )
        from .character_source_reads import source_active
        if not source_active(phase=source_read_phase):
            return None
        if is_xianxia_system(definition.system):
            return None
        failure_diagnostics = None
        try:
            failure_diagnostics = _CharacterProjectionDiagnostics()
        except BaseException:
            pass
        unsupplied = object()
        def project(phase, systems=unsupplied, page_store=unsupplied):
            projection = build_character_numeric_projection(
                campaign=campaign,
                definition=definition,
                state=state,
                state_revision=state_revision,
                systems_service=phase.systems_view() if phase is not None else (systems if systems is not unsupplied else get_systems_service()),
                campaign_page_records=phase.character_pages() if phase is not None else (list_visible_character_page_records_for_store(page_store, campaign.slug, campaign, include_body=True, excluded_sections={"Sessions"}) if page_store is not unsupplied else list_visible_character_page_records(campaign.slug, campaign)),
                _failure_diagnostics=failure_diagnostics,
            )
            if any(row.get("code") in {"read_time_projection_failed", "transient_mechanics_projection_failed"}
                   for row in list(projection.get("projection_warnings") or [])):
                failure = CharacterNumericProjectionError("Character numeric authority could not be projected.")
                try:
                    warning_mask = 0
                    for warning in list(projection.get("projection_warnings") or []):
                        code = warning.get("code")
                        if code == "read_time_projection_failed":
                            warning_mask |= 1
                        elif code == "transient_mechanics_projection_failed":
                            warning_mask |= 2
                    failure._attach_projection_diagnostic(warning_mask, failure_diagnostics)
                except BaseException:
                    pass
                raise failure
            authority = projection.get("source_authority")
            if authority is None or authority.state_revision != state_revision:
                raise CharacterNumericProjectionError("Character numeric authority is unavailable.")
            return authority

        from .character_request_context import state_action_authority, has_state_action_observation
        if state_action_record is not None and has_state_action_observation(character_state_service):
            # Select each original supplied provider once, after the ordinary
            # activation/diagnostic checks. A declined phase consumes those same
            # supplied objects through the unchanged page-selection recipe.
            systems, page_store = get_systems_service(), get_campaign_page_store()
            return state_action_authority(
                character_state_service, state_action_record, campaign=campaign,
                systems_service=systems, page_store=page_store,
                producer=lambda phase: project(phase, systems, page_store),
            )
        return project(source_read_phase)

    def current_character_numeric_authority(record):
        """Rebuild a service-write authority from current durable and source inputs."""
        from .committed_publication import active
        if not active():
            return None
        campaign_slug = record.definition.campaign_slug
        character_slug = record.definition.character_slug
        current = character_repository.get_combat_seed_character(campaign_slug, character_slug)
        campaign = repository_store.get().get_campaign(campaign_slug)
        if current is None or campaign is None:
            raise ValueError("Character numeric authority is unavailable.")
        if (current.state_record.revision != record.state_record.revision
                or current.state_record.state != record.state_record.state
                or current.definition.to_dict() != record.definition.to_dict()):
            raise ValueError("Character changed before this state action. Refresh and try again.")
        return prospective_character_numeric_authority(
            campaign, current.definition, current.state_record.state,
            current.state_record.revision, state_action_record=current,
        )

    def load_play_combat_character_pair(connection, campaign_slug, character_slug, *, linked):
        """Load one Character and its numeric authority inside the Play read."""
        from .character_request_context import _checked_hp_bindings
        from .character_source_reads import SourceReadConflict
        from .committed_publication import _snapshot_connection_supported, active
        from .db import get_db

        if (get_db() is not connection or not connection.in_transaction
                or connection.execute("PRAGMA query_only").fetchone()[0] != 1):
            raise SourceReadConflict("Play Character requires its owned query-only view.")
        # The linked route's admission distinguishes hidden/missing targets
        # from an existing pointer with a broken generation or admission.
        repository = (get_character_repository() if linked else
                      app.extensions["character_repository"])
        service = (get_character_state_service() if linked else
                   app.extensions["character_state_service"])
        load = (repository.get_committed_play_combat_seed_character if linked
                else repository.get_combat_seed_character)
        record = load(campaign_slug, character_slug)
        if record is None:
            return None, None

        # Use the stock binding check only to recognize the existing read
        # producer. Its write-side capability and transactions are never used.
        if (repository is not character_repository
                or repository.state_store is not character_state_store
                or type(character_state_store) is not CharacterStateStore
                or any(name in vars(character_state_store)
                       or not _function_recipe_matches(recipe, vars(CharacterStateStore).get(name))
                       for name, recipe in _NATIVE_PLAY_STATE_READ_RECIPES)
                or not _snapshot_connection_supported(connection)
                or not _checked_hp_bindings(service, checked_hp_recipe)
                or (linked and ("get_committed_play_combat_seed_character" in vars(repository)
                    or not _function_recipe_matches(_NATIVE_PLAY_LINKED_SEED_RECIPE,
                        vars(CharacterRepository).get("get_committed_play_combat_seed_character"))))
                or not is_dnd_5e_system(record.definition.system)):
            return record, service.current_authority(record)
        if not active(connection):
            raise SourceReadConflict("Play Character lost committed source authority.")
        campaign = repository_store.get().get_campaign(campaign_slug)
        if campaign is None:
            raise ValueError("Character numeric authority is unavailable.")
        authority = prospective_character_numeric_authority(
            campaign, record.definition, record.state_record.state,
            record.state_record.revision, state_action_record=record,
        )
        # The ordinary current_authority consumer requires the same result.
        if (authority is None or authority.state_revision != record.state_record.revision
                or not getattr(authority, "identity", "")):
            raise ValueError("Character numeric authority changed. Refresh before saving.")
        return record, authority

    def present_assignment_read(record, *, campaign=None):
        """Finish a current read phase before exposing assignment display data."""
        from copy import deepcopy
        from .committed_publication import active
        from .db import get_db
        from .character_artificer_assignments import presentation
        from .character_source_reads import native_character_source_context

        systems = get_systems_service()
        if (not is_dnd_5e_system(record.definition.system) or not active()
                or get_db().in_transaction):
            return presentation(record.definition, record.state_record.state,
                                character_state_service.current_authority(record), systems)
        if campaign is None:
            campaign = repository_store.get().get_campaign(record.definition.campaign_slug)
        if campaign is None:
            raise ValueError("Character numeric authority is unavailable.")
        with native_character_source_context(record, systems_service=systems,
                campaign=campaign, purpose="assignment-read") as (phase, reader, _pages, _owner):
            authority = (
                prospective_character_numeric_authority(
                    phase.campaign(), record.definition, record.state_record.state,
                    record.state_record.revision, source_read_phase=phase)
                if phase is not None else character_state_service.current_authority(record)
            )
            proposed = deepcopy(presentation(record.definition, record.state_record.state,
                                             authority, reader))
        return proposed

    app.extensions["character_assignment_read_projection"] = present_assignment_read
    character_state_service.authority_provider = current_character_numeric_authority
    app.extensions["_native_character_state_authority_provider"] = current_character_numeric_authority
    from .character_request_context import _capture_checked_hp_provider
    checked_hp_recipe = _capture_checked_hp_provider(
        (current_character_numeric_authority, prospective_character_numeric_authority,
         get_systems_service, get_campaign_page_store, list_visible_character_page_records),
        ((character_repository, CharacterRepository,
          ("get_combat_seed_character", "_load_character", "is_character_visible")),
         (repository_store, RepositoryStore, ("get", "refresh_from_database"))),
        systems_service=systems_service, page_store=campaign_page_store,
        native_provider_methods=_NATIVE_CHECKED_HP_PROVIDER_METHODS,
    )
    app.extensions["_native_checked_hp_authority_recipe"] = checked_hp_recipe
    app.extensions["_play_combat_character_read_pair"] = load_play_combat_character_pair
    character_publication_coordinator.numeric_authority_provider = (
        lambda prior_record, candidate_definition, prospective_state=None: prospective_character_numeric_authority(
            repository_store.get().get_campaign(candidate_definition.campaign_slug),
            candidate_definition,
            prior_record.state_record.state if prospective_state is None else prospective_state,
            prior_record.state_record.revision,
        )
    )
    character_publication_coordinator.native_choice_source_context_provider = (
        lambda record: (
            get_systems_service(),
            list_visible_character_page_records(
                record.definition.campaign_slug,
                repository_store.get().get_campaign(record.definition.campaign_slug),
            ),
        )
    )

    def source_read_numeric_authority_provider(prior_record, candidate_definition, prospective_state=None, *,
                                               source_read_owner, source_read_phase=None):
        from .character_source_reads import native_character_source_context
        with native_character_source_context(prior_record, source_read_owner=source_read_owner,
                purpose="publication-numeric-authority", source_read_phase=source_read_phase) as (phase, service, pages, owner):
            campaign = phase.campaign() if phase is not None else service._get_campaign(candidate_definition.campaign_slug)
            return prospective_character_numeric_authority(campaign, candidate_definition,
                prior_record.state_record.state if prospective_state is None else prospective_state,
                prior_record.state_record.revision, source_read_phase=phase)

    from contextlib import contextmanager

    @contextmanager
    def source_read_native_choice_context_provider(record, *, source_read_owner):
        from .character_source_reads import native_character_source_context
        with native_character_source_context(record, source_read_owner=source_read_owner,
                purpose="publication-choice-context") as (phase, service, pages, owner):
            yield service, pages

    character_publication_coordinator.source_read_numeric_authority_provider = source_read_numeric_authority_provider
    character_publication_coordinator.source_read_native_choice_context_provider = source_read_native_choice_context_provider

    def list_visible_character_item_page_records(
        campaign_slug: str,
        campaign,
        *,
        include_page_refs: set[str] | None = None,
    ) -> list[object]:
        return filter_character_page_records(
            list_visible_character_page_records(campaign_slug, campaign),
            section=CHARACTER_ITEMS_SECTION,
            include_page_refs=include_page_refs,
        )

    def format_character_systems_item_weight(value: object) -> str:
        if value in (None, ""):
            return ""
        try:
            numeric_value = float(value)
        except (TypeError, ValueError):
            return str(value).strip()
        if numeric_value <= 0:
            return ""
        if numeric_value.is_integer():
            return f"{int(numeric_value)} lb."
        return f"{numeric_value:g} lb."

    def build_character_systems_ref(entry) -> dict[str, str]:
        return {
            "entry_key": str(entry.entry_key or "").strip(),
            "entry_type": str(entry.entry_type or "").strip(),
            "title": str(entry.title or "").strip(),
            "slug": str(entry.slug or "").strip(),
            "source_id": str(entry.source_id or "").strip(),
        }

    def build_character_item_catalog(
        campaign_slug: str,
        *,
        campaign_page_records: list[object] | None = None,
    ) -> dict[str, object]:
        from .committed_publication import active

        page_store = get_campaign_page_store()
        if active():
            current_records = list_visible_character_page_records_for_store(
                page_store, campaign_slug, None, include_body=True,
                excluded_sections={"Sessions"},
            )
            if campaign_page_records is not None:
                selected_refs = {str(getattr(record, "page_ref", "") or "")
                                 for record in campaign_page_records}
                current_records = [record for record in current_records
                                   if record.page_ref in selected_refs]
            campaign_page_records = current_records
        if campaign_page_records is not None:
            retained_page_records = list(campaign_page_records)

            class _RequestPageStore:
                def list_page_records(
                    self,
                    requested_campaign_slug: str,
                    *,
                    include_body: bool = False,
                ) -> list[object]:
                    del include_body
                    if requested_campaign_slug != campaign_slug:
                        return []
                    return retained_page_records

            page_store = _RequestPageStore()
        return build_shared_character_item_catalog(
            get_systems_service(),
            page_store,
            campaign_slug,
        )

    def build_equipment_state_form_values() -> dict[str, object]:
        return {
            "is_equipped": bool(request.form.get("is_equipped")),
            "is_attuned": bool(request.form.get("is_attuned")),
            "weapon_wield_mode": request.form.get("weapon_wield_mode"),
        }

    def equipment_state_page_records(campaign_slug: str) -> list[object]:
        campaign = get_repository().get_campaign(campaign_slug)
        return list_visible_character_page_records(campaign_slug, campaign) if campaign is not None else []

    def build_character_inventory_manager_context(
        campaign_slug: str,
        campaign,
        record,
        *,
        campaign_page_records: list[object],
        item_catalog: dict[str, object] | None = None,
        _prepared_search_url: str | None = None,
    ) -> dict[str, object]:
        item_catalog = (
            item_catalog
            if item_catalog is not None
            else build_character_item_catalog(campaign_slug)
        )
        from .character_equipment_activation import effective_definition, effective_inventory_rows
        effective_equipment_definition, _ = effective_definition(record.definition, record.state_record.state)
        normalized_definition_equipment = _normalize_equipment_payloads(
            list(effective_equipment_definition.equipment_catalog or []),
            item_catalog=item_catalog,
        )
        campaign_item_page_options = build_character_page_link_options(
            campaign_page_records,
            section=CHARACTER_ITEMS_SECTION,
        )
        inventory_by_ref = {
            build_character_inventory_item_ref(item): dict(item)
            for item in effective_inventory_rows(record.definition, record.state_record.state)
            if build_character_inventory_item_ref(item)
        }
        supplemental_items: list[dict[str, object]] = []
        removable_item_refs: list[str] = []
        for item in normalized_definition_equipment:
            item_id = str(item.get("id") or "").strip()
            if item_id and item_id in inventory_by_ref and not bool(item.get("is_currency_only")):
                removable_item_refs.append(item_id)
            if str(item.get("source_kind") or "").strip() != "manual_edit":
                continue
            if not item_id:
                continue
            inventory_item = inventory_by_ref.get(item_id, {})
            systems_ref = dict(item.get("systems_ref") or {})
            page_ref = normalize_character_page_ref(item.get("page_ref"))
            item_page_options = build_character_page_link_options(
                campaign_page_records,
                section=CHARACTER_ITEMS_SECTION,
                include_page_refs={page_ref} if page_ref else None,
            )
            quantity_value = inventory_item.get("quantity")
            default_quantity = item.get("default_quantity")
            supplemental_items.append(
                {
                    "id": item_id,
                    "name": str(item.get("name") or "Item").strip(),
                    "quantity": int(quantity_value if quantity_value is not None else default_quantity or 0),
                    "weight": str(item.get("weight") or "").strip(),
                    "notes": str(inventory_item.get("notes") if "notes" in inventory_item else item.get("notes") or "").strip(),
                    "charges_current": inventory_item.get("charges_current"),
                    "charges_max": inventory_item.get("charges_max"),
                    "active_infusions": [dict(value) for value in list(inventory_item.get("active_infusions") or []) if isinstance(value, dict)],
                    "is_attuned": bool(inventory_item.get("is_attuned", False)),
                    "page_ref": page_ref,
                    "href": build_character_entry_href(
                        campaign.slug,
                        systems_ref=systems_ref,
                        page_ref=item.get("page_ref"),
                    ),
                    "is_systems_item": bool(systems_ref),
                    "is_campaign_item": bool(page_ref and not systems_ref),
                    "page_options": item_page_options,
                    "source_label": (
                        f"Systems item ({systems_ref.get('source_id') or 'Unknown source'})"
                        if systems_ref
                        else "Campaign item"
                        if page_ref
                        else "Custom item"
                    ),
                }
            )
        return {
            "search_url": _prepared_search_url if _prepared_search_url is not None else url_for(
                "character_equipment_systems_item_search",
                campaign_slug=campaign_slug,
                character_slug=record.definition.character_slug,
            ),
            "campaign_item_page_options": campaign_item_page_options,
            "removable_item_refs": sorted({item_ref for item_ref in removable_item_refs if item_ref}),
            "supplemental_items": sorted(
                supplemental_items,
                key=lambda item: (str(item["name"]).lower(), str(item["id"]).lower()),
            ),
        }

    app.extensions["prepared_character_inventory_manager_builder"] = build_character_inventory_manager_context
    _NATIVE_FULL_INVENTORY_MANAGERS[app] = (
        build_character_inventory_manager_context,
        tuple(_capture_full_inventory_manager_function(function)
              for function in (build_character_inventory_manager_context,
                  build_character_item_catalog, build_character_page_link_options,
                  filter_character_page_records, normalize_character_page_ref,
                  get_campaign_page_store, get_systems_service)),
    )

    def build_character_equipment_state_context(
        campaign_slug: str,
        campaign,
        record,
        *,
        item_catalog: dict[str, object] | None = None,
        campaign_page_records: list[object] | None = None,
        systems_service=None,
    ) -> dict[str, object]:
        systems_service = systems_service or get_systems_service()
        item_catalog = (
            item_catalog
            if item_catalog is not None
            else build_character_item_catalog(campaign_slug)
        )
        definition_item_lookup, support_lookup = build_record_equipment_support_lookup(
            record,
            item_catalog=item_catalog,
            systems_service=systems_service,
            campaign_page_records=campaign_page_records,
        )
        equipment_items: list[dict[str, object]] = []
        from .character_equipment_activation import effective_inventory_rows
        for inventory_item in effective_inventory_rows(record.definition, record.state_record.state):
            item_ref = build_character_inventory_item_ref(inventory_item)
            if not item_ref:
                continue
            definition_item = definition_item_lookup.get(item_ref, {})
            support = dict(support_lookup.get(item_ref) or {})
            if not bool(support.get("supports_equipped_state")):
                continue
            support_item = {
                **dict(definition_item or {}),
                **dict(inventory_item or {}),
            }
            systems_ref = dict(definition_item.get("systems_ref") or {})
            page_ref = normalize_character_page_ref(definition_item.get("page_ref"))
            href = build_character_entry_href(
                campaign.slug,
                systems_ref=systems_ref,
                page_ref=definition_item.get("page_ref"),
            )
            requires_attunement = bool(support.get("requires_attunement"))
            resolved_weapon_wield_mode = resolve_weapon_wield_mode(
                support_item,
                item_catalog=item_catalog,
                support=support,
            )
            supports_weapon_wield_mode = bool(support.get("supports_weapon_wield_mode"))
            from .character_equipment_presentation import activation_display
            activation = activation_display(inventory_item,
                requires_attunement=requires_attunement,
                supports_weapon_wield_mode=supports_weapon_wield_mode,
                resolved_weapon_wield_mode=resolved_weapon_wield_mode,
                weapon_wield_mode_label=weapon_wield_mode_label)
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
                    "description_html": (
                        resolve_item_description_html(
                            campaign,
                            definition_item,
                            systems_service=systems_service,
                            campaign_page_records=campaign_page_records,
                        )
                        if href
                        else ""
                    ),
                    **activation,
                    "requires_attunement": requires_attunement,
                    "supports_attunement": requires_attunement,
                    "supports_weapon_wield_mode": supports_weapon_wield_mode,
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
                        f"Systems item ({systems_ref.get('source_id') or 'Unknown source'})"
                        if systems_ref
                        else "Campaign item"
                        if page_ref
                        else "Custom item"
                        if str(definition_item.get("source_kind") or "").strip() == "manual_edit"
                        else "Sheet item"
                    ),
                }
            )
        max_attuned_items = int(
            ((record.state_record.state or {}).get("attunement") or {}).get("max_attuned_items") or 3
        )
        from .character_equipment_presentation import manager_counts
        return {
            "rows": equipment_items,
            **manager_counts(equipment_items, max_attuned_items),
            "equipment_item_refs": [str(item.get("id") or "").strip() for item in equipment_items if str(item.get("id") or "").strip()],
            "attunable_item_refs": [
                str(item.get("id") or "").strip()
                for item in equipment_items
                if bool(item.get("requires_attunement")) and str(item.get("id") or "").strip()
            ],
        }

    app.extensions["prepared_character_equipment_manager_builder"] = build_character_equipment_state_context

    def build_prepared_full_equipment_manager(campaign_slug, campaign, record, *,
                                              campaign_page_records, systems_service):
        # Match the full route's ordinary catalog AND its Equipment page frame.
        catalog = build_character_item_catalog(campaign_slug,
            campaign_page_records=campaign_page_records)
        return build_character_equipment_state_context(campaign_slug, campaign, record,
            item_catalog=catalog, campaign_page_records=campaign_page_records,
            systems_service=systems_service)

    if _full_equipment_recipe_matches(_FULL_EQUIPMENT_CAPTURE_RECIPE, _capture_full_inventory_manager_function):
        _NATIVE_FULL_EQUIPMENT_MANAGERS[app] = (
            build_prepared_full_equipment_manager, build_character_equipment_state_context,
            tuple(_capture_full_inventory_manager_function(function) for function in (
                build_prepared_full_equipment_manager, build_character_equipment_state_context,
                build_character_item_catalog, normalize_character_page_ref,
                get_campaign_page_store, get_systems_service)),
        )

    def build_projected_item_use_actions(campaign_slug: str, campaign, record) -> list[dict[str, object]]:
        projection = build_character_mechanics_projection(
            campaign=campaign,
            definition=record.definition,
            state=record.state_record.state,
            state_revision=record.state_record.revision,
            systems_service=get_systems_service(),
            campaign_page_records=list_visible_character_page_records(campaign_slug, campaign),
        )
        return [
            dict(action or {})
            for action in list(projection.get("item_use_actions") or [])
            if isinstance(action, dict)
        ]

    def build_divine_avatar_proposed_state_validator(
        campaign_slug: str,
        record,
        action: str,
    ):
        normalized_action = str(action or "").strip().lower().replace("-", "_")
        # Ending must remain available as a safe escape if transient projection breaks.
        # Resolving already-applied table damage does not activate or alter transient rules.
        if normalized_action in {"end", "resolve_end_cost"}:
            return None
        def validate(proposed_state: dict[str, object]) -> None:
            # The phase is bound to the reserved original, while the numeric
            # producer receives the proposed state. Immutable source facts may
            # be shared; the two state-specific authorities are never aliased.
            from .character_request_context import state_action_authority
            campaign = load_campaign_context(campaign_slug)
            systems, page_store = get_systems_service(), get_campaign_page_store()
            def project(phase):
                validate_divine_avatar_proposed_state_projection(
                    campaign=phase.campaign() if phase is not None else campaign,
                    definition=record.definition,
                    state=proposed_state,
                    state_revision=record.state_record.revision,
                    systems_service=phase.systems_view() if phase is not None else systems,
                    campaign_page_records=(phase.character_pages() if phase is not None else
                        list_visible_character_page_records_for_store(
                            page_store, campaign_slug, campaign, include_body=True,
                            excluded_sections={"Sessions"})),
                )
            state_action_authority(
                character_state_service, record, campaign=campaign,
                systems_service=systems, page_store=page_store, producer=project,
            )

        return validate

    character_state_service.divine_avatar_validator_factory = lambda record, action: (
        build_divine_avatar_proposed_state_validator(
            record.definition.campaign_slug, record, action,
        )
    )

    def resolve_projected_item_use_action(campaign_slug: str, campaign, record, action_id: str) -> dict[str, object]:
        action = find_item_use_action(
            build_projected_item_use_actions(campaign_slug, campaign, record),
            action_id,
        )
        if action is None:
            raise ValueError("Choose a modeled item action for this character.")
        return action

    character_state_service.item_action_resolver = lambda record, action_id: resolve_projected_item_use_action(
        record.definition.campaign_slug,
        load_campaign_context(record.definition.campaign_slug),
        record, action_id,
    )

    def resolve_character_spellcasting_class_entries(
        campaign_slug: str,
        definition,
        *,
        systems_service=None,
    ) -> list[dict[str, object]]:
        systems_service = systems_service or get_systems_service()
        spellcasting_rows = [dict(row or {}) for row in list((definition.spellcasting or {}).get("class_rows") or []) if isinstance(row, dict)]
        profile_rows = ensure_profile_class_rows(definition.profile)
        profile_rows_by_id = {
            str(row.get("row_id") or "").strip() or f"class-row-{index}": dict(row or {})
            for index, row in enumerate(profile_rows, start=1)
        }
        results: list[dict[str, object]] = []
        candidate_rows = spellcasting_rows or [
            {
                "class_row_id": str(row.get("row_id") or "").strip() or f"class-row-{index}",
                "class_ref": dict(row.get("systems_ref") or {}),
            }
            for index, row in enumerate(profile_rows, start=1)
        ]
        for index, row in enumerate(candidate_rows, start=1):
            row_id = str(row.get("class_row_id") or row.get("row_id") or "").strip() or f"class-row-{index}"
            profile_row = dict(profile_rows_by_id.get(row_id) or {})
            systems_ref = dict(row.get("class_ref") or row.get("systems_ref") or {})
            if str(systems_ref.get("entry_type") or "").strip() != "class":
                continue
            entry_slug = str(systems_ref.get("slug") or "").strip()
            if not entry_slug:
                continue
            entry = systems_service.get_entry_by_slug_for_campaign(campaign_slug, entry_slug)
            if entry is None or str(entry.entry_type or "").strip() != "class":
                continue
            selected_subclass = None
            subclass_slug = str(dict(profile_row.get("subclass_ref") or {}).get("slug") or "").strip()
            if subclass_slug:
                selected_subclass = systems_service.get_entry_by_slug_for_campaign(campaign_slug, subclass_slug)
                if selected_subclass is not None and str(selected_subclass.entry_type or "").strip() != "subclass":
                    selected_subclass = None
            results.append(
                {
                    "class_row_id": row_id,
                    "row_id": row_id,
                    "row_level": int(profile_row.get("level") or row.get("level") or 0),
                    "selected_class": entry,
                    "selected_subclass": selected_subclass,
                }
            )
        if not results:
            profile = dict(definition.profile or {})
            systems_ref = profile_primary_class_ref(profile) or dict(profile.get("class_ref") or {})
            entry_slug = str(dict(systems_ref or {}).get("slug") or "").strip()
            if entry_slug:
                entry = systems_service.get_entry_by_slug_for_campaign(campaign_slug, entry_slug)
                if entry is not None and str(entry.entry_type or "").strip() == "class":
                    first_profile_row = dict((profile_rows or [{}])[0] or {})
                    selected_subclass = None
                    subclass_slug = str(dict(first_profile_row.get("subclass_ref") or {}).get("slug") or "").strip()
                    if subclass_slug:
                        selected_subclass = systems_service.get_entry_by_slug_for_campaign(campaign_slug, subclass_slug)
                        if selected_subclass is not None and str(selected_subclass.entry_type or "").strip() != "subclass":
                            selected_subclass = None
                    results.append(
                        {
                            "class_row_id": "class-row-1",
                            "row_id": "class-row-1",
                            "row_level": int(first_profile_row.get("level") or 0),
                            "selected_class": entry,
                            "selected_subclass": selected_subclass,
                        }
                    )
        return results

    def character_spell_management_projection(
        campaign_slug: str,
        campaign,
        record,
        *,
        systems_service=None,
    ):
        """Use the shared current read projection while retaining raw custody."""
        from .committed_publication import active
        from .character_spell_grants import has_native_grants
        if not active() and not has_native_grants(record.definition):
            return {"definition": record.definition, "spell_metric_presentations": {}, "source_authority": None}
        projection = build_character_mechanics_projection(
            campaign=campaign,
            definition=record.definition,
            state=record.state_record.state or {},
            state_revision=record.state_record.revision,
            systems_service=systems_service or get_systems_service(),
            campaign_page_records=list_visible_character_page_records(campaign_slug, campaign),
        )
        return projection

    def project_character_spell_management_definition(
        campaign_slug: str, campaign, record, *, systems_service=None,
    ):
        # Keep the existing injected definition-only interface for search/catalogs.
        return character_spell_management_projection(
            campaign_slug, campaign, record, systems_service=systems_service)["definition"]

    def load_character_spell_management_support(
        campaign_slug: str,
        definition,
        *,
        spell_catalog: dict[str, object] | None = None,
        systems_service=None,
    ) -> tuple[dict[str, object], list[dict[str, object]]]:
        systems_service = systems_service or get_systems_service()
        resolved_spell_catalog = (
            spell_catalog
            if spell_catalog is not None
            else _build_spell_catalog(
                _list_campaign_enabled_entries(
                    systems_service,
                    campaign_slug,
                    "spell",
                )
            )
        )
        selected_class_rows = resolve_character_spellcasting_class_entries(
            campaign_slug,
            definition,
            systems_service=systems_service,
        )
        return resolved_spell_catalog, selected_class_rows

    def build_session_character_spell_manager_catalog(
        campaign_slug: str,
        record,
        *,
        campaign,
        systems_service=None,
    ) -> dict[str, object]:
        """Reuse the request-scoped, campaign-policy-safe spell enumeration."""
        systems_service = systems_service or get_systems_service()
        definition = project_character_spell_management_definition(
            campaign_slug, campaign, record, systems_service=systems_service,
        )
        enabled_catalog = _build_scoped_spell_catalog(
            systems_service,
            campaign_slug,
        )
        return _build_targeted_spell_manager_catalog(
            definition,
            list(enabled_catalog.get("entries") or []),
        )

    def build_session_character_equipment_manager_catalog(
        campaign_slug: str,
        record,
        *,
        campaign_page_records: list[object],
        item_catalog: dict[str, object] | None = None,
    ) -> dict[str, object]:
        """Resolve sheet-linked support without a second full item enumeration."""
        if item_catalog is not None:
            return item_catalog
        equipment_catalog = list(record.definition.equipment_catalog or [])
        return _build_targeted_item_support_catalog(
            equipment_catalog,
            campaign_slug=campaign_slug,
            systems_service=get_systems_service(),
            campaign_page_records=campaign_page_records,
            include_inactive=True,
        )

    def build_character_spell_manager_context(
        campaign_slug: str,
        campaign,
        record,
        *,
        spell_catalog: dict[str, object] | None = None,
        selected_class_rows: list[dict[str, object]] | None = None,
        systems_service=None,
    ) -> dict[str, object] | None:
        management_projection = character_spell_management_projection(
            campaign_slug, campaign, record, systems_service=systems_service,
        )
        management_definition = management_projection["definition"]
        resolved_spell_catalog, resolved_class_rows = load_character_spell_management_support(
            campaign_slug,
            management_definition,
            spell_catalog=spell_catalog,
            systems_service=systems_service,
        )
        if selected_class_rows is not None:
            resolved_class_rows = selected_class_rows
        manager = build_character_spell_management_context(
            management_definition,
            spell_catalog=resolved_spell_catalog,
            selected_class_rows=resolved_class_rows,
        )
        if manager is None:
            return None

        sections: list[dict[str, object]] = []
        for section in list(manager.get("sections") or []):
            section_payload = dict(section or {})
            if section_payload.get("spell_attack_bonus") not in {"", None}:
                section_payload["spell_attack_bonus"] = format_signed(section_payload.get("spell_attack_bonus"))
            rows: list[dict[str, object]] = []
            for row in list(section_payload.get("rows") or []):
                payload = dict(row.get("payload") or {})
                metric_presentation = None
                if management_projection.get("source_authority") is not None:
                    from .character_spell_metrics import spell_attack_save_presentation
                    metric_presentation = spell_attack_save_presentation(
                        management_projection.get("spell_metric_presentations", {}), payload)
                rows.append(
                    {
                        **dict(row),
                        "href": build_character_entry_href(
                            campaign.slug,
                            systems_ref=payload.get("systems_ref"),
                            page_ref=payload.get("page_ref"),
                        ),
                        "casting_time": str(payload.get("casting_time") or "").strip(),
                        "range": str(payload.get("range") or "").strip(),
                        "duration": str(payload.get("duration") or "").strip(),
                        "components": str(payload.get("components") or "").strip(),
                        "save_or_hit": (metric_presentation["label"] if metric_presentation is not None
                                        else str(payload.get("save_or_hit") or "").strip()),
                        "spell_metric_presentation": metric_presentation,
                        "source": str(payload.get("source") or "").strip(),
                        "reference": str(payload.get("reference") or "").strip(),
                    }
                )
            section_payload["rows"] = rows
            sections.append(section_payload)

        return {
            **manager,
            "sections": sections,
            "search_url": url_for(
                "character_spell_search",
                _external=False,
                campaign_slug=campaign_slug,
                character_slug=record.definition.character_slug,
            ),
            "add_url": url_for(
                "character_spell_add",
                _external=False,
                campaign_slug=campaign_slug,
                character_slug=record.definition.character_slug,
            ),
            "update_url": url_for(
                "character_spell_update",
                _external=False,
                campaign_slug=campaign_slug,
                character_slug=record.definition.character_slug,
            ),
            "remove_url": url_for(
                "character_spell_remove",
                _external=False,
                campaign_slug=campaign_slug,
                character_slug=record.definition.character_slug,
            ),
        }

    app.extensions["prepared_character_spell_manager_builder"] = build_character_spell_manager_context

    def build_character_spellcasting_placeholder(spell_manager: dict[str, object]) -> dict[str, object] | None:
        sections = [dict(section or {}) for section in list(spell_manager.get("sections") or []) if isinstance(section, dict)]
        if not sections:
            return None
        primary_section = dict(sections[0] or {})
        row_sections = [
            {
                "class_row_id": str(section.get("class_row_id") or "").strip(),
                "title": str(section.get("title") or "Spellcasting").strip() or "Spellcasting",
                "spellcasting_ability": str(section.get("spellcasting_ability") or "").strip(),
                "spell_save_dc": section.get("spell_save_dc"),
                "spell_attack_bonus": str(section.get("spell_attack_bonus") or "").strip(),
                "counts": list(section.get("counts") or []),
                "spells": [],
                "spell_level_sections": [],
                "row_kind": str(section.get("row_kind") or "class").strip() or "class",
                "spell_mode": str(section.get("mode") or "").strip(),
            }
            for section in sections
        ]
        current_row_sections = [dict(section) for section in row_sections]
        return {
            "spellcasting_class": str(primary_section.get("title") or "Spellcasting").strip() or "Spellcasting",
            "spellcasting_ability": str(primary_section.get("spellcasting_ability") or "").strip(),
            "spell_save_dc": primary_section.get("spell_save_dc"),
            "spell_attack_bonus": str(primary_section.get("spell_attack_bonus") or "").strip(),
            "slots": [],
            "slots_title": "",
            "slot_pools": [],
            "multiclass_summary": "",
            "row_sections": current_row_sections,
            "current_row_sections": current_row_sections,
            "preparation_row_sections": [],
            "is_multiclass": len(row_sections) > 1,
        }

    def validate_character_portrait_upload(upload) -> tuple[str, bytes]:
        return prepare_character_portrait_file(
            str(getattr(upload, "filename", "") or ""),
            (
                read_bounded_upload(
                    upload,
                    max_bytes=MAX_INGRESS_FILE_BYTES,
                    message="Character portraits must stay under 8 MB.",
                )
                if upload is not None
                else b""
            ),
        )

    def build_character_portrait_context(campaign, definition) -> dict[str, str] | None:
        portrait = character_portrait_profile(definition)
        asset_ref = str(portrait["asset_ref"])
        if not asset_ref:
            return None
        from .committed_publication import active
        if active():
            from .committed_character_publication import portrait_bytes
            try:
                proof = portrait_bytes(campaign.slug, definition.character_slug)
            except (ValueError, RuntimeError):
                return None
            if proof is None or proof[0] != asset_ref:
                return None
        elif get_campaign_asset_file(campaign, asset_ref) is None:
            return None
        return {
            "asset_ref": asset_ref,
            "url": url_for(
                "character_portrait_asset",
                campaign_slug=campaign.slug,
                character_slug=definition.character_slug,
                _external=False,
            ),
            "alt": str(portrait["alt_text"]),
            "caption": str(portrait["caption"]),
        }

    app.extensions["character_portrait_context_builder"] = build_character_portrait_context

    def finalize_character_definition_for_write(
        campaign_slug: str,
        definition,
        *,
        campaign=None,
        mode: str = "historical",
    ):
        resolved_campaign = campaign or load_campaign_context(campaign_slug)
        if not campaign_supports_native_character_tools(resolved_campaign):
            return definition
        normalized = normalize_definition_to_native_model(
            definition,
            item_catalog=build_character_item_catalog(campaign_slug),
            systems_service=get_systems_service(),
            mode=mode,
        )
        if mode == "native_create":
            require_resolved_ability_inputs(normalized)
        return normalized

    def redirect_to_character_mode(
        campaign_slug: str, character_slug: str, *, anchor: str | None = None,
        admission: CharacterSessionAdmission | None = None,
        loaded_context: LoadedCharacterSessionContext | None = None,
        response_admission: CharacterSessionAdmission | None = None,
    ):
        if response_admission is not None and (admission is not None or loaded_context is not None):
            abort(403)
        admission_kwargs = {}
        if loaded_context is not None:
            validate_session_loaded_context(loaded_context, campaign_slug, character_slug)
            admission_kwargs["loaded_context"] = loaded_context
        if admission is not None:
            validate_session_admission(admission, campaign_slug, character_slug)
            admission_kwargs["admission"] = admission
        if response_admission is not None:
            admission_kwargs["response_admission"] = response_admission
        if is_session_character_return_requested(campaign_slug, character_slug):
            return redirect_to_campaign_session_character(
                campaign_slug,
                character_slug,
                anchor=anchor,
                **admission_kwargs,
            )
        campaign, record = (
            (admission.campaign, admission.record) if admission is not None
            else validate_session_loaded_context(loaded_context, campaign_slug, character_slug)
            if loaded_context is not None
            else validate_session_admission(
                response_admission, campaign_slug, character_slug, consume=False,
            )
            if response_admission is not None
            else load_character_context(campaign_slug, character_slug)
        )
        spellcasting_payload = dict(record.definition.spellcasting or {})
        read_subpage = normalize_character_read_subpage(
            request.values.get("page", ""),
            include_spellcasting=bool(
                campaign_supports_dnd5e_character_spellcasting_tools(campaign)
                and (
                    spellcasting_payload.get("spells")
                    or spellcasting_payload.get("slot_progression")
                    or spellcasting_payload.get("slot_lanes")
                )
            ),
            include_controls=(
                (admission is not None or has_session_mode_access(campaign_slug, character_slug))
                and campaign_supports_character_controls_routes(campaign)
            ),
            xianxia_read=xianxia_read_subpage_context_for_redirect(record.definition),
        )
        mode = request.values.get("mode", "").strip().lower()
        route_values = {
            "campaign_slug": campaign_slug,
            "character_slug": character_slug,
            "page": read_subpage,
            "_anchor": anchor,
        }
        if mode == "session":
            route_values["mode"] = mode
        return redirect(
            url_for("character_read_view", **route_values)
        )

    def redirect_to_character_controls(
        campaign_slug: str,
        character_slug: str,
        *,
        anchor: str | None = None,
    ):
        route_values = {
            "campaign_slug": campaign_slug,
            "character_slug": character_slug,
            "page": "controls",
            "_anchor": anchor,
        }
        requested_mode = request.values.get("mode", "").strip().lower()
        if requested_mode == "session" and has_session_mode_access(campaign_slug, character_slug):
            route_values["mode"] = requested_mode
        return redirect(url_for("character_read_view", **route_values))

    def redirect_to_campaign_session(
        campaign_slug: str,
        *,
        anchor: str | None = None,
        article_mode: str | None = None,
    ):
        return redirect(
            url_for(
                "campaign_session_view",
                campaign_slug=campaign_slug,
                article_mode=article_mode,
                _anchor=anchor,
            )
        )

    def redirect_to_campaign_session_dm(
        campaign_slug: str,
        *,
        anchor: str | None = None,
        article_mode: str | None = None,
        dm_view: str = "tools",
    ):
        return redirect(
            url_for(
                "campaign_session_dm_view",
                campaign_slug=campaign_slug,
                dm_view=dm_view,
                article_mode=article_mode,
                _anchor=anchor,
            )
        )

    def redirect_to_campaign_session_character(
        campaign_slug: str,
        character_slug: str,
        *,
        anchor: str | None = None,
        confirm_rest: str | None = None,
        admission: CharacterSessionAdmission | None = None,
        loaded_context: LoadedCharacterSessionContext | None = None,
        response_admission: CharacterSessionAdmission | None = None,
    ):
        if response_admission is not None and (admission is not None or loaded_context is not None):
            abort(403)
        campaign, record = (
            validate_session_admission(admission, campaign_slug, character_slug)
            if admission is not None
            else validate_session_loaded_context(loaded_context, campaign_slug, character_slug)
            if loaded_context is not None
            else validate_session_admission(
                response_admission, campaign_slug, character_slug, consume=False,
            )
            if response_admission is not None
            else load_character_context(campaign_slug, character_slug)
        )
        if not campaign_supports_character_session_routes(campaign):
            abort(404)
        spellcasting_payload = dict(record.definition.spellcasting or {})
        session_subpage = normalize_session_character_subpage(
            request.values.get("page", ""),
            include_spellcasting=bool(
                campaign_supports_dnd5e_character_spellcasting_tools(campaign)
                and (
                    spellcasting_payload.get("spells")
                    or spellcasting_payload.get("slot_progression")
                    or spellcasting_payload.get("slot_lanes")
                )
            ),
            xianxia_read=xianxia_read_subpage_context_for_redirect(record.definition),
        )
        route_values: dict[str, object] = {
            "campaign_slug": campaign_slug,
            "character": character_slug,
            "page": session_subpage,
            "_anchor": anchor,
        }
        normalized_confirm_rest = str(confirm_rest or "").strip().lower()
        if normalized_confirm_rest in {"short", "long"}:
            route_values["confirm_rest"] = normalized_confirm_rest
        if is_async_request() and request.values.get("fragment") == "1":
            route_values["fragment"] = "1"
        return redirect(url_for("campaign_play_view", view="character", **route_values))

    def redirect_to_campaign_combat(
        campaign_slug: str,
        *,
        anchor: str | None = None,
        combatant_id: int | None = None,
    ):
        return redirect(
            url_for(
                "campaign_combat_view",
                campaign_slug=campaign_slug,
                combatant=combatant_id,
                _anchor=anchor,
            )
        )

    def redirect_to_campaign_combat_dm(
        campaign_slug: str,
        *,
        anchor: str | None = None,
        combatant_id: int | None = None,
        combat_dm_view: str | None = None,
    ):
        route_values = {
            "campaign_slug": campaign_slug,
            "combatant": combatant_id,
            "_anchor": anchor,
        }
        if normalize_combat_dm_view(combat_dm_view or "") == "controls":
            route_values["view"] = "controls"
        return redirect(
            url_for(
                "campaign_combat_dm_view",
                **route_values,
            )
        )

    def redirect_to_campaign_combat_status(
        campaign_slug: str,
        *,
        anchor: str | None = None,
        combatant_id: int | None = None,
    ):
        return redirect(
            url_for(
                "campaign_combat_status_view",
                campaign_slug=campaign_slug,
                combatant=combatant_id,
                _anchor=anchor,
            )
        )

    def redirect_to_campaign_combat_character(
        campaign_slug: str,
        *,
        anchor: str | None = None,
        combatant_id: int | None = None,
    ):
        return redirect(
            url_for(
                "campaign_combat_character_view",
                campaign_slug=campaign_slug,
                combatant=combatant_id,
                _anchor=anchor,
            )
        )

    def redirect_to_campaign_dm_content(
        campaign_slug: str,
        *,
        anchor: str | None = None,
        article_mode: str | None = None,
        subpage: str | None = None,
    ):
        normalized_subpage = normalize_dm_content_subpage(subpage or "")
        if normalized_subpage:
            return redirect(
                url_for(
                    "campaign_dm_content_subpage_view",
                    campaign_slug=campaign_slug,
                    dm_content_subpage=normalized_subpage,
                    article_mode=article_mode or None,
                    _anchor=anchor,
                )
            )
        return redirect(
            url_for(
                "campaign_dm_content_view",
                campaign_slug=campaign_slug,
                article_mode=article_mode or None,
                _anchor=anchor,
            )
        )

    def is_async_request() -> bool:
        return request.headers.get("X-Requested-With", "").lower() == "xmlhttprequest"

    def render_flash_stack_html() -> str:
        return render_template("_flash_stack.html")

    def parse_live_detail_state_token_header() -> str:
        return parse_shared_live_detail_state_token_header(request.headers)

    def attach_live_response_diagnostics(
        response,
        *,
        view_name: str,
        changed: bool,
        state_check_ms: float,
        render_ms: float,
        snapshot_sync_metrics: PlayerCharacterSnapshotSyncMetrics | None = None,
        live_revision: int | None = None,
    ):
        query_metrics = get_db_query_metrics()
        query_count = int(query_metrics["query_count"] or 0)
        query_time_ms = float(query_metrics["query_time_ms"] or 0.0)
        write_count = int(query_metrics["write_count"] or 0)
        write_time_ms = float(query_metrics["write_time_ms"] or 0.0)
        commit_count = int(query_metrics["commit_count"] or 0)
        commit_time_ms = float(query_metrics["commit_time_ms"] or 0.0)
        rollback_count = int(query_metrics["rollback_count"] or 0)
        rollback_time_ms = float(query_metrics["rollback_time_ms"] or 0.0)
        request_started_at = getattr(g, "live_request_started_at", None)
        request_time_ms = (
            (time.perf_counter() - request_started_at) * 1000
            if isinstance(request_started_at, float)
            else state_check_ms + render_ms
        )
        payload_bytes = len(response.get_data())
        live_response_summary = {
            "view": view_name,
            "path": sanitize_request_path(request.path),
            "changed": changed,
            "live_revision": live_revision,
            "query_count": query_count,
            "query_time_ms": round(query_time_ms, 2),
            "request_time_ms": round(request_time_ms, 2),
            "state_check_ms": round(state_check_ms, 2),
            "render_ms": round(render_ms, 2),
            "write_count": write_count,
            "write_time_ms": round(write_time_ms, 2),
            "commit_count": commit_count,
            "commit_time_ms": round(commit_time_ms, 2),
            "rollback_count": rollback_count,
            "rollback_time_ms": round(rollback_time_ms, 2),
            "payload_bytes": payload_bytes,
        }
        if snapshot_sync_metrics is not None:
            live_response_summary.update(snapshot_sync_metrics.to_diagnostics_payload())

        slow_log_threshold_ms = float(app.config.get("LIVE_SLOW_LOG_THRESHOLD_MS") or 0.0)

        if app.config["LIVE_DIAGNOSTICS"]:
            server_timing_parts = [
                f"state-check;dur={state_check_ms:.2f}",
                f"db;dur={query_time_ms:.2f}",
                f"render;dur={render_ms:.2f}",
                f"total;dur={request_time_ms:.2f}",
            ]
            response.headers["Server-Timing"] = ", ".join(server_timing_parts)
            response.headers["X-Live-State-Changed"] = "true" if changed else "false"
            if live_revision is not None:
                response.headers["X-Live-Revision"] = str(live_revision)
            response.headers["X-Live-Payload-Bytes"] = str(payload_bytes)
            response.headers["X-Live-Query-Count"] = str(query_count)
            response.headers["X-Live-Query-Time-Ms"] = f"{query_time_ms:.2f}"
            response.headers["X-Live-Write-Count"] = str(write_count)
            response.headers["X-Live-Write-Time-Ms"] = f"{write_time_ms:.2f}"
            response.headers["X-Live-Commit-Count"] = str(commit_count)
            response.headers["X-Live-Commit-Time-Ms"] = f"{commit_time_ms:.2f}"
            response.headers["X-Live-Request-Time-Ms"] = f"{request_time_ms:.2f}"
            response.headers["X-Live-View"] = view_name
            if snapshot_sync_metrics is not None:
                response.headers["X-Live-Snapshot-Sync"] = json.dumps(
                    snapshot_sync_metrics.to_diagnostics_payload(),
                    sort_keys=True,
                )
            app.logger.info("live_response %s", json.dumps(live_response_summary, sort_keys=True))

        if slow_log_threshold_ms > 0 and request_time_ms >= slow_log_threshold_ms:
            app.logger.warning("slow_live_response %s", json.dumps(live_response_summary, sort_keys=True))
        return response

    def build_live_json_response(
        payload: dict[str, object],
        *,
        view_name: str,
        changed: bool,
        live_revision: int | None,
        state_check_ms: float,
        render_ms: float,
        snapshot_sync_metrics: PlayerCharacterSnapshotSyncMetrics | None = None,
    ):
        response = jsonify(payload)
        return attach_live_response_diagnostics(
            response,
            view_name=view_name,
            changed=changed,
            live_revision=live_revision,
            state_check_ms=state_check_ms,
            render_ms=render_ms,
            snapshot_sync_metrics=snapshot_sync_metrics,
        )

    def build_combat_live_metadata(
        campaign_slug: str,
        combat_subpage: str,
        *,
        selected_combatant_id: int | None = None,
        combat_dm_view: str | None = None,
    ) -> dict[str, object]:
        combat_service = get_campaign_combat_service()
        snapshot_sync_metrics = combat_service.sync_player_character_snapshots(
            campaign_slug,
            blocking=False,
        )
        if selected_combatant_id is None:
            selected_combatant_id = parse_requested_combatant_id()
        live_revision = combat_service.get_live_revision(campaign_slug)
        can_manage_combat = can_manage_campaign_combat(campaign_slug)
        owned_character_slugs = (
            frozenset() if can_manage_combat else frozenset(get_owned_character_slugs(campaign_slug))
        )
        return {
            "snapshot_sync_metrics": snapshot_sync_metrics,
            "live_revision": live_revision,
            "owned_character_slugs": owned_character_slugs,
            "live_view_token": build_shared_combat_live_view_token(
                campaign_slug,
                combat_subpage,
                selected_combatant_id=selected_combatant_id,
                combat_dm_view=combat_dm_view,
                can_manage_combat=can_manage_combat,
                owned_character_slugs=owned_character_slugs,
                normalize_combat_dm_view=normalize_combat_dm_view,
            ),
        }

    def build_session_live_metadata(campaign_slug: str, session_subpage: str) -> dict[str, object]:
        session_service = get_campaign_session_service()
        current_preferences = get_current_user_preferences()
        return {
            "live_revision": session_service.get_live_revision(campaign_slug),
            "live_view_token": build_shared_session_live_view_token(
                campaign_slug,
                session_subpage,
                session_chat_order=current_preferences.session_chat_order,
                can_manage_session=can_manage_campaign_session(campaign_slug),
                can_post_session_messages=can_post_campaign_session_messages(campaign_slug),
            ),
        }

    def build_session_manager_state_token(
        *,
        active_session_id: int | None,
        staged_articles: list[dict[str, object]],
        revealed_articles: list[dict[str, object]],
        session_logs: list[dict[str, object]],
    ) -> str:
        def article_token(article: dict[str, object]) -> str:
            payload = [
                str(article.get("id") or ""),
                str(article.get("status") or ""),
                str(article.get("base_token") or ""),
                str(article.get("title") or ""),
                str(article.get("source_page_ref") or ""),
                str(article.get("source_title") or ""),
                str(article.get("source_url") or ""),
                str(article.get("body_markdown") or ""),
                str(article.get("image_url") or ""),
                str(article.get("image_updated_at") or ""),
                str(article.get("image_content_digest") or ""),
                str(article.get("image_filename") or ""),
                str(article.get("image_media_type") or ""),
                str(article.get("image_alt") or ""),
                str(article.get("image_caption") or ""),
                str(article.get("converted_page_title") or ""),
                str(article.get("converted_page_url") or ""),
                str(article.get("converted_page_reveal_after_session") or ""),
            ]
            digest = hashlib.sha1(json.dumps(payload, separators=(",", ":")).encode("utf-8")).hexdigest()[:12]
            return f"{article.get('id') or ''}:{digest}"

        staged_ids = ",".join(article_token(article) for article in staged_articles)
        revealed_ids = ",".join(article_token(article) for article in revealed_articles)
        log_ids = ",".join(str(log["id"]) for log in session_logs)
        return f"{active_session_id or 0}|{staged_ids}|{revealed_ids}|{log_ids}"

    def build_combat_live_state_token(tracker_view: dict[str, object]) -> str:
        combatants = tracker_view.get("combatants", [])
        parts = [
            str(tracker_view.get("round_number", "")),
            str(tracker_view.get("current_turn_label", "")),
            str(tracker_view.get("combatant_count", "")),
        ]
        for combatant in combatants:
            conditions = combatant.get("conditions", [])
            condition_text = ",".join(
                f"{condition['id']}:{condition['name']}:{condition['duration_text']}"
                for condition in conditions
            )
            parts.append(
                "|".join(
                    [
                        str(combatant.get("id", "")),
                        str(combatant.get("turn_value", "")),
                        str(combatant.get("dexterity_modifier", "")),
                        str(combatant.get("initiative_priority", "")),
                        str(combatant.get("current_hp", "")),
                        str(combatant.get("max_hp", "")),
                        str(combatant.get("temp_hp", "")),
                        str(combatant.get("movement_total", "")),
                        str(combatant.get("movement_remaining", "")),
                        "1" if combatant.get("has_action") else "0",
                        "1" if combatant.get("has_bonus_action") else "0",
                        "1" if combatant.get("has_reaction") else "0",
                        "1" if combatant.get("is_current_turn") else "0",
                        str(combatant.get("source_identity", "")),
                        condition_text,
                    ]
                )
            )
        return "||".join(parts)

    def build_selected_combatant_state_token(
        tracker_view: dict[str, object],
        selected_combatant: dict[str, object] | None,
    ) -> str:
        if not selected_combatant:
            return ""
        return build_combat_live_state_token(
            {
                "round_number": tracker_view.get("round_number", 1),
                "current_turn_label": tracker_view.get("current_turn_label", ""),
                "combatant_count": 1,
                "combatants": [
                    {
                        **selected_combatant,
                        "source_identity": "|".join(
                            [
                                str(selected_combatant.get("source_kind", "")),
                                str(selected_combatant.get("source_ref", "")),
                                str(selected_combatant.get("combatant_revision", "")),
                                str(selected_combatant.get("state_revision", "")),
                            ]
                        ),
                    }
                ],
            }
        )

    def parse_expected_revision() -> int:
        raw_value = request.form.get("expected_revision", "").strip()
        if not raw_value:
            raise ValueError("Missing sheet revision. Refresh the page and try again.")
        return int(raw_value)

    def parse_expected_combatant_revision() -> int | None:
        raw_value = request.form.get("expected_combatant_revision", "").strip()
        if not raw_value:
            return None
        return int(raw_value)

    def parse_hit_dice_current_values() -> dict[int, str] | None:
        values: dict[int, str] = {}
        for key, value in request.form.items():
            if not key.startswith("hit_dice_d"):
                continue
            raw_faces = key.removeprefix("hit_dice_d").strip()
            if not raw_faces:
                continue
            try:
                faces = int(raw_faces)
            except ValueError:
                continue
            values[faces] = value
        return values or None

    def get_owned_character_slugs(campaign_slug: str) -> set[str]:
        user = get_current_user()
        if (
            user is None
            or get_campaign_role(campaign_slug) != "player"
            or not can_access_campaign_scope(campaign_slug, "campaign")
        ):
            return set()
        assignments = get_auth_store().list_character_assignments_for_user(
            user.id,
            campaign_slug=campaign_slug,
        )
        return {assignment.character_slug for assignment in assignments}

    def can_access_session_character_surface(campaign_slug: str, character_slug: str) -> bool:
        if can_access_campaign_scope(campaign_slug, "session"):
            return can_manage_campaign_session(campaign_slug) or has_session_mode_access(
                campaign_slug, character_slug
            )
        return get_campaign_role(campaign_slug) == "player" and has_session_mode_access(
            campaign_slug, character_slug
        )

    def is_session_character_return_requested(campaign_slug: str, character_slug: str) -> bool:
        return (
            request.values.get("return_view", "").strip().lower() == "session-character"
            and can_access_session_character_surface(campaign_slug, character_slug)
        )

    def ensure_active_session_for_session_character_mutation(
        campaign_slug: str,
        character_slug: str,
        *,
        anchor: str,
        admission: CharacterSessionAdmission | None = None,
        loaded_context: LoadedCharacterSessionContext | None = None,
        response_admission: CharacterSessionAdmission | None = None,
    ):
        if response_admission is not None and (admission is not None or loaded_context is not None):
            abort(403)
        admission_kwargs = {}
        if loaded_context is not None:
            validate_session_loaded_context(loaded_context, campaign_slug, character_slug)
            admission_kwargs["loaded_context"] = loaded_context
        if admission is not None:
            validate_session_admission(admission, campaign_slug, character_slug)
            admission_kwargs["admission"] = admission
        if response_admission is not None:
            admission_kwargs["response_admission"] = response_admission
        if not is_session_character_return_requested(campaign_slug, character_slug):
            return None
        if get_campaign_session_service().get_active_session(campaign_slug) is not None:
            return None
        flash(
            "The live session has ended. Session character editing is no longer available.",
            "error",
        )
        return redirect_to_campaign_session_character(
            campaign_slug,
            character_slug,
            anchor=anchor,
            **admission_kwargs,
        )

    def list_session_accessible_character_records(campaign_slug: str):
        return [
            record
            for record in get_character_repository().list_visible_characters(campaign_slug)
            if can_access_session_character_surface(campaign_slug, record.definition.character_slug)
        ]

    def get_default_session_character_slug(
        campaign_slug: str,
        *,
        accessible_records=None,
    ) -> str | None:
        owned_character_slugs = get_owned_character_slugs(campaign_slug)
        if not owned_character_slugs:
            return None
        records = (
            accessible_records
            if accessible_records is not None
            else list_session_accessible_character_records(campaign_slug)
        )
        for record in records:
            character_slug = record.definition.character_slug
            if character_slug in owned_character_slugs:
                return character_slug
        return None

    def build_session_character_read_view_url(
        campaign_slug: str,
        character_slug: str,
        session_subpage: str,
        *,
        xianxia_read: dict[str, object] | None = None,
    ) -> str:
        if xianxia_read:
            read_page = normalize_session_character_subpage(
                session_subpage,
                xianxia_read=xianxia_read,
            )
            anchor = ""
        else:
            read_page, anchor = SESSION_CHARACTER_FULL_SHEET_PAGE_MAP.get(
                session_subpage,
                ("quick", ""),
            )
        href = url_for(
            "character_read_view",
            campaign_slug=campaign_slug,
            character_slug=character_slug,
            page=read_page,
        )
        return f"{href}{anchor}" if anchor else href

    def find_tracked_player_combatant_for_character(
        campaign_slug: str,
        character_slug: str,
        *,
        campaign=None,
    ):
        if not character_slug:
            return None
        campaign = campaign if campaign is not None else load_campaign_context(campaign_slug)
        if not supports_combat_tracker(campaign.system):
            return None
        for combatant in get_campaign_combat_service().list_combatants(
            campaign_slug,
            sync_player_character_snapshots=False,
        ):
            if combatant.is_player_character and combatant.character_slug == character_slug:
                return combatant
        return None

    def build_session_character_empty_state(
        campaign_slug: str,
        *,
        can_manage_session: bool,
        accessible_records: list[object],
    ) -> tuple[str, str]:
        if can_manage_session:
            return (
                "No session character available",
                "No active visible characters are available to open from the Session feature right now.",
            )

        role = get_campaign_role(campaign_slug)
        if role == "observer":
            return (
                "Character tab unavailable",
                "Observers stay on the main Session page. Only assigned players, DMs, and admins "
                "can open the Character surface.",
            )
        if role == "player":
            return (
                "No session character available",
                "This account does not currently have a session-enabled character assigned in this "
                "campaign. Assigned players can open only their own session-enabled character here.",
            )
        if accessible_records:
            return (
                "No session character available",
                "No session-enabled character is available to open right now.",
            )
        return (
            "Character tab unavailable",
            "Only assigned players, DMs, and admins can open the Session character surface.",
        )

    def build_combat_route_values(
        campaign_slug: str,
        *,
        selected_combatant_id: int | None = None,
        selected_character_slug: str | None = None,
    ) -> dict[str, object]:
        route_values: dict[str, object] = {"campaign_slug": campaign_slug}
        if selected_combatant_id is not None:
            route_values["combatant"] = selected_combatant_id
        elif selected_character_slug:
            route_values["character"] = selected_character_slug
        return route_values

    def player_combat_handoff_url(campaign_slug: str, *, combatant_id: int | None = None):
        # Navigation only. Native scope/target/mutation checks remain the caller's
        # responsibility; the destination independently authorizes every read.
        campaign = load_campaign_context(campaign_slug)
        if not supports_combat_tracker(campaign.system) or can_manage_campaign_combat(campaign_slug):
            return None
        return url_for("campaign_play_view", campaign_slug=campaign_slug, view="combat",
                       combatant=combatant_id,
                       _anchor=f"combatant-{combatant_id}" if combatant_id is not None else None)

    def build_combat_surface_urls(
        campaign_slug: str,
        *,
        combat_subpage: str,
        selected_combatant_id: int | None = None,
        combat_dm_view: str | None = None,
    ) -> dict[str, str]:
        route_values = build_combat_route_values(
            campaign_slug,
            selected_combatant_id=selected_combatant_id,
        )
        if combat_subpage == "dm":
            normalized_dm_view = normalize_combat_dm_view(combat_dm_view or "")
            if normalized_dm_view == "controls":
                route_values["view"] = "controls"
        view_endpoint = {
            "combat": "campaign_combat_view",
            "dm": "campaign_combat_dm_view",
            "status": "campaign_combat_dm_view",
        }.get(combat_subpage)
        live_endpoint = {
            "combat": "campaign_combat_live_state",
            "dm": "campaign_combat_dm_live_state",
            "status": "campaign_combat_status_live_state",
        }.get(combat_subpage)
        if view_endpoint is None or live_endpoint is None:
            return {"page_url": "", "live_url": ""}
        return {
            "page_url": url_for(view_endpoint, **route_values),
            "live_url": url_for(live_endpoint, **route_values),
        }

    def parse_requested_combatant_id(
        *,
        raw_value: str | None = None,
        strict: bool = False,
    ) -> int | None:
        normalized = (raw_value if raw_value is not None else request.args.get("combatant", "")).strip()
        if not normalized:
            return None
        try:
            return int(normalized)
        except ValueError:
            if strict:
                abort(404)
            return None

    def get_requested_combatant_id_from_values() -> int | None:
        return parse_requested_combatant_id(raw_value=request.values.get("combatant", ""))

    def resolve_selected_tracker_combatant(
        tracker_view: dict[str, object],
        combatants: list[object],
        *,
        explicit_combatant_id: int | None = None,
        strict_explicit: bool = False,
    ) -> tuple[object | None, dict[str, object] | None]:
        combatants_by_id = {combatant.id: combatant for combatant in combatants if getattr(combatant, "id", None) is not None}
        presented_combatants_by_id = {
            int(combatant["id"]): combatant
            for combatant in list(tracker_view.get("combatants") or [])
            if combatant.get("id") is not None
        }

        if explicit_combatant_id is not None:
            combatant_record = combatants_by_id.get(explicit_combatant_id)
            presented_combatant = presented_combatants_by_id.get(explicit_combatant_id)
            if combatant_record is not None and presented_combatant is not None:
                return combatant_record, presented_combatant
            if strict_explicit:
                abort(404)

        current_turn_id = next(
            (
                int(combatant["id"])
                for combatant in list(tracker_view.get("combatants") or [])
                if combatant.get("is_current_turn")
            ),
            None,
        )
        if current_turn_id is not None:
            combatant_record = combatants_by_id.get(current_turn_id)
            presented_combatant = presented_combatants_by_id.get(current_turn_id)
            if combatant_record is not None and presented_combatant is not None:
                return combatant_record, presented_combatant

        if combatants:
            first_combatant = combatants[0]
            presented_combatant = presented_combatants_by_id.get(first_combatant.id)
            if presented_combatant is not None:
                return first_combatant, presented_combatant

        return None, None

    def list_accessible_combat_character_rows(
        combatants: list[object],
        tracker_view: dict[str, object],
        character_records_by_slug: dict[str, object],
        *,
        campaign_slug: str,
        can_manage_combat: bool,
        owned_character_slugs: set[str] | frozenset[str] | None = None,
    ) -> list[dict[str, object]]:
        if can_manage_combat:
            return []
        owned_character_slugs = owned_character_slugs if owned_character_slugs is not None else get_owned_character_slugs(
            campaign_slug
        )
        presented_combatants_by_id = {
            int(combatant["id"]): combatant
            for combatant in list(tracker_view.get("combatants") or [])
            if combatant.get("id") is not None
        }
        rows = []
        for combatant in combatants:
            if not combatant.is_player_character or not combatant.character_slug:
                continue
            if combatant.character_slug not in owned_character_slugs:
                continue
            record = character_records_by_slug.get(combatant.character_slug)
            presented_combatant = presented_combatants_by_id.get(combatant.id)
            if record is None or presented_combatant is None:
                continue
            rows.append(
                {
                    "combatant_record": combatant,
                    "combatant": presented_combatant,
                    "record": record,
                }
            )
        return rows

    def build_combat_subpages(
        campaign_slug: str,
        *,
        current_subpage: str,
        include_character_subpage: bool = True,
        selected_combatant_id: int | None = None,
        selected_character_combatant_id: int | None = None,
        selected_character_slug: str | None = None,
    ) -> list[dict[str, object]]:
        focused_route_values = build_combat_route_values(
            campaign_slug,
            selected_combatant_id=selected_combatant_id,
        )
        character_route_values = build_combat_route_values(
            campaign_slug,
            selected_combatant_id=(
                selected_character_combatant_id
                if selected_character_combatant_id is not None
                else selected_combatant_id
            ),
            selected_character_slug=selected_character_slug,
        )

        subpages = [
            {
                "slug": "combat",
                "label": COMBAT_SUBPAGE_LABELS["combat"],
                "href": url_for("campaign_combat_view", **focused_route_values),
                "is_active": current_subpage == "combat",
            },
        ]
        if include_character_subpage:
            subpages.append(
                {
                    "slug": "character",
                    "label": COMBAT_SUBPAGE_LABELS["character"],
                    "href": url_for("campaign_combat_character_view", **character_route_values),
                    "is_active": current_subpage == "character",
                }
            )
        if can_manage_campaign_combat(campaign_slug):
            dm_route_values = dict(focused_route_values)
            dm_route_values["view"] = "controls"
            subpages.append(
                {
                    "slug": "status",
                    "label": COMBAT_SUBPAGE_LABELS["status"],
                    "href": url_for("campaign_combat_dm_view", **focused_route_values),
                    "is_active": current_subpage == "status",
                }
            )
            subpages.append(
                {
                    "slug": "dm",
                    "label": COMBAT_SUBPAGE_LABELS["dm"],
                    "href": url_for("campaign_combat_dm_view", **dm_route_values),
                    "is_active": current_subpage == "dm",
                }
            )
        return subpages

    def require_supported_combat_system(campaign_slug: str):
        campaign = load_campaign_context(campaign_slug)
        if not supports_combat_tracker(campaign.system):
            flash(
                f"Combat tracker support for {campaign.system or 'this system'} is not available yet.",
                "error",
            )
            return None
        return campaign

    def campaign_supports_native_character_tools(campaign) -> bool:
        return supports_native_character_tools(getattr(campaign, "system", ""))

    def campaign_supports_native_character_create(campaign) -> bool:
        return supports_native_character_create(getattr(campaign, "system", ""))

    def campaign_supports_native_character_advancement(campaign) -> bool:
        return supports_native_character_advancement(getattr(campaign, "system", ""))

    def campaign_supports_dnd5e_character_spellcasting_tools(campaign) -> bool:
        return supports_dnd5e_character_spellcasting_tools(getattr(campaign, "system", ""))

    def campaign_supports_character_read_routes(campaign) -> bool:
        return supports_character_read_routes(getattr(campaign, "system", ""))

    def campaign_supports_character_session_routes(campaign) -> bool:
        return supports_character_session_routes(getattr(campaign, "system", ""))

    def campaign_supports_character_controls_routes(campaign) -> bool:
        return supports_character_controls_routes(getattr(campaign, "system", ""))

    def redirect_unsupported_native_character_tools(
        campaign_slug: str,
        *,
        character_slug: str | None = None,
        message: str | None = None,
    ):
        flash(message or NATIVE_CHARACTER_TOOLS_UNSUPPORTED_MESSAGE, "error")
        if character_slug is None:
            return redirect(url_for("character_roster_view", campaign_slug=campaign_slug))
        return redirect(
            url_for(
                "character_read_view",
                campaign_slug=campaign_slug,
                character_slug=character_slug,
            )
        )

    def redirect_unsupported_dnd5e_character_spellcasting_tools(
        campaign_slug: str,
        character_slug: str,
    ):
        flash(DND5E_CHARACTER_SPELLCASTING_TOOLS_UNSUPPORTED_MESSAGE, "error")
        return redirect(
            url_for(
                "character_read_view",
                campaign_slug=campaign_slug,
                character_slug=character_slug,
            )
        )

    def build_campaign_help_context(campaign_slug: str) -> dict[str, object]:
        campaign = load_campaign_context(campaign_slug)
        return build_shared_campaign_help_context(campaign_slug, campaign=campaign)





    app.extensions["campaign_help_context_builder"] = build_campaign_help_context

    def merge_condition_options(*option_sets: list[str] | tuple[str, ...]) -> list[str]:
        merged: list[str] = []
        seen: set[str] = set()
        for option_set in option_sets:
            for option in option_set:
                normalized = normalize_lookup(str(option or ""))
                if not normalized or normalized in seen:
                    continue
                seen.add(normalized)
                merged.append(str(option).strip())
        return merged

    def render_protected_character_conflict(
        campaign_slug: str,
        character_slug: str,
        *,
        notes_draft: str | None = None,
        physical_description_draft: str | None = None,
        background_draft: str | None = None,
        session_surface: bool = False,
        protected_conflict: bool = False,
        show_unprotected: bool = False,
        recovery_draft_names: tuple[str, ...] = (),
        refresh_href: str | None = None,
        recovery_message: str | None = None,
        status_code: int = 409,
        reselect_portrait: bool = False,
        mutation_outcome: str = "character-revision-conflict",
    ):
        # This is reached only after an authorized mutation refused. Do not
        # reload a protected Character just to display the caller's own draft.
        if request.method != "POST" or not (
            protected_conflict or show_unprotected
            or is_character_reconciliation_protected(campaign_slug, character_slug)
        ):
            return None
        campaign = load_character_campaign_context(campaign_slug, character_slug)
        drafts = [
            ("player_notes_markdown", "Your unsaved notes", notes_draft),
            ("physical_description_markdown", "Your unsaved description", physical_description_draft),
            ("background_markdown", "Your unsaved background", background_draft),
        ]
        # Only route-owned, visible form fields may be copied from the request.
        # Existing notes drafts retain their original behavior above. New form
        # drafts are bounded, with any omitted text disclosed in the response.
        remaining_draft_chars = 32000
        shown_form_drafts = 0
        form_drafts_incomplete = False
        seen_names: set[str] = set()
        for name in recovery_draft_names:
            if name in seen_names or name not in request.form:
                continue
            seen_names.add(name)
            values = request.form.getlist(name)
            if len(values) > 1:
                form_drafts_incomplete = True
            value = values[0]
            if shown_form_drafts >= 77 or remaining_draft_chars <= 0:
                form_drafts_incomplete = True
                continue
            shown = value[:min(2000, remaining_draft_chars)]
            if len(shown) < len(value):
                form_drafts_incomplete = True
            drafts.append((name, name.replace("_", " ").title()[:100], shown))
            remaining_draft_chars -= len(shown)
            shown_form_drafts += 1
        if physical_description_draft is not None or background_draft is not None:
            page = "personal"
        elif notes_draft is not None:
            page = "notes"
        else:
            # Validate navigation vocabulary only; do not derive a protected sheet.
            requested_page = request.form.get("page", "").strip().lower()
            allowed_pages = (
                set(CHARACTER_READ_SUBPAGE_LABELS) | set(SESSION_CHARACTER_SECTION_LABELS)
                | set(XIANXIA_SESSION_CHARACTER_SECTION_ALIASES.values())
            )
            page = requested_page if requested_page in allowed_pages else ("overview" if session_surface else "quick")
        mode = "session" if request.form.get("mode") == "session" else "read"
        if refresh_href is None:
            if session_surface:
                refresh_href = url_for("campaign_play_view", view="character", campaign_slug=campaign_slug, character=character_slug, page=page)
            else:
                refresh_href = url_for("character_read_view", campaign_slug=campaign_slug, character_slug=character_slug, page=page, mode=mode)
        response = make_response(render_template(
            "character_write_conflict.html", campaign=campaign,
            active_nav="session" if session_surface else "characters",
            conflict_drafts=[draft for draft in drafts if draft[2] is not None],
            conflict_page=page, conflict_mode=mode,
            conflict_character_slug=character_slug,
            session_surface=session_surface, refresh_href=refresh_href,
            recovery_message=recovery_message[:600] if recovery_message is not None else None,
            reselect_portrait=reselect_portrait,
            form_drafts_incomplete=form_drafts_incomplete,
        ), status_code)
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["X-Live-Mutation-Outcome"] = mutation_outcome
        return response

    def render_prepared_notes_error(
        campaign_slug: str, character_slug: str, *, notes_draft,
        physical_description_draft=None, background_draft=None,
        status_code: int, protected_conflict: bool, session_surface: bool,
    ):
        # A refused Notes save needs the caller's draft and a refresh link,
        # not reconstruction of the current character just to render an error.
        # Reuse the established draft-only recovery surface and its protocol.
        from .prepared_character_runtime import participating_write_request, _access_observation
        from .prepared_character_writes import _native_notes_policies
        if (status_code not in {400, 409} or protected_conflict
                or request.endpoint != "character_session_notes"
                or getattr(g, "prepared_character_write", False)
                or (not session_surface and request.values.get("mode", "").strip().lower() == "session")
                or type(notes_draft) is not str
                or physical_description_draft is not None or background_draft is not None
                or request.values.get("page", "").strip().lower() != "notes"
                or request.values.get("confirm_rest", "").strip()
                or not participating_write_request(campaign_slug, character_slug)
                or not _native_notes_policies(get_character_state_service())):
            return None
        from .auth import clear_campaign_visibility_cache
        from .db import get_db
        db = get_db()
        if db.in_transaction:
            return None
        db.execute("BEGIN")
        try:
            observation = _access_observation(db, campaign_slug)
            clear_campaign_visibility_cache(campaign_slug)
            allowed = observation is not None and (
                can_access_campaign_scope(campaign_slug, "characters")
                or can_access_own_character(campaign_slug, character_slug)
            ) and has_session_mode_access(campaign_slug, character_slug)
        finally:
            db.rollback()
        if not allowed:
            abort(403)
        message = (
            "This sheet changed before your note could be saved. Keep a copy of your draft, "
            "then refresh Notes and review the current sheet before trying again."
            if status_code == 409 else
            "Your note was not saved because its submission was invalid. Keep a copy of your draft, "
            "then refresh Notes before correcting and submitting it again."
        )
        return render_protected_character_conflict(
            campaign_slug, character_slug, notes_draft=notes_draft,
            session_surface=session_surface, show_unprotected=True,
            status_code=status_code, recovery_message=message,
        )

    def render_character_page(
        campaign_slug: str,
        character_slug: str,
        *,
        notes_draft: str | None = None,
        physical_description_draft: str | None = None,
        background_draft: str | None = None,
        force_session_mode: bool = False,
        status_code: int = 200,
        protected_conflict: bool = False,
    ):
        if status_code == 409:
            protected_response = render_protected_character_conflict(
                campaign_slug, character_slug, notes_draft=notes_draft,
                physical_description_draft=physical_description_draft,
                background_draft=background_draft,
                protected_conflict=protected_conflict,
            )
            if protected_response is not None:
                return protected_response
        notes_error = render_prepared_notes_error(
            campaign_slug, character_slug, notes_draft=notes_draft,
            physical_description_draft=physical_description_draft, background_draft=background_draft,
            status_code=status_code, protected_conflict=protected_conflict, session_surface=False,
        )
        if notes_error is not None:
            return notes_error
        from .prepared_character_runtime import participating_request
        from .prepared_character_reader import build_character_context
        from .prepared_character_live import LiveOverlayUnavailable
        try:
            prepared_context = build_character_context(campaign_slug, character_slug,
                enabled=(participating_request(campaign_slug, character_slug)
                    and (request.values.get("page", "").strip().lower() != "inventory"
                         or _native_full_inventory_manager_builder(app) is not None)),
                force_session_mode=force_session_mode, status_code=status_code,
                protected_conflict=protected_conflict, notes_draft=notes_draft,
                physical_description_draft=physical_description_draft,
                background_draft=background_draft)
        except LiveOverlayUnavailable:
            g.prepared_character_reads = []
            prepared_context = None
        if prepared_context is not None:
            return render_template("character_read.html", **prepared_context), status_code
        campaign, record = load_character_context(campaign_slug, character_slug)
        if not campaign_supports_character_read_routes(campaign):
            abort(404)
        native_character_tools_supported = campaign_supports_native_character_tools(campaign)
        dnd5e_spellcasting_tools_supported = campaign_supports_dnd5e_character_spellcasting_tools(campaign)
        can_use_session_mode = (
            has_session_mode_access(campaign_slug, character_slug)
            and campaign_supports_character_session_routes(campaign)
        )
        can_manage_character = can_manage_campaign_session(campaign_slug)
        requested_mode = request.values.get("mode", "").strip().lower()
        requested_session_mode = requested_mode == "session"
        requested_character_subpage = request.values.get("page", "").strip().lower()
        scoped_dnd_read = bool(
            is_dnd_5e_system(getattr(campaign, "system", ""))
            and is_dnd_5e_system(getattr(record.definition, "system", ""))
        )
        with selected_character_read_context(
            record, campaign=campaign, systems_service=get_systems_service(),
            page_store=get_campaign_page_store(),
            enabled=(scoped_dnd_read and requested_character_subpage in {"", "quick", "inventory"}
                and request.method in {"GET", "HEAD"} and status_code == 200
                and not protected_conflict and notes_draft is None
                and physical_description_draft is None and background_draft is None
                and request.values.get("confirm_rest", "").strip().lower() not in {"short", "long"}),
        ) as (read_systems_service, read_page_store):
            from .committed_publication import active
            from .db import get_db
            source_phase_features_read = bool(
                scoped_dnd_read
                and requested_character_subpage == "features"
                and request.method in {"GET", "HEAD"}
                and status_code == 200
                and not protected_conflict
                and not get_db().in_transaction
                and active()
            )
            character_read_effective_visibility = (
                {
                    scope: get_effective_campaign_visibility(campaign_slug, scope)
                    for scope in ("campaign", "characters", "wiki", "systems")
                }
                if scoped_dnd_read
                else {}
            )
            with measure_character_read_component("page-records"):
                campaign_page_records = list_visible_character_page_records_for_store(
                    read_page_store, campaign_slug, campaign,
                    include_body=not scoped_dnd_read, excluded_sections={"Sessions"},
                )
                builder_campaign_page_records = [
                    page_record
                    for page_record in campaign_page_records
                    if str(page_record.page.section or "").strip()
                    in BUILDER_RELEVANT_CAMPAIGN_SECTIONS
                ]
            visible_campaign_page_manifest = list(campaign_page_records)

            def materialize_feature_phase_pages(phase, phase_campaign, *, section):
                # Rebuild the original shell-then-section body union in THIS
                # snapshot; no Page from the earlier phase becomes trusted input.
                with measure_character_read_component("page-records"):
                    shell_pages = materialize_dnd_character_read_page_records(
                        phase.page_store(), campaign_slug, visible_campaign_page_manifest,
                        record.definition, record.state_record.state or {},
                        section="shell", campaign=phase_campaign,
                    )
                    if section == "shell":
                        return shell_pages
                    return materialize_dnd_character_read_page_records(
                        phase.page_store(), campaign_slug,
                        shell_pages or visible_campaign_page_manifest,
                        record.definition, record.state_record.state or {},
                        section=section, campaign=phase_campaign,
                    )

            include_controls_subpage = (
                can_use_session_mode and campaign_supports_character_controls_routes(campaign)
            )
            shell_projection: dict[str, object] = {}
            include_spellcasting_subpage = False
            available_character_subpages: dict[str, str] = {}
            character_subpage = ""
            if scoped_dnd_read:
                shell_campaign_page_records: list[object] | None = None
                shell_projection_key = build_character_read_projection_cache_key(
                    "dnd-shell",
                    campaign_slug=campaign_slug,
                    record=record,
                    systems_service=read_systems_service,
                    campaign_page_records=visible_campaign_page_manifest,
                    campaign_current_session=campaign.current_session,
                    effective_visibility=character_read_effective_visibility,
                )

                def build_character_shell_projection() -> dict[str, object]:
                    nonlocal shell_campaign_page_records
                    if source_phase_features_read and not get_db().in_transaction and active():
                        from copy import deepcopy
                        from .character_source_reads import native_character_source_context
                        proposed = None
                        with native_character_source_context(
                            record, systems_service=read_systems_service, campaign=campaign,
                            purpose="character-shell-read",
                        ) as (phase, reader, _pages, _owner):
                            if phase is not None:
                                phase_campaign = phase.campaign()
                                phase_pages = materialize_feature_phase_pages(
                                    phase, phase_campaign, section="shell",
                                )
                                proposed = deepcopy(build_dnd_character_read_shell_projection(
                                    phase_campaign, record, systems_service=reader,
                                    campaign_page_records=phase_pages,
                                ))
                        if proposed is not None:
                            return proposed
                    with measure_character_read_component("page-records"):
                        shell_campaign_page_records = materialize_dnd_character_read_page_records(
                            read_page_store,
                            campaign_slug,
                            visible_campaign_page_manifest,
                            record.definition,
                            record.state_record.state or {},
                            section="shell",
                            campaign=campaign,
                        )
                    return build_dnd_character_read_shell_projection(
                        campaign,
                        record,
                        systems_service=read_systems_service,
                        campaign_page_records=shell_campaign_page_records,
                    )

                with measure_character_read_component("presentation"):
                    shell_projection = load_cached_character_read_projection(
                        shell_projection_key,
                        build_character_shell_projection,
                    )
                include_spellcasting_subpage = bool(
                    dnd5e_spellcasting_tools_supported
                    and shell_projection.get("include_spellcasting")
                )
                available_character_subpages = get_character_read_subpage_labels(
                    include_spellcasting=include_spellcasting_subpage,
                    include_controls=include_controls_subpage,
                )
                character_subpage = normalize_character_read_subpage(
                    requested_character_subpage,
                    include_spellcasting=include_spellcasting_subpage,
                    include_controls=include_controls_subpage,
                )
                if not source_phase_features_read:
                    with measure_character_read_component("page-records"):
                        campaign_page_records = materialize_dnd_character_read_page_records(
                            read_page_store,
                            campaign_slug,
                            shell_campaign_page_records or visible_campaign_page_manifest,
                            record.definition,
                            record.state_record.state or {},
                            section=character_subpage,
                            campaign=campaign,
                        )
            shared_item_catalog: dict[str, object] | None = None
            shared_spell_catalog: dict[str, object] | None = None
            advancement_lane = character_advancement_lane(getattr(campaign, "system", ""))

            def get_read_item_catalog() -> dict[str, object]:
                nonlocal shared_item_catalog
                if shared_item_catalog is None:
                    with measure_character_read_component("catalogs"):
                        shared_item_catalog = build_character_item_catalog(
                            campaign_slug,
                            campaign_page_records=campaign_page_records,
                        )
                return shared_item_catalog

            def get_read_spell_catalog() -> dict[str, object]:
                nonlocal shared_spell_catalog
                if shared_spell_catalog is None:
                    with measure_character_read_component("catalogs"):
                        shared_spell_catalog = _build_spell_catalog(
                            _list_campaign_enabled_entries(
                                read_systems_service,
                                campaign_slug,
                                "spell",
                            )
                        )
                return shared_spell_catalog

            retraining_page_records = (
                [
                    page_record
                    for page_record in visible_campaign_page_manifest
                ]
                if can_use_session_mode and native_character_tools_supported
                else []
            )
            level_up_readiness = None
            linked_feature_authoring: dict[str, object] = {
                "supported": False,
                "is_imported": False,
                "message": "",
            }
            can_retrain = False
            if can_use_session_mode and native_character_tools_supported:
                header_projection_key = build_character_read_projection_cache_key(
                    "dnd-header-actions",
                    campaign_slug=campaign_slug,
                    record=record,
                    systems_service=read_systems_service,
                    campaign_page_records=visible_campaign_page_manifest,
                    campaign_current_session=campaign.current_session,
                    effective_visibility=character_read_effective_visibility,
                )

                def build_character_header_projection() -> dict[str, object]:
                    readiness = native_level_up_readiness(
                        read_systems_service,
                        campaign_slug,
                        record.definition,
                        campaign_page_records=builder_campaign_page_records,
                    )
                    linked_authoring = build_linked_feature_authoring_support(
                        record.definition,
                        readiness=readiness,
                    )
                    projected_can_retrain = False
                    if retraining_page_records and bool(linked_authoring.get("supported")):
                        retraining_context = build_native_character_retraining_context(
                            record.definition,
                            campaign_page_records=retraining_page_records,
                            optionalfeature_catalog={
                                str(entry.slug or "").strip(): entry
                                for entry in _list_campaign_enabled_entries(
                                    read_systems_service,
                                    campaign_slug,
                                    "optionalfeature",
                                )
                                if str(entry.slug or "").strip()
                            },
                            spell_catalog=get_read_spell_catalog(),
                        )
                        projected_can_retrain = bool(retraining_context.get("feature_rows"))
                    return {
                        "level_up_readiness": {
                            "status": str(readiness.get("status") or "").strip(),
                            "message": str(readiness.get("message") or "").strip(),
                            "reasons": [
                                str(reason or "").strip()
                                for reason in list(readiness.get("reasons") or [])
                                if str(reason or "").strip()
                            ],
                        },
                        "linked_feature_authoring": {
                            "supported": bool(linked_authoring.get("supported")),
                            "is_imported": bool(linked_authoring.get("is_imported")),
                            "message": str(linked_authoring.get("message") or "").strip(),
                        },
                        "can_retrain": projected_can_retrain,
                    }

                with measure_character_read_component("readiness"):
                    header_projection = load_cached_character_read_projection(
                        header_projection_key,
                        build_character_header_projection,
                    )
                level_up_readiness = dict(
                    header_projection.get("level_up_readiness") or {}
                )
                linked_feature_authoring = dict(
                    header_projection.get("linked_feature_authoring") or {}
                )
                can_retrain = bool(header_projection.get("can_retrain"))
            can_level_up = bool(
                can_use_session_mode
                and level_up_readiness
                and level_up_readiness.get("status") == "ready"
            )
            can_prepare_level_up = bool(
                can_manage_character
                and level_up_readiness
                and level_up_readiness.get("status") == "repairable"
            )
            can_use_xianxia_cultivation = bool(
                can_manage_character
                and advancement_lane == CHARACTER_ADVANCEMENT_LANE_XIANXIA_CULTIVATION
                and is_xianxia_system(getattr(record.definition, "system", ""))
            )
            # Session mode for the legacy read-path is now a compatibility-only URL hint.
            # Keep full-character reads in the read shell while preserving the requested page.
            is_session_mode = False
            character_read_mode_param = "session" if (requested_session_mode and can_use_session_mode) else None

            confirm_rest = (
                request.values.get("confirm_rest", "").strip().lower()
                if requested_session_mode and can_use_session_mode
                else ""
            )
            rest_preview = None
            if confirm_rest in {"short", "long"}:
                try:
                    rest_preview = get_character_state_service().preview_rest(record, confirm_rest)
                except ValueError as exc:
                    flash(str(exc), "warning")

            def present_selected_character():
                nonlocal campaign_page_records
                if source_phase_features_read and character_subpage == "features":
                    from copy import deepcopy
                    from .character_source_reads import native_character_source_context
                    proposed = None
                    if not get_db().in_transaction and active():
                        with native_character_source_context(
                            record, systems_service=read_systems_service, campaign=campaign,
                            purpose="character-section-read",
                        ) as (phase, reader, _pages, _owner):
                            if phase is not None:
                                phase_campaign = phase.campaign()
                                phase_pages = materialize_feature_phase_pages(
                                    phase, phase_campaign, section=character_subpage,
                                )
                                proposed = deepcopy(present_dnd_character_section(
                                    phase_campaign, record, section=character_subpage,
                                    include_player_notes_section=not is_session_mode,
                                    systems_service=reader, campaign_page_records=phase_pages,
                                ))
                    if proposed is not None:
                        return proposed
                    # A pre-dispatch decline retains the original unphased recipe.
                    with measure_character_read_component("page-records"):
                        fallback_shell_pages = shell_campaign_page_records
                        if fallback_shell_pages is None:
                            fallback_shell_pages = materialize_dnd_character_read_page_records(
                                read_page_store, campaign_slug, visible_campaign_page_manifest,
                                record.definition, record.state_record.state or {},
                                section="shell", campaign=campaign,
                            )
                        campaign_page_records = materialize_dnd_character_read_page_records(
                            read_page_store, campaign_slug,
                            fallback_shell_pages or visible_campaign_page_manifest,
                            record.definition, record.state_record.state or {},
                            section=character_subpage, campaign=campaign,
                        )
                return (
                    present_dnd_character_section(
                        campaign,
                        record,
                        section=character_subpage,
                        include_player_notes_section=not is_session_mode,
                        systems_service=read_systems_service,
                        campaign_page_records=campaign_page_records,
                    )
                    if scoped_dnd_read
                    else present_character_detail(
                        campaign,
                        record,
                        include_player_notes_section=not is_session_mode,
                        systems_service=read_systems_service,
                        campaign_page_records=campaign_page_records,
                    )
                )
            with measure_character_read_component("presentation"):
                character = present_selected_character()
            if scoped_dnd_read:
                character.setdefault(
                    "death_save_summary",
                    shell_projection.get("death_save_summary"),
                )
                character.setdefault(
                    "divine_avatar_forms_state",
                    dict(shell_projection.get("divine_avatar_forms_state") or {}),
                )
            if notes_draft is not None:
                character["player_notes_markdown"] = notes_draft
            if physical_description_draft is not None:
                character["physical_description_markdown"] = physical_description_draft
            if background_draft is not None:
                character["personal_background_markdown"] = background_draft
            character["portrait"] = build_character_portrait_context(campaign, record.definition)
            if not dnd5e_spellcasting_tools_supported:
                character.pop("spellcasting", None)
            xianxia_read_context = (
                dict(character.get("xianxia_read") or {})
                if isinstance(character.get("xianxia_read"), dict)
                else None
            )
            if not scoped_dnd_read:
                has_feature_spell_manager = any(
                    dict(feature or {}).get("spell_manager")
                    for feature in list(record.definition.features or [])
                )
                include_spellcasting_subpage = bool(
                    dnd5e_spellcasting_tools_supported
                    and (character.get("spellcasting") or has_feature_spell_manager)
                )
                available_character_subpages = get_character_read_subpage_labels(
                    include_spellcasting=include_spellcasting_subpage,
                    include_controls=include_controls_subpage,
                    xianxia_read=xianxia_read_context,
                )
                character_subpage = normalize_character_read_subpage(
                    requested_character_subpage,
                    include_spellcasting=include_spellcasting_subpage,
                    include_controls=include_controls_subpage,
                    xianxia_read=xianxia_read_context,
                )
            spell_manager = None
            if dnd5e_spellcasting_tools_supported and character_subpage == "spellcasting":
                spell_catalog = get_read_spell_catalog()
                with measure_character_read_component("managers"):
                    spell_manager = build_character_spell_manager_context(
                        campaign_slug,
                        campaign,
                        record,
                        spell_catalog=spell_catalog,
                    )
                if not character.get("spellcasting") and spell_manager is not None:
                    spellcasting_placeholder = build_character_spellcasting_placeholder(spell_manager)
                    if spellcasting_placeholder is not None:
                        character["spellcasting"] = spellcasting_placeholder

            character_controls = None
            if include_controls_subpage and character_subpage == "controls":
                with measure_character_read_component("managers"):
                    character_controls = build_character_controls_context(
                        campaign_slug,
                        character_slug,
                    )
                from .committed_publication import active
                if character_controls["can_delete_character"] and active():
                    character_controls["delete_committed_revision"] = record.committed_revision
                    character_controls["delete_state_revision"] = record.state_record.revision
            item_catalog = (
                get_read_item_catalog()
                if not xianxia_read_context
                and character_subpage in {"inventory", "equipment"}
                else None
            )
            inventory_manager = None
            if (
                can_use_session_mode
                and not xianxia_read_context
                and character_subpage == "inventory"
            ):
                with measure_character_read_component("managers"):
                    inventory_manager = build_character_inventory_manager_context(
                        campaign_slug,
                        campaign,
                        record,
                        campaign_page_records=campaign_page_records,
                        item_catalog=item_catalog,
                    )
            equipment_state_manager = None
            if not xianxia_read_context and character_subpage == "equipment":
                with measure_character_read_component("managers"):
                    equipment_state_manager = build_character_equipment_state_context(
                        campaign_slug,
                        campaign,
                        record,
                        item_catalog=item_catalog,
                        campaign_page_records=campaign_page_records,
                    )
            character_subpages = [
                {
                    "slug": slug,
                    "label": label,
                    "href": url_for(
                        "character_read_view",
                        campaign_slug=campaign.slug,
                        character_slug=character["slug"],
                        mode=character_read_mode_param,
                        page=slug,
                    ),
                    "is_active": slug == character_subpage,
                }
                for slug, label in available_character_subpages.items()
            ]
            character_session_surface_href = ""
            if (
                is_session_mode
                and get_campaign_session_service().get_active_session(campaign_slug) is not None
                and can_access_session_character_surface(campaign_slug, character_slug)
            ):
                session_character_page = (
                    normalize_session_character_subpage(
                        character_subpage,
                        xianxia_read=xianxia_read_context,
                    )
                    if xianxia_read_context
                    else CHARACTER_READ_TO_SESSION_CHARACTER_PAGE_MAP.get(
                        character_subpage,
                        "overview",
                    )
                )
                character_session_surface_href = url_for("campaign_play_view", view="character",
                    campaign_slug=campaign.slug,
                    character=character_slug,
                    page=session_character_page,
                )
            character_combat_surface_href = ""
            character_combat_surface_action_label = ""
            if is_session_mode and can_access_campaign_scope(campaign_slug, "combat"):
                tracked_combatant = find_tracked_player_combatant_for_character(
                    campaign_slug,
                    character_slug,
                    campaign=campaign,
                )
                if tracked_combatant is not None:
                    if can_manage_campaign_combat(campaign_slug):
                        character_combat_surface_action_label = "Open encounter status"
                        character_combat_surface_href = url_for(
                            "campaign_combat_dm_view",
                            campaign_slug=campaign.slug,
                            combatant=tracked_combatant.id,
                        )
                    elif character_slug in get_owned_character_slugs(campaign_slug):
                        character_combat_surface_action_label = "Open Combat"
                        character_combat_surface_href = url_for(
                            "campaign_play_view", view="combat",
                            campaign_slug=campaign.slug,
                            combatant=tracked_combatant.id,
                            _anchor=f"combatant-{tracked_combatant.id}",
                        )

            from .systems_service import PhaseCharacterReadSystemsService

            quick_fragment = (
                wants_quick_fragment() and character_subpage == "quick"
                and status_code == 200 and can_use_session_mode
                and type(read_systems_service) is PhaseCharacterReadSystemsService
            )
            with measure_character_read_component("template"), quick_fragment_render(quick_fragment):
                rendered_character_page = render_template(
                    "character_read.html",
                    character_read_layout="_character_quick_fragment_base.html" if quick_fragment else "base.html",
                    campaign=campaign,
                    character=character,
                    character_subpage=character_subpage,
                    character_subpages=character_subpages,
                    active_nav="characters",
                    can_use_session_mode=can_use_session_mode,
                    native_character_tools_supported=native_character_tools_supported,
                    can_preview_character_update=bool(
                        can_manage_character and scoped_dnd_read
                    ),
                    can_repair_equipment_activation=bool(
                        scoped_dnd_read and can_manage_campaign_content(campaign_slug)
                    ),
                    can_level_up=can_level_up,
                    can_prepare_level_up=can_prepare_level_up,
                    can_use_xianxia_cultivation=can_use_xianxia_cultivation,
                    can_retrain=can_retrain,
                    level_up_readiness=level_up_readiness,
                    linked_feature_authoring_message=(
                        str(linked_feature_authoring.get("message") or "").strip()
                        if can_use_session_mode and not bool(linked_feature_authoring.get("supported"))
                        else ""
                    ),
                    is_session_mode=is_session_mode,
                    character_session_surface_href=character_session_surface_href,
                    character_combat_surface_href=character_combat_surface_href,
                    character_combat_surface_action_label=character_combat_surface_action_label,
                    rest_preview=rest_preview,
                    character_controls=character_controls,
                    inventory_manager=inventory_manager,
                    equipment_state_manager=equipment_state_manager,
                    spell_manager=spell_manager,
                )
            if quick_fragment:
                return rendered_character_page, status_code, {
                    QUICK_FRAGMENT_HEADER: QUICK_FRAGMENT_VERSION,
                    "Cache-Control": "private, no-store",
                }
            return rendered_character_page, status_code

    @contextmanager
    def quick_fragment_render(enabled):
        if not enabled:
            yield
            return
        g.character_quick_fragment_render = True
        try:
            yield
        finally:
            g.pop("character_quick_fragment_render", None)

    def current_browser_character_owner(campaign_slug, character_slug, user):
        from .auth import AUTH_SESSION_KEY, get_current_session_record
        from flask import session

        session_record = get_current_session_record()
        raw_token = session.get(AUTH_SESSION_KEY)
        if (get_current_auth_source() != "browser_session" or user is None or user.is_admin
                or session_record is None or not isinstance(raw_token, str) or not raw_token):
            return False
        store = get_auth_store()
        current_session = store.get_active_session(raw_token)
        current_user = store.get_user_by_id(user.id)
        membership = store.get_membership(user.id, campaign_slug, statuses=("active",))
        if (current_session is None or current_session.id != session_record.id or current_session.user_id != user.id
                or current_user is None or not current_user.is_active or current_user.is_admin
                or membership is None or membership.role != "player"):
            return False
        clear_campaign_visibility_cache(campaign_slug)
        return can_access_own_character(campaign_slug, character_slug)

    def ordinary_resource_save_response(saved, receipt, basis, user):
        from .committed_publication import current, read_snapshot
        from .db import get_db

        connection, data_version, committed_revision = basis
        campaign_slug, character_slug = saved.campaign_slug, saved.character_slug
        if connection is not get_db() or connection.in_transaction:
            return None

        @read_snapshot
        def still_current():
            # Only this connection's owned commit is admitted. A foreign data
            # change invalidates the write-time source proof conservatively.
            row = connection.execute(
                "SELECT revision FROM character_state WHERE campaign_slug=? AND character_slug=?",
                (campaign_slug, character_slug),
            ).fetchone()
            if (row is None or row["revision"] != saved.revision
                    or connection.execute("PRAGMA main.data_version").fetchone()[0] != data_version
                    or not current_browser_character_owner(campaign_slug, character_slug, user)):
                return False
            generation = current(campaign_slug, "character", character_slug, connection=connection)
            return generation is not None and generation["revision"] == committed_revision

        try:
            if not still_current():
                return None
        except CommittedSourceConflict:
            return None
        row = next(item for item in saved.state["resources"] if item["id"] == receipt[1])
        response = jsonify(kind="character-resource-save-v2", campaign_slug=campaign_slug,
            character_slug=character_slug, previous_revision=receipt[0], revision=saved.revision,
            refresh_url=url_for("character_read_view", campaign_slug=campaign_slug,
                character_slug=character_slug, page="quick", _anchor="session-resources"),
            resource_id=receipt[1], current=row["current"], maximum=row["max"])
        response.headers["X-Character-Save-Ack"] = "resource-v2"
        response.headers["Cache-Control"] = "private, no-store"
        return response

    def ordinary_armor_save_response(campaign, original, saved, user, item_id, previous_revision):
        from dataclasses import replace
        from .auth import get_current_session_record
        from .character_equipment_state import project_ordinary_armor_save
        from .character_source_reads import SourceReadConflict, phase_of
        from .committed_publication import current, read_snapshot
        from .db import get_db

        path = original.definition
        session_record = get_current_session_record()
        if (request.headers.get("X-Character-Save-Ack") != "equipment-v1"
                or get_current_auth_source() != "browser_session" or session_record is None
                or user.is_admin or get_campaign_role(path.campaign_slug) != "player"
                or request.args or original.committed_revision is None or saved.revision != previous_revision + 1
                or saved.updated_by_user_id != user.id
                or not is_dnd_5e_system(path.system)
                or request.form.getlist("page") != ["equipment"] or request.form.getlist("mode") != ["read"]
                or request.form.getlist("expected_revision") != [str(previous_revision)]
                or request.form.getlist("is_equipped") not in ([], ["1"])
                or set(request.form) - {"_csrf_token", "expected_revision", "mode", "page", "is_equipped"}):
            return None

        def still_owner():
            return current_browser_character_owner(path.campaign_slug, path.character_slug, user)

        def rules_selection(connection):
            row = connection.execute(
                "SELECT serial, enabled FROM campaign_rules_selections WHERE campaign_slug=?",
                (path.campaign_slug,),
            ).fetchone()
            return tuple(row) if row is not None else None

        @read_snapshot
        def still_current(selection):
            connection = get_db()
            revision = connection.execute(
                "SELECT revision FROM character_state WHERE campaign_slug=? AND character_slug=?",
                (path.campaign_slug, path.character_slug),
            ).fetchone()
            if (revision is None or revision["revision"] != saved.revision
                    or rules_selection(connection) != selection or not still_owner()):
                return False
            generation = current(path.campaign_slug, "character", path.character_slug, connection=connection)
            return generation is not None and generation["revision"] == original.committed_revision

        record = replace(original, state_record=saved)
        try:
            with selected_character_read_context(
                    record, campaign=campaign, systems_service=get_systems_service(),
                    page_store=get_campaign_page_store(), enabled=True,
            ) as (systems, _):
                phase = phase_of(systems)
                if phase is None or not still_owner():
                    return None
                selection = rules_selection(phase.connection)
                # The native GET owns enabled preparation, including its
                # refusal and healing behavior. This response uses native rules.
                if selection is not None and selection[1] != 0:
                    return None
                delta = project_ordinary_armor_save(record, item_id, phase=phase)
            if (delta is None or delta["equipped"] != bool(request.form.get("is_equipped"))
                    or not still_current(selection)):
                return None
        except (SourceReadConflict, CommittedSourceConflict, CharacterBuildError, TypeError, ValueError):
            # The write has completed. A declined projection follows the existing
            # return and must never trigger another activation.
            return None

        response = jsonify({
            "kind": "character-equipment-save-v1", "campaign_slug": path.campaign_slug,
            "character_slug": path.character_slug, "previous_revision": previous_revision,
            "revision": saved.revision, **delta,
        })
        response.headers["X-Character-Save-Ack"] = "equipment-v1"
        response.headers["Cache-Control"] = "no-store"
        return response

    def run_character_definition_mutation(
        campaign_slug: str,
        character_slug: str,
        *,
        anchor: str,
        success_message: str,
        action,
        explicit_removed_item_id: str | None = None,
        equipment_item_id: str | None = None,
        equipment_values: dict[str, object] | None = None,
    ):
        campaign, record = load_character_context(campaign_slug, character_slug)
        if not campaign_supports_character_session_routes(campaign):
            abort(404)
        if not has_session_mode_access(campaign_slug, character_slug):
            abort(403)

        user = get_current_user()
        if user is None:
            abort(403)

        inactive_session_redirect = ensure_active_session_for_session_character_mutation(
            campaign_slug,
            character_slug,
            anchor=anchor,
        )
        if inactive_session_redirect is not None:
            return inactive_session_redirect

        try:
            expected_revision = parse_expected_revision()
            dnd_removed_item_id = (
                explicit_removed_item_id
                if not is_xianxia_system(getattr(record.definition, "system", ""))
                else None
            )
            if dnd_removed_item_id and request.form.get("confirm_inventory_delete") != dnd_removed_item_id:
                raise CharacterEditValidationError(
                    "Confirm deletion of the selected inventory row and its quantity, charges, notes, infusions, and attunement."
                )
            if anchor == "character-equipment-state":
                saved = character_publication_coordinator.update_equipment_activation(
                    record,
                    action,
                    expected_revision=expected_revision,
                    updated_by_user_id=user.id,
                    item_id=equipment_item_id,
                    values=equipment_values,
                )
                response = ordinary_armor_save_response(
                    campaign, record, saved, user, equipment_item_id, expected_revision,
                )
                if response is not None:
                    return response
                flash(success_message, "success")
                return redirect_to_character_mode(campaign_slug, character_slug, anchor=anchor)
            finalize_character_definition_for_write(campaign_slug, record.definition)
            result = action(record)
            inventory_state_overrides = None
            if isinstance(result, tuple) and len(result) == 4:
                definition, import_metadata, inventory_quantity_overrides, inventory_state_overrides = result
            else:
                definition, import_metadata, inventory_quantity_overrides = result
            definition = finalize_character_definition_for_write(campaign_slug, definition)
            spell_choice_markers = ()
            spell_choice_bases = {}
            spell_choice_snapshot = ""
            from .committed_publication import active
            committed_mode = active()
            if committed_mode and anchor == "character-spell-manager" and is_dnd_5e_system(definition.system):
                from .character_source_authority import (
                    prepare_native_spell_choice_authorizations,
                )
                definition, spell_choice_markers, spell_choice_bases, spell_choice_snapshot = (
                    prepare_native_spell_choice_authorizations(
                        prior_definition=record.definition, candidate_definition=definition,
                        prior_record=record,
                        actor_id=user.id,
                        state=record.state_record.state,
                        state_revision=record.state_record.revision,
                        systems_service=get_systems_service(),
                        campaign_page_records=list_visible_character_page_records(campaign_slug, campaign),
                    )
                )
            from .character_service import prospective_inventory_projection_state
            prospective_state = prospective_inventory_projection_state(
                record.definition, definition, record.state_record.state,
                explicit_removed_item_id=dnd_removed_item_id,
                inventory_quantity_overrides=inventory_quantity_overrides,
            ) if is_dnd_5e_system(definition.system) else record.state_record.state
            merged_state = merge_state_with_definition(
                definition,
                record.state_record.state,
                source_authority=prospective_character_numeric_authority(
                    campaign, definition, prospective_state,
                    record.state_record.revision,
                ),
                inventory_quantity_overrides=inventory_quantity_overrides,
                inventory_state_overrides=inventory_state_overrides,
                prior_definition=record.definition if dnd_removed_item_id else None,
                explicit_removed_item_id=dnd_removed_item_id,
            )
            native_choice_audit = None
            if spell_choice_markers:
                def native_choice_audit():
                    from .character_source_repair import prepare_native_spell_choice_audit_metadata
                    return prepare_native_spell_choice_audit_metadata(
                        record, definition, merged_state, actor_id=user.id,
                        markers=spell_choice_markers,
                        source_snapshot_digest=spell_choice_snapshot,
                        source_basis_digests=spell_choice_bases,
                        event_type="character_native_spell_selected",
                        systems_service=get_systems_service(),
                        campaign_page_records=list_visible_character_page_records(campaign_slug, campaign),
                    )
            character_publication_coordinator.update(
                record,
                definition,
                import_metadata,
                merged_state,
                expected_revision=expected_revision,
                updated_by_user_id=user.id,
                operation_kind="interactive_update",
                trusted_spell_choice_authoring=committed_mode and anchor == "character-spell-manager",
                native_choice_audit=native_choice_audit,
                explicit_removed_item_id=dnd_removed_item_id,
            )
            if spell_choice_markers:
                from .character_source_authority import build_reconciled_source_authority
                from .character_source_repair import (
                    load_verified_manual_actions, load_verified_numeric_actions,
                    record_confirmed_native_level_up_witness,
                )
                choice_confirmed = False
                try:
                    current_campaign, readback = load_character_context(campaign_slug, character_slug)
                    current_authority = build_reconciled_source_authority(
                        definition=readback.definition, state=readback.state_record.state,
                        state_revision=readback.state_record.revision,
                        systems_service=get_systems_service(),
                        campaign_page_records=list_visible_character_page_records(
                            campaign_slug, current_campaign),
                        verified_manual_actions=load_verified_manual_actions(campaign_slug, character_slug),
                        verified_numeric_actions=load_verified_numeric_actions(campaign_slug, character_slug),
                    )
                    if (current_authority.source_snapshot_digest == spell_choice_snapshot
                            and all(current_authority.numeric_basis_digest(target_id) == basis
                                    for target_id, basis in spell_choice_bases.items())):
                        choice_confirmed = record_confirmed_native_level_up_witness(
                            expected_definition=definition, readback_record=readback,
                            markers=spell_choice_markers,
                            prior_revision=record.state_record.revision,
                            source_snapshot_digest=spell_choice_snapshot,
                            source_basis_digests=spell_choice_bases,
                            actor_id=user.id, auth_store=get_auth_store(),
                            witness_kind="native_spell_choice",
                            prior_record=record, prior_definition=record.definition,
                            systems_service=get_systems_service(),
                            campaign_page_records=list_visible_character_page_records(
                                campaign_slug, current_campaign),
                        )
                except Exception:
                    choice_confirmed = False
                if not choice_confirmed:
                    flash("Spell choice change was saved, but its selection or retirement could not be confirmed. Review the Character before submitting again; automatic choice effects remain withheld.", "warning")
                    return redirect_to_character_mode(campaign_slug, character_slug, anchor=anchor)
        except CharacterPublicationConflict:
            draft_names_by_anchor = {
                "character-inventory-manager": (
                    "entry_slug", "page_ref", "name", "quantity", "weight", "notes",
                ),
                "character-equipment-state": (
                    "is_equipped", "is_attuned", "weapon_wield_mode",
                ),
                "character-spell-manager": (
                    "kind", "selected_value", "target_class_row_id", "spell_key", "prepared_value",
                ),
                "xianxia-dao-immolating-use-request": (
                    "dao_immolating_prepared_index", "dao_immolating_request_name",
                    "dao_immolating_request_notes",
                ),
                "xianxia-approval-dao-immolating-use-records": (
                    "dao_immolating_use_index", "dao_immolating_use_notes",
                ),
            }
            return render_protected_character_conflict(
                campaign_slug, character_slug,
                protected_conflict=True,
                session_surface=request.form.get("return_view") == "session-character",
                recovery_draft_names=draft_names_by_anchor.get(anchor, ()),
                recovery_message="The Character update needs reconciliation. Its saved outcome is uncertain. Keep a copy of your choices and inspect the current Character before submitting again.",
                status_code=409,
                mutation_outcome="publication-conflict",
            )
        except CharacterStateConflictError as exc:
            flash("This sheet changed in another session. Refresh the page and try again.", "error")
            protected_response = render_protected_character_conflict(
                campaign_slug, character_slug,
                protected_conflict=isinstance(exc, CharacterStateUnavailableError),
                show_unprotected=anchor == "character-equipment-state",
                session_surface=request.form.get("return_view") == "session-character",
                recovery_draft_names=("is_equipped", "is_attuned", "weapon_wield_mode")
                if anchor == "character-equipment-state" else (),
            )
            if protected_response is not None:
                return protected_response
        except (CharacterEditValidationError, CharacterStateValidationError, ValueError) as exc:
            flash(str(exc), "error")
        else:
            flash(success_message, "success")

        return redirect_to_character_mode(campaign_slug, character_slug, anchor=anchor)

    def render_character_builder_page(
        campaign_slug: str,
        builder_context: dict[str, object],
        *,
        status_code: int = 200,
    ):
        def _parse_live_builder_regions() -> list[str]:
            raw_regions = str(request.args.get("regions") or "").strip()
            if not raw_regions:
                return []
            regions: list[str] = []
            seen_regions: set[str] = set()
            for region_id in raw_regions.split(","):
                normalized_region_id = str(region_id or "").strip()
                if not normalized_region_id or normalized_region_id in seen_regions:
                    continue
                seen_regions.add(normalized_region_id)
                regions.append(normalized_region_id)
            return regions

        campaign = load_campaign_context(campaign_slug)
        builder_ready = bool(
            builder_context.get("class_options")
            and builder_context.get("species_options")
            and builder_context.get("background_options")
        )
        is_live_preview = request.method == "GET" and request.args.get("_live_preview") == "1"
        requested_regions = _parse_live_builder_regions() if is_live_preview else []
        template_name = (
            "_character_create_builder_regions.html"
            if requested_regions
            else "_character_create_builder.html"
            if is_live_preview
            else "character_create.html"
        )
        render_started_at = time.perf_counter()
        response = make_response(
            render_template(
                template_name,
                campaign=campaign,
                builder=builder_context,
                builder_ready=builder_ready,
                active_nav="characters",
                live_diagnostics_enabled=app.config["LIVE_DIAGNOSTICS"],
                requested_regions=requested_regions,
            ),
            status_code,
        )
        render_ms = (time.perf_counter() - render_started_at) * 1000
        if is_live_preview:
            return attach_live_response_diagnostics(
                response,
                view_name="builder-create",
                changed=True,
                live_revision=None,
                state_check_ms=0.0,
                render_ms=render_ms,
            )
        return response

    def render_xianxia_character_create_page(
        campaign_slug: str,
        create_context: dict[str, object],
        *,
        status_code: int = 200,
    ):
        campaign = load_campaign_context(campaign_slug)
        return (
            render_template(
                "character_create_xianxia.html",
                campaign=campaign,
                builder=create_context,
                active_nav="characters",
            ),
            status_code,
        )

    def render_xianxia_manual_import_page(
        campaign_slug: str,
        import_context: dict[str, object],
        *,
        status_code: int = 200,
    ):
        campaign = load_campaign_context(campaign_slug)
        return (
            render_template(
                "character_import_xianxia_manual.html",
                campaign=campaign,
                import_context=import_context,
                active_nav="characters",
            ),
            status_code,
        )

    def render_character_edit_page(
        campaign_slug: str,
        character_slug: str,
        edit_context: dict[str, object],
        *,
        campaign_page_records: list[object] | None = None,
        status_code: int = 200,
    ):
        campaign, record = load_character_context(campaign_slug, character_slug)
        resolved_campaign_page_records = (
            campaign_page_records
            if campaign_page_records is not None
            else list_visible_character_page_records(campaign_slug, campaign)
        )
        return (
            render_template(
                "character_edit.html",
                campaign=campaign,
                character=present_character_detail(
                    campaign,
                    record,
                    include_player_notes_section=True,
                    systems_service=get_systems_service(),
                    campaign_page_records=resolved_campaign_page_records,
                ),
                edit_context=edit_context,
                active_nav="characters",
            ),
            status_code,
        )

    def render_character_retraining_page(
        campaign_slug: str,
        character_slug: str,
        retraining_context: dict[str, object],
        *,
        campaign_page_records: list[object] | None = None,
        status_code: int = 200,
    ):
        campaign, record = load_character_context(campaign_slug, character_slug)
        resolved_campaign_page_records = (
            campaign_page_records
            if campaign_page_records is not None
            else list_visible_character_page_records(campaign_slug, campaign)
        )
        return (
            render_template(
                "character_retraining.html",
                campaign=campaign,
                character=present_character_detail(
                    campaign,
                    record,
                    include_player_notes_section=True,
                    systems_service=get_systems_service(),
                    campaign_page_records=resolved_campaign_page_records,
                ),
                retraining_context=retraining_context,
                active_nav="characters",
            ),
            status_code,
        )

    def character_sheet_return_href(campaign_slug: str, character_slug: str) -> str:
        if can_access_campaign_scope(campaign_slug, "characters") or can_access_own_character(
            campaign_slug, character_slug
        ):
            return url_for(
                "character_read_view",
                campaign_slug=campaign_slug,
                character_slug=character_slug,
            )
        if has_session_mode_access(campaign_slug, character_slug):
            return url_for("campaign_play_view", view="character",
                campaign_slug=campaign_slug,
                character=character_slug,
            )
        return url_for(
            "character_read_view",
            campaign_slug=campaign_slug,
            character_slug=character_slug,
        )

    def render_character_level_up_page(
        campaign_slug: str,
        character_slug: str,
        level_up_context: dict[str, object],
        *,
        status_code: int = 200,
    ):
        def _parse_live_builder_regions() -> list[str]:
            raw_regions = str(request.args.get("regions") or "").strip()
            if not raw_regions:
                return []
            regions: list[str] = []
            seen_regions: set[str] = set()
            for region_id in raw_regions.split(","):
                normalized_region_id = str(region_id or "").strip()
                if not normalized_region_id or normalized_region_id in seen_regions:
                    continue
                seen_regions.add(normalized_region_id)
                regions.append(normalized_region_id)
            return regions

        campaign = load_campaign_context(campaign_slug)
        is_live_preview = request.method == "GET" and request.args.get("_live_preview") == "1"
        requested_regions = _parse_live_builder_regions() if is_live_preview else []
        template_name = (
            "_character_level_up_builder_regions.html"
            if requested_regions
            else "_character_level_up_builder.html"
            if is_live_preview
            else "character_level_up.html"
        )
        render_started_at = time.perf_counter()
        response = make_response(
            render_template(
                template_name,
                campaign=campaign,
                character_slug=character_slug,
                level_up_back_href=character_sheet_return_href(campaign_slug, character_slug),
                level_up=level_up_context,
                active_nav="characters",
                live_diagnostics_enabled=app.config["LIVE_DIAGNOSTICS"],
                requested_regions=requested_regions,
            ),
            status_code,
        )
        render_ms = (time.perf_counter() - render_started_at) * 1000
        if is_live_preview:
            return attach_live_response_diagnostics(
                response,
                view_name="builder-level-up",
                changed=True,
                live_revision=None,
                state_check_ms=0.0,
                render_ms=render_ms,
            )
        return response

    def render_character_progression_repair_page(
        campaign_slug: str,
        character_slug: str,
        repair_context: dict[str, object],
        *,
        status_code: int = 200,
    ):
        campaign = load_campaign_context(campaign_slug)
        return (
            render_template(
                "character_progression_repair.html",
                campaign=campaign,
                character_slug=character_slug,
                repair=repair_context,
                active_nav="characters",
            ),
            status_code,
        )

    def run_character_state_mutation(
        campaign_slug: str,
        character_slug: str,
        *,
        anchor: str,
        success_message: str,
        action,
        invalidate_live_views: bool = False,
    ):
        campaign, record = load_character_context(campaign_slug, character_slug)
        if not campaign_supports_character_session_routes(campaign):
            abort(404)
        if not has_session_mode_access(campaign_slug, character_slug):
            abort(403)

        user = get_current_user()
        if user is None:
            abort(403)

        inactive_session_redirect = ensure_active_session_for_session_character_mutation(
            campaign_slug,
            character_slug,
            anchor=anchor,
        )
        if inactive_session_redirect is not None:
            return inactive_session_redirect

        try:
            expected_revision = parse_expected_revision()
            action(record, expected_revision, user.id)
        except CharacterStateConflictError as exc:
            flash("This sheet changed in another session. Refresh the page and try again.", "error")
            protected_response = render_protected_character_conflict(
                campaign_slug, character_slug,
                protected_conflict=isinstance(exc, CharacterStateUnavailableError),
                session_surface=request.form.get("return_view") == "session-character",
            )
            if protected_response is not None:
                return protected_response
        except (CharacterStateValidationError, ValueError) as exc:
            flash(str(exc), "error")
        else:
            if invalidate_live_views:
                get_campaign_combat_service().mark_character_state_changed(
                    campaign_slug,
                    updated_by_user_id=user.id,
                )
                get_campaign_session_service().bump_live_state_revision(
                    campaign_slug,
                    updated_by_user_id=user.id,
                )
            flash(success_message, "success")

        return redirect_to_character_mode(campaign_slug, character_slug, anchor=anchor)

    def run_session_mutation(
        campaign_slug: str,
        character_slug: str,
        *,
        anchor: str,
        success_message: str,
        action,
        invalidate_live_views: bool = False,
        admission: CharacterSessionAdmission | None = None,
        loaded_context: LoadedCharacterSessionContext | None = None,
    ):
        admission_kwargs = {}
        if admission is None:
            campaign, record = (
                validate_session_loaded_context(loaded_context, campaign_slug, character_slug)
                if loaded_context is not None
                else load_character_context(campaign_slug, character_slug)
            )
            if not has_session_mode_access(campaign_slug, character_slug):
                abort(403)
            user = get_current_user()
            if user is None:
                abort(403)
            admission = issue_request_session_admission(
                LoadedCharacterSessionContext(campaign_slug, character_slug, campaign, record), user,
            )
            if loaded_context is not None:
                admission_kwargs["admission"] = admission
            else:
                # URL reuse must retain the ordinary late Controls permission check.
                admission_kwargs["response_admission"] = admission
        else:
            user = get_current_user()
            admission_kwargs["admission"] = admission

        g.pop("character_vitals_committed_result", None)
        g.pop("character_resource_committed_result", None)
        g.pop("character_resource_delta_basis", None)
        g.pop("character_inventory_committed_result", None)
        try:
            outcome = execute_character_session_mutation(
                campaign_slug, character_slug, admission=admission,
                request_identity=request._get_current_object(),
                user_id=user.id if user is not None else None, issuance_state=g,
                raw_expected_revision=request.form.get("expected_revision", ""),
                active_session_decision=lambda: ensure_active_session_for_session_character_mutation(
                    campaign_slug, character_slug, anchor=anchor, **admission_kwargs,
                ),
                action=action,
            )
        except CharacterSessionAdmissionError:
            abort(403)
        if outcome.kind == "inactive":
            return outcome.response
        if outcome.kind == "conflict":
            flash("This sheet changed in another session. Refresh the page and try again.", "error")
            session_surface = request.form.get("return_view") == "session-character"
            ordinary_session_feedback = (
                is_async_request() and session_surface
                and not isinstance(outcome.error, CharacterStateUnavailableError)
            )
            protected_response = render_protected_character_conflict(
                campaign_slug, character_slug,
                protected_conflict=isinstance(outcome.error, CharacterStateUnavailableError),
                session_surface=session_surface,
                show_unprotected=ordinary_session_feedback,
                recovery_message=(
                    "This sheet changed in another session. Refresh the page and try again."
                    if ordinary_session_feedback else None
                ),
            )
            if protected_response is not None:
                return protected_response
        elif outcome.kind == "invalid":
            flash(str(outcome.error), "error")
        else:
            if invalidate_live_views:
                get_campaign_combat_service().mark_character_state_changed(
                    campaign_slug,
                    updated_by_user_id=user.id,
                )
                get_campaign_session_service().bump_live_state_revision(
                    campaign_slug,
                    updated_by_user_id=user.id,
                )
            # A character commit and its two normal notification commits are
            # separate. Acknowledge only after the existing callbacks return;
            # their exceptions still propagate without a receipt or replay.
            committed = g.pop("character_vitals_committed_result", None)
            saved = outcome.saved_state
            if (outcome.kind == "success" and request.endpoint == "character_session_vitals"
                    and invalidate_live_views is True
                    and request.headers.get("X-Character-Save-Ack") == "vitals-v1"
                    and request.form.get("mode") == "read" and request.form.get("page") == "quick"
                    and request.values.get("mode", "").strip().lower() == "read"
                    and request.values.get("page", "").strip().lower() == "quick"
                    and request.values.get("return_view", "").strip().lower() != "session-character"
                    and type(saved) is CharacterStateRecord
                    and type(committed) is tuple and len(committed) == 2
                    and type(committed[0]) is int and committed[0] > 0 and committed[1] is saved
                    and saved.revision == committed[0] + 1
                    and saved.campaign_slug == campaign_slug and saved.character_slug == character_slug
                    and user is not None and saved.updated_by_user_id == user.id):
                response = jsonify(kind="character-vitals-save-v1", campaign_slug=campaign_slug,
                    character_slug=character_slug, previous_revision=committed[0], revision=saved.revision,
                    refresh_url=url_for("character_read_view", campaign_slug=campaign_slug,
                        character_slug=character_slug, page="quick", _anchor="session-vitals"))
                response.headers["X-Character-Save-Ack"] = "vitals-v1"
                response.headers["Cache-Control"] = "private, no-store"
                return response
            resource_commit = g.pop("character_resource_committed_result", None)
            resource_basis = g.pop("character_resource_delta_basis", None)
            if (outcome.kind == "success" and resource_commit is not None and resource_basis is not None
                    and not invalidate_live_views and resource_commit[2] is saved is resource_basis[0]):
                delta_response = ordinary_resource_save_response(saved, resource_commit, resource_basis[1], user)
                if delta_response is not None:
                    return delta_response
            if (outcome.kind == "success" and request.endpoint == "character_session_resource"
                    and invalidate_live_views is False
                    and request.headers.get("X-Character-Save-Ack") in {"resource-v1", "resource-v2"}
                    and request.form.get("mode") == "read" and request.form.get("page") == "quick"
                    and request.values.get("mode", "").strip().lower() == "read"
                    and request.values.get("page", "").strip().lower() == "quick"
                    and request.values.get("return_view", "").strip().lower() != "session-character"
                    and type(saved) is CharacterStateRecord
                    and type(resource_commit) is tuple and len(resource_commit) == 3
                    and type(resource_commit[0]) is int and resource_commit[0] > 0
                    and type(resource_commit[1]) is str and resource_commit[1]
                    and resource_commit[1] == resource_commit[1].strip()
                    and type(request.view_args) is dict
                    and resource_commit[1] == request.view_args.get("resource_id")
                    and resource_commit[2] is saved and saved.revision == resource_commit[0] + 1
                    and saved.campaign_slug == campaign_slug and saved.character_slug == character_slug
                    and user is not None and saved.updated_by_user_id == user.id):
                response = jsonify(kind="character-resource-save-v1", campaign_slug=campaign_slug,
                    character_slug=character_slug, previous_revision=resource_commit[0], revision=saved.revision,
                    refresh_url=url_for("character_read_view", campaign_slug=campaign_slug,
                        character_slug=character_slug, page="quick", _anchor="session-resources"),
                    resource_id=resource_commit[1])
                response.headers["X-Character-Save-Ack"] = "resource-v1"
                response.headers["Cache-Control"] = "private, no-store"
                return response
            flash(success_message, "success")

        # Derive the ordinary response exactly once. In particular, Inventory
        # acknowledgement must retain its late admission/Controls checks and flash.
        legacy_response = redirect_to_character_mode(
            campaign_slug, character_slug, anchor=anchor, **admission_kwargs,
        )
        inventory_commit = g.pop("character_inventory_committed_result", None)
        saved = outcome.saved_state
        if (outcome.kind == "success" and request.endpoint == "character_session_inventory"
                and invalidate_live_views is False
                and request.headers.get("X-Character-Save-Ack") == "inventory-v1"
                and not request.args
                and request.form.get("mode") == "read" and request.form.get("page") == "inventory"
                and request.values.get("mode", "").strip().lower() == "read"
                and request.values.get("page", "").strip().lower() == "inventory"
                and request.values.get("return_view", "").strip().lower() == ""
                and request.form.get("operation") in (None, "", "quantity")
                and request.form.get("delta") is None
                and type(saved) is CharacterStateRecord
                and type(inventory_commit) is tuple and len(inventory_commit) == 4
                and type(inventory_commit[0]) is int and inventory_commit[0] > 0
                and type(inventory_commit[1]) is str and inventory_commit[1]
                and inventory_commit[1] == inventory_commit[1].strip()
                and type(inventory_commit[2]) is int and inventory_commit[2] >= 0
                and type(request.view_args) is dict
                and inventory_commit[1] == request.view_args.get("item_id")
                and inventory_commit[3] is saved and type(saved.revision) is int
                and saved.revision == inventory_commit[0] + 1 and type(saved.updated_by_user_id) is int
                and saved.campaign_slug == campaign_slug and saved.character_slug == character_slug
                and user is not None and saved.updated_by_user_id == user.id):
            refresh_url = url_for("character_read_view", campaign_slug=campaign_slug,
                character_slug=character_slug, page="inventory", _anchor="session-inventory")
            if legacy_response.status_code == 302 and legacy_response.headers.get("Location") == refresh_url:
                response = jsonify(kind="character-inventory-save-v1", campaign_slug=campaign_slug,
                    character_slug=character_slug, previous_revision=inventory_commit[0], revision=saved.revision,
                    refresh_url=refresh_url, item_id=inventory_commit[1])
                response.headers["X-Character-Save-Ack"] = "inventory-v1"
                response.headers["Cache-Control"] = "private, no-store"
                return response
        return legacy_response

    def run_combat_character_mutation(
        campaign_slug: str,
        combatant_id: int,
        *,
        anchor: str,
        success_message: str,
        action,
        invalidate_session_live: bool = False,
    ):
        combatant = get_campaign_combat_service().get_combatant(campaign_slug, combatant_id)
        if combatant is None:
            abort(404)
        if not combatant.is_player_character or not combatant.character_slug:
            abort(404)
        if (
            combatant.character_slug not in get_owned_character_slugs(campaign_slug)
            and not can_manage_campaign_combat(campaign_slug)
        ):
            abort(403)

        record = get_character_repository().get_visible_character(campaign_slug, combatant.character_slug)
        if record is None:
            abort(404)

        user = get_current_user()
        if user is None:
            abort(403)

        mutation_succeeded = False
        mutation_outcome = None
        try:
            expected_revision = parse_expected_revision()
            action(record, expected_revision, user.id)
        except CharacterStateConflictError:
            mutation_outcome = "character-revision-conflict"
            flash("This sheet changed in another session. Refresh the page and try again.", "error")
        except (CharacterStateValidationError, ValueError) as exc:
            flash(str(exc), "error")
        else:
            mutation_succeeded = True
            get_campaign_combat_service().mark_character_state_changed(
                campaign_slug,
                updated_by_user_id=user.id,
            )
            if invalidate_session_live:
                get_campaign_session_service().bump_live_state_revision(
                    campaign_slug,
                    updated_by_user_id=user.id,
                )
            flash(success_message, "success")

        combat_return_view_raw = str(request.values.get("combat_view") or "").strip().lower()
        if is_async_request() or combat_return_view_raw in {"character", "combat", "dm", "status"}:
            return respond_to_campaign_combat_mutation(
                campaign_slug,
                mutation_succeeded=mutation_succeeded,
                mutation_outcome=mutation_outcome,
                anchor=anchor,
                fallback_combatant_id=combatant_id,
            )

        return redirect_to_campaign_combat_character(
            campaign_slug,
            combatant_id=combatant_id,
            anchor=anchor,
        )

    def run_combat_character_definition_mutation(
        campaign_slug: str,
        combatant_id: int,
        *,
        anchor: str,
        success_message: str,
        action,
        equipment_item_id: str | None = None,
        equipment_values: dict[str, object] | None = None,
    ):
        combatant = get_campaign_combat_service().get_combatant(campaign_slug, combatant_id)
        if combatant is None:
            abort(404)
        if not combatant.is_player_character or not combatant.character_slug:
            abort(404)
        if (
            combatant.character_slug not in get_owned_character_slugs(campaign_slug)
            and not can_manage_campaign_combat(campaign_slug)
        ):
            abort(403)

        record = get_character_repository().get_visible_character(campaign_slug, combatant.character_slug)
        if record is None:
            abort(404)

        user = get_current_user()
        if user is None:
            abort(403)

        def conflict_refresh_href():
            # Navigation intent only, after native actor/target authorization.
            # The route owns combatant_id; a submitted target never selects it.
            if (request.method == "POST"
                    and request.endpoint == "campaign_combat_character_equipment_state"
                    and request.form.get("return_view") == "play-character-combat"):
                return url_for("campaign_play_view", campaign_slug=campaign_slug,
                               view="character", combatant=combatant_id)
            return url_for("campaign_combat_character_view", campaign_slug=campaign_slug,
                           combatant=combatant_id)

        mutation_succeeded = False
        mutation_outcome = None
        try:
            expected_revision = parse_expected_revision()
            if anchor == "combat-character-equipment":
                character_publication_coordinator.update_equipment_activation(
                    record,
                    action,
                    expected_revision=expected_revision,
                    updated_by_user_id=user.id,
                    item_id=equipment_item_id,
                    values=equipment_values,
                )
                mutation_succeeded = True
                flash(success_message, "success")
                return respond_to_campaign_combat_mutation(
                    campaign_slug,
                    mutation_succeeded=True,
                    mutation_outcome=None,
                    anchor=anchor,
                )
            finalize_character_definition_for_write(campaign_slug, record.definition)
            result = action(record)
            inventory_state_overrides = None
            if isinstance(result, tuple) and len(result) == 4:
                definition, import_metadata, inventory_quantity_overrides, inventory_state_overrides = result
            else:
                definition, import_metadata, inventory_quantity_overrides = result
            definition = finalize_character_definition_for_write(campaign_slug, definition)
            merged_state = merge_state_with_definition(
                definition,
                record.state_record.state,
                source_authority=prospective_character_numeric_authority(
                    campaign, definition, record.state_record.state,
                    record.state_record.revision,
                ),
                inventory_quantity_overrides=inventory_quantity_overrides,
                inventory_state_overrides=inventory_state_overrides,
            )
            character_publication_coordinator.update(
                record,
                definition,
                import_metadata,
                merged_state,
                expected_revision=expected_revision,
                updated_by_user_id=user.id,
            )
        except CharacterPublicationConflict:
            message = (
                "The equipment update needs reconciliation. Its saved outcome is uncertain. "
                "Inspect the current Character before submitting again."
            )
            if is_async_request():
                response = make_response(jsonify({
                    "ok": False,
                    "error": {"code": "publication_conflict", "message": message},
                }), 409)
                response.headers["Cache-Control"] = "private, no-store"
                response.headers["X-Live-Mutation-Outcome"] = "publication-conflict"
                return response
            return render_protected_character_conflict(
                campaign_slug, combatant.character_slug,
                protected_conflict=True,
                recovery_draft_names=("is_equipped", "is_attuned", "weapon_wield_mode"),
                refresh_href=conflict_refresh_href(),
                recovery_message=message,
                status_code=409,
                mutation_outcome="publication-conflict",
            )
        except CharacterStateConflictError:
            mutation_outcome = "character-revision-conflict"
            flash("This sheet changed in another session. Refresh the page and try again.", "error")
            if anchor == "combat-character-equipment" and not is_async_request():
                return render_protected_character_conflict(
                    campaign_slug, combatant.character_slug,
                    show_unprotected=True,
                    recovery_draft_names=("is_equipped", "is_attuned", "weapon_wield_mode"),
                    refresh_href=conflict_refresh_href(),
                    status_code=409,
                )
        except (CharacterEditValidationError, CharacterStateValidationError, ValueError) as exc:
            flash(str(exc), "error")
        else:
            mutation_succeeded = True
            flash(success_message, "success")

        return respond_to_campaign_combat_mutation(
            campaign_slug,
            mutation_succeeded=mutation_succeeded,
            mutation_outcome=mutation_outcome,
            anchor=anchor,
        )

    def build_campaign_session_page_context(
        campaign_slug: str,
        *,
        session_subpage: str = "session",
        session_dm_view: str | None = None,
        panel_scope: str = "full_document",
        include_character_navigation: bool = True,
    ) -> dict[str, object]:
        campaign = load_campaign_context(campaign_slug)
        session_service = get_campaign_session_service()
        current_user = get_current_user()
        can_manage_session = can_manage_campaign_session(campaign_slug)
        can_post_messages = can_post_campaign_session_messages(campaign_slug)
        session_article_form_mode = normalize_session_article_form_mode(
            request.args.get("article_mode", "manual")
        )
        projection = build_session_projection(
            campaign_slug, campaign, current_user=current_user, can_manage_session=can_manage_session,
            panel_scope=panel_scope,
            dependencies=SessionProjectionDependencies(
                session_service=session_service,
                list_published_pages_for_session_articles=list_published_pages_for_session_articles,
                get_page_record=lambda *args, **kwargs: get_campaign_page_store().get_page_record(
                    *args, **kwargs,
                ),
                resolve_systems_entry=lambda slug, source_ref: get_shared_pullable_session_systems_entry(
                    slug, source_ref, systems_service=get_systems_service(),
                    can_access_systems=can_access_campaign_scope(slug, "systems"),
                    can_access_systems_entry=lambda entry_slug: can_access_campaign_systems_entry(
                        slug, entry_slug,
                    ),
                ),
                url_for=url_for,
                present_session_messages=present_session_messages,
                present_session_record=present_session_record,
                present_session_articles=present_session_articles,
                present_session_log_summaries=present_session_log_summaries,
            ),
        )
        active_session_record = projection["active_session_record"]
        active_session = projection["active_session"]
        session_messages = projection["session_messages"]
        staged_articles = projection["staged_articles"]
        revealed_articles = projection["revealed_articles"]
        session_logs = projection["session_logs"]
        build_full_document = projection["build_full_document"]
        build_player_panel = projection["build_player_panel"]
        scoped_dm_view = projection["scoped_dm_view"]
        requested_session_subpage = str(session_subpage or "").strip().lower()
        session_shell_active_pane = (
            requested_session_subpage
            if requested_session_subpage in {"session", "character", "dm"}
            else "session"
        )
        normalized_session_subpage = normalize_session_subpage(session_subpage)
        session_poll_settings = build_session_poll_settings(normalized_session_subpage)
        session_player_poll_settings = build_session_poll_settings("session")
        session_dm_poll_settings = build_session_poll_settings("dm")
        session_live_revision = session_service.get_live_revision(campaign_slug)
        current_preferences = get_current_user_preferences()

        def _session_live_view_token(subpage: str) -> str:
            return build_shared_session_live_view_token(
                campaign_slug,
                subpage,
                session_chat_order=current_preferences.session_chat_order,
                can_manage_session=can_manage_session,
                can_post_session_messages=can_post_messages,
            )

        session_live_view_token = _session_live_view_token(normalized_session_subpage)
        session_player_live_view_token = _session_live_view_token("session")
        session_dm_live_view_token = _session_live_view_token("dm")
        accessible_session_character_records = (
            list_session_accessible_character_records(campaign_slug)
            if include_character_navigation
            and (build_full_document or (can_manage_session and scoped_dm_view == "tools"))
            else []
        )
        show_session_character_tab = bool(accessible_session_character_records)
        default_session_character_slug = (
            get_default_session_character_slug(
                campaign_slug,
                accessible_records=accessible_session_character_records,
            )
            if include_character_navigation
            else None
        )
        show_session_dm_passive_scores = bool(
            can_manage_session
            and is_dnd_5e_system(campaign.system)
            and session_shell_active_pane == "dm"
            and str(session_dm_view or "").strip().lower() == "tools"
        )
        session_dm_passive_scores = (
            present_session_dm_passive_score_rows(
                campaign,
                accessible_session_character_records,
                systems_service=get_systems_service(),
                campaign_page_records=list_visible_character_page_records(campaign.slug, campaign),
            )
            if show_session_dm_passive_scores
            else []
        )

        return {
            "campaign": campaign,
            "active_session": active_session,
            "active_session_id": active_session_record.id if active_session_record is not None else None,
            "session_messages": session_messages,
            "staged_articles": staged_articles,
            "revealed_articles": revealed_articles,
            "session_logs": session_logs,
            "can_manage_session": can_manage_session,
            "can_post_messages": can_post_messages,
            "chat_is_open": active_session is not None,
            "session_article_form_mode": session_article_form_mode,
            "session_message_recipient_player_choices": (
                build_session_message_recipient_player_choices(campaign_slug)
                if build_player_panel
                else []
            ),
            "session_manager_state_token": build_session_manager_state_token(
                active_session_id=active_session_record.id if active_session_record is not None else None,
                staged_articles=staged_articles,
                revealed_articles=revealed_articles,
                session_logs=session_logs,
            ),
            "session_live_revision": session_live_revision,
            "session_live_view_token": session_live_view_token,
            "session_player_live_view_token": session_player_live_view_token,
            "session_dm_live_view_token": session_dm_live_view_token,
            "live_diagnostics_enabled": app.config["LIVE_DIAGNOSTICS"],
            "session_poll_active_interval_ms": session_poll_settings["active_interval_ms"],
            "session_poll_idle_interval_ms": session_poll_settings["idle_interval_ms"],
            "session_poll_idle_threshold_ms": session_poll_settings["idle_threshold_ms"],
            "session_player_poll_active_interval_ms": session_player_poll_settings["active_interval_ms"],
            "session_player_poll_idle_interval_ms": session_player_poll_settings["idle_interval_ms"],
            "session_player_poll_idle_threshold_ms": session_player_poll_settings["idle_threshold_ms"],
            "session_dm_poll_active_interval_ms": session_dm_poll_settings["active_interval_ms"],
            "session_dm_poll_idle_interval_ms": session_dm_poll_settings["idle_interval_ms"],
            "session_dm_poll_idle_threshold_ms": session_dm_poll_settings["idle_threshold_ms"],
            "session_subpage": normalized_session_subpage,
            "session_shell_active_pane": session_shell_active_pane,
            "session_dm_passive_scores": session_dm_passive_scores,
            "show_session_dm_passive_scores": show_session_dm_passive_scores,
            "session_character_panel_loaded": False,
            "show_session_character_tab": show_session_character_tab,
            "session_character_switch_href": (
                url_for("campaign_play_view", view="character",
                    campaign_slug=campaign.slug,
                    character=default_session_character_slug,
                )
                if show_session_character_tab
                else ""
            ),
            "session_character_fragment_href": (
                url_for("campaign_play_view", view="character",
                    campaign_slug=campaign.slug,
                    character=default_session_character_slug,
                    fragment="1",
                )
                if show_session_character_tab
                else ""
            ),
            "active_nav": "session",
        }

    def build_campaign_session_shell_context(
        campaign_slug: str,
        *,
        active_pane: str = "session",
        dm_view: str = "tools",
        character_context: dict[str, object] | None = None,
        panel_scope: str = "full_document",
    ) -> dict[str, object]:
        normalized_active_pane = str(active_pane or "").strip().lower()
        if normalized_active_pane not in {"session", "character", "dm"}:
            normalized_active_pane = "session"

        if normalized_active_pane == "character":
            if character_context is None:
                character_context = build_campaign_session_character_page_context(campaign_slug)
            session_context = dict(character_context)
            session_context.update(
                {
                    "session_shell_active_pane": "character",
                    "session_dm_view": dm_view,
                    "session_character_panel_loaded": True,
                    "session_player_panel_loaded": False,
                    "session_player_fragment_href": url_for(
                        "campaign_session_view",
                        campaign_slug=campaign_slug,
                        fragment="1",
                    ),
                    "session_dm_panel_loaded": False,
                    "session_dm_fragment_href": (
                        url_for(
                            "campaign_session_dm_view",
                            campaign_slug=campaign_slug,
                            dm_view="tools",
                            shell_fragment="1",
                        )
                        if bool(session_context.get("can_manage_session"))
                        else ""
                    ),
                    "show_session_dm_pane": True,
                }
            )
            return session_context

        session_context = build_campaign_session_page_context(
            campaign_slug,
            session_subpage=(
                "dm"
                if normalized_active_pane == "dm"
                else "session"
            ),
            session_dm_view=(dm_view if normalized_active_pane == "dm" else None),
            panel_scope=panel_scope,
        )
        session_context["session_shell_active_pane"] = normalized_active_pane
        session_context["session_dm_view"] = dm_view
        session_context["session_player_panel_loaded"] = True
        session_context["session_player_fragment_href"] = url_for(
            "campaign_session_view",
            campaign_slug=campaign_slug,
            fragment="1",
        )
        session_context["session_dm_panel_loaded"] = True
        session_context["session_dm_fragment_href"] = url_for(
            "campaign_session_dm_view",
            campaign_slug=campaign_slug,
            dm_view="tools",
            shell_fragment="1",
        )
        session_context["show_session_dm_pane"] = True
        return session_context

    def create_session_article_from_request(
        campaign_slug: str,
        *,
        created_by_user_id: int,
    ):
        session_service = get_campaign_session_service()
        article = None
        article_mode = normalize_session_article_form_mode(request.form.get("article_mode", "manual"))
        markdown_file = request.files.get("markdown_file")
        image_file = request.files.get("image_file")
        referenced_image_file = request.files.get("referenced_image_file")
        source_kind = ""
        legacy_image_omitted = False

        try:
            if article_mode == "upload":
                markdown_filename = (markdown_file.filename or "").strip() if markdown_file is not None else ""
                markdown_upload = session_service.parse_article_markdown_upload(
                    filename=markdown_filename,
                    data_blob=(
                        read_bounded_upload(
                            markdown_file,
                            max_bytes=MAX_MARKDOWN_BYTES,
                            message="Session article markdown files must stay under 1 MB.",
                        )
                        if markdown_file is not None
                        else b""
                    ),
                )
                referenced_image_filename = (
                    (referenced_image_file.filename or "").strip() if referenced_image_file is not None else ""
                )
                if markdown_upload.image_reference and not referenced_image_filename:
                    raise CampaignSessionValidationError(
                        "This markdown file references an image. Upload the referenced image file too."
                    )
                referenced_image_upload = None
                if referenced_image_file is not None and referenced_image_filename:
                    referenced_image_upload = session_service.prepare_article_image_upload(
                        filename=referenced_image_filename,
                        media_type=referenced_image_file.mimetype,
                        data_blob=read_bounded_upload(
                            referenced_image_file,
                            max_bytes=MAX_INGRESS_FILE_BYTES,
                            message="Session article images must stay under 8 MB.",
                        ),
                        alt_text=markdown_upload.image_alt,
                        caption=markdown_upload.image_caption,
                    )
                article = session_service.create_article(
                    campaign_slug,
                    title=markdown_upload.title,
                    body_markdown=markdown_upload.body_markdown,
                    image_upload=referenced_image_upload,
                    created_by_user_id=created_by_user_id,
                )
            elif article_mode == "wiki":
                try:
                    campaign = load_campaign_context(campaign_slug)
                except CommittedSourceConflict:
                    abort(campaign_integrity_unavailable_response())
                source_kind, source_ref = parse_session_article_source_ref(
                    request.form.get("source_ref", "") or request.form.get("wiki_page_ref", "")
                )
                if source_kind == SESSION_ARTICLE_SOURCE_KIND_SYSTEMS:
                    entry = get_shared_pullable_session_systems_entry(
                        campaign_slug,
                        source_ref,
                        systems_service=get_systems_service(),
                        can_access_systems=can_access_campaign_scope(campaign_slug, "systems"),
                        can_access_systems_entry=lambda entry_slug: can_access_campaign_systems_entry(
                            campaign_slug,
                            entry_slug,
                        ),
                    )
                    if entry is None:
                        raise CampaignSessionValidationError(
                            "Choose a visible published wiki page or Systems entry before pulling it into the session store."
                        )

                    source_body_html = entry.rendered_html.strip() or str(
                        ((entry.body or {}).get("rendered") or {}).get("summary_html") or ""
                    ).strip()
                    if not source_body_html:
                        raise CampaignSessionValidationError(
                            "The selected Systems entry does not have rendered article content to pull into the session store."
                        )

                    article = session_service.create_article(
                        campaign_slug,
                        title=entry.title,
                        body_markdown=source_body_html,
                        source_page_ref=build_session_article_systems_source_ref(entry.slug),
                        created_by_user_id=created_by_user_id,
                    )
                else:
                    page_payload = get_pullable_session_wiki_article_payload(
                        campaign, source_ref, page_store=get_campaign_page_store(),
                        session_service=session_service,
                        get_campaign_asset_file=get_campaign_asset_file,
                        guess_campaign_asset_media_type=guess_campaign_asset_media_type,
                        read_bounded_file=read_bounded_file,
                        max_ingress_file_bytes=MAX_INGRESS_FILE_BYTES,
                    )
                    if page_payload is None:
                        raise CampaignSessionValidationError(
                            "Choose a visible published wiki page or Systems entry before pulling it into the session store."
                        )
                    legacy_image_omitted = page_payload.legacy_image_omitted
                    article = session_service.create_article(
                        campaign_slug,
                        title=page_payload.title,
                        body_markdown=page_payload.body_markdown,
                        source_page_ref=page_payload.source_page_ref,
                        image_upload=page_payload.image_upload,
                        created_by_user_id=created_by_user_id,
                    )
            else:
                image_filename = (image_file.filename or "").strip() if image_file is not None else ""
                manual_image_upload = None
                if image_file is not None and image_filename:
                    manual_image_upload = session_service.prepare_article_image_upload(
                        filename=image_filename,
                        media_type=image_file.mimetype,
                        data_blob=read_bounded_upload(
                            image_file,
                            max_bytes=MAX_INGRESS_FILE_BYTES,
                            message="Session article images must stay under 8 MB.",
                        ),
                        alt_text=request.form.get("image_alt", ""),
                        caption=request.form.get("image_caption", ""),
                    )
                article = session_service.create_article(
                    campaign_slug,
                    title=request.form.get("title", ""),
                    body_markdown=request.form.get("body_markdown", ""),
                    image_upload=manual_image_upload,
                    created_by_user_id=created_by_user_id,
                )
        except CampaignSessionValidationError:
            if article is not None:
                try:
                    session_service.delete_article(campaign_slug, article.id, updated_by_user_id=created_by_user_id)
                except CampaignSessionValidationError:
                    pass
            raise

        return article, article_mode, source_kind, legacy_image_omitted

    def update_session_article_from_request(
        campaign_slug: str,
        article_id: int,
        *,
        updated_by_user_id: int,
    ):
        session_service = get_campaign_session_service()
        validate_session_article_base_token(request.form.get("base_token"))
        image_file = request.files.get("image_file")
        image_filename = (image_file.filename or "").strip() if image_file is not None else ""
        image_alt = request.form.get("image_alt", "")
        image_caption = request.form.get("image_caption", "")
        image_upload = None
        if image_file is not None and image_filename:
            image_upload = session_service.prepare_article_image_upload(
                filename=image_filename,
                media_type=image_file.mimetype,
                data_blob=read_bounded_upload(
                    image_file,
                    max_bytes=MAX_INGRESS_FILE_BYTES,
                    message="Session article images must stay under 8 MB.",
                ),
                alt_text=image_alt,
                caption=image_caption,
            )
        existing_image = session_service.get_article_image(campaign_slug, article_id)
        updated_article = session_service.update_article(
            campaign_slug, article_id,
            title=request.form.get("title", ""),
            body_markdown=request.form.get("body_markdown", ""),
            base_token=request.form.get("base_token"), image_upload=image_upload,
            image_metadata=(image_alt, image_caption) if existing_image is not None else None,
            updated_by_user_id=updated_by_user_id,
        )
        return updated_article

    def build_campaign_session_character_page_context(
        campaign_slug: str,
        *,
        selected_character_slug: str | None = None,
        requested_subpage: str | None = None,
        requested_confirm_rest: str | None = None,
        notes_draft: str | None = None,
        physical_description_draft: str | None = None,
        background_draft: str | None = None,
    ) -> dict[str, object]:
        from .prepared_character_runtime import participating_request
        from .prepared_character_reader import build_session_context
        from .prepared_character_live import LiveOverlayUnavailable
        try:
            prepared_context = build_session_context(campaign_slug,
                enabled=(participating_request(campaign_slug, selected_character_slug)
                    and ((requested_subpage or request.args.get("page", "")).strip().lower() != "inventory"
                         or (_native_inventory_read_policy()
                             and all(globals().get(name) is recipe
                                     for name, recipe in _NATIVE_SESSION_INVENTORY_ALIASES)))),
                session_service=get_campaign_session_service(),
                selected_character_slug=selected_character_slug,
                requested_subpage=requested_subpage, requested_confirm_rest=requested_confirm_rest,
                notes_draft=notes_draft, physical_description_draft=physical_description_draft,
                background_draft=background_draft)
        except LiveOverlayUnavailable:
            g.prepared_character_reads = []
            prepared_context = None
        if prepared_context is not None:
            return prepared_context
        campaign = load_campaign_context(campaign_slug)
        if not campaign_supports_character_session_routes(campaign):
            abort(404)
        dnd5e_spellcasting_tools_supported = campaign_supports_dnd5e_character_spellcasting_tools(campaign)
        native_character_tools_supported = campaign_supports_native_character_tools(campaign)
        session_service = get_campaign_session_service()
        character_systems_service = get_systems_service().character_read_view()
        character_systems_service.bind_campaign_for_request(campaign_slug, campaign)
        can_manage_session = can_manage_campaign_session(campaign_slug)
        can_view_session_workspace = can_access_campaign_scope(campaign_slug, "session")
        campaign_role = get_campaign_role(campaign_slug)
        user = get_current_user()
        assignments = (
            get_auth_store().list_character_assignments_for_user(
                user.id,
                campaign_slug=campaign_slug,
            )
            if user is not None
            else []
        )
        owned_character_slugs = frozenset(
            assignment.character_slug for assignment in assignments
        )
        character_repository = get_character_repository()
        if can_manage_session:
            accessible_records = character_repository.list_visible_characters(campaign_slug)
        else:
            accessible_records = [
                record
                for character_slug in dict.fromkeys(
                    assignment.character_slug for assignment in assignments
                )
                if (
                    record := character_repository.get_visible_character(
                        campaign_slug,
                        character_slug,
                    )
                )
                is not None
            ]
        accessible_records_by_slug = {
            record.definition.character_slug: record for record in accessible_records
        }

        active_session_record = session_service.get_active_session(campaign_slug)
        active_session = None
        if active_session_record is not None and can_view_session_workspace:
            visible_message_count = session_service.count_visible_messages(
                active_session_record.id,
                viewer_user_id=int(user.id if user else 0) or None,
                can_manage_session=can_manage_session,
            )
            active_session = present_session_record(
                active_session_record,
                message_count=visible_message_count,
            )

        close_requested = (
            selected_character_slug is None
            and can_manage_session
            and request.args.get("closed") == "1"
        )
        requested_character_slug = (
            str(selected_character_slug).strip()
            if selected_character_slug is not None
            else request.args.get("character", "").strip()
        )
        if requested_character_slug and requested_character_slug not in accessible_records_by_slug:
            abort(403)
        selected_character_slug = (
            ""
            if close_requested
            else requested_character_slug
            or (
                next(
                    (
                        record.definition.character_slug
                        for record in accessible_records
                        if record.definition.character_slug in owned_character_slugs
                    ),
                    None,
                )
                or ""
            )
        )

        with measure_character_read_component("session-roster"):
            session_character_cards = []
            # Match the template's chooser predicate: a hidden one-player chooser
            # consumes identity/count only, so it needs no mechanics projection.
            session_roster_projection_identity = None
            if can_manage_session or len(accessible_records) > 1:
                from .prepared_character_reader import build_native_session_roster_cards
                prepared_roster = build_native_session_roster_cards(
                    campaign, accessible_records,
                    enabled=(present_character_roster is _native_session_roster_presenter.present_character_roster
                        and present_character_directory is _native_session_roster_presenter.present_character_directory
                        and all(getattr(_native_session_roster_presenter, name, None) is recipe
                                for name, recipe in _NATIVE_SESSION_ROSTER_RECIPES)),
                    selected_character_slug=selected_character_slug,
                    requested_subpage=requested_subpage, requested_confirm_rest=requested_confirm_rest,
                    notes_draft=notes_draft, physical_description_draft=physical_description_draft,
                    background_draft=background_draft,
                )
                if prepared_roster:
                    native_records = [record for record in accessible_records
                                      if record.definition.character_slug not in prepared_roster]
                    # Each remaining card enters its ordinary producer once. Keep
                    # native order; prepared data never selects or hides a record.
                    native_cards = iter(present_roster_with_current_context(native_records, campaign))
                    session_roster = [prepared_roster[record.definition.character_slug]
                        if record.definition.character_slug in prepared_roster else next(native_cards)
                        for record in accessible_records]
                    # Bind every visible card, including native fallback changes,
                    # alongside the exact consumed prepared source/live observations.
                    session_roster_projection_identity = (
                        [{field: card[field] for field in (
                            "slug", "name", "class_level_text", "species", "background",
                            "current_hp", "max_hp", "temp_hp", "resource_preview",
                        )} for card in session_roster],
                        tuple(getattr(g, "prepared_character_reads", ())),
                    )
                else:
                    session_roster = present_roster_with_current_context(accessible_records, campaign)
                g.session_roster_prepared_cards = len(prepared_roster)
                g.session_roster_native_cards = len(accessible_records) - len(prepared_roster)
            else:
                session_roster = present_character_directory(accessible_records)
            for card in session_roster:
                card_slug = str(card.get("slug") or "").strip()
                session_character_cards.append(
                    {
                        **card,
                        "is_selected": card_slug == selected_character_slug,
                        "href": url_for("campaign_play_view", view="character",
                            campaign_slug=campaign.slug,
                            character=card_slug,
                        ),
                    }
                )

        character = None
        character_subpage = "overview"
        character_subpages = []
        equipment_state_manager = None
        spell_manager = None
        rest_preview = None
        session_character_editing_enabled = False
        can_view_full_character_sheet = False
        full_character_sheet_url = ""
        session_surface_return_url = ""
        session_surface_short_rest_url = ""
        session_surface_long_rest_url = ""
        session_personal_edit_block_message = ""
        session_personal_edit_block_href = ""
        session_personal_edit_block_action_label = ""
        session_character_empty_state_title = ""
        session_character_empty_state_message = ""
        session_character_response_identity: dict[str, object] = {
            "character": "",
            "page": "",
            "state_revision": 0,
            "active_session_id": int(active_session_record.id) if active_session_record is not None else 0,
            "projection": "",
            "access": "",
        }

        if selected_character_slug:
            record = accessible_records_by_slug[selected_character_slug]
            with selected_character_read_context(
                record, campaign=campaign, systems_service=character_systems_service,
                page_store=get_campaign_page_store(),
                enabled=(is_dnd_5e_system(getattr(campaign, "system", ""))
                    and is_dnd_5e_system(getattr(record.definition, "system", ""))
                    and request.method in {"GET", "HEAD"} and notes_draft is None
                    and physical_description_draft is None and background_draft is None
                    and str(requested_confirm_rest if requested_confirm_rest is not None
                            else request.args.get("confirm_rest", "")).strip().lower()
                        not in {"short", "long"}),
            ) as (character_systems_service, character_page_store):
                session_character_item_catalog: dict[str, object] | None = None

                def get_session_character_item_catalog() -> dict[str, object]:
                    nonlocal session_character_item_catalog
                    if session_character_item_catalog is None:
                        session_character_item_catalog = _build_targeted_item_support_catalog(
                            list(record.definition.equipment_catalog or []),
                            campaign_slug=campaign_slug,
                            systems_service=character_systems_service,
                            campaign_page_records=character_campaign_page_manifest,
                            include_inactive=True,
                        )
                    return session_character_item_catalog

                session_character_editing_enabled = bool(
                    active_session_record is not None
                    and (
                        can_manage_session
                        or (
                            campaign_role == "player"
                            and selected_character_slug in owned_character_slugs
                        )
                    )
                )
                scoped_dnd_session_character = bool(
                    is_dnd_5e_system(getattr(campaign, "system", ""))
                    and is_dnd_5e_system(getattr(record.definition, "system", ""))
                )
                character_projection_identity: object = ()
                xianxia_read_context: dict[str, object] | None = None

                if scoped_dnd_session_character:
                    character_read_effective_visibility = {
                        scope: get_effective_campaign_visibility(campaign_slug, scope)
                        for scope in ("campaign", "characters", "wiki", "systems")
                    }
                    with measure_character_read_component("page-records"):
                        character_campaign_page_manifest = list_visible_character_page_records_for_store(
                            character_page_store, campaign_slug, campaign,
                            include_body=False, excluded_sections={"Sessions"},
                        )
                    character_projection_key = build_character_read_projection_cache_key(
                        "dnd-session-character-shell",
                        campaign_slug=campaign_slug,
                        record=record,
                        systems_service=character_systems_service,
                        campaign_page_records=character_campaign_page_manifest,
                        campaign_current_session=campaign.current_session,
                        effective_visibility=character_read_effective_visibility,
                    )

                    def build_session_character_shell_projection() -> dict[str, object]:
                        combined_subpage = ""
                        combined = bool(
                            is_play_character_request()
                            and request.method in {"GET", "HEAD"}
                            and request.args.get("manage") != "1"
                            and notes_draft is None and physical_description_draft is None
                            and background_draft is None
                            and not str(requested_confirm_rest if requested_confirm_rest is not None
                                        else request.args.get("confirm_rest", "")).strip()
                            and (combined_subpage := str(
                                requested_subpage if requested_subpage is not None
                                else request.args.get("page", "")
                            ).strip().lower()) in {"equipment", "inventory"}
                            and all(globals().get(name) is function
                                    for name, function in _NATIVE_SESSION_SHELL_COUNTS_ALIASES)
                            and _ordinary_session_equipment_shell_counts(
                                campaign, record, systems_service=character_systems_service,
                                page_store=character_page_store,
                            )
                        )
                        if combined:
                            shell_projection = _build_session_equipment_shell_counts(
                                campaign, record, systems_service=character_systems_service,
                                campaign_page_records=character_campaign_page_manifest,
                            )
                            section_counts = shell_projection["section_counts"]
                            if combined_subpage == "inventory":
                                g.session_inventory_shell_counts_combined = True
                            else:
                                g.session_equipment_shell_counts_combined = True
                        else:
                            shell_projection = build_dnd_character_read_shell_projection(
                                campaign,
                                record,
                                systems_service=character_systems_service,
                                campaign_page_records=character_campaign_page_manifest,
                            )
                            section_counts = present_dnd_character_section_counts(
                                campaign,
                                record,
                                systems_service=character_systems_service,
                                campaign_page_records=character_campaign_page_manifest,
                            )
                        equipment_support_catalog = get_session_character_item_catalog()
                        _, lightweight_equipment_support = build_record_equipment_support_lookup(
                            record,
                            item_catalog=equipment_support_catalog,
                            systems_service=character_systems_service,
                            campaign_page_records=character_campaign_page_manifest,
                        )
                        return {
                            **shell_projection,
                            "section_counts": section_counts,
                            "equipment_state_row_count": sum(
                                1
                                for support in lightweight_equipment_support.values()
                                if bool(dict(support or {}).get("supports_equipped_state"))
                            ),
                        }

                    with measure_character_read_component("presentation"):
                        session_shell_projection = load_cached_character_read_projection(
                            character_projection_key,
                            build_session_character_shell_projection,
                        )
                    include_spellcasting_subpage = bool(
                        dnd5e_spellcasting_tools_supported
                        and session_shell_projection.get("include_spellcasting")
                    )
                    character_subpage = normalize_session_character_subpage(
                        requested_subpage
                        if requested_subpage is not None
                        else request.args.get("page", ""),
                        include_spellcasting=include_spellcasting_subpage,
                    )
                    with measure_character_read_component("page-records"):
                        character_campaign_page_records = materialize_dnd_character_read_page_records(
                            character_page_store,
                            campaign_slug,
                            character_campaign_page_manifest,
                            record.definition,
                            record.state_record.state or {},
                            section=character_subpage,
                            campaign=campaign,
                        )
                    if (
                        character_subpage != "notes"
                        or session_character_item_catalog is not None
                    ):
                        targeted_item_catalog = get_session_character_item_catalog()
                        character_systems_service.set_enabled_entry_subset_for_request(
                            campaign_slug,
                            entry_type="item",
                            entries=list(targeted_item_catalog.get("entries") or []),
                            source_generation=targeted_item_catalog.get("systems_source_generation"),
                        )
                    with measure_character_read_component("presentation"):
                        character = present_dnd_character_section(
                            campaign,
                            record,
                            section=character_subpage,
                            include_player_notes_section=True,
                            systems_service=character_systems_service,
                            campaign_page_records=character_campaign_page_records,
                        )
                    character.setdefault(
                        "death_save_summary",
                        session_shell_projection.get("death_save_summary"),
                    )
                    character.setdefault(
                        "divine_avatar_forms_state",
                        dict(session_shell_projection.get("divine_avatar_forms_state") or {}),
                    )

                    character_item_catalog: dict[str, object] | None = None
                    if character_subpage == "equipment":
                        with measure_character_read_component("catalogs"):
                            character_item_catalog = build_session_character_equipment_manager_catalog(
                                campaign_slug,
                                record,
                                campaign_page_records=character_campaign_page_manifest,
                                item_catalog=get_session_character_item_catalog(),
                            )
                    if character_subpage == "spells" and dnd5e_spellcasting_tools_supported:
                        with measure_character_read_component("catalogs"):
                            character_spell_catalog = build_session_character_spell_manager_catalog(
                                campaign_slug,
                                record,
                                campaign=campaign,
                                systems_service=character_systems_service,
                            )
                        with measure_character_read_component("managers"):
                            spell_manager = build_character_spell_manager_context(
                                campaign_slug,
                                campaign,
                                record,
                                spell_catalog=character_spell_catalog,
                                systems_service=character_systems_service,
                            )
                        if not character.get("spellcasting") and spell_manager is not None:
                            spellcasting_placeholder = build_character_spellcasting_placeholder(
                                spell_manager
                            )
                            if spellcasting_placeholder is not None:
                                character["spellcasting"] = spellcasting_placeholder
                    if character_subpage == "equipment":
                        with measure_character_read_component("managers"):
                            equipment_state_manager = build_character_equipment_state_context(
                                campaign_slug,
                                campaign,
                                record,
                                item_catalog=character_item_catalog,
                                campaign_page_records=character_campaign_page_records,
                                systems_service=character_systems_service,
                            )

                    character_subpages = [
                        {
                            "slug": str(section.get("slug") or ""),
                            "label": str(section.get("label") or ""),
                            "count": int(section.get("count") or 0),
                            "href": url_for("campaign_play_view", view="character",
                                campaign_slug=campaign.slug,
                                character=selected_character_slug,
                                page=section.get("slug"),
                            ),
                            "is_active": str(section.get("slug") or "") == character_subpage,
                        }
                        for section in build_dnd_session_section_navigation(
                            dict(session_shell_projection.get("section_counts") or {}),
                            equipment_state_row_count=int(
                                session_shell_projection.get("equipment_state_row_count") or 0
                            ),
                            include_spellcasting=include_spellcasting_subpage,
                            session_character_subpage_labels=get_session_character_subpage_labels(
                                include_spellcasting=include_spellcasting_subpage,
                            ),
                            portrait=build_character_portrait_context(
                                campaign,
                                record.definition,
                            ),
                        )
                    ]
                    character_projection_identity = character_projection_key or (
                        selected_character_slug,
                        int(record.state_record.revision or 0),
                        int(campaign.current_session or 0),
                        tuple(
                            (
                                str(getattr(page_record, "page_ref", "") or ""),
                                str(getattr(page_record, "updated_at", "") or ""),
                            )
                            for page_record in character_campaign_page_manifest
                        ),
                    )
                else:
                    with measure_character_read_component("page-records"):
                        character_campaign_page_records = list_visible_character_page_records(
                            campaign_slug,
                            campaign,
                        )
                    with measure_character_read_component("catalogs"):
                        character_spell_catalog = (
                            _build_spell_catalog(
                                _list_campaign_enabled_entries(
                                    app.extensions["systems_service"],
                                    campaign_slug,
                                    "spell",
                                )
                            )
                            if dnd5e_spellcasting_tools_supported
                            else {}
                        )
                    with measure_character_read_component("presentation"):
                        character = present_character_detail(
                            campaign,
                            record,
                            include_player_notes_section=True,
                            systems_service=character_systems_service,
                            campaign_page_records=character_campaign_page_records,
                        )
                    if dnd5e_spellcasting_tools_supported:
                        with measure_character_read_component("managers"):
                            spell_manager = build_character_spell_manager_context(
                                campaign_slug,
                                campaign,
                                record,
                                spell_catalog=character_spell_catalog,
                            )
                        if not character.get("spellcasting") and spell_manager is not None:
                            spellcasting_placeholder = build_character_spellcasting_placeholder(
                                spell_manager
                            )
                            if spellcasting_placeholder is not None:
                                character["spellcasting"] = spellcasting_placeholder
                    else:
                        character.pop("spellcasting", None)
                    include_spellcasting_subpage = bool(character.get("spellcasting"))
                    xianxia_read_context = (
                        dict(character.get("xianxia_read") or {})
                        if isinstance(character.get("xianxia_read"), dict)
                        else None
                    )
                    character_subpage = normalize_session_character_subpage(
                        requested_subpage
                        if requested_subpage is not None
                        else request.args.get("page", ""),
                        include_spellcasting=include_spellcasting_subpage,
                        xianxia_read=xianxia_read_context,
                    )
                    with measure_character_read_component("managers"):
                        character_subpages = [
                            {
                                "slug": str(section.get("slug") or ""),
                                "label": str(section.get("label") or ""),
                                "count": int(section.get("count") or 0),
                                "href": url_for("campaign_play_view", view="character",
                                    campaign_slug=campaign.slug,
                                    character=selected_character_slug,
                                    page=section.get("slug"),
                                ),
                                "is_active": str(section.get("slug") or "")
                                == character_subpage,
                            }
                            for section in build_session_character_sections(
                                character,
                                equipment_state_manager=equipment_state_manager,
                                include_spellcasting=include_spellcasting_subpage,
                                session_character_subpage_labels=get_session_character_subpage_labels(
                                    include_spellcasting=include_spellcasting_subpage,
                                    xianxia_read=xianxia_read_context,
                                ),
                            )
                        ]
                    character_projection_identity = (
                        selected_character_slug,
                        int(record.state_record.revision or 0),
                        int(campaign.current_session or 0),
                        tuple(
                            (
                                str(getattr(page_record, "page_ref", "") or ""),
                                str(getattr(page_record, "updated_at", "") or ""),
                            )
                            for page_record in character_campaign_page_records
                        ),
                    )

                if notes_draft is not None:
                    character["player_notes_markdown"] = notes_draft
                if physical_description_draft is not None:
                    character["physical_description_markdown"] = physical_description_draft
                if background_draft is not None:
                    character["personal_background_markdown"] = background_draft
                character["portrait"] = build_character_portrait_context(campaign, record.definition)
                confirm_rest = (
                    str(requested_confirm_rest).strip().lower()
                    if requested_confirm_rest is not None
                    else request.args.get("confirm_rest", "").strip().lower()
                )
                if session_character_editing_enabled and confirm_rest in {"short", "long"}:
                    try:
                        rest_preview = get_character_state_service().preview_rest(record, confirm_rest)
                    except ValueError as exc:
                        flash(str(exc), "warning")
                can_view_full_character_sheet = bool(
                    selected_character_slug and (
                        can_access_campaign_scope(campaign_slug, "characters")
                        or can_access_own_character(campaign_slug, selected_character_slug)
                    )
                )
                full_character_sheet_url = (
                    build_session_character_read_view_url(
                        campaign.slug,
                        selected_character_slug,
                        character_subpage,
                        xianxia_read=xianxia_read_context,
                    )
                    if can_view_full_character_sheet
                    else ""
                )
                session_surface_return_url = url_for("campaign_play_view", view="character",
                    campaign_slug=campaign.slug,
                    character=selected_character_slug,
                    page=character_subpage,
                )
                session_surface_short_rest_url = url_for("campaign_play_view", view="character",
                    campaign_slug=campaign.slug,
                    character=selected_character_slug,
                    page=character_subpage,
                    confirm_rest="short",
                )
                session_surface_long_rest_url = url_for("campaign_play_view", view="character",
                    campaign_slug=campaign.slug,
                    character=selected_character_slug,
                    page=character_subpage,
                    confirm_rest="long",
                )
                if session_character_editing_enabled:
                    if native_character_tools_supported:
                        session_personal_edit_block_message = (
                            SESSION_CHARACTER_ADVANCED_PERSONAL_EDIT_BLOCK_MESSAGE
                        )
                        session_personal_edit_block_href = url_for(
                            "character_edit_view",
                            campaign_slug=campaign.slug,
                            character_slug=selected_character_slug,
                        )
                        session_personal_edit_block_action_label = "Open Advanced Editor"
                    else:
                        session_personal_edit_block_message = SESSION_CHARACTER_PERSONAL_EDIT_BLOCK_MESSAGE
                        session_personal_edit_block_href = (
                            build_session_character_read_view_url(
                                campaign.slug,
                                selected_character_slug,
                                "personal",
                                xianxia_read=xianxia_read_context,
                            )
                            if can_view_full_character_sheet
                            else ""
                        )
                        session_personal_edit_block_action_label = "Open full character page"

                authenticated_user = getattr(g, "authenticated_user", None)
                effective_user = get_current_user()
                access_identity_payload = (
                    int(getattr(authenticated_user, "id", 0) or 0),
                    int(getattr(effective_user, "id", 0) or 0),
                    str(getattr(g, "current_auth_source", "") or ""),
                    str(campaign_role or ""),
                    bool(can_manage_session),
                    bool(session_character_editing_enabled),
                    tuple(sorted(accessible_records_by_slug)),
                )
                session_character_response_identity = {
                    "character": selected_character_slug,
                    "page": character_subpage,
                    "state_revision": int(record.state_record.revision or 0),
                    "active_session_id": (
                        int(active_session_record.id) if active_session_record is not None else 0
                    ),
                    "projection": hashlib.sha256(
                        repr(character_projection_identity if session_roster_projection_identity is None
                             else (character_projection_identity, session_roster_projection_identity)).encode("utf-8")
                    ).hexdigest(),
                    "access": hashlib.sha256(
                        repr(access_identity_payload).encode("utf-8")
                    ).hexdigest(),
                }

        else:
            (
                session_character_empty_state_title,
                session_character_empty_state_message,
            ) = build_session_character_empty_state(
                campaign_slug,
                can_manage_session=can_manage_session,
                accessible_records=accessible_records,
            )

        if session_roster_projection_identity is not None and not selected_character_slug:
            session_character_response_identity["projection"] = hashlib.sha256(
                repr(session_roster_projection_identity).encode("utf-8")
            ).hexdigest()

        return {
            "campaign": campaign,
            "active_session": active_session,
            "active_session_id": active_session_record.id if active_session_record is not None else None,
            "can_manage_session": can_manage_session,
            "can_view_session_workspace": can_view_session_workspace,
            "session_subpage": "character",
            "show_session_character_tab": bool(accessible_records),
            "session_character_switch_href": (
                url_for("campaign_play_view", view="character",
                    campaign_slug=campaign.slug,
                    character=selected_character_slug or None,
                    page=character_subpage if selected_character_slug else None,
                )
                if accessible_records
                else ""
            ),
            "session_character_fragment_href": (
                url_for("campaign_play_view", view="character",
                    campaign_slug=campaign.slug,
                    character=selected_character_slug or None,
                    page=character_subpage if selected_character_slug else None,
                    fragment="1",
                )
                if accessible_records
                else ""
            ),
            "session_character_cards": session_character_cards,
            "session_character_can_close": bool(can_manage_session and selected_character_slug),
            "session_character_close_href": (
                url_for("campaign_play_view", view="character",
                    campaign_slug=campaign.slug,
                    closed="1",
                )
                if can_manage_session and selected_character_slug
                else ""
            ),
            "session_character_empty_state_title": session_character_empty_state_title,
            "session_character_empty_state_message": session_character_empty_state_message,
            "character": character,
            "character_subpage": character_subpage,
            "character_subpages": character_subpages,
            "equipment_state_manager": equipment_state_manager,
            "spell_manager": spell_manager,
            "inventory_manager": None,
            "character_controls": None,
            "can_use_session_mode": session_character_editing_enabled,
            "is_session_mode": session_character_editing_enabled,
            "rest_preview": rest_preview,
            "session_character_editing_enabled": session_character_editing_enabled,
            "session_personal_edit_block_message": session_personal_edit_block_message,
            "session_personal_edit_block_href": session_personal_edit_block_href,
            "session_personal_edit_block_action_label": session_personal_edit_block_action_label,
            "session_return_view": "session-character",
            "session_surface_return_url": session_surface_return_url,
            "session_surface_short_rest_url": session_surface_short_rest_url,
            "session_surface_long_rest_url": session_surface_long_rest_url,
            "can_view_full_character_sheet": can_view_full_character_sheet,
            "full_character_sheet_url": full_character_sheet_url,
            "session_character_response_identity": session_character_response_identity,
            "active_nav": "session",
        }

    def render_session_character_page(
        campaign_slug: str,
        character_slug: str,
        *,
        notes_draft: str | None = None,
        physical_description_draft: str | None = None,
        background_draft: str | None = None,
        status_code: int = 200,
        protected_conflict: bool = False,
    ):
        if status_code == 409:
            protected_response = render_protected_character_conflict(
                campaign_slug, character_slug, notes_draft=notes_draft,
                physical_description_draft=physical_description_draft,
                background_draft=background_draft, session_surface=True,
                protected_conflict=protected_conflict,
            )
            if protected_response is not None:
                return protected_response
        notes_error = render_prepared_notes_error(
            campaign_slug, character_slug, notes_draft=notes_draft,
            physical_description_draft=physical_description_draft, background_draft=background_draft,
            status_code=status_code, protected_conflict=protected_conflict, session_surface=True,
        )
        if notes_error is not None:
            return notes_error
        context = build_campaign_session_character_page_context(
            campaign_slug,
            selected_character_slug=character_slug,
            requested_subpage=request.values.get("page", ""),
            requested_confirm_rest=request.values.get("confirm_rest", ""),
            notes_draft=notes_draft,
            physical_description_draft=physical_description_draft,
            background_draft=background_draft,
        )
        # The native producer above already preserved drafts, status and current
        # selection. Decorate it; never issue a second Character read on failure.
        shell_context = build_campaign_session_shell_context(
            campaign_slug, active_pane="character", character_context=context,
        )
        from .session_routes import play_shell_context
        return render_template("play.html", **play_shell_context(
            shell_context, pane="character")), status_code

    def resolve_combat_character_target(
        tracker_view: dict[str, object],
        allowed_target_rows: list[dict[str, object]],
        *,
        explicit_combatant_id_raw: str = "",
        explicit_character_slug: str = "",
        strict_explicit: bool = False,
    ) -> dict[str, object] | None:
        selected_target = None
        normalized_combatant_id = explicit_combatant_id_raw.strip()
        normalized_character_slug = explicit_character_slug.strip()

        if normalized_combatant_id:
            try:
                explicit_combatant_id = int(normalized_combatant_id)
            except ValueError:
                if strict_explicit:
                    abort(403)
                explicit_combatant_id = None
            if explicit_combatant_id is not None:
                selected_target = next(
                    (
                        row
                        for row in allowed_target_rows
                        if row["combatant_record"].id == explicit_combatant_id
                    ),
                    None,
                )
                if selected_target is None and strict_explicit:
                    abort(403)
        elif normalized_character_slug:
            selected_target = next(
                (
                    row
                    for row in allowed_target_rows
                    if row["record"].definition.character_slug == normalized_character_slug
                ),
                None,
            )
            if selected_target is None and strict_explicit:
                abort(403)

        if selected_target is None:
            current_turn_id = next(
                (
                    int(combatant["id"])
                    for combatant in list(tracker_view.get("combatants") or [])
                    if combatant.get("is_current_turn")
                ),
                None,
            )
            if current_turn_id is not None:
                selected_target = next(
                    (
                        row
                        for row in allowed_target_rows
                        if row["combatant_record"].id == current_turn_id
                    ),
                    None,
                )
            if selected_target is None and allowed_target_rows:
                selected_target = allowed_target_rows[0]

        return selected_target

    def _combat_npc_heading_text(value: object) -> str:
        return " ".join(
            unescape(COMBAT_NPC_HTML_TAG_PATTERN.sub("", str(value or ""))).split()
        )

    def _combat_npc_heading_section(value: object) -> tuple[str, bool]:
        normalized = normalize_lookup(_combat_npc_heading_text(value))
        if not normalized:
            return "", False
        section_slug = COMBAT_NPC_WORKSPACE_SECTION_HEADING_ALIASES.get(normalized, "")
        if section_slug:
            return section_slug, False
        entry_section_slug = COMBAT_NPC_WORKSPACE_SECTION_ENTRY_ALIASES.get(normalized, "")
        if entry_section_slug:
            return entry_section_slug, True
        heading_text = _combat_npc_heading_text(value)
        match = COMBAT_NPC_WORKSPACE_ENTRY_HEADING_WITH_SUFFIX_PATTERN.match(heading_text)
        if match:
            normalized_without_suffix = normalize_lookup(match.group("name"))
            entry_section_slug = COMBAT_NPC_WORKSPACE_SECTION_ENTRY_ALIASES.get(
                normalized_without_suffix,
                "",
            )
            if entry_section_slug:
                return entry_section_slug, True
        return "", False

    def _combat_npc_format_bonus(value: object) -> str:
        if value is None:
            return ""
        if isinstance(value, str):
            normalized = value.strip()
            if not normalized:
                return ""
            if re.fullmatch(r"[+-]?\d+", normalized):
                return format_signed(int(normalized))
            return normalized
        if isinstance(value, (int, float)):
            return format_signed(int(value))
        return str(value).strip()

    def _combat_npc_format_named_value(name: object) -> str:
        raw_name = str(name or "").strip().replace("_", " ")
        if not raw_name:
            return ""
        normalized = normalize_lookup(raw_name)
        if normalized in COMBAT_NPC_ABILITY_LABELS:
            return COMBAT_NPC_ABILITY_LABELS[normalized]
        return raw_name.title()

    def _combat_npc_extract_statblock_line(markdown_text: str, label: str) -> str:
        pattern = re.compile(
            rf"(?im)^\s*\*{{0,2}}{re.escape(label)}\*{{0,2}}\s*:?\s*(?P<value>.+?)\s*$"
        )
        match = pattern.search(markdown_text or "")
        return str(match.group("value") if match is not None else "").strip()

    def _combat_npc_parse_named_bonus_items(markdown_text: str, label: str) -> list[dict[str, str]]:
        line = _combat_npc_extract_statblock_line(markdown_text, label)
        if not line:
            return []
        entries: list[dict[str, str]] = []
        for match in re.finditer(r"(?P<name>[A-Za-z][A-Za-z' /()-]*?)\s*(?P<bonus>[+-]\d+)\b", line):
            name = _combat_npc_format_named_value(match.group("name"))
            bonus = _combat_npc_format_bonus(match.group("bonus"))
            if not name or not bonus:
                continue
            entries.append({"name": name, "bonus": bonus})
        return entries

    def _combat_npc_build_ability_rows(
        raw_scores: dict[str, object],
        *,
        raw_saves: dict[str, object] | None = None,
    ) -> list[dict[str, str]]:
        rows: list[dict[str, str]] = []
        save_lookup = raw_saves or {}
        for ability_key in COMBAT_NPC_ABILITY_ORDER:
            raw_score = raw_scores.get(ability_key)
            try:
                score = int(raw_score)
            except (TypeError, ValueError):
                continue
            modifier = (score - 10) // 2
            save_bonus = _combat_npc_format_bonus(save_lookup.get(ability_key))
            if not save_bonus:
                save_bonus = format_signed(modifier)
            rows.append(
                {
                    "abbr": ability_key.upper(),
                    "name": COMBAT_NPC_ABILITY_LABELS[ability_key],
                    "score": str(score),
                    "modifier": format_signed(modifier),
                    "save_bonus": save_bonus,
                }
            )
        return rows

    def _combat_npc_parse_statblock_abilities(markdown_text: str) -> dict[str, int]:
        score_lookup: dict[str, int] = {}
        for match in COMBAT_NPC_STATBLOCK_ABILITY_PATTERN.finditer(markdown_text or ""):
            ability_key = normalize_lookup(match.group("key"))
            if ability_key not in COMBAT_NPC_ABILITY_LABELS:
                continue
            if ability_key in score_lookup:
                continue
            score_lookup[ability_key] = int(match.group("score"))
        return score_lookup

    def _combat_npc_parse_html_blocks_by_section(body_html: str) -> dict[str, list[dict[str, str]]]:
        section_blocks = {slug: [] for slug in COMBAT_NPC_WORKSPACE_SECTION_ORDER}
        normalized_html = str(body_html or "").strip()
        if not normalized_html:
            return section_blocks

        heading_matches = list(COMBAT_NPC_HTML_HEADING_PATTERN.finditer(normalized_html))
        if not heading_matches:
            section_blocks["actions"].append({"title": "", "body_html": normalized_html})
            return section_blocks

        active_slug = ""
        for index, heading_match in enumerate(heading_matches):
            next_start = (
                heading_matches[index + 1].start()
                if index + 1 < len(heading_matches)
                else len(normalized_html)
            )
            title = _combat_npc_heading_text(heading_match.group("title"))
            section_slug, preserve_title = _combat_npc_heading_section(heading_match.group("title"))
            body_fragment = normalized_html[heading_match.end() : next_start].strip()
            if section_slug:
                active_slug = section_slug
                if body_fragment:
                    section_blocks[section_slug].append(
                        {
                            "title": title if preserve_title else "",
                            "body_html": body_fragment,
                        }
                    )
                continue
            target_slug = active_slug or "actions"
            if not title and not body_fragment:
                continue
            section_blocks[target_slug].append(
                {
                    "title": title,
                    "body_html": body_fragment,
                }
            )
        return section_blocks

    def _combat_npc_build_systems_abilities_skills_payload(
        metadata: dict[str, object],
    ) -> dict[str, object]:
        raw_abilities_value = metadata.get("abilities")
        raw_saving_throws_value = metadata.get("saving_throws")
        raw_skills_value = metadata.get("skills")
        raw_abilities = dict(raw_abilities_value) if isinstance(raw_abilities_value, dict) else {}
        raw_saving_throws = (
            dict(raw_saving_throws_value) if isinstance(raw_saving_throws_value, dict) else {}
        )
        raw_skills = dict(raw_skills_value) if isinstance(raw_skills_value, dict) else {}
        skills = [
            {
                "name": _combat_npc_format_named_value(skill_name),
                "bonus": _combat_npc_format_bonus(skill_bonus),
            }
            for skill_name, skill_bonus in raw_skills.items()
            if _combat_npc_format_named_value(skill_name)
            and _combat_npc_format_bonus(skill_bonus)
        ]
        skills.sort(key=lambda item: item["name"])
        supplemental_rows = []
        for label, raw_value in (
            ("Senses", metadata.get("senses")),
            ("Languages", metadata.get("languages")),
            ("Challenge", metadata.get("cr")),
        ):
            if isinstance(raw_value, list):
                value = ", ".join(str(item).strip() for item in raw_value if str(item).strip())
            elif isinstance(raw_value, dict):
                challenge_rating = str(raw_value.get("cr") or "").strip()
                challenge_xp = str(raw_value.get("xp") or "").strip()
                if challenge_rating and challenge_xp:
                    value = f"{challenge_rating} ({challenge_xp} XP)"
                else:
                    value = challenge_rating or challenge_xp
            else:
                value = str(raw_value or "").strip()
            if value:
                supplemental_rows.append({"label": label, "value": value})
        return {
            "abilities": _combat_npc_build_ability_rows(
                raw_abilities,
                raw_saves=raw_saving_throws,
            ),
            "skills": skills,
            "supplemental_rows": supplemental_rows,
            "suppress_html_blocks": True,
        }

    def _combat_npc_build_statblock_abilities_skills_payload(
        markdown_text: str,
    ) -> dict[str, object]:
        saving_throws = _combat_npc_parse_named_bonus_items(markdown_text, "Saving Throws")
        save_lookup = {
            normalize_lookup(entry["name"]): entry["bonus"]
            for entry in saving_throws
            if entry.get("name") and entry.get("bonus")
        }
        skills = _combat_npc_parse_named_bonus_items(markdown_text, "Skills")
        supplemental_rows = []
        for label in ("Senses", "Languages", "Challenge"):
            value = _combat_npc_extract_statblock_line(markdown_text, label)
            if value:
                supplemental_rows.append({"label": label, "value": value})
        return {
            "abilities": _combat_npc_build_ability_rows(
                _combat_npc_parse_statblock_abilities(markdown_text),
                raw_saves=save_lookup,
            ),
            "skills": skills,
            "supplemental_rows": supplemental_rows,
            "suppress_html_blocks": False,
        }

    def build_combat_npc_workspace_sections(
        *,
        body_html: str,
        abilities_skills_payload: dict[str, object] | None = None,
    ) -> tuple[list[dict[str, object]], str]:
        parsed_blocks = _combat_npc_parse_html_blocks_by_section(body_html)
        abilities_payload = dict(abilities_skills_payload or {})
        abilities = [dict(item or {}) for item in list(abilities_payload.get("abilities") or [])]
        skills = [dict(item or {}) for item in list(abilities_payload.get("skills") or [])]
        supplemental_rows = [
            dict(item or {}) for item in list(abilities_payload.get("supplemental_rows") or [])
        ]
        suppress_html_blocks = bool(abilities_payload.get("suppress_html_blocks"))
        sections: list[dict[str, object]] = []
        for slug in COMBAT_NPC_WORKSPACE_SECTION_ORDER:
            blocks = [dict(item or {}) for item in list(parsed_blocks.get(slug) or [])]
            section_payload: dict[str, object] = {
                "slug": slug,
                "label": COMBAT_NPC_WORKSPACE_SECTION_LABELS[slug],
                "count": len(blocks),
                "has_content": bool(blocks),
                "entry_blocks": blocks,
                "empty_message": COMBAT_NPC_WORKSPACE_SECTION_EMPTY_MESSAGES[slug],
            }
            if slug == "abilities_skills":
                section_payload.update(
                    {
                        "abilities": abilities,
                        "skills": skills,
                        "supplemental_rows": supplemental_rows,
                        "suppress_html_blocks": suppress_html_blocks,
                    }
                )
                section_payload["count"] = (
                    len(skills)
                    or len(abilities)
                    or len(supplemental_rows)
                    or len(blocks)
                )
                section_payload["has_content"] = bool(
                    abilities or skills or supplemental_rows or blocks
                )
            sections.append(section_payload)

        sections = [section for section in sections if section["has_content"]]
        default_section = next((section["slug"] for section in sections), "")
        for section in sections:
            section["is_default"] = section["slug"] == default_section
        return sections, default_section

    def build_combat_character_detail_context(campaign_slug: str, campaign, record) -> dict[str, object]:
        with get_systems_service().combat_detail_read(
            campaign_slug, get_campaign_page_store(),
        ) as prepared:
            campaign_page_records = list_visible_character_page_records_for_store(
                prepared, campaign_slug, campaign, include_body=True,
                excluded_sections={"Sessions"},
            )
            from .committed_publication import active

            item_page_store = prepared
            if active():
                class _VisibleCombatPageStore:
                    def list_page_records(self, requested_campaign_slug, *, include_body=False):
                        del include_body
                        return campaign_page_records if requested_campaign_slug == campaign_slug else []

                item_page_store = _VisibleCombatPageStore()
            item_catalog = build_shared_character_item_catalog(
                prepared.systems_service, item_page_store, campaign_slug,
            )
            character_detail = present_character_detail(
                campaign,
                record,
                include_player_notes_section=False,
                systems_service=prepared.systems_service,
                campaign_page_records=campaign_page_records,
            )
            equipment_state_manager = build_character_equipment_state_context(
                campaign_slug,
                campaign,
                record,
                item_catalog=item_catalog,
                campaign_page_records=campaign_page_records,
                systems_service=prepared.systems_service,
            )
        workspace_sections, workspace_default_section = build_combat_character_workspace_sections(
            character_detail,
            equipment_state_manager,
        )
        overview_stats = [
            stat
            for stat in list(character_detail.get("overview_stats") or [])
            if stat.get("label") not in {"Current HP", "Temp HP"}
        ]
        selected_character_slug = record.definition.character_slug
        combat_session_relationship_available = False
        combat_session_character_url = ""
        combat_session_page_url = ""
        if (
            get_campaign_session_service().get_active_session(campaign_slug) is not None
            and can_access_session_character_surface(campaign_slug, selected_character_slug)
        ):
            combat_session_relationship_available = True
            combat_session_character_url = url_for("campaign_play_view", view="character",
                campaign_slug=campaign.slug,
                character=selected_character_slug,
            )
            combat_session_page_url = url_for(
                "campaign_session_view",
                campaign_slug=campaign.slug,
            )
        return {
            "selected_combat_character": character_detail,
            "selected_combat_overview_stats": overview_stats,
            "combat_equipment_state_manager": equipment_state_manager,
            "combat_workspace_sections": workspace_sections,
            "combat_workspace_default_section": workspace_default_section,
            "combat_session_relationship_available": combat_session_relationship_available,
            "combat_session_character_url": combat_session_character_url,
            "combat_session_page_url": combat_session_page_url,
            "combat_and_session_combat_scope": COMBAT_AND_SESSION_COMBAT_SCOPE,
            "combat_and_session_session_scope": COMBAT_AND_SESSION_SESSION_SCOPE,
            "can_view_full_character_sheet": bool(selected_character_slug)
            and (
                can_access_campaign_scope(campaign_slug, "characters")
                or can_access_own_character(campaign_slug, selected_character_slug)
            ),
            "full_character_sheet_url": (
                url_for(
                    "character_read_view",
                    campaign_slug=campaign.slug,
                    character_slug=selected_character_slug,
                )
                if selected_character_slug
                else ""
            ),
        }

    def build_campaign_combat_page_context(
        campaign_slug: str,
        *,
        include_control_choices: bool = False,
        combat_subpage: str = "combat",
        selected_combatant_id: int | None = None,
        sync_player_character_snapshots: bool = True,
        combat_dm_view: str | None = None,
        include_player_workspace_detail: bool = True,
        requested_detail_state_token: str = "",
        owned_character_slugs: frozenset[str] | None = None,
    ) -> dict[str, object]:
        requested_combatant_id = (
            selected_combatant_id
            if selected_combatant_id is not None
            else parse_requested_combatant_id()
        )
        normalized_combat_dm_view = (
            normalize_combat_dm_view(combat_dm_view or request.values.get("view", ""))
            if combat_subpage == "dm"
            else "status"
        )
        campaign = load_campaign_context(campaign_slug)
        can_manage_combat = can_manage_campaign_combat(campaign_slug)
        if can_manage_combat:
            owned_character_slugs = frozenset()
        combat_system_supported = supports_combat_tracker(campaign.system)
        can_access_dm_content = can_access_campaign_scope(campaign_slug, "dm_content")
        can_access_systems = can_access_campaign_scope(campaign_slug, "systems")

        tracker_view = {
            "round_number": 1,
            "current_turn_label": "",
            "has_current_turn": False,
            "combatant_count": 0,
            "combatants": [],
        }
        available_character_choices: list[dict[str, str]] = []
        available_statblock_choices: list[dict[str, str]] = []
        combat_condition_options = list(DND_5E_CONDITION_OPTIONS)
        character_records_by_slug = {}
        combatants = []
        conditions_by_combatant: dict[int, list[object]] = {}
        selected_combatant_record = None
        selected_combatant = None
        combat_tracker_display_combatants: list[dict[str, object]] = []
        combat_tracker_section_title = "Turn order"
        combat_tracker_section_meta = "Highest turn value acts first. The current-turn badge marks the active combatant."
        dm_focus_combatant_choices: list[dict[str, object]] = []

        if combat_system_supported:
            combat_service = get_campaign_combat_service()
            dm_content_service = get_campaign_dm_content_service()
            combatants = combat_service.list_combatants(
                campaign_slug,
                sync_player_character_snapshots=sync_player_character_snapshots,
            )
            player_combatant_ids = (
                [combatant.id for combatant in combatants]
                if combat_subpage == "combat" and not can_manage_combat
                else None
            )
            tracker = combat_service.get_tracker(campaign_slug)
            for combatant in combatants:
                if not combatant.character_slug:
                    continue
                record = get_character_repository().get_visible_character(campaign_slug, combatant.character_slug)
                if record is not None:
                    character_records_by_slug[combatant.character_slug] = record
            conditions_by_combatant = (
                combat_service.list_conditions_by_combatant(
                    campaign_slug,
                    combatant_ids=player_combatant_ids,
                )
                if player_combatant_ids is not None
                else combat_service.list_conditions_by_combatant(campaign_slug)
            )

            if owned_character_slugs is None:
                owned_character_slugs = frozenset(get_owned_character_slugs(campaign_slug))
            tracker_view = present_combat_tracker(
                tracker,
                combatants,
                conditions_by_combatant,
                (
                    combat_service.list_resource_counters_by_combatant(
                        campaign_slug,
                        combatant_ids=player_combatant_ids,
                    )
                    if player_combatant_ids is not None
                    else combat_service.list_resource_counters_by_combatant(campaign_slug)
                ),
                (
                    combat_service.list_resource_notes_by_combatant(
                        campaign_slug,
                        combatant_ids=player_combatant_ids,
                    )
                    if player_combatant_ids is not None
                    else combat_service.list_resource_notes_by_combatant(campaign_slug)
                ),
                character_records_by_slug=character_records_by_slug,
                owned_character_slugs=owned_character_slugs,
                can_manage_combat=can_manage_combat,
            )

            if can_manage_combat and include_control_choices:
                available_character_choices = [
                    {
                        "slug": record.definition.character_slug,
                        "name": record.definition.name,
                        "subtitle": profile_class_level_text(record.definition.profile).strip(),
                        "initiative_bonus": str(int(record.definition.stats.get("initiative_bonus") or 0)),
                    }
                    for record in combat_service.list_available_player_characters(campaign_slug)
                ]

                if can_access_dm_content:
                    available_statblock_choices = [
                        {
                            "id": str(statblock.id),
                            "title": statblock.title,
                            "subtitle": f"HP {statblock.max_hp} - Speed {statblock.speed_text}",
                            "initiative_bonus": (
                                f"+{statblock.initiative_bonus}"
                                if statblock.initiative_bonus > 0
                                else str(statblock.initiative_bonus)
                            ),
                        }
                        for statblock in dm_content_service.list_statblocks(campaign_slug)
                    ]

            combat_condition_options = merge_condition_options(
                DND_5E_CONDITION_OPTIONS,
                [condition.name for condition in dm_content_service.list_condition_definitions(campaign_slug)],
            )

            selected_combatant_record, selected_combatant = resolve_selected_tracker_combatant(
                tracker_view,
                combatants,
                explicit_combatant_id=requested_combatant_id,
                strict_explicit=False,
            )
            combat_tracker_display_combatants = list(tracker_view.get("combatants") or [])
        combat_poll_settings = build_combat_poll_settings(combat_subpage)
        combat_live_revision = tracker.revision if combat_system_supported else 0

        if owned_character_slugs is None:
            owned_character_slugs = frozenset(get_owned_character_slugs(campaign_slug))
        selected_combatant_id = (
            selected_combatant_record.id if selected_combatant_record is not None else None
        )
        accessible_combat_character_rows = list_accessible_combat_character_rows(
            combatants,
            tracker_view,
            character_records_by_slug,
            campaign_slug=campaign_slug,
            can_manage_combat=can_manage_combat,
            owned_character_slugs=owned_character_slugs,
        )
        show_player_combat_workspace = False
        combat_workspace_targets: list[dict[str, object]] = []
        combat_character_state_token = ""
        can_edit_combat_character_state = False
        can_edit_combat_equipment_state = False
        skip_player_workspace_detail = False
        player_workspace_detail_context: dict[str, object] = {}
        if combat_subpage == "combat" and not can_manage_combat and accessible_combat_character_rows:
            selected_target = resolve_combat_character_target(
                tracker_view,
                accessible_combat_character_rows,
                explicit_combatant_id_raw=request.args.get("combatant", ""),
                strict_explicit=False,
            )
            if selected_target is not None:
                selected_combatant_record = selected_target["combatant_record"]
                selected_combatant = selected_target["combatant"]
                selected_combatant_id = selected_combatant_record.id
                requested_combatant_id = selected_combatant_id
                show_player_combat_workspace = True
                can_edit_combat_character_state = True
                can_edit_combat_equipment_state = True
                combat_character_state_token = build_selected_combatant_state_token(
                    tracker_view,
                    selected_combatant,
                )
                skip_player_workspace_detail = should_skip_selected_combatant_detail_render(
                    requested_detail_state_token=requested_detail_state_token,
                    selected_detail_state_token=combat_character_state_token,
                )
                if include_player_workspace_detail and not skip_player_workspace_detail:
                    # Detail and its token share this captured authorized record.
                    player_workspace_detail_context = build_combat_character_detail_context(
                        campaign_slug,
                        campaign,
                        selected_target["record"],
                    )
                combat_workspace_targets = [
                    {
                        "combatant_id": row["combatant_record"].id,
                        "character_slug": row["record"].definition.character_slug,
                        "name": row["combatant"]["name"],
                        "subtitle": row["combatant"]["subtitle"],
                        "href": url_for(
                            "campaign_play_view", view="character",
                            campaign_slug=campaign.slug,
                            combatant=row["combatant_record"].id,
                        ),
                        "is_active": row["combatant_record"].id == selected_combatant_id,
                    }
                    for row in accessible_combat_character_rows
                ]
        if combat_subpage == "dm":
            requested_combatant_id = selected_combatant_id
            dm_focus_combatant_choices = [
                {
                    "id": combatant.get("id"),
                    "label": " - ".join(
                        part
                        for part in [
                            str(combatant.get("name") or "").strip(),
                            str(combatant.get("type_label") or "").strip(),
                            f"Turn {combatant.get('turn_value')}",
                            "Current turn" if combatant.get("is_current_turn") else "",
                        ]
                        if part
                    ),
                }
                for combatant in list(tracker_view.get("combatants") or [])
                if combatant.get("id") is not None
            ]
            combat_tracker_display_combatants = [selected_combatant] if selected_combatant is not None else []
            combat_tracker_section_title = "Selected combatant"
            combat_tracker_section_meta = (
                "Choose a combatant from the focus picker above to inspect and edit one participant at a time."
            )
        combat_live_view_token = build_shared_combat_live_view_token(
            campaign_slug,
            combat_subpage,
            selected_combatant_id=requested_combatant_id,
            combat_dm_view=normalized_combat_dm_view,
            can_manage_combat=can_manage_combat,
            owned_character_slugs=owned_character_slugs,
            normalize_combat_dm_view=normalize_combat_dm_view,
        )
        selected_combat_character_row = next(
            (
                row
                for row in accessible_combat_character_rows
                if row["combatant_record"].id == selected_combatant_id
            ),
            None,
        )
        combat_character_entry_row = selected_combat_character_row
        if combat_character_entry_row is None and accessible_combat_character_rows:
            combat_character_entry_row = accessible_combat_character_rows[0]
        selected_character_combatant_id = (
            combat_character_entry_row["combatant_record"].id
            if combat_character_entry_row is not None
            else None
        )
        selected_character_slug = (
            combat_character_entry_row["record"].definition.character_slug
            if combat_character_entry_row is not None
            else ""
        )
        selected_combatant_character_url = (
            url_for(
                "campaign_combat_character_view",
                campaign_slug=campaign.slug,
                combatant=selected_combat_character_row["combatant_record"].id,
            )
            if selected_combat_character_row is not None
            else ""
        )
        combat_character_entry_url = (
            url_for(
                "campaign_combat_character_view",
                campaign_slug=campaign.slug,
                combatant=selected_character_combatant_id,
            )
            if selected_character_combatant_id is not None
            else ""
        )
        selected_combatant_status_url = (
            url_for(
                "campaign_combat_dm_view",
                campaign_slug=campaign.slug,
                combatant=selected_combatant_id,
            )
            if can_manage_combat and selected_combatant_id is not None
            else ""
        )

        context = {
            "campaign": campaign,
            "combat_system_supported": combat_system_supported,
            "combat_tracker": tracker_view,
            "available_character_choices": available_character_choices,
            "available_statblock_choices": available_statblock_choices,
            "combat_condition_options": combat_condition_options,
            "can_manage_combat": can_manage_combat,
            "can_access_dm_content": can_access_dm_content,
            "can_access_systems": can_access_systems,
            "combat_live_state_token": build_combat_live_state_token(tracker_view),
            "combat_live_revision": combat_live_revision,
            "combat_live_view_token": combat_live_view_token,
            "live_diagnostics_enabled": app.config["LIVE_DIAGNOSTICS"],
            "combat_poll_active_interval_ms": combat_poll_settings["active_interval_ms"],
            "combat_poll_idle_interval_ms": combat_poll_settings["idle_interval_ms"],
            "combat_poll_idle_threshold_ms": combat_poll_settings["idle_threshold_ms"],
            "combat_subpage": combat_subpage,
            "combat_dm_view": normalized_combat_dm_view if combat_subpage == "dm" else "status",
            "combat_subpages": build_combat_subpages(
                campaign_slug,
                current_subpage=combat_subpage,
                include_character_subpage=bool(accessible_combat_character_rows),
                selected_combatant_id=selected_combatant_id,
                selected_character_combatant_id=selected_character_combatant_id,
                selected_character_slug=selected_character_slug or None,
            ),
            "combat_return_view": "dm" if combat_subpage == "dm" else "combat",
            "show_clear_tracker_in_summary": combat_subpage != "dm",
            "selected_combatant": selected_combatant,
            "selected_combatant_id": selected_combatant_id,
            "requested_combatant_id": requested_combatant_id,
            "combat_tracker_display_combatants": combat_tracker_display_combatants,
            "combat_tracker_section_title": combat_tracker_section_title,
            "combat_tracker_section_meta": combat_tracker_section_meta,
            "dm_focus_combatant_choices": dm_focus_combatant_choices,
            "selected_combatant_source_label": (
                str(selected_combatant.get("source_label") or "").strip()
                if isinstance(selected_combatant, dict)
                else ""
            ),
            "combat_character_entry_url": combat_character_entry_url,
            "selected_combatant_character_url": selected_combatant_character_url,
            "selected_combatant_status_url": selected_combatant_status_url,
            "show_player_combat_workspace": show_player_combat_workspace,
            "combat_workspace_targets": combat_workspace_targets,
            "combat_character_state_token": combat_character_state_token,
            "can_edit_combat_character_state": can_edit_combat_character_state,
            "can_edit_combat_equipment_state": can_edit_combat_equipment_state,
            "_skip_player_workspace_detail": skip_player_workspace_detail,
            "active_nav": "combat",
            "_combatant_records": combatants,
            "_combat_conditions_by_combatant": conditions_by_combatant,
            "_combat_character_records_by_slug": character_records_by_slug,
            "_selected_combatant_record": selected_combatant_record,
        }
        context.update(player_workspace_detail_context)
        if combat_subpage == "dm":
            resolved_selected_combatant_id = context["selected_combatant_id"]
            status_dm_route_values = build_combat_route_values(
                campaign_slug,
                selected_combatant_id=resolved_selected_combatant_id,
            )
            controls_dm_route_values = dict(status_dm_route_values)
            controls_dm_route_values["view"] = "controls"
            context["combat_dm_view_status_url"] = url_for(
                "campaign_combat_dm_view",
                **status_dm_route_values,
            )
            context["combat_dm_view_controls_url"] = url_for(
                "campaign_combat_dm_view",
                **controls_dm_route_values,
            )
            dm_surface_urls = build_combat_surface_urls(
                campaign_slug,
                combat_subpage="dm",
                selected_combatant_id=resolved_selected_combatant_id,
                combat_dm_view=normalized_combat_dm_view,
            )
            context["combat_dm_live_url"] = dm_surface_urls["live_url"]
        return context

    def build_campaign_combat_character_context(
        campaign_slug: str,
        *,
        sync_player_character_snapshots: bool = True,
    ) -> dict[str, object]:
        context = build_campaign_combat_page_context(
            campaign_slug,
            combat_subpage="character",
            sync_player_character_snapshots=sync_player_character_snapshots,
        )
        campaign = context["campaign"]
        tracker_view = dict(context["combat_tracker"] or {})
        combatants = list(context["_combatant_records"] or [])
        character_records_by_slug = dict(context["_combat_character_records_by_slug"] or {})
        can_manage_combat = bool(context["can_manage_combat"])
        owned_character_slugs = get_owned_character_slugs(campaign_slug)
        allowed_target_rows = list_accessible_combat_character_rows(
            combatants,
            tracker_view,
            character_records_by_slug,
            campaign_slug=campaign_slug,
            can_manage_combat=can_manage_combat,
            owned_character_slugs=owned_character_slugs,
        )
        selected_target = resolve_combat_character_target(
            tracker_view,
            allowed_target_rows,
            explicit_combatant_id_raw=request.args.get("combatant", ""),
            explicit_character_slug=request.args.get("character", ""),
            strict_explicit=True,
        )

        selected_combatant = selected_target["combatant"] if selected_target is not None else None
        selected_record = selected_target["record"] if selected_target is not None else None
        selected_character_slug = (
            selected_record.definition.character_slug if selected_record is not None else None
        )
        selected_combatant_id = (
            selected_target["combatant_record"].id if selected_target is not None else None
        )

        character_detail_context = {}
        if selected_record is not None:
            character_detail_context = build_combat_character_detail_context(
                campaign_slug,
                campaign,
                selected_record,
            )

        accessible_targets = []
        for row in allowed_target_rows:
            record = row["record"]
            combatant = row["combatant"]
            accessible_targets.append(
                {
                    "combatant_id": row["combatant_record"].id,
                    "character_slug": record.definition.character_slug,
                    "name": combatant["name"],
                    "subtitle": combatant["subtitle"],
                    "href": url_for(
                        "campaign_play_view",
                        campaign_slug=campaign.slug,
                        view="character",
                        combatant=row["combatant_record"].id,
                    ),
                    "is_active": selected_combatant_id == row["combatant_record"].id,
                }
            )

        context.update(
            {
                "combat_subpages": build_combat_subpages(
                    campaign_slug,
                    current_subpage="character",
                    include_character_subpage=bool(allowed_target_rows),
                    selected_combatant_id=selected_combatant_id,
                    selected_character_combatant_id=selected_combatant_id,
                    selected_character_slug=selected_character_slug,
                ),
                "selected_combatant": selected_combatant,
                "selected_combatant_id": selected_combatant_id,
                "combat_character_targets": accessible_targets,
                "can_edit_combat_character_state": selected_target is not None,
                "can_edit_combat_equipment_state": selected_target is not None,
                "combat_character_state_token": build_selected_combatant_state_token(
                    tracker_view,
                    selected_combatant,
                ),
            }
        )
        context.update(character_detail_context)
        return context

    def build_play_combat_character_context(campaign_slug: str):
        # No origin/surface flag grants rights. Reuse the exact native Combat
        # target selector, owner/manager and visible-record checks once.
        if get_current_user() is None or not can_access_campaign_scope(campaign_slug, "combat"):
            abort(403)
        if (request.args.get("page", "") not in {"", "overview"}
                or request.args.get("confirm_rest") or request.args.get("manage")):
            abort(403)
        raw_id = request.args.get("combatant", "").strip()
        try:
            combatant_id = int(raw_id)
        except ValueError:
            abort(403)
        if combatant_id <= 0:
            abort(403)
        if can_manage_campaign_combat(campaign_slug):
            context = build_campaign_combat_status_context(
                campaign_slug, selected_combatant_id=combatant_id,
                strict_selected_combatant=True,
            )
            context["combat_character_state_token"] = context["combat_status_state_token"]
        else:
            context = build_campaign_combat_character_context(campaign_slug)
        selected = context.get("selected_combatant") or {}
        character = context.get("selected_combat_character") or {}
        native_target = context.get("_selected_combatant_record")
        slug = str(selected.get("character_slug") or "")
        if (context.get("selected_combatant_id") != combatant_id or not slug
                or native_target is None or native_target.id != combatant_id
                or not native_target.is_player_character or native_target.character_slug != slug
                or not character or not context.get("can_edit_combat_character_state")
                or (request.args.get("character", "").strip()
                    and request.args["character"].strip() != slug)):
            abort(403)
        from .play_navigation import PlayCombatCharacterCapability
        capability = PlayCombatCharacterCapability(slug, combatant_id, get_current_user().id)
        context.update(
            play_combat_character=capability,
            combat_subpage="character", combat_return_view="character",
            play_character_fragment_url=url_for("campaign_play_view", campaign_slug=campaign_slug,
                view="character", character=slug, combatant=combatant_id, fragment="1"),
            # This capability exposes only the existing Combat projection. It
            # does not borrow Session chooser, Notes, drafts, chat or tools.
            play_character_canonical_url=url_for("campaign_play_view", campaign_slug=campaign_slug,
                view="character", character=slug, combatant=combatant_id),
        )
        return context

    def build_committed_play_combat_character_context(campaign_slug: str, *, read_character):
        from dataclasses import replace

        from .auth import get_current_memberships
        from .campaign_combat_service import build_character_combat_snapshot
        from .character_source_reads import SourceReadConflict
        from .play_navigation import PlayCombatCharacterCapability

        if not play_linked_repository_active():
            raise SourceReadConflict("Linked Character requires the Play campaign observation.")
        if (request.args.get("page", "") not in {"", "overview"}
                or request.args.get("confirm_rest") or request.args.get("manage")):
            abort(403)
        try:
            combatant_id = int(request.args.get("combatant", "").strip())
        except ValueError:
            abort(403)
        if combatant_id <= 0:
            abort(403)
        requested_slug = request.args.get("character", "").strip()
        actor = get_current_user()
        authenticated = get_authenticated_user()
        auth_store = get_auth_store()
        if (actor is None or authenticated is None
                or auth_store.get_user_by_id(authenticated.id) != authenticated
                or (actor != authenticated and auth_store.get_user_by_id(actor.id) != actor)
                or auth_store.list_memberships_for_user(actor.id) != get_current_memberships()
                or not can_access_campaign_scope(campaign_slug, "combat")):
            abort(403)
        campaign = load_campaign_context(campaign_slug)
        manager = can_manage_campaign_combat(campaign_slug)
        if not supports_combat_tracker(campaign.system):
            abort(404 if manager else 403)
        owned_slugs = set() if manager else get_owned_character_slugs(campaign_slug)
        service = get_campaign_combat_service()
        # Native lookup treats any positive unmatched ID as absent. SQLite
        # cannot bind values larger than a signed integer.
        combatant = (service.get_combatant(campaign_slug, combatant_id)
                     if combatant_id <= 2**63 - 1 else None)
        if combatant is None:
            abort(404 if manager else 403)
        slug = combatant.character_slug if combatant.is_player_character else ""
        if (not slug or (requested_slug and requested_slug != slug)
                or (not manager and slug not in owned_slugs)
                or (manager and combatant.source_kind not in {"", COMBAT_SOURCE_KIND_CHARACTER})):
            abort(403)
        tracker = service.store.get_tracker(campaign_slug)
        if tracker is None:
            raise SourceReadConflict("The linked encounter tracker is unavailable.")

        # Broken source/state proof is a conflict, not a historic HP fallback.
        record, authority = read_character(campaign_slug, slug, linked=True)
        if record is None:
            abort(403)
        historical = False
        try:
            seed = build_character_combat_snapshot(record, source_authority=authority)
        except CampaignCombatValidationError:
            historical = True
        else:
            combatant = replace(
                combatant, display_name=record.definition.name,
                initiative_bonus=seed["initiative_bonus"], dexterity_modifier=seed["dexterity_modifier"],
                current_hp=seed["current_hp"], max_hp=seed["max_hp"], temp_hp=seed["temp_hp"],
                movement_total=seed["movement_total"],
                movement_remaining=min(combatant.movement_remaining, seed["movement_total"]),
            )

        tracker_view = present_combat_tracker(
            tracker, [combatant],
            service.list_conditions_by_combatant(campaign_slug, combatant_ids=[combatant_id]),
            character_records_by_slug={slug: record}, owned_character_slugs=owned_slugs,
            can_manage_combat=manager, linked_character_observation=(authority, historical),
        )
        if tracker.current_combatant_id not in {None, combatant_id}:
            current_turn = service.get_combatant(campaign_slug, tracker.current_combatant_id)
            if current_turn is not None:
                tracker_view.update(current_turn_label=current_turn.display_name, has_current_turn=True)
        selected = tracker_view["combatants"][0]
        context = build_combat_character_detail_context(campaign_slug, campaign, record)
        route_values = dict(campaign_slug=campaign_slug, view="character",
                            character=slug, combatant=combatant_id)
        context.update(
            campaign=campaign,
            play_combat_character=PlayCombatCharacterCapability(slug, combatant_id, actor.id),
            combat_subpage="character", combat_return_view="character",
            combat_tracker=tracker_view, selected_combatant=selected,
            selected_combatant_id=combatant_id,
            can_edit_combat_character_state=True, can_edit_combat_equipment_state=True,
            combat_character_state_token=build_selected_combatant_state_token(tracker_view, selected),
            combat_live_view_token=build_shared_combat_live_view_token(
                campaign_slug, "status" if manager else "character",
                selected_combatant_id=combatant_id, can_manage_combat=manager,
                owned_character_slugs=owned_slugs, normalize_combat_dm_view=normalize_combat_dm_view,
            ),
            play_character_fragment_url=url_for("campaign_play_view", **route_values, fragment="1"),
            play_character_canonical_url=url_for("campaign_play_view", **route_values),
        )
        return context

    def require_explicit_combat_character_target_access(campaign_slug: str) -> None:
        explicit_combatant_id_raw = request.args.get("combatant", "").strip()
        explicit_character_slug = request.args.get("character", "").strip()
        if not explicit_combatant_id_raw and not explicit_character_slug:
            return
        if can_manage_campaign_combat(campaign_slug):
            return

        owned_character_slugs = get_owned_character_slugs(campaign_slug)
        combat_service = get_campaign_combat_service()
        if explicit_combatant_id_raw:
            try:
                explicit_combatant_id = int(explicit_combatant_id_raw)
            except ValueError:
                abort(403)
            combatant = combat_service.get_combatant(campaign_slug, explicit_combatant_id)
            character_slug = (
                combatant.character_slug
                if combatant is not None and combatant.is_player_character
                else None
            )
        else:
            character_slug = explicit_character_slug
            combatant = next(
                (
                    candidate
                    for candidate in combat_service.list_combatants(
                        campaign_slug,
                        sync_player_character_snapshots=False,
                    )
                    if candidate.is_player_character and candidate.character_slug == character_slug
                ),
                None,
            )

        if (
            combatant is None
            or not character_slug
            or character_slug not in owned_character_slugs
            or get_character_repository().get_visible_character(campaign_slug, character_slug) is None
        ):
            abort(403)

    def build_combat_status_source_context(
        campaign_slug: str,
        campaign,
        combatant_record,
        selected_combatant: dict[str, object],
        character_records_by_slug: dict[str, object],
    ) -> dict[str, object]:
        source_kind = str(
            combatant_record.source_kind
            or selected_combatant.get("source_kind")
            or (
                COMBAT_SOURCE_KIND_CHARACTER
                if combatant_record.character_slug
                else COMBAT_SOURCE_KIND_MANUAL_NPC
            )
        ).strip()
        source_context: dict[str, object] = {
            "combat_status_source_mode": source_kind,
            "combat_status_source_label": COMBAT_SOURCE_LABELS.get(source_kind, "Unknown source"),
            "combat_status_source_available": True,
            "combat_status_source_unavailable_message": "",
            "combat_status_statblock": None,
            "combat_status_systems_entry": None,
            "combat_status_character_url": "",
        }

        if source_kind == COMBAT_SOURCE_KIND_CHARACTER:
            record = character_records_by_slug.get(combatant_record.character_slug or "")
            if record is None and combatant_record.character_slug:
                record = get_character_repository().get_visible_character(
                    campaign_slug,
                    combatant_record.character_slug,
                )
            if record is None:
                source_context["combat_status_source_available"] = False
                source_context["combat_status_source_unavailable_message"] = (
                    "The linked character record is no longer available."
                )
                return source_context
            source_context.update(
                build_combat_character_detail_context(
                    campaign_slug,
                    campaign,
                    record,
                )
            )
            source_context["combat_status_character_url"] = url_for(
                "campaign_play_view", campaign_slug=campaign_slug, view="character",
                character=record.definition.character_slug, combatant=combatant_record.id,
            )
            return source_context

        if source_kind == COMBAT_SOURCE_KIND_DM_STATBLOCK:
            statblock = None
            try:
                statblock_id = int(combatant_record.source_ref)
            except (TypeError, ValueError):
                statblock_id = None
            if statblock_id is not None:
                statblock = get_campaign_dm_content_service().get_statblock(campaign_slug, statblock_id)
            if statblock is None:
                source_context["combat_status_source_available"] = False
                source_context["combat_status_source_unavailable_message"] = (
                    "The linked DM Content statblock is no longer available."
                )
                return source_context
            body_html = render_campaign_markdown(campaign, statblock.body_markdown)
            workspace_sections, workspace_default_section = build_combat_npc_workspace_sections(
                body_html=body_html,
                abilities_skills_payload=_combat_npc_build_statblock_abilities_skills_payload(
                    statblock.body_markdown
                ),
            )
            source_context["combat_status_statblock"] = {
                "id": statblock.id,
                "title": statblock.title,
                "source_filename": statblock.source_filename,
                "armor_class": statblock.armor_class,
                "max_hp": statblock.max_hp,
                "speed_text": statblock.speed_text,
                "initiative_bonus_label": (
                    f"+{statblock.initiative_bonus}"
                    if statblock.initiative_bonus > 0
                    else str(statblock.initiative_bonus)
                ),
                "body_html": body_html,
                "workspace_sections": workspace_sections,
                "workspace_default_section": workspace_default_section,
            }
            return source_context

        if source_kind == COMBAT_SOURCE_KIND_SYSTEMS_MONSTER:
            systems_entry = get_systems_service().get_entry_for_campaign(
                campaign_slug,
                combatant_record.source_ref,
            )
            if systems_entry is None or systems_entry.entry_type != "monster":
                source_context["combat_status_source_available"] = False
                source_context["combat_status_source_unavailable_message"] = (
                    "The linked Systems monster is no longer available to this campaign."
                )
                return source_context
            monster_seed = get_systems_service().build_monster_combat_seed(systems_entry)
            body_html = str(systems_entry.rendered_html or "").strip()
            workspace_sections, workspace_default_section = build_combat_npc_workspace_sections(
                body_html=body_html,
                abilities_skills_payload=_combat_npc_build_systems_abilities_skills_payload(
                    dict(systems_entry.metadata or {})
                ),
            )
            source_context["combat_status_systems_entry"] = {
                "entry_key": systems_entry.entry_key,
                "entry_slug": systems_entry.slug,
                "title": systems_entry.title,
                "source_id": systems_entry.source_id,
                "href": url_for(
                    "campaign_systems_entry_detail",
                    campaign_slug=campaign.slug,
                    entry_slug=systems_entry.slug,
                ),
                "max_hp": monster_seed.max_hp,
                "speed_label": monster_seed.speed_label,
                "initiative_bonus_label": (
                    f"+{monster_seed.initiative_bonus}"
                    if monster_seed.initiative_bonus > 0
                    else str(monster_seed.initiative_bonus)
                ),
                "body_html": body_html,
                "workspace_sections": workspace_sections,
                "workspace_default_section": workspace_default_section,
            }
            return source_context

        source_context["combat_status_source_available"] = False
        source_context["combat_status_source_unavailable_message"] = (
            "This combatant was added manually, so there is no linked source detail to inspect yet."
        )
        return source_context

    def build_campaign_combat_status_context(
        campaign_slug: str,
        *,
        selected_combatant_id: int | None = None,
        sync_player_character_snapshots: bool = True,
        strict_selected_combatant: bool = True,
    ) -> dict[str, object]:
        if not can_manage_campaign_combat(campaign_slug):
            abort(403)

        explicit_combatant_id = (
            selected_combatant_id
            if selected_combatant_id is not None
            else parse_requested_combatant_id(strict=strict_selected_combatant)
        )
        context = build_campaign_combat_page_context(
            campaign_slug,
            combat_subpage="status",
            selected_combatant_id=explicit_combatant_id,
            sync_player_character_snapshots=sync_player_character_snapshots,
        )
        campaign = context["campaign"]
        tracker_view = dict(context["combat_tracker"] or {})
        combatants = list(context["_combatant_records"] or [])
        character_records_by_slug = dict(context["_combat_character_records_by_slug"] or {})
        selected_combatant_record, selected_combatant = resolve_selected_tracker_combatant(
            tracker_view,
            combatants,
            explicit_combatant_id=explicit_combatant_id,
            strict_explicit=explicit_combatant_id is not None and strict_selected_combatant,
        )
        selected_combatant_id = (
            selected_combatant_record.id if selected_combatant_record is not None else None
        )

        source_context = {}
        if selected_combatant_record is not None and selected_combatant is not None:
            source_context = build_combat_status_source_context(
                campaign_slug,
                campaign,
                selected_combatant_record,
                selected_combatant,
                character_records_by_slug,
            )

        context.update(
            {
                "combat_subpages": build_combat_subpages(
                    campaign_slug,
                    current_subpage="status",
                    include_character_subpage=False,
                    selected_combatant_id=selected_combatant_id,
                    selected_character_combatant_id=(
                        selected_combatant_id
                        if isinstance(selected_combatant, dict)
                        and selected_combatant.get("can_open_character_page")
                        else None
                    ),
                    selected_character_slug=(
                        str(selected_combatant.get("character_slug") or "")
                        if isinstance(selected_combatant, dict)
                        and selected_combatant.get("can_open_character_page")
                        else None
                    ),
                ),
                "selected_combatant": selected_combatant,
                "selected_combatant_id": selected_combatant_id,
                "combat_status_state_token": build_selected_combatant_state_token(
                    tracker_view,
                    selected_combatant,
                ),
                "can_edit_combat_character_state": bool(
                    selected_combatant_record is not None
                    and selected_combatant_record.is_player_character
                    and selected_combatant_record.character_slug
                ),
                "can_edit_combat_equipment_state": bool(
                    selected_combatant_record is not None
                    and selected_combatant_record.is_player_character
                    and selected_combatant_record.character_slug
                ),
            }
        )
        context.update(source_context)
        return context

    def build_campaign_combat_dm_status_context(
        campaign_slug: str,
        *,
        selected_combatant_id: int | None = None,
        sync_player_character_snapshots: bool = True,
    ) -> dict[str, object]:
        context = build_campaign_combat_status_context(
            campaign_slug,
            selected_combatant_id=selected_combatant_id,
            sync_player_character_snapshots=sync_player_character_snapshots,
            strict_selected_combatant=False,
        )
        resolved_selected_combatant_id = context["selected_combatant_id"]
        selected_combatant = context["selected_combatant"]
        selected_character_combatant_id = (
            resolved_selected_combatant_id
            if isinstance(selected_combatant, dict)
            and selected_combatant.get("can_open_character_page")
            else None
        )
        selected_character_slug = (
            str(selected_combatant.get("character_slug") or "")
            if isinstance(selected_combatant, dict)
            and selected_combatant.get("can_open_character_page")
            else None
        )
        route_values = build_combat_route_values(
            campaign_slug,
            selected_combatant_id=resolved_selected_combatant_id,
        )
        controls_route_values = dict(route_values)
        controls_route_values["view"] = "controls"
        dm_live_urls = build_combat_surface_urls(
            campaign_slug,
            combat_subpage="dm",
            selected_combatant_id=resolved_selected_combatant_id,
            combat_dm_view="status",
        )
        dm_poll_settings = build_combat_poll_settings("dm")
        context.update(
            {
                "combat_subpage": "dm",
                "combat_dm_view": "status",
                "combat_return_view": "dm",
                "combat_summary_compact": True,
                "combat_summary_show_focus_picker": False,
                "combat_dm_view_status_url": url_for(
                    "campaign_combat_dm_view",
                    **route_values,
                ),
                "combat_dm_view_controls_url": url_for(
                    "campaign_combat_dm_view",
                    **controls_route_values,
                ),
                "combat_dm_live_url": dm_live_urls["live_url"],
                "combat_poll_active_interval_ms": dm_poll_settings["active_interval_ms"],
                "combat_poll_idle_interval_ms": dm_poll_settings["idle_interval_ms"],
                "combat_poll_idle_threshold_ms": dm_poll_settings["idle_threshold_ms"],
            }
        )
        context["combat_subpages"] = build_combat_subpages(
            campaign_slug,
            current_subpage="dm",
            include_character_subpage=selected_character_combatant_id is not None,
            selected_combatant_id=resolved_selected_combatant_id,
            selected_character_combatant_id=selected_character_combatant_id,
            selected_character_slug=selected_character_slug,
        )
        context["show_clear_tracker_in_summary"] = False
        return context

    def build_campaign_dm_content_page_context(
        campaign_slug: str,
        *,
        dm_content_subpage: str = "statblocks",
        dm_statblock_form_overrides=None,
        dm_condition_form_overrides=None,
        player_wiki_edit_record=None,
        player_wiki_form_data=None,
        custom_systems_edit_entry=None,
        custom_systems_entry_form_data=None,
        systems_import_form_data=None,
        systems_source_enablement_validation_active: bool = False,
        systems_entry_override_validation_active: bool = False,
    ) -> dict[str, object]:
        campaign = load_campaign_context(campaign_slug)
        dm_content_service = get_campaign_dm_content_service()
        can_manage_dm_content = can_manage_campaign_dm_content(campaign_slug)
        can_manage_content = can_manage_campaign_content(campaign_slug)
        can_manage_session = can_manage_campaign_session(campaign_slug)
        can_manage_systems = can_manage_campaign_systems(campaign_slug)
        normalized_subpage = normalize_dm_content_subpage(dm_content_subpage, allow_default=True)
        statblocks = dm_content_service.list_statblocks(campaign_slug)
        top_level_statblocks, statblock_subsection_groups = build_dm_statblock_subsection_groups(statblocks)
        custom_conditions = dm_content_service.list_condition_definitions(campaign_slug)
        systems_management_context: dict[str, object] = {}
        systems_management_count = 0
        if can_manage_systems:
            if normalized_subpage == "systems":
                systems_management_context = build_campaign_systems_control_context(
                    campaign_slug,
                    return_to="dm-content-systems",
                    active_nav="dm_content",
                    custom_systems_edit_entry=custom_systems_edit_entry,
                    custom_systems_entry_form_data=custom_systems_entry_form_data,
                    systems_import_form_data=systems_import_form_data,
                    systems_source_enablement_validation_active=(
                        systems_source_enablement_validation_active
                    ),
                    systems_entry_override_validation_active=(
                        systems_entry_override_validation_active
                    ),
                )
                systems_management_count = int(systems_management_context.get("systems_management_count") or 0)
            else:
                systems_management_count = len(get_systems_service().list_campaign_source_states(campaign_slug))
        player_wiki_records = []
        player_wiki_pages = []
        player_wiki_form = None
        player_wiki_editor_open = False
        player_wiki_advanced_open = False
        player_wiki_image_reselection_required = False
        player_wiki_page_count = len(campaign.pages) if can_manage_content else 0
        player_wiki_query = request.args.get("q", "").strip()
        if can_manage_content and normalized_subpage == "player-wiki":
            player_wiki_records = list_campaign_page_files(
                campaign,
                page_store=get_campaign_page_store(),
            )
            player_wiki_page_count = len(player_wiki_records)
            player_wiki_removal_safety = build_dm_player_wiki_removal_safety_index(
                campaign_slug,
                campaign,
                player_wiki_records,
                session_articles=get_campaign_session_service().list_articles(campaign_slug),
                character_records=get_character_repository().list_characters(campaign_slug),
            )
            for record in player_wiki_records:
                page_summary = build_dm_player_wiki_page_summary(
                    campaign,
                    record,
                    removal_safety=player_wiki_removal_safety.get(record.page_ref),
                )
                page_summary["updated_at"] = record.updated_at
                player_wiki_pages.append(page_summary)
            player_wiki_pages.sort(
                key=lambda page: (
                    str(page["title"]).casefold(),
                    str(page["page_ref"]).casefold(),
                )
            )
            player_wiki_pages.sort(
                key=lambda page: str(page["updated_at"]),
                reverse=True,
            )
            if player_wiki_query:
                lowered_query = player_wiki_query.lower()
                player_wiki_pages = [
                    page
                    for page in player_wiki_pages
                    if lowered_query in str(page["search_text"])
                ]
            player_wiki_form = build_dm_player_wiki_form(
                campaign,
                record=player_wiki_edit_record,
                form_data=player_wiki_form_data,
            )
            player_wiki_editor_open = (
                player_wiki_edit_record is not None or player_wiki_form_data is not None
            )
            advanced_field_values = (
                str(player_wiki_form.get("subsection") or ""),
                str(player_wiki_form.get("summary") or ""),
                str(player_wiki_form.get("aliases") or ""),
                (
                    str(player_wiki_form.get("reveal_after_session") or "")
                    if str(player_wiki_form.get("reveal_after_session") or "")
                    != str(campaign.current_session)
                    else ""
                ),
                (
                    str(player_wiki_form.get("display_order") or "")
                    if str(player_wiki_form.get("display_order") or "") != "10000"
                    else ""
                ),
                str(player_wiki_form.get("source_ref") or ""),
                str(player_wiki_form.get("image") or ""),
                str(player_wiki_form.get("image_alt") or ""),
                str(player_wiki_form.get("image_caption") or ""),
            )
            player_wiki_advanced_open = player_wiki_form_data is not None or (
                player_wiki_edit_record is not None
                and any(advanced_field_values)
            )
            image_file = request.files.get("image_file")
            player_wiki_image_reselection_required = bool(
                player_wiki_form_data is not None
                and image_file is not None
                and str(image_file.filename or "").strip()
            )
        session_service = get_campaign_session_service()
        staged_article_count = (
            len(session_service.list_articles(campaign_slug, statuses=("staged",)))
            if can_manage_session
            else 0
        )
        staged_articles = []
        session_article_form_mode = normalize_session_article_form_mode(
            request.args.get("article_mode", "manual")
        )
        active_session = None
        chat_is_open = False
        if normalized_subpage == "staged-articles" and can_manage_session:
            session_context = build_campaign_session_page_context(campaign_slug, session_subpage="dm")
            staged_articles = list(session_context["staged_articles"] or [])
            session_article_form_mode = str(session_context["session_article_form_mode"] or "manual")
            active_session = session_context["active_session"]
            chat_is_open = bool(session_context["chat_is_open"])

        dm_content_subpages = []
        for subpage_key, label in DM_CONTENT_SUBPAGE_LABELS.items():
            if subpage_key == "player-wiki" and not can_manage_content:
                continue
            if subpage_key == "systems" and not can_manage_systems:
                continue
            if subpage_key == "staged-articles" and not can_manage_session:
                continue
            count = 0
            if subpage_key == "player-wiki":
                count = player_wiki_page_count
            elif subpage_key == "systems":
                count = systems_management_count
            elif subpage_key == "statblocks":
                count = len(statblocks)
            elif subpage_key == "staged-articles":
                count = staged_article_count
            else:
                count = len(custom_conditions)
            dm_content_subpages.append(
                {
                    "key": subpage_key,
                    "label": label,
                    "count": count,
                    "is_active": subpage_key == normalized_subpage,
                    "href": url_for(
                        "campaign_dm_content_subpage_view",
                        campaign_slug=campaign.slug,
                        dm_content_subpage=subpage_key,
                    ),
                }
            )

        return {
            "campaign": campaign,
            "dm_content_system_supported": supports_dnd5e_statblock_upload(campaign.system),
            "dm_statblocks": statblocks,
            "dm_statblock_top_level": top_level_statblocks,
            "dm_statblock_subsection_groups": statblock_subsection_groups,
            "dm_statblock_show_subsections": bool(statblock_subsection_groups),
            "dm_statblock_form_overrides": dm_statblock_form_overrides or {},
            "custom_condition_definitions": custom_conditions,
            "dm_condition_form_overrides": dm_condition_form_overrides or {},
            "can_manage_dm_content": can_manage_dm_content,
            "can_manage_content": can_manage_content,
            "can_manage_session": can_manage_session,
            "can_manage_systems": can_manage_systems,
            "dm_content_subpage": normalized_subpage,
            "dm_content_subpage_label": DM_CONTENT_SUBPAGE_LABELS[normalized_subpage],
            "dm_content_subpages": dm_content_subpages,
            "player_wiki_pages": player_wiki_pages,
            "player_wiki_page_count": player_wiki_page_count,
            "player_wiki_query": player_wiki_query,
            "player_wiki_section_choices": list_section_choices(),
            "player_wiki_form": player_wiki_form
            if player_wiki_form is not None
            else build_dm_player_wiki_form(campaign),
            "player_wiki_edit_record": player_wiki_edit_record,
            "player_wiki_editor_open": player_wiki_editor_open,
            "player_wiki_advanced_open": player_wiki_advanced_open,
            "player_wiki_image_reselection_required": (
                player_wiki_image_reselection_required
            ),
            "staged_articles": staged_articles,
            "staged_article_count": staged_article_count,
            "session_article_form_mode": session_article_form_mode,
            "active_session": active_session,
            "chat_is_open": chat_is_open,
            "active_nav": "dm_content",
            **systems_management_context,
        }

    def build_campaign_visibility_control_context(campaign_slug: str) -> dict[str, object]:
        campaign = load_campaign_context(campaign_slug)
        user = get_current_user()
        include_private = bool(user and user.is_admin)
        visibility_rows = []
        for scope in CAMPAIGN_VISIBILITY_SCOPES:
            configured_visibility = get_auth_store().get_campaign_visibility_setting(campaign_slug, scope)
            current_visibility = configured_visibility.visibility if configured_visibility is not None else ""
            effective_visibility = get_effective_campaign_visibility(campaign_slug, scope)
            base_visibility = current_visibility or get_campaign_default_scope_visibility(campaign_slug, scope)
            visibility_rows.append(
                {
                    "scope": scope,
                    "label": CAMPAIGN_VISIBILITY_SCOPE_LABELS[scope],
                    "selected_visibility": base_visibility,
                    "configured_visibility": current_visibility,
                    "configured_visibility_label": VISIBILITY_LABELS.get(current_visibility, "") if current_visibility else "",
                    "effective_visibility": effective_visibility,
                    "effective_visibility_label": VISIBILITY_LABELS[effective_visibility],
                    "choices": list_visibility_choices(include_private=include_private),
                    "is_overridden_by_campaign": scope != "campaign"
                    and effective_visibility != current_visibility
                    and effective_visibility == get_effective_campaign_visibility(campaign_slug, "campaign"),
                }
            )

        return {
            "campaign": campaign,
            "visibility_rows": visibility_rows,
            "can_set_private_visibility": include_private,
            "active_nav": "control",
        }

    def build_campaign_systems_control_context(
        campaign_slug: str,
        *,
        return_to: str = "",
        active_nav: str = "systems",
        custom_systems_edit_entry=None,
        custom_systems_entry_form_data=None,
        systems_import_form_data=None,
        systems_source_enablement_validation_active: bool = False,
        systems_entry_override_validation_active: bool = False,
    ) -> dict[str, object]:
        campaign = load_campaign_context(campaign_slug)
        user = get_current_user()
        include_private = bool(user and user.is_admin)
        systems_service = get_systems_service()
        policy = systems_service.get_campaign_policy(campaign_slug)
        source_states = systems_service.list_campaign_source_states(campaign_slug)
        source_rows = []
        for state in source_states:
            entry_count = systems_service.count_entries_for_source(campaign_slug, state.source.source_id)
            choices = []
            for choice in list_visibility_choices(include_private=include_private):
                choices.append(
                    {
                        **choice,
                        "disabled": choice["value"] == "public" and not state.source.public_visibility_allowed,
                    }
                )
            source_rows.append(
                {
                    "source_id": state.source.source_id,
                    "title": state.source.title,
                    "license_class": state.source.license_class,
                    "license_class_label": LICENSE_CLASS_LABELS.get(
                        state.source.license_class,
                        state.source.license_class.replace("_", " ").title(),
                    ),
                    "public_visibility_allowed": state.source.public_visibility_allowed,
                    "requires_unofficial_notice": state.source.requires_unofficial_notice,
                    "is_enabled": state.is_enabled,
                    "selected_visibility": state.default_visibility,
                    "choices": choices,
                    "is_configured": state.is_configured,
                    "entry_count": entry_count,
                }
            )

        entry_override_form_entry_key = request.args.get("entry_key", "").strip()
        library_slug = policy.library_slug if policy is not None else systems_service.get_campaign_library_slug(campaign_slug)
        entry_override_rows = []
        if library_slug:
            for override in systems_service.store.list_campaign_entry_overrides(campaign_slug, library_slug):
                entry = systems_service.store.get_entry(library_slug, override.entry_key)
                source_state = (
                    systems_service.get_campaign_source_state(campaign_slug, entry.source_id)
                    if entry is not None
                    else None
                )
                visibility_label = (
                    VISIBILITY_LABELS.get(override.visibility_override, override.visibility_override)
                    if override.visibility_override
                    else "Inherit source default"
                )
                if override.is_enabled_override is None:
                    enablement_label = "Inherit source enablement"
                elif override.is_enabled_override:
                    enablement_label = "Enabled"
                else:
                    enablement_label = "Disabled"
                entry_override_rows.append(
                    {
                        "entry_key": override.entry_key,
                        "entry_title": entry.title if entry is not None else "Unknown entry",
                        "entry_type_label": (
                            SYSTEMS_ENTRY_TYPE_LABELS.get(entry.entry_type, entry.entry_type.replace("_", " ").title())
                            if entry is not None
                            else ""
                        ),
                        "entry_href": (
                            url_for(
                                "campaign_systems_entry_detail",
                                campaign_slug=campaign.slug,
                                entry_slug=entry.slug,
                            )
                            if entry is not None and can_access_campaign_systems_entry(campaign_slug, entry.slug)
                            else ""
                        ),
                        "source_label": (
                            f"{source_state.source.title} ({source_state.source.source_id})"
                            if source_state is not None
                            else (entry.source_id if entry is not None else "")
                        ),
                        "visibility_label": visibility_label,
                        "enablement_label": enablement_label,
                    }
                )

        custom_entry_source_rows = []
        custom_entry_count = 0
        for state in source_states:
            if state.source.license_class != "custom_campaign":
                continue
            entries = systems_service.store.list_entries_for_source(
                state.source.library_slug,
                state.source.source_id,
                limit=None,
            )
            entry_count = len(entries)
            custom_entry_count += entry_count
            active_entry_count = 0
            entry_rows = []
            for entry in entries:
                override = systems_service.store.get_campaign_entry_override(campaign_slug, entry.entry_key)
                is_archived = bool(override is not None and override.is_enabled_override is False)
                if not is_archived:
                    active_entry_count += 1
                entry_visibility = (
                    override.visibility_override
                    if override is not None and override.visibility_override
                    else systems_service.get_default_entry_visibility_for_campaign(campaign_slug, entry)
                )
                entry_rows.append(
                    {
                        "dom_id": custom_systems_entry_dom_id(entry),
                        "title": entry.title,
                        "entry_key": entry.entry_key,
                        "entry_slug": entry.slug,
                        "entry_type_label": SYSTEMS_ENTRY_TYPE_LABELS.get(
                            entry.entry_type,
                            entry.entry_type.replace("_", " ").title(),
                        ),
                        "source_id": entry.source_id,
                        "visibility_label": VISIBILITY_LABELS.get(entry_visibility, entry_visibility),
                        "status_label": "Archived" if is_archived else "Active",
                        "is_archived": is_archived,
                        "provenance": str((entry.metadata or {}).get("provenance") or entry.source_path or ""),
                        "search_metadata": str((entry.metadata or {}).get("search_metadata") or ""),
                        "rendered_html": entry.rendered_html,
                        "href": (
                            url_for(
                                "campaign_systems_entry_detail",
                                campaign_slug=campaign.slug,
                                entry_slug=entry.slug,
                            )
                            if can_access_campaign_systems_entry(campaign_slug, entry.slug)
                            else ""
                        ),
                        "edit_href": url_for(
                            "campaign_systems_control_panel_edit_custom_entry",
                            campaign_slug=campaign.slug,
                            entry_slug=entry.slug,
                            return_to=return_to or None,
                            _anchor="systems-custom-entry-editor",
                        ),
                        "archive_href": url_for(
                            "campaign_systems_control_panel_archive_custom_entry",
                            campaign_slug=campaign.slug,
                            entry_slug=entry.slug,
                        ),
                        "restore_href": url_for(
                            "campaign_systems_control_panel_restore_custom_entry",
                            campaign_slug=campaign.slug,
                            entry_slug=entry.slug,
                        ),
                    }
                )
            custom_entry_source_rows.append(
                {
                    "source_id": state.source.source_id,
                    "title": state.source.title,
                    "is_enabled": state.is_enabled,
                    "default_visibility_label": VISIBILITY_LABELS.get(
                        state.default_visibility,
                        state.default_visibility,
                    ),
                    "entry_count": entry_count,
                    "active_entry_count": active_entry_count,
                    "archived_entry_count": entry_count - active_entry_count,
                    "entries": entry_rows,
                }
            )

        custom_entry_form_visibility = systems_service.get_custom_campaign_entry_default_visibility(
            campaign_slug
        )
        if custom_systems_edit_entry is not None:
            edit_override = systems_service.store.get_campaign_entry_override(
                campaign_slug,
                custom_systems_edit_entry.entry_key,
            )
            custom_entry_form_visibility = (
                edit_override.visibility_override
                if edit_override is not None and edit_override.visibility_override
                else systems_service.get_default_entry_visibility_for_campaign(
                    campaign_slug,
                    custom_systems_edit_entry,
                )
            )

        import_run_rows = []
        if library_slug:
            for import_run in systems_service.store.list_import_runs(library_slug=library_slug, limit=10):
                summary = dict(import_run.summary or {})
                imported_by_type = summary.get("imported_by_type")
                type_summary = []
                if isinstance(imported_by_type, dict):
                    for entry_type, count in sorted(imported_by_type.items()):
                        type_summary.append(
                            f"{SYSTEMS_ENTRY_TYPE_LABELS.get(str(entry_type), str(entry_type).replace('_', ' ').title())}: {count}"
                        )
                source_files = summary.get("source_files")
                import_run_rows.append(
                    {
                        "id": import_run.id,
                        "source_id": import_run.source_id,
                        "status": import_run.status,
                        "import_version": import_run.import_version,
                        "imported_count": summary.get("imported_count"),
                        "type_summary": type_summary,
                        "source_files": source_files if isinstance(source_files, list) else [],
                        "source_file_count": len(source_files) if isinstance(source_files, list) else None,
                        "error": str(summary.get("error") or ""),
                        "started_at": import_run.started_at,
                        "completed_at": import_run.completed_at,
                    }
                )

        import_source_choices = [
            {
                "source_id": state.source.source_id,
                "title": state.source.title,
                "license_class_label": LICENSE_CLASS_LABELS.get(
                    state.source.license_class,
                    state.source.license_class.replace("_", " ").title(),
                ),
                "entry_count": systems_service.count_entries_for_source(campaign_slug, state.source.source_id),
            }
            for state in source_states
            if state.source.source_id != "RULES" and state.source.license_class != "custom_campaign"
        ]

        return {
            "campaign": campaign,
            "systems_library": library_slug if policy is not None else "",
            "systems_scope_visibility_label": VISIBILITY_LABELS[get_effective_campaign_visibility(campaign_slug, "systems")],
            "source_rows": source_rows,
            "systems_source_enablement_setup_needed": not any(
                row["is_enabled"] for row in source_rows
            ),
            "systems_source_enablement_validation_active": bool(
                systems_source_enablement_validation_active
            ),
            "has_proprietary_sources": any(row["license_class"] == "proprietary_private" for row in source_rows),
            "proprietary_acknowledged": bool(policy and policy.proprietary_acknowledged_at is not None),
            "allow_dm_shared_core_entry_edits": bool(policy and policy.allow_dm_shared_core_entry_edits),
            "can_manage_shared_core_entry_edit_permission": bool(user and user.is_admin),
            "can_set_private_visibility": include_private,
            "systems_management_return_to": return_to,
            "entry_override_form_entry_key": entry_override_form_entry_key,
            "entry_override_rows": entry_override_rows,
            "entry_override_count": len(entry_override_rows),
            "systems_entry_overrides_open": bool(
                entry_override_rows
                or entry_override_form_entry_key
                or systems_entry_override_validation_active
            ),
            "custom_entry_source_rows": custom_entry_source_rows,
            "custom_entry_count": custom_entry_count,
            "custom_systems_edit_entry": custom_systems_edit_entry,
            "custom_systems_entry_form": build_dm_custom_systems_entry_form(
                entry=custom_systems_edit_entry,
                form_data=custom_systems_entry_form_data,
                visibility=custom_entry_form_visibility,
            ),
            "custom_systems_entry_type_choices": build_dm_custom_systems_entry_type_choices(
                library_slug=library_slug,
            ),
            "custom_systems_entry_visibility_choices": list_visibility_choices(include_private=include_private),
            "systems_import_form": build_systems_import_form(systems_import_form_data),
            "systems_import_source_choices": import_source_choices,
            "systems_import_entry_type_choices": build_systems_import_entry_type_choices(),
            "can_import_shared_systems": bool(user and user.is_admin),
            "import_run_rows": import_run_rows,
            "import_run_count": len(import_run_rows),
            "systems_management_count": len(source_rows),
            "active_nav": active_nav,
        }

    def build_rules_reference_search_result(entry) -> dict[str, object]:
        metadata = dict(entry.metadata or {})
        reference_scope = ""
        if entry.entry_type == "book":
            scope_parts = [str(metadata.get("section_label") or "").strip()]
            chapter_title = str(metadata.get("chapter_title") or "").strip()
            if chapter_title and chapter_title != entry.title:
                scope_parts.append(chapter_title)
            reference_scope = " | ".join(part for part in scope_parts if part)
        elif entry.entry_type == "rule":
            facets = [
                str(value).strip()
                for value in list(metadata.get("rule_facets") or [])
                if str(value).strip()
            ]
            aliases = [
                str(value).strip()
                for value in list(metadata.get("aliases") or [])
                if str(value).strip()
            ]
            summary_values = facets or aliases
            if summary_values:
                reference_scope = ", ".join(summary_values[:3])
        return {
            "title": entry.title,
            "entry_type": entry.entry_type,
            "entry_type_label": SYSTEMS_ENTRY_TYPE_LABELS.get(
                entry.entry_type,
                entry.entry_type.replace("_", " ").title(),
            ),
            "source_id": entry.source_id,
            "slug": entry.slug,
            "reference_scope": reference_scope,
        }

    def build_campaign_systems_index_context(
        campaign_slug: str,
        *,
        query: str = "",
        reference_query: str = "",
    ) -> dict[str, object]:
        campaign = load_campaign_context(campaign_slug)
        systems_service = get_systems_service()
        source_cards = []
        for state in systems_service.list_campaign_source_states(campaign_slug):
            if not state.is_enabled or not can_access_campaign_systems_source(campaign_slug, state.source.source_id):
                continue
            accessible_source_entries = list_shared_accessible_campaign_source_entries(
                campaign_slug,
                state.source.source_id,
                systems_service=systems_service,
                can_access_campaign_systems_entry=can_access_campaign_systems_entry,
                limit=None,
            )
            source_has_rules_reference_entries = bool(
                filter_shared_accessible_systems_entries(
                    campaign_slug,
                    systems_service.list_rules_reference_entries_for_campaign(
                        campaign_slug,
                        include_source_ids=[state.source.source_id],
                        limit=None,
                    ),
                    can_access_campaign_systems_entry=can_access_campaign_systems_entry,
                    limit=1,
                )
            )
            source_cards.append(
                {
                    "source_id": state.source.source_id,
                    "title": state.source.title,
                    "license_class_label": LICENSE_CLASS_LABELS.get(
                        state.source.license_class,
                        state.source.license_class.replace("_", " ").title(),
                    ),
                    "entry_count": len(accessible_source_entries),
                    "default_visibility_label": VISIBILITY_LABELS[state.default_visibility],
                    "has_rules_reference_entries": source_has_rules_reference_entries,
                    "rules_reference_search_scope": systems_service.get_rules_reference_search_scope_for_source(
                        state.source
                    ),
                }
            )

        search_query = query.strip()
        rules_reference_query = reference_query.strip()
        include_source_ids = [row["source_id"] for row in source_cards]
        global_rules_reference_source_ids = [
            row["source_id"]
            for row in source_cards
            if row["has_rules_reference_entries"] and row["rules_reference_search_scope"] == "global"
        ]
        source_scoped_rules_reference_sources = [
            {
                "source_id": row["source_id"],
                "title": row["title"],
            }
            for row in source_cards
            if row["has_rules_reference_entries"] and row["rules_reference_search_scope"] == "source_only"
        ]
        search_results = []
        if search_query:
            for entry in filter_shared_accessible_systems_entries(
                campaign_slug,
                systems_service.search_entries_for_campaign(
                    campaign_slug,
                    query=search_query,
                    include_source_ids=include_source_ids,
                    limit=250,
                    visible_to=campaign_systems_search_visibilities(campaign_slug),
                ),
                can_access_campaign_systems_entry=can_access_campaign_systems_entry,
                limit=250,
            ):
                search_results.append(
                    {
                        "title": entry.title,
                        "entry_type": entry.entry_type,
                        "entry_type_label": SYSTEMS_ENTRY_TYPE_LABELS.get(
                            entry.entry_type,
                            entry.entry_type.replace("_", " ").title(),
                        ),
                        "source_id": entry.source_id,
                        "slug": entry.slug,
                    }
                )
        rules_reference_results = []
        if rules_reference_query:
            for entry in filter_shared_accessible_systems_entries(
                campaign_slug,
                systems_service.search_rules_reference_entries_for_campaign(
                    campaign_slug,
                    query=rules_reference_query,
                    include_source_ids=global_rules_reference_source_ids,
                    limit=None,
                ),
                can_access_campaign_systems_entry=can_access_campaign_systems_entry,
                limit=100,
            ):
                rules_reference_results.append(build_rules_reference_search_result(entry))

        return {
            "campaign": campaign,
            "query": search_query,
            "reference_query": rules_reference_query,
            "source_cards": source_cards,
            "search_results": search_results,
            "rules_reference_results": rules_reference_results,
            "has_rules_reference_search": bool(global_rules_reference_source_ids),
            "source_scoped_rules_reference_sources": source_scoped_rules_reference_sources,
            "can_manage_systems": can_manage_campaign_systems(campaign_slug),
            "active_nav": "systems",
        }

    def build_campaign_systems_source_context(
        campaign_slug: str,
        source_id: str,
        *,
        reference_query: str = "",
    ) -> dict[str, object]:
        campaign = load_campaign_context(campaign_slug)
        systems_service = get_systems_service()
        state = systems_service.get_campaign_source_state(campaign_slug, source_id)
        if state is None or not state.is_enabled:
            abort(404)
        accessible_entries_by_type: dict[str, list[object]] = {}
        all_entry_groups = []
        for entry_type, _ in systems_service.list_entry_type_counts_for_campaign_source(campaign_slug, source_id):
            accessible_entries = list_shared_accessible_campaign_source_entries(
                campaign_slug,
                source_id,
                systems_service=systems_service,
                can_access_campaign_systems_entry=can_access_campaign_systems_entry,
                entry_type=entry_type,
                limit=None,
            )
            if not accessible_entries:
                continue
            accessible_entries_by_type[entry_type] = accessible_entries
            all_entry_groups.append(
                {
                    "entry_type": entry_type,
                    "label": systems_entry_type_label(entry_type),
                    "count": len(accessible_entries),
                }
            )
        all_entry_groups.sort(key=lambda group: systems_entry_type_sort_key(group["entry_type"]))
        entry_groups = [
            group for group in all_entry_groups if group["entry_type"] not in SYSTEMS_SOURCE_INDEX_HIDDEN_ENTRY_TYPES
        ]
        browsable_entry_count = sum(group["count"] for group in entry_groups)
        hidden_entry_count = sum(
            group["count"] for group in all_entry_groups if group["entry_type"] in SYSTEMS_SOURCE_INDEX_HIDDEN_ENTRY_TYPES
        )
        hidden_entry_types = [
            group["entry_type"] for group in all_entry_groups if group["entry_type"] in SYSTEMS_SOURCE_INDEX_HIDDEN_ENTRY_TYPES
        ]
        book_entries = list(accessible_entries_by_type.get("book") or [])
        raw_rules_reference_entries = systems_service.list_rules_reference_entries_for_campaign(
            campaign_slug,
            include_source_ids=[source_id],
            limit=None,
        )
        rules_reference_entries = filter_shared_accessible_systems_entries(
            campaign_slug,
            raw_rules_reference_entries,
            can_access_campaign_systems_entry=can_access_campaign_systems_entry,
            limit=None,
        )
        has_book_rules_reference_entries = any(
            entry.entry_type == "book" for entry in rules_reference_entries
        )
        has_rule_rules_reference_entries = any(
            entry.entry_type == "rule" for entry in rules_reference_entries
        )
        rules_reference_search_scope = systems_service.get_rules_reference_search_scope_for_source(state.source)
        book_visibility_policy_note = (
            systems_service.get_book_entry_policy_note_for_source(state.source)
            if systems_service.count_entries_for_source(campaign_slug, source_id, entry_type="book")
            else ""
        )
        if has_book_rules_reference_entries and has_rule_rules_reference_entries:
            rules_reference_search_meta = (
                "Searches only this source's book chapters and rules entries using curated metadata "
                "like chapter labels, section headings, aliases, formulas, and rule facets. "
                "It does not search full entry body text."
            )
        elif has_book_rules_reference_entries:
            rules_reference_search_meta = (
                "Searches only this source's book chapters using curated metadata like chapter labels "
                "and section headings. It does not search full entry body text."
            )
        elif has_rule_rules_reference_entries:
            rules_reference_search_meta = (
                "Searches only this source's rules entries using curated metadata like aliases, formulas, "
                "and rule facets. It does not search full entry body text."
            )
        else:
            rules_reference_search_meta = ""
        rules_reference_scope_note = ""
        if (
            rules_reference_entries
            and rules_reference_search_scope == "source_only"
        ):
            rules_reference_scope_note = (
                "This DM-heavy source keeps chapter browse and rules-reference metadata search on this "
                "source page instead of surfacing those chapter matches in the landing-page Rules "
                "Reference Search."
            )
        rules_reference_query = reference_query.strip()
        rules_reference_results = []
        if rules_reference_query:
            for entry in filter_shared_accessible_systems_entries(
                campaign_slug,
                systems_service.search_rules_reference_entries_for_campaign(
                    campaign_slug,
                    query=rules_reference_query,
                    include_source_ids=[source_id],
                    limit=None,
                ),
                can_access_campaign_systems_entry=can_access_campaign_systems_entry,
                limit=100,
            ):
                rules_reference_results.append(build_rules_reference_search_result(entry))
        return {
            "campaign": campaign,
            "source_state": state,
            "source_browse_intro": systems_source_browse_intro(state.source.library_slug),
            "entry_groups": entry_groups,
            "book_entries": book_entries,
            "book_visibility_policy_note": book_visibility_policy_note,
            "has_rules_reference_search": bool(rules_reference_entries),
            "rules_reference_search_meta": rules_reference_search_meta,
            "rules_reference_scope_note": rules_reference_scope_note,
            "reference_query": rules_reference_query,
            "rules_reference_results": rules_reference_results,
            "entry_count": sum(group["count"] for group in all_entry_groups),
            "browsable_entry_count": browsable_entry_count,
            "hidden_entry_count": hidden_entry_count,
            "hidden_entry_types": hidden_entry_types,
            "can_manage_systems": can_manage_campaign_systems(campaign_slug),
            "license_class_label": LICENSE_CLASS_LABELS.get(
                state.source.license_class,
                state.source.license_class.replace("_", " ").title(),
            ),
            "active_nav": "systems",
        }

    def build_campaign_systems_source_category_context(
        campaign_slug: str,
        source_id: str,
        entry_type: str,
        *,
        query: str = "",
    ) -> dict[str, object]:
        campaign = load_campaign_context(campaign_slug)
        systems_service = get_systems_service()
        state = systems_service.get_campaign_source_state(campaign_slug, source_id)
        if state is None or not state.is_enabled:
            abort(404)
        normalized_entry_type = (entry_type or "").strip().lower()
        if not normalized_entry_type:
            abort(404)
        entry_count = len(
            list_shared_accessible_campaign_source_entries(
                campaign_slug,
                source_id,
                systems_service=systems_service,
                can_access_campaign_systems_entry=can_access_campaign_systems_entry,
                entry_type=normalized_entry_type,
                limit=None,
            )
        )
        if not entry_count:
            abort(404)
        normalized_query = query.strip()
        entries = list_shared_accessible_campaign_source_entries(
            campaign_slug,
            source_id,
            systems_service=systems_service,
            can_access_campaign_systems_entry=can_access_campaign_systems_entry,
            entry_type=normalized_entry_type,
            query=normalized_query,
            limit=None,
        )
        return {
            "campaign": campaign,
            "source_state": state,
            "entry_type": normalized_entry_type,
            "entry_type_label": systems_entry_type_label(normalized_entry_type),
            "entries": entries,
            "query": normalized_query,
            "entry_count": entry_count,
            "filtered_entry_count": len(entries),
            "can_manage_systems": can_manage_campaign_systems(campaign_slug),
            "license_class_label": LICENSE_CLASS_LABELS.get(
                state.source.license_class,
                state.source.license_class.replace("_", " ").title(),
            ),
            "active_nav": "systems",
        }

    def build_campaign_systems_entry_context(campaign_slug: str, entry_slug: str) -> dict[str, object]:
        campaign = load_campaign_context(campaign_slug)
        systems_service = get_systems_service()
        entry = systems_service.get_entry_by_slug_for_campaign(campaign_slug, entry_slug)
        if entry is None:
            abort(404)
        source_state = systems_service.get_campaign_source_state(campaign_slug, entry.source_id)
        if source_state is None or not source_state.is_enabled:
            abort(404)
        is_campaign_custom_entry = systems_service.is_campaign_custom_entry(campaign_slug, entry)
        entry_source_link_available = bool(
            can_access_campaign_systems_source(campaign_slug, entry.source_id)
        )
        entry_category_link_available = bool(
            can_access_campaign_systems_source(campaign_slug, entry.source_id)
            and list_shared_accessible_campaign_source_entries(
                campaign_slug,
                entry.source_id,
                systems_service=systems_service,
                can_access_campaign_systems_entry=can_access_campaign_systems_entry,
                entry_type=entry.entry_type,
                limit=1,
            )
        )

        def filter_base_rule_refs(value: object) -> list[dict[str, object]]:
            filtered_refs: list[dict[str, object]] = []
            for raw_item in list(value or []):
                item = dict(raw_item or {}) if isinstance(raw_item, dict) else {}
                target_entry = item.get("entry")
                if target_entry is None or not can_access_campaign_systems_entry(campaign_slug, target_entry.slug):
                    continue
                filtered_refs.append(item)
            return filtered_refs

        def filter_embedded_card(value: object) -> dict[str, object] | None:
            card = dict(value or {}) if isinstance(value, dict) else {}
            if not card:
                return None
            card["base_rule_refs"] = filter_base_rule_refs(card.get("base_rule_refs"))
            return card

        def filter_progression_groups(value: object) -> list[dict[str, object]]:
            filtered_groups: list[dict[str, object]] = []
            for raw_group in list(value or []):
                group = dict(raw_group or {}) if isinstance(raw_group, dict) else {}
                if not group:
                    continue
                filtered_rows: list[dict[str, object]] = []
                for raw_row in list(group.get("feature_rows") or []):
                    row = dict(raw_row or {}) if isinstance(raw_row, dict) else {}
                    if not row:
                        continue
                    row["embedded_card"] = filter_embedded_card(row.get("embedded_card"))
                    filtered_rows.append(row)
                group["feature_rows"] = filtered_rows
                filtered_groups.append(group)
            return filtered_groups

        book_default_visibility_label = ""
        book_visibility_policy_note = ""
        if entry.entry_type == "book":
            book_default_visibility_label = VISIBILITY_LABELS[
                systems_service.get_default_entry_visibility_for_campaign(campaign_slug, entry)
            ]
            book_visibility_policy_note = systems_service.get_book_entry_policy_note_for_source(source_state.source)
        class_feature_progression_groups = (
            systems_service.build_class_feature_progression_for_class_entry(campaign_slug, entry)
            if entry.entry_type == "class"
            else []
        )
        subclass_feature_progression_groups = (
            systems_service.build_subclass_feature_progression_for_subclass_entry(campaign_slug, entry)
            if entry.entry_type == "subclass"
            else []
        )
        class_optionalfeature_sections = (
            systems_service.build_class_optionalfeature_sections(
                campaign_slug,
                entry,
                class_feature_progression_groups,
            )
            if entry.entry_type == "class"
            else []
        )
        subclass_optionalfeature_sections = (
            systems_service.build_subclass_optionalfeature_sections(
                campaign_slug,
                entry,
                subclass_feature_progression_groups,
            )
            if entry.entry_type == "subclass"
            else []
        )
        class_starting_proficiency_rows = (
            systems_service.build_class_starting_proficiency_rows(campaign_slug, entry)
            if entry.entry_type == "class"
            else []
        )
        class_feature_progression_groups = filter_progression_groups(class_feature_progression_groups)
        subclass_feature_progression_groups = filter_progression_groups(subclass_feature_progression_groups)
        feature_detail_card = (
            systems_service.build_feature_detail_card(campaign_slug, entry)
            if entry.entry_type in {"classfeature", "subclassfeature", "optionalfeature"}
            else None
        )
        feature_detail_card = filter_embedded_card(feature_detail_card)
        active_campaign_overlays = systems_service.build_active_campaign_overlays_for_entry(
            campaign_slug,
            entry,
        )
        related_rule_entries = [
            candidate
            for candidate in systems_service.build_related_rules_for_entry(campaign_slug, entry)
            if can_access_campaign_systems_entry(campaign_slug, candidate.slug)
        ]
        source_chapter_context_entries = []
        for candidate in systems_service.build_source_chapter_context_entries_for_entry(
            campaign_slug,
            entry,
        ):
            if not isinstance(candidate, dict):
                continue
            context_entry = candidate.get("entry")
            if context_entry is None or not can_access_campaign_systems_entry(
                campaign_slug,
                context_entry.slug,
            ):
                continue
            source_chapter_context_entries.append(candidate)
        related_race_entries = []
        related_feat_entries = []
        related_item_entries = []
        related_monster_entries = []
        book_source_context_sections = []
        book_source_context_note = ""
        book_headers = []
        book_section_outline = []
        if entry.entry_type == "book":
            related_race_entries = [
                candidate
                for candidate in systems_service.build_related_races_for_entry(campaign_slug, entry)
                if can_access_campaign_systems_entry(campaign_slug, candidate.slug)
            ]
            related_feat_entries = [
                candidate
                for candidate in systems_service.build_related_feats_for_entry(campaign_slug, entry)
                if can_access_campaign_systems_entry(campaign_slug, candidate.slug)
            ]
            related_item_entries = [
                candidate
                for candidate in systems_service.build_related_items_for_entry(campaign_slug, entry)
                if can_access_campaign_systems_entry(campaign_slug, candidate.slug)
            ]
            related_monster_entries = [
                candidate
                for candidate in systems_service.build_related_monsters_for_entry(campaign_slug, entry)
                if can_access_campaign_systems_entry(campaign_slug, candidate.slug)
            ]
            book_source_context_sections = systems_service.build_source_context_sections_for_entry(entry)
            if book_source_context_sections:
                book_source_context_note = (
                    "These VGM sections are preserved as readable source context for roleplaying, lair, tactics, "
                    "and variant-ability guidance. The app does not currently model them automatically."
                )
            book_related_rules_by_anchor = systems_service.build_related_rules_for_book_sections(
                campaign_slug,
                entry,
            )
            book_related_entities_by_anchor = systems_service.build_related_entities_for_book_sections(
                campaign_slug,
                entry,
            )
            raw_headers = (entry.metadata or {}).get("headers")
            if isinstance(raw_headers, list):
                book_headers = [str(item).strip() for item in raw_headers if str(item).strip()]
            raw_outline = (entry.metadata or {}).get("section_outline")
            if isinstance(raw_outline, list):
                for item in raw_outline:
                    if not isinstance(item, dict):
                        continue
                    title = str(item.get("title", "") or "").strip()
                    anchor = str(item.get("anchor", "") or "").strip()
                    if not title or not anchor:
                        continue
                    raw_depth = item.get("depth")
                    depth = int(raw_depth) if isinstance(raw_depth, int) and raw_depth > 0 else 1
                    page = str(item.get("page", "") or "").strip()
                    section_related_rule_entries = [
                        candidate
                        for candidate in book_related_rules_by_anchor.get(anchor, [])
                        if can_access_campaign_systems_entry(campaign_slug, candidate.slug)
                    ]
                    section_related_entity_groups = []
                    for group in book_related_entities_by_anchor.get(anchor, []):
                        if not isinstance(group, dict):
                            continue
                        group_entries = group.get("entries")
                        if not isinstance(group_entries, list):
                            continue
                        accessible_group_entries = [
                            candidate
                            for candidate in group_entries
                            if can_access_campaign_systems_entry(campaign_slug, candidate.slug)
                        ]
                        if not accessible_group_entries:
                            continue
                        section_related_entity_groups.append(
                            {
                                "label": str(group.get("label") or "").strip(),
                                "entries": accessible_group_entries,
                            }
                        )
                    book_section_outline.append(
                        {
                            "title": title,
                            "anchor": anchor,
                            "depth": depth,
                            "page": page,
                            "related_rule_entries": section_related_rule_entries,
                            "related_entity_groups": section_related_entity_groups,
                        }
                    )
        return {
            "campaign": campaign,
            "entry": entry,
            "entry_source_link_available": entry_source_link_available,
            "entry_category_link_available": entry_category_link_available,
            "entry_type_label": SYSTEMS_ENTRY_TYPE_LABELS.get(
                entry.entry_type,
                entry.entry_type.replace("_", " ").title(),
            ),
            "class_starting_proficiency_rows": class_starting_proficiency_rows,
            "class_feature_progression_groups": class_feature_progression_groups,
            "class_optionalfeature_sections": class_optionalfeature_sections,
            "subclass_feature_progression_groups": subclass_feature_progression_groups,
            "subclass_optionalfeature_sections": subclass_optionalfeature_sections,
            "feature_detail_card": feature_detail_card,
            "active_campaign_overlays": active_campaign_overlays,
            "related_rule_entries": related_rule_entries,
            "source_chapter_context_entries": source_chapter_context_entries,
            "related_race_entries": related_race_entries,
            "related_feat_entries": related_feat_entries,
            "related_item_entries": related_item_entries,
            "related_monster_entries": related_monster_entries,
            "book_source_context_sections": book_source_context_sections,
            "book_source_context_note": book_source_context_note,
            "book_headers": book_headers,
            "book_section_outline": book_section_outline,
            "book_default_visibility_label": book_default_visibility_label,
            "book_visibility_policy_note": book_visibility_policy_note,
            "source_state": source_state,
            "can_manage_systems": can_manage_campaign_systems(campaign_slug),
            "is_campaign_custom_entry": is_campaign_custom_entry,
            "license_class_label": LICENSE_CLASS_LABELS.get(
                source_state.source.license_class,
                source_state.source.license_class.replace("_", " ").title(),
            ),
            "active_nav": "systems",
        }

    def build_campaign_session_live_state(
        campaign_slug: str,
        *,
        session_subpage: str = "session",
        include_flash: bool = False,
        mutation_succeeded: bool | None = None,
        anchor: str | None = None,
        live_revision: int | None = None,
        live_view_token: str | None = None,
    ) -> dict[str, object]:
        normalized_session_subpage = normalize_session_subpage(session_subpage)
        context = build_campaign_session_page_context(
            campaign_slug,
            session_subpage=normalized_session_subpage,
            panel_scope=("dm_live" if normalized_session_subpage == "dm" else "full_document"),
            include_character_navigation=False,
        )
        if live_revision is None:
            live_revision = int(context["session_live_revision"] or 0)
        if live_view_token is None:
            live_view_token = str(context["session_live_view_token"] or "")
        payload = {
            "changed": True,
            "live_revision": live_revision,
            "live_view_token": live_view_token,
            "active_session_id": context["active_session_id"],
            "manager_state_token": context["session_manager_state_token"],
            "status_html": render_template("_session_status_card.html", **context),
        }
        if normalized_session_subpage == "dm":
            payload.update(
                {
                    "controls_html": render_template("_session_status_controls_card.html", **context),
                    "staged_articles_html": render_template("_session_staged_articles_card.html", **context),
                    "revealed_articles_html": render_template("_session_revealed_articles_card.html", **context),
                    "logs_html": render_template("_session_logs_card.html", **context),
                }
            )
        else:
            payload.update(
                {
                    "chat_html": render_template("_session_chat_card.html", **context),
                    "composer_html": render_template("_session_composer_card.html", **context),
                }
            )
        if include_flash:
            payload["flash_html"] = render_flash_stack_html()
        if mutation_succeeded is not None:
            payload["ok"] = mutation_succeeded
        if anchor:
            payload["anchor"] = anchor
        return payload

    def build_campaign_combat_live_state(
        campaign_slug: str,
        *,
        requested_detail_state_token: str = "",
        include_flash: bool = False,
        mutation_succeeded: bool | None = None,
        anchor: str | None = None,
        selected_combatant_id: int | None = None,
        live_revision: int | None = None,
        live_view_token: str | None = None,
        sync_player_character_snapshots: bool = True,
        owned_character_slugs: frozenset[str] | None = None,
    ) -> dict[str, object]:
        context = build_campaign_combat_page_context(
            campaign_slug,
            combat_subpage="combat",
            selected_combatant_id=selected_combatant_id,
            sync_player_character_snapshots=sync_player_character_snapshots,
            requested_detail_state_token=requested_detail_state_token,
            owned_character_slugs=owned_character_slugs,
        )
        include_player_workspace_sections = not context["_skip_player_workspace_detail"]
        if live_revision is None:
            live_revision = int(context["combat_live_revision"] or 0)
        if live_view_token is None:
            live_view_token = str(context["combat_live_view_token"] or "")
        summary_template = "_combat_summary_card.html"
        tracker_template = (
            "_combat_player_workspace_sections.html"
            if context.get("show_player_combat_workspace")
            else "_combat_tracker_section.html"
        )
        sidebar_template = (
            "_combat_player_workspace_sidebar.html"
            if context.get("show_player_combat_workspace")
            else "_combat_context_panel.html"
        )
        with _combat_live_fragment_scope():
            payload = {
                "changed": True,
                "live_revision": live_revision,
                "live_view_token": live_view_token,
                "combat_state_token": context["combat_live_state_token"],
                "combatant_detail_state_token": str(context.get("combat_character_state_token") or ""),
                "summary_html": (
                    render_template(
                        summary_template,
                        combat_summary_compact=bool(context.get("show_player_combat_workspace")),
                        **context,
                    )
                    + (
                        render_template(
                            "_combat_combatant_navigation.html",
                            combatant_navigation_mode="carousel",
                            **context,
                        )
                        + render_template("_combat_character_snapshot.html", **context)
                        if context.get("show_player_combat_workspace")
                        else ""
                    )
                ),
                "tracker_html": (
                    render_template(tracker_template, **context)
                    if include_player_workspace_sections
                    else None
                ),
                "context_html": (
                    render_template(sidebar_template, **context)
                    if include_player_workspace_sections
                    else None
                ),
                "selected_combatant_id": context["selected_combatant_id"],
            }
            if "tracker_html" not in payload or payload["tracker_html"] is None:
                payload.pop("tracker_html", None)
            if "context_html" not in payload or payload["context_html"] is None:
                payload.pop("context_html", None)
            payload.update(
                build_combat_surface_urls(
                    campaign_slug,
                    combat_subpage="combat",
                    selected_combatant_id=context["selected_combatant_id"],
                )
            )
            if include_flash:
                payload["flash_html"] = render_flash_stack_html()
            if mutation_succeeded is not None:
                payload["ok"] = mutation_succeeded
            if anchor:
                payload["anchor"] = anchor
            return payload

    def build_campaign_combat_dm_live_state(
        campaign_slug: str,
        *,
        include_flash: bool = False,
        mutation_succeeded: bool | None = None,
        anchor: str | None = None,
        selected_combatant_id: int | None = None,
        combat_dm_view: str | None = None,
        live_revision: int | None = None,
        live_view_token: str | None = None,
        sync_player_character_snapshots: bool = True,
        include_selected_detail: bool = True,
        context: dict[str, object] | None = None,
    ) -> dict[str, object]:
        normalized_combat_dm_view = normalize_combat_dm_view(combat_dm_view or "")
        if normalized_combat_dm_view == "controls":
            context = build_campaign_combat_page_context(
                campaign_slug,
                include_control_choices=True,
                combat_subpage="dm",
                selected_combatant_id=selected_combatant_id,
                combat_dm_view=normalized_combat_dm_view,
                sync_player_character_snapshots=sync_player_character_snapshots,
            )
        else:
            context = context or build_campaign_combat_dm_status_context(
                campaign_slug,
                selected_combatant_id=selected_combatant_id,
                sync_player_character_snapshots=sync_player_character_snapshots,
            )
        if live_revision is None:
            live_revision = int(context["combat_live_revision"] or 0)
        if live_view_token is None:
            live_view_token = str(context["combat_live_view_token"] or "")
        payload = {
            "changed": True,
            "live_revision": live_revision,
            "live_view_token": live_view_token,
            "combat_state_token": context["combat_live_state_token"],
            "combatant_detail_state_token": str(context.get("combat_status_state_token") or ""),
            "selected_combatant_id": context["selected_combatant_id"],
        }
        if normalized_combat_dm_view == "status":
            summary_context = dict(context)
            summary_context["combat_summary_compact"] = True
            summary_context["combat_summary_show_focus_picker"] = False
            payload.update(
                {
                    "summary_html": render_template(
                        "_combat_summary_card.html",
                        **summary_context,
                    ),
                    "tracker_html": render_template(
                        "_combat_combatant_navigation.html",
                        combatant_navigation_mode="carousel",
                        **context,
                    ),
                    "tracker_authority_html": render_template("_combat_dm_selected_authority.html", **context),
                }
            )
            if include_selected_detail:
                payload["tracker_detail_html"] = _build_cached_combat_status_detail_html(
                    campaign_slug=campaign_slug,
                    detail_view="combat-dm-status",
                    selected_combatant_state_token=str(context.get("combat_status_state_token") or ""),
                    context=context,
                )
        else:
            payload["controls_html"] = render_template("_combat_dm_controls.html", **context)
        payload.update(
            build_combat_surface_urls(
                campaign_slug,
                combat_subpage="dm",
                selected_combatant_id=context["selected_combatant_id"],
                combat_dm_view=normalized_combat_dm_view,
            )
        )
        if include_flash:
            payload["flash_html"] = render_flash_stack_html()
        if mutation_succeeded is not None:
            payload["ok"] = mutation_succeeded
        if anchor:
            payload["anchor"] = anchor
        return payload

    def build_campaign_combat_character_live_state(
        campaign_slug: str,
        *,
        live_revision: int | None = None,
        live_view_token: str | None = None,
        sync_player_character_snapshots: bool = True,
    ) -> dict[str, object]:
        context = build_campaign_combat_character_context(
            campaign_slug,
            sync_player_character_snapshots=sync_player_character_snapshots,
        )
        if live_revision is None:
            live_revision = int(context["combat_live_revision"] or 0)
        if live_view_token is None:
            live_view_token = str(context["combat_live_view_token"] or "")
        return {
            "changed": True,
            "live_revision": live_revision,
            "live_view_token": live_view_token,
            "combat_state_token": context["combat_character_state_token"],
            "snapshot_html": render_template("_combat_character_snapshot.html", **context),
        }

    def build_campaign_combat_status_live_state(
        campaign_slug: str,
        *,
        include_flash: bool = False,
        mutation_succeeded: bool | None = None,
        selected_combatant_id: int | None = None,
        live_revision: int | None = None,
        live_view_token: str | None = None,
        sync_player_character_snapshots: bool = True,
        include_selected_detail: bool = True,
        context: dict[str, object] | None = None,
    ) -> dict[str, object]:
        context = (
            context
            if context is not None
            else build_campaign_combat_status_context(
                campaign_slug,
                selected_combatant_id=selected_combatant_id,
                sync_player_character_snapshots=sync_player_character_snapshots,
                strict_selected_combatant=False,
            )
        )
        if live_revision is None:
            live_revision = int(context["combat_live_revision"] or 0)
        if live_view_token is None:
            live_view_token = str(context["combat_live_view_token"] or "")
        selected_combatant_state_token = str(context["combat_status_state_token"] or "")
        payload = {
            "changed": True,
            "live_revision": live_revision,
            "live_view_token": live_view_token,
            "combat_state_token": context["combat_live_state_token"],
            "combatant_detail_state_token": selected_combatant_state_token,
            "board_html": render_template("_combat_status_board.html", **context),
            "selected_combatant_id": context["selected_combatant_id"],
        }
        if include_selected_detail:
            payload["detail_html"] = _build_cached_combat_status_detail_html(
                campaign_slug=campaign_slug,
                detail_view="combat-status",
                selected_combatant_state_token=selected_combatant_state_token,
                context=context,
            )
        payload.update(
            build_combat_surface_urls(
                campaign_slug,
                combat_subpage="status",
                selected_combatant_id=context["selected_combatant_id"],
            )
        )
        if include_flash:
            payload["flash_html"] = render_flash_stack_html()
        if mutation_succeeded is not None:
            payload["ok"] = mutation_succeeded
        return payload

    def respond_to_campaign_session_mutation(
        campaign_slug: str,
        *,
        mutation_succeeded: bool,
        anchor: str | None = None,
        article_mode: str | None = None,
        dm_view: str = "tools",
        redirect_to_dm: bool = False,
    ):
        session_subpage = "dm" if redirect_to_dm else "session"
        if is_async_request():
            return jsonify(
                build_campaign_session_live_state(
                    campaign_slug,
                    session_subpage=session_subpage,
                    include_flash=True,
                    mutation_succeeded=mutation_succeeded,
                    anchor=anchor,
                )
            )
        if redirect_to_dm:
            return redirect_to_campaign_session_dm(
                campaign_slug,
                anchor=anchor,
                article_mode=article_mode,
                dm_view=dm_view,
            )
        return redirect_to_campaign_session(
            campaign_slug,
            anchor=anchor,
            article_mode=article_mode,
        )

    def respond_to_campaign_combat_mutation(
        campaign_slug: str,
        *,
        mutation_succeeded: bool,
        mutation_outcome: str | None = None,
        anchor: str | None = None,
        ignore_requested_combatant_for_dm: bool = False,
        fallback_combatant_id: int | None = None,
        player_vitals_return: bool = False,
    ):
        def with_mutation_outcome(response):
            if mutation_outcome in {"combatant-revision-conflict", "character-revision-conflict"}:
                response.headers["X-Live-Mutation-Outcome"] = mutation_outcome
            return response

        # Return intent is considered only AFTER the native mutation path has
        # performed its own authorization, validation and commit/refusal.
        if (request.method == "POST"
                and request.endpoint in {
                    "campaign_combat_update_vitals",
                    "campaign_combat_character_resource", "campaign_combat_character_spell_slots",
                    "campaign_combat_character_flexible_casting", "campaign_combat_character_item_action_use",
                    "campaign_combat_character_equipment_state", "campaign_combat_character_feature_state",
                    "campaign_combat_character_divine_avatar_form"}
                and request.form.get("return_view") == "play-character-combat"):
            target_id = (request.view_args or {}).get("combatant_id")
            if type(target_id) is not int:
                abort(403)
            return with_mutation_outcome(redirect(url_for("campaign_play_view",
                campaign_slug=campaign_slug, view="character", combatant=target_id,
                fragment="1" if is_async_request() and request.form.get("fragment") == "1" else None,
                _anchor=anchor)))

        combat_return_view = normalize_combat_return_view(request.values.get("combat_view", ""))
        combat_dm_view = normalize_combat_dm_view(request.values.get("view", ""))
        selected_combatant_id = (
            None
            if ignore_requested_combatant_for_dm and combat_return_view == "dm"
            else get_requested_combatant_id_from_values() or fallback_combatant_id
        )
        # Only this native PC branch opts ordinary HTML fallback into Play.
        # Legacy XHR still needs its original full-workspace payload contract.
        if (player_vitals_return and request.method == "POST"
                and request.endpoint == "campaign_combat_update_vitals"
                and not is_async_request()
                and "return_view" not in request.values
                and combat_return_view == "combat"
                and not can_manage_campaign_combat(campaign_slug)):
            target_id = (request.view_args or {}).get("combatant_id")
            if type(target_id) is not int:
                abort(403)
            return redirect(url_for("campaign_play_view", campaign_slug=campaign_slug,
                view="combat", combatant=target_id, _anchor=f"combatant-{target_id}"))
        if (player_vitals_return and mutation_succeeded and is_async_request()
                and request.headers.get("X-Play-Combat-Handoff") == "1"
                and "return_view" not in request.values
                and combat_return_view == "combat"):
            target_id = (request.view_args or {}).get("combatant_id")
            if type(target_id) is not int:
                abort(403)
            destination = player_combat_handoff_url(campaign_slug, combatant_id=target_id)
            if destination is not None:
                # Keep native flashes queued for the authorized destination GET.
                # This is a response after the original save/refusal, never a write redirect.
                return with_mutation_outcome(jsonify(ok=mutation_succeeded, navigation_url=destination))
        if is_async_request():
            if combat_return_view == "dm":
                return with_mutation_outcome(jsonify(
                    build_campaign_combat_dm_live_state(
                        campaign_slug,
                        include_flash=True,
                        mutation_succeeded=mutation_succeeded,
                        anchor=anchor,
                        selected_combatant_id=selected_combatant_id,
                        combat_dm_view=combat_dm_view,
                    )
                ))
            if combat_return_view == "status":
                return with_mutation_outcome(jsonify(
                    build_campaign_combat_status_live_state(
                        campaign_slug,
                        include_flash=True,
                        mutation_succeeded=mutation_succeeded,
                        selected_combatant_id=selected_combatant_id,
                    )
                ))
            if combat_return_view == "character":
                payload = build_campaign_combat_character_live_state(campaign_slug)
                payload["flash_html"] = render_flash_stack_html()
                payload["ok"] = mutation_succeeded
                if anchor:
                    payload["anchor"] = anchor
                return with_mutation_outcome(jsonify(payload))
            return with_mutation_outcome(jsonify(
                build_campaign_combat_live_state(
                    campaign_slug,
                    include_flash=True,
                    mutation_succeeded=mutation_succeeded,
                    anchor=anchor,
                    selected_combatant_id=selected_combatant_id,
                )
            ))
        if combat_return_view == "dm":
            return redirect_to_campaign_combat_dm(
                campaign_slug,
                anchor=anchor,
                combatant_id=selected_combatant_id,
                combat_dm_view=combat_dm_view,
            )
        if combat_return_view == "status":
            return redirect_to_campaign_combat_status(
                campaign_slug,
                anchor=anchor,
                combatant_id=selected_combatant_id,
            )
        if combat_return_view == "character":
            return redirect_to_campaign_combat_character(
                campaign_slug,
                anchor=anchor,
                combatant_id=selected_combatant_id,
            )
        return redirect_to_campaign_combat(
            campaign_slug,
            anchor=anchor,
            combatant_id=selected_combatant_id,
        )

    def build_session_article_convert_context(
        campaign_slug: str,
        article_id: int,
        *,
        form_data: dict[str, object] | None = None,
    ) -> dict[str, object]:
        campaign = load_campaign_context(campaign_slug)
        session_service = get_campaign_session_service()
        article_record = session_service.get_article(campaign_slug, article_id)
        if article_record is None:
            abort(404)

        article_image = session_service.get_article_image(campaign_slug, article_id)
        existing_page = find_published_page_for_session_article(campaign, article_id)
        default_options = build_default_publish_options(campaign, article_record)
        initial_form_data = {
            "title": default_options.title,
            "slug_leaf": default_options.slug_leaf,
            "summary": default_options.summary,
            "section": default_options.section,
            "page_type": default_options.page_type,
            "subsection": default_options.subsection,
            "reveal_after_session": default_options.reveal_after_session,
        }
        if form_data is not None:
            initial_form_data.update(form_data)

        presented_article = present_session_articles(
            campaign,
            [article_record],
            {article_id: article_image} if article_image is not None else {},
            image_url_builder=lambda current_article_id: url_for(
                "campaign_session_article_image",
                campaign_slug=campaign.slug,
                article_id=current_article_id,
            ),
            converted_pages={article_id: existing_page} if existing_page is not None else {},
            page_url_builder=lambda page_slug: url_for(
                "page_view",
                campaign_slug=campaign.slug,
                page_slug=page_slug,
            ),
        )[0]

        return {
            "campaign": campaign,
            "article": presented_article,
            "article_record": article_record,
            "existing_page": existing_page,
            "existing_page_url": (
                url_for("page_view", campaign_slug=campaign.slug, page_slug=existing_page.route_slug)
                if existing_page is not None and campaign.is_page_visible(existing_page)
                else ""
            ),
            "publish_form": initial_form_data,
            "section_choices": list_section_choices(),
            "active_nav": "session",
        }

    @app.context_processor
    def inject_helpers() -> dict[str, object]:
        def _build_loading_media_urls() -> list[str]:
            # Prepared pages do not reconstruct a campaign graph to choose a
            # transient loading-cover image. The current page remains usable.
            if getattr(g, "character_quick_fragment_render", False):
                return []
            if getattr(g, "prepared_character_reads", None):
                return []
            if getattr(g, "prepared_mutation_campaign", None) is not None:
                return []
            if getattr(g, "_combat_live_fragment_rendering", False):
                return []
            if request.endpoint in mechanics_impact_browser_endpoints:
                return []
            if g.get("committed_play_linked_attempt") and not play_linked_repository_active():
                # An error document must not start a second campaign observation.
                return []
            if (
                is_play_character_request()
                and request.args.get("fragment") == "1"
            ):
                return []
            view_args = request.view_args or {}
            campaign_slug = str(view_args.get("campaign_slug", "")).strip()
            return _build_campaign_loading_media_urls(campaign_slug)

        loading_media_urls = _build_loading_media_urls()
        loading_image_url = loading_media_urls[0] if loading_media_urls else None
        return {
            "slugify": slugify,
            "combat_navigation_href": combat_navigation_href,
            "app_metadata": build_app_metadata(app.config),
            "stylesheet_url": _build_stylesheet_url,
            "static_asset_url": _build_static_asset_url,
            "app_loading_media_urls": loading_media_urls,
            "app_loading_image_url": loading_image_url,
        }

    from .db import SourceReadConnectionFatal

    @app.errorhandler(SourceReadConnectionFatal)
    def source_read_connection_unavailable(_error):
        return "Character source connection is unavailable.", 503, {"Content-Type": "text/plain; charset=utf-8"}

    @app.errorhandler(500)
    def source_read_internal_failure(error):
        if isinstance(getattr(error, "original_exception", None), SourceReadConnectionFatal):
            return source_read_connection_unavailable(error)
        return error

    @app.errorhandler(404)
    def not_found(_: Exception):
        return render_template("not_found.html"), 404

    @app.errorhandler(RequestEntityTooLarge)
    def request_too_large(error: RequestEntityTooLarge):
        if request.path.startswith("/api/v1/"):
            return (
                jsonify(
                    {
                        "ok": False,
                        "error": {
                            "code": "request_too_large",
                            "message": "The request is too large.",
                        },
                    }
                ),
                413,
            )
        return error.get_response()

    @app.get("/healthz")
    def health():
        repository = get_repository()
        return jsonify(
            {
                "status": "ok",
                "environment": app.config["APP_ENV"],
                "campaign_count": len(repository.campaigns),
                "app": build_app_metadata(app.config),
                "data": {
                    "db_path": str(app.config["DB_PATH"]),
                    "campaigns_dir": str(app.config["CAMPAIGNS_DIR"]),
                },
                "repository": repository_store.status(),
            }
        )

    @app.get("/livez")
    def liveness():
        return jsonify(liveness_payload())

    @app.get("/readyz")
    def readiness():
        payload, status_code = readiness_payload(
            database_path=app.config["DB_PATH"],
            campaigns_dir=app.config["CAMPAIGNS_DIR"],
        )
        supervisor = app.extensions.get("prepared_character_supervisor")
        if supervisor is not None:
            # Process health is distinct from per-character publication readiness.
            payload["preparation_worker"] = supervisor.status()
        return jsonify(payload), status_code

    @app.get("/")
    def home():
        user = get_current_user()
        if user is None:
            public_entries = get_public_campaign_entries(get_repository())
            if len(public_entries) == 1:
                return redirect(url_for("campaign_view", campaign_slug=public_entries[0].campaign.slug))
            return redirect(url_for("campaign_picker"))

        campaign_entries = get_accessible_campaign_entries(get_repository())
        if len(campaign_entries) == 1:
            return redirect(
                url_for("campaign_view", campaign_slug=campaign_entries[0].campaign.slug)
            )
        return redirect(url_for("campaign_picker"))

    @app.get("/campaigns/<campaign_slug>")
    @campaign_scope_access_required("campaign")
    def campaign_view(campaign_slug: str):
        repository = get_repository()
        campaign = repository.get_campaign(campaign_slug)
        if not campaign:
            abort(404)

        can_view_wiki = can_access_campaign_scope(campaign_slug, "wiki")
        query = request.args.get("q", "").strip() if can_view_wiki else ""
        grouped_pages: dict[str, list] = {}
        result_count = 0
        latest_session_summary = None
        if can_view_wiki:
            pages = repository.search_pages(campaign_slug, query)
            grouped_pages_map: dict[str, list] = defaultdict(list)
            for page in pages:
                grouped_pages_map[page.section].append(page)
            grouped_pages = dict(sorted(grouped_pages_map.items(), key=lambda item: section_sort_key(item[0])))
            result_count = len(pages)
            if not query:
                overview_pages = grouped_pages.get("Overview", [])
                if overview_pages:
                    repository.get_page_body_html(campaign_slug, overview_pages[0].route_slug)
            if not query:
                latest_session_summary = repository.get_latest_session_summary_page(campaign_slug)

        own_character_links = []
        user = get_current_user()
        if user is not None and get_campaign_role(campaign_slug) == "player":
            for assignment in get_auth_store().list_character_assignments_for_user(
                user.id, campaign_slug=campaign_slug
            ):
                record = get_character_repository().get_visible_character(
                    campaign_slug, assignment.character_slug
                )
                if record is not None and has_session_mode_access(campaign_slug, assignment.character_slug):
                    own_character_links.append({
                        "name": record.definition.name,
                        "href": url_for(
                            "character_read_view",
                            campaign_slug=campaign_slug,
                            character_slug=assignment.character_slug,
                        ),
                    })

        return render_template(
            "campaign.html",
            campaign=campaign,
            grouped_pages=grouped_pages,
            query=query,
            result_count=result_count,
            latest_session_summary=latest_session_summary,
            can_view_wiki=can_view_wiki,
            own_character_links=own_character_links,
            wiki_visibility_label=VISIBILITY_LABELS[get_effective_campaign_visibility(campaign_slug, "wiki")],
            active_nav="wiki",
        )

    @app.get("/campaigns/<campaign_slug>/global-search")
    @campaign_scope_access_required("campaign")
    def campaign_global_search(campaign_slug: str):
        query = request.args.get("q", "").strip()
        if len(query) < 2:
            return jsonify(
                {
                    "results": [],
                    "message": "Type at least 2 letters to search wiki pages and Systems entries.",
                }
            )

        results = build_campaign_global_search_results(campaign_slug, query, limit=30)
        message = (
            "Showing the first 30 matching references."
            if len(results) == 30
            else (
                f"Found {len(results)} matching reference{'s' if len(results) != 1 else ''}."
                if results
                else "No visible wiki pages or Systems entries matched that search."
            )
        )
        return jsonify({"results": results, "message": message})

    @app.get("/campaigns/<campaign_slug>/global-search/preview")
    @campaign_scope_access_required("campaign")
    def campaign_global_search_preview(campaign_slug: str):
        result_id = request.args.get("result_id", "").strip()
        if not result_id:
            return jsonify({"preview_html": ""})

        preview_context = build_campaign_global_search_preview_context(campaign_slug, result_id)
        if preview_context is None:
            return (
                jsonify(
                    {
                        "preview_html": render_template(
                            "_campaign_global_search_preview.html",
                            result_unavailable_message="That reference is not currently visible.",
                        )
                    }
                ),
                404,
            )

        return jsonify(
            {
                "preview_html": render_template(
                    "_campaign_global_search_preview.html",
                    **preview_context,
                )
            }
        )

    @app.get("/campaigns/<campaign_slug>/help")
    @campaign_scope_access_required("campaign")
    def campaign_help_view(campaign_slug: str):
        context = build_campaign_help_context(campaign_slug)
        return render_template("campaign_help.html", **context)

    register_session_routes(
        app,
        build_campaign_session_shell_context=build_campaign_session_shell_context,
        build_play_combat_character_context=build_play_combat_character_context,
        build_committed_play_combat_character_context=build_committed_play_combat_character_context,
        build_session_live_metadata=build_session_live_metadata,
        build_campaign_session_live_state=build_campaign_session_live_state,
        build_live_json_response=build_live_json_response,
        build_session_article_convert_context=build_session_article_convert_context,
        normalize_publish_options=lambda **kwargs: normalize_publish_options(**kwargs),
        publish_session_article=lambda *args, **kwargs: publish_session_article(*args, **kwargs),
        get_player_wiki_reconciler=lambda: player_wiki_reconciler,
        normalize_session_article_form_mode=normalize_session_article_form_mode,
        create_session_article_from_request=create_session_article_from_request,
        update_session_article_from_request=update_session_article_from_request,
        load_campaign_context=load_campaign_context,
        get_campaign_session_service=get_campaign_session_service,
        get_campaign_page_store=get_campaign_page_store,
        get_systems_service=get_systems_service,
        can_player_access_campaign_scope=can_player_access_campaign_scope,
        build_player_session_wiki_search_results=build_player_session_wiki_search_results,
        build_player_session_wiki_lookup_preview_context=build_player_session_wiki_lookup_preview_context,
        respond_to_campaign_session_mutation=respond_to_campaign_session_mutation,
        redirect_to_campaign_session_dm=redirect_to_campaign_session_dm,
    )
    register_session_closeout_routes(
        app,
        dependencies=SessionCloseoutRouteDependencies(
            login_required=login_required,
            load_campaign_context=load_campaign_context,
            get_closeout_service=lambda: campaign_session_closeout_service,
            get_session_service=lambda: campaign_session_service,
            can_manage_campaign_content=can_manage_campaign_content,
            can_manage_campaign_session=can_manage_campaign_session,
            can_access_campaign_scope=can_access_campaign_scope,
            can_manage_campaign_combat=can_manage_campaign_combat,
            can_manage_campaign_dm_content=can_manage_campaign_dm_content,
            campaign_supports_combat_tracker=lambda campaign: supports_combat_tracker(
                getattr(campaign, "system", "")
            ),
            is_read_only_request=lambda: get_current_auth_source() == "view_as",
            has_real_actor=lambda: get_authenticated_user() is not None,
            render_session_log_detail=render_campaign_session_log_detail,
        ),
    )
    register_publishing_routes(
        app,
        dm_content_context_builder=build_campaign_dm_content_page_context,
    )
    register_dm_content_routes(
        app,
        load_campaign=load_campaign_context,
        get_service=get_campaign_dm_content_service,
        build_page_context=build_campaign_dm_content_page_context,
        redirect_to_dm_content=redirect_to_campaign_dm_content,
    )
    register_manager_tools_routes(
        app,
        dependencies=ManagerToolsRouteDependencies(
            login_required=login_required,
            load_campaign_context=load_campaign_context,
            can_manage_campaign_content=can_manage_campaign_content,
            can_access_campaign_scope=can_access_campaign_scope,
            can_manage_campaign_session=can_manage_campaign_session,
            can_manage_campaign_combat=can_manage_campaign_combat,
            campaign_supports_native_character_tools=(
                campaign_supports_native_character_tools
            ),
            campaign_supports_combat_tracker=lambda campaign: supports_combat_tracker(
                getattr(campaign, "system", "")
            ),
            count_campaign_combat_presets=lambda *args, **kwargs: (
                campaign_combat_preset_service.count_presets_up_to(
                    *args,
                    **kwargs,
                )
            ),
            summarize_session_readiness_characters=lambda *args, **kwargs: (
                character_repository.summarize_session_readiness_characters(
                    *args,
                    **kwargs,
                )
            ),
            summarize_session_readiness_assignments=lambda *args, **kwargs: (
                get_auth_store().summarize_session_readiness_assignments(
                    *args,
                    **kwargs,
                )
            ),
            get_session_readiness_summary=lambda *args, **kwargs: (
                campaign_session_service.get_readiness_summary(
                    *args,
                    **kwargs,
                )
            ),
            build_source_health_report=lambda *args, **kwargs: (
                source_health_service.build_report(
                    *args,
                    **kwargs,
                )
            ),
        ),
    )

    register_systems_routes(
        app,
        build_index_context=build_campaign_systems_index_context,
        build_source_context=build_campaign_systems_source_context,
        build_source_category_context=build_campaign_systems_source_category_context,
        build_entry_context=build_campaign_systems_entry_context,
        load_campaign=load_campaign_context,
        get_service=get_systems_service,
        build_control_context=build_campaign_systems_control_context,
        build_dm_content_context=build_campaign_dm_content_page_context,
        redirect_to_dm_content=redirect_to_campaign_dm_content,
        custom_entry_dom_id=custom_systems_entry_dom_id,
    )

    register_campaign_visibility_browser_routes(
        app,
        dependencies=CampaignVisibilityBrowserDependencies(
            login_required=login_required,
            load_campaign_context=load_campaign_context,
            can_manage_campaign_visibility=can_manage_campaign_visibility,
            build_campaign_visibility_control_context=build_campaign_visibility_control_context,
            get_current_user=get_current_user,
            get_auth_store=get_auth_store,
            get_campaign_default_scope_visibility=get_campaign_default_scope_visibility,
            normalize_visibility_choice=normalize_visibility_choice,
            is_valid_visibility=is_valid_visibility,
            clear_campaign_visibility_cache=clear_campaign_visibility_cache,
            campaign_visibility_scopes=CAMPAIGN_VISIBILITY_SCOPES,
            campaign_visibility_scope_labels=CAMPAIGN_VISIBILITY_SCOPE_LABELS,
            visibility_private=VISIBILITY_PRIVATE,
        ),
    )

    @app.get("/campaigns/<campaign_slug>/source-health")
    @login_required
    def campaign_source_health_view(campaign_slug: str):
        campaign = load_campaign_context(campaign_slug)
        if not can_manage_campaign_content(campaign_slug):
            abort(403)

        try:
            report = app.extensions["source_health_snapshot_service"].open_report(
                campaign_slug, continuation_loader=parse_source_health_continuation,
            )
        except SourceHealthCursorError:
            return render_source_health_response(
                campaign,
                unavailable_source_health_view(),
                status_code=400,
            )
        except SourceHealthDenied:
            abort(403)
        except Exception:
            report = unavailable_source_health_view()
        return render_source_health_response(campaign, report)

    @app.get("/campaigns/<campaign_slug>/systems/control-panel")
    @login_required
    def campaign_systems_control_panel_view(campaign_slug: str):
        load_campaign_context(campaign_slug)
        if not can_manage_campaign_systems(campaign_slug):
            abort(403)
        context = build_campaign_systems_control_context(campaign_slug)
        return render_template("campaign_systems_control_panel.html", **context)

    @app.get("/campaigns/<campaign_slug>/dm-content")
    @campaign_scope_access_required("dm_content")
    def campaign_dm_content_view(campaign_slug: str):
        context = build_campaign_dm_content_page_context(campaign_slug, dm_content_subpage="statblocks")
        return render_template("dm_content.html", **context)

    @app.get("/campaigns/<campaign_slug>/dm-content/<dm_content_subpage>")
    @campaign_scope_access_required("dm_content")
    def campaign_dm_content_subpage_view(campaign_slug: str, dm_content_subpage: str):
        normalized_subpage = normalize_dm_content_subpage(dm_content_subpage)
        if not normalized_subpage:
            abort(404)
        if normalized_subpage == "systems" and not can_manage_campaign_systems(campaign_slug):
            abort(403)
        context = build_campaign_dm_content_page_context(
            campaign_slug,
            dm_content_subpage=normalized_subpage,
        )
        return render_template("dm_content.html", **context)

    @app.post("/campaigns/<campaign_slug>/dm-content/staged-articles")
    @campaign_scope_access_required("dm_content")
    def campaign_dm_content_create_staged_article(campaign_slug: str):
        if not can_manage_campaign_session(campaign_slug):
            abort(403)

        user = get_current_user()
        if user is None:
            abort(403)

        article_mode = normalize_session_article_form_mode(request.form.get("article_mode", "manual"))
        source_kind = ""
        try:
            _, article_mode, source_kind, legacy_image_omitted = (
                create_session_article_from_request(
                    campaign_slug,
                    created_by_user_id=user.id,
                )
            )
        except CampaignSessionValidationError as exc:
            flash(str(exc), "error")
        else:
            if article_mode == "wiki":
                if source_kind == SESSION_ARTICLE_SOURCE_KIND_SYSTEMS:
                    flash("Systems entry added to staged articles.", "success")
                else:
                    message = "Published wiki page added to staged articles."
                    if legacy_image_omitted:
                        message += f" {LEGACY_WIKI_IMAGE_OMISSION_NOTICE}"
                    flash(message, "success")
            else:
                flash("Staged article added to the session reveal queue.", "success")

        return redirect_to_campaign_dm_content(
            campaign_slug,
            article_mode=article_mode,
            subpage="staged-articles",
            anchor="dm-content-staged-article-store",
        )

    @app.post("/campaigns/<campaign_slug>/dm-content/staged-articles/<int:article_id>")
    @campaign_scope_access_required("dm_content")
    def campaign_dm_content_update_staged_article(campaign_slug: str, article_id: int):
        if not can_manage_campaign_session(campaign_slug):
            abort(403)

        user = get_current_user()
        if user is None:
            abort(403)

        try:
            update_session_article_from_request(
                campaign_slug,
                article_id,
                updated_by_user_id=user.id,
            )
        except CampaignSessionValidationError as exc:
            flash(str(exc), "error")
            context = build_campaign_dm_content_page_context(campaign_slug, dm_content_subpage="staged-articles")
            retain_session_article_draft(context, article_id, request.form, str(exc))
            return render_template("dm_content.html", **context), (409 if isinstance(exc, SessionArticleEditConflictError) else 400)
        else:
            flash("Staged article updated.", "success")

        return redirect_to_campaign_dm_content(
            campaign_slug,
            subpage="staged-articles",
            anchor="dm-content-staged-articles-queue",
        )

    @app.post("/campaigns/<campaign_slug>/dm-content/staged-articles/<int:article_id>/delete")
    @campaign_scope_access_required("dm_content")
    def campaign_dm_content_delete_staged_article(campaign_slug: str, article_id: int):
        if not can_manage_campaign_session(campaign_slug):
            abort(403)

        user = get_current_user()
        if user is None:
            abort(403)

        try:
            get_campaign_session_service().delete_article(
                campaign_slug,
                article_id,
                expected_article_id=request.form.get("article_id", ""),
                expected_status="staged" if request.form.get("expected_status") == "staged" else "",
                base_token=request.form.get("base_token", ""),
                updated_by_user_id=user.id,
            )
        except CampaignSessionValidationError as exc:
            flash(str(exc), "error")
        else:
            flash("Staged article deleted from the session reveal queue.", "success")

        return redirect_to_campaign_dm_content(
            campaign_slug,
            subpage="staged-articles",
            anchor="dm-content-staged-articles-queue",
        )

    from .prepared_dm_status import bind_renderers as bind_prepared_dm_renderers
    bind_prepared_dm_renderers(app, build_campaign_combat_dm_live_state, build_live_json_response)
    register_combat_routes(
        app,
        build_campaign_combat_page_context=build_campaign_combat_page_context,
        player_combat_handoff_url=player_combat_handoff_url,
        redirect_to_campaign_combat_dm=redirect_to_campaign_combat_dm,
        parse_requested_combatant_id=parse_requested_combatant_id,
        build_combat_live_metadata=build_combat_live_metadata,
        build_campaign_combat_live_state=build_campaign_combat_live_state,
        build_live_json_response=build_live_json_response,
        normalize_combat_dm_view=normalize_combat_dm_view,
        build_campaign_combat_dm_status_context=build_campaign_combat_dm_status_context,
        build_campaign_combat_dm_live_state=build_campaign_combat_dm_live_state,
        build_campaign_combat_status_context=build_campaign_combat_status_context,
        build_campaign_combat_status_live_state=build_campaign_combat_status_live_state,
        parse_live_detail_state_token_header=parse_live_detail_state_token_header,
        require_supported_combat_system=require_supported_combat_system,
        get_campaign_combat_service=get_campaign_combat_service,
        respond_to_campaign_combat_mutation=respond_to_campaign_combat_mutation,
        parse_expected_combatant_revision=parse_expected_combatant_revision,
        normalize_combat_return_view=normalize_combat_return_view,
        get_requested_combatant_id_from_values=get_requested_combatant_id_from_values,
    )

    @app.get("/campaigns/<campaign_slug>/combat/character")
    @campaign_scope_access_required("combat")
    def campaign_combat_character_view(campaign_slug: str):
        requested_combatant_id = parse_requested_combatant_id()
        if can_manage_campaign_combat(campaign_slug):
            return redirect_to_campaign_combat_status(
                campaign_slug,
                combatant_id=requested_combatant_id,
            )
        context = build_campaign_combat_character_context(campaign_slug)
        return render_template("combat_character.html", **context)

    @app.get("/campaigns/<campaign_slug>/combat/character/live-state")
    @campaign_scope_access_required("combat")
    def campaign_combat_character_live_state(campaign_slug: str):
        require_explicit_combat_character_target_access(campaign_slug)
        state_check_started_at = time.perf_counter()
        live_metadata = build_combat_live_metadata(campaign_slug, "character")
        snapshot_sync_metrics = live_metadata.get("snapshot_sync_metrics")
        state_check_ms = (time.perf_counter() - state_check_started_at) * 1000
        if should_short_circuit_shared_live_response(
            request.headers,
            live_revision=int(live_metadata["live_revision"] or 0),
            live_view_token=str(live_metadata["live_view_token"] or ""),
        ):
            return build_live_json_response(
                build_unchanged_live_payload(
                    live_revision=int(live_metadata["live_revision"] or 0),
                    live_view_token=str(live_metadata["live_view_token"] or ""),
                ),
                view_name="combat-character",
                changed=False,
                live_revision=int(live_metadata["live_revision"] or 0),
                snapshot_sync_metrics=snapshot_sync_metrics,
                state_check_ms=state_check_ms,
                render_ms=0.0,
            )

        render_started_at = time.perf_counter()
        payload = build_campaign_combat_character_live_state(
            campaign_slug,
            live_revision=int(live_metadata["live_revision"] or 0),
            live_view_token=str(live_metadata["live_view_token"] or ""),
            sync_player_character_snapshots=False,
        )
        render_ms = (time.perf_counter() - render_started_at) * 1000
        return build_live_json_response(
            payload,
            view_name="combat-character",
            changed=True,
            live_revision=int(live_metadata["live_revision"] or 0),
            snapshot_sync_metrics=snapshot_sync_metrics,
            state_check_ms=state_check_ms,
            render_ms=render_ms,
        )

    @app.post("/campaigns/<campaign_slug>/combat/character/combatants/<int:combatant_id>/resources/<resource_id>")
    @campaign_scope_access_required("combat")
    def campaign_combat_character_resource(
        campaign_slug: str,
        combatant_id: int,
        resource_id: str,
    ):
        return run_combat_character_mutation(
            campaign_slug,
            combatant_id,
            anchor="combat-character-resources",
            success_message="Resource updated.",
            action=lambda record, expected_revision, user_id: get_character_state_service().update_resource(
                record,
                resource_id,
                expected_revision=expected_revision,
                current=request.form.get("current"),
                delta=request.form.get("delta"),
                updated_by_user_id=user_id,
            ),
        )

    @app.post("/campaigns/<campaign_slug>/combat/character/combatants/<int:combatant_id>/spell-slots/<int:level>")
    @campaign_scope_access_required("combat")
    def campaign_combat_character_spell_slots(
        campaign_slug: str,
        combatant_id: int,
        level: int,
    ):
        campaign = load_campaign_context(campaign_slug)
        if not campaign_supports_dnd5e_character_spellcasting_tools(campaign):
            flash(DND5E_CHARACTER_SPELLCASTING_TOOLS_UNSUPPORTED_MESSAGE, "error")
            return redirect(url_for("campaign_view", campaign_slug=campaign_slug))

        return run_combat_character_mutation(
            campaign_slug,
            combatant_id,
            anchor="combat-character-spell-slots",
            success_message="Spell slot usage updated.",
            action=lambda record, expected_revision, user_id: get_character_state_service().update_spell_slots(
                record,
                level,
                slot_lane_id=request.form.get("slot_lane_id", ""),
                expected_revision=expected_revision,
                used=request.form.get("used"),
                delta_used=request.form.get("delta_used"),
                updated_by_user_id=user_id,
            ),
        )

    @app.post("/campaigns/<campaign_slug>/combat/character/combatants/<int:combatant_id>/flexible-casting")
    @campaign_scope_access_required("combat")
    def campaign_combat_character_flexible_casting(campaign_slug: str, combatant_id: int):
        campaign = load_campaign_context(campaign_slug)
        if not campaign_supports_dnd5e_character_spellcasting_tools(campaign):
            flash(DND5E_CHARACTER_SPELLCASTING_TOOLS_UNSUPPORTED_MESSAGE, "error")
            return redirect(url_for("campaign_view", campaign_slug=campaign_slug))

        def action(record, expected_revision, user_id):
            direction = request.form.get("direction", "")
            if direction == "convert":
                from .character_spell_slots import parse_spell_slot_selection
                lane, level = parse_spell_slot_selection(request.form.get("slot_selection"))
            else:
                lane, level = "", request.form.get("level")
            return get_character_state_service().flexible_casting(
                record, direction=direction, slot_level=level, slot_lane_id=lane,
                expected_revision=expected_revision, updated_by_user_id=user_id)

        return run_combat_character_mutation(campaign_slug, combatant_id,
            anchor="combat-character-spell-slots", success_message="Flexible Casting updated.", action=action)

    @app.post("/campaigns/<campaign_slug>/combat/character/combatants/<int:combatant_id>/item-actions/<action_id>/use")
    @campaign_scope_access_required("combat")
    def campaign_combat_character_item_action_use(
        campaign_slug: str,
        combatant_id: int,
        action_id: str,
    ):
        campaign = load_campaign_context(campaign_slug)
        if not campaign_supports_dnd5e_character_spellcasting_tools(campaign):
            flash(DND5E_CHARACTER_SPELLCASTING_TOOLS_UNSUPPORTED_MESSAGE, "error")
            return redirect(url_for("campaign_view", campaign_slug=campaign_slug))

        def _action(record, expected_revision, user_id):
            slot_lane_id, slot_level = parse_item_action_slot_selection(
                request.form.get("slot_selection")
            )
            if not slot_level:
                slot_level = int(request.form.get("slot_level") or 0)
                slot_lane_id = request.form.get("slot_lane_id", "")
            return get_character_state_service().use_spell_slot_item_action(
                record,
                resolve_projected_item_use_action(campaign_slug, campaign, record, action_id),
                choice_id=request.form.get("choice_id", ""),
                slot_level=slot_level,
                slot_lane_id=slot_lane_id,
                expected_revision=expected_revision,
                updated_by_user_id=user_id,
            )

        return run_combat_character_mutation(
            campaign_slug,
            combatant_id,
            anchor="combat-character-equipment",
            success_message="Item action used.",
            action=_action,
        )

    @app.post("/campaigns/<campaign_slug>/combat/character/combatants/<int:combatant_id>/equipment/<item_id>/state")
    @campaign_scope_access_required("combat")
    def campaign_combat_character_equipment_state(
        campaign_slug: str,
        combatant_id: int,
        item_id: str,
    ):
        values = build_equipment_state_form_values()

        return run_combat_character_definition_mutation(
            campaign_slug,
            combatant_id,
            anchor="combat-character-equipment",
            success_message="Equipment state updated.",
            equipment_item_id=item_id,
            equipment_values=values,
            action=lambda record: build_shared_equipment_state_update_result(
                campaign_slug,
                record,
                item_id,
                item_catalog=build_character_item_catalog(campaign_slug),
                systems_service=get_systems_service(),
                campaign_page_records=equipment_state_page_records(campaign_slug),
                values=values,
            ),
        )

    @app.post("/campaigns/<campaign_slug>/combat/character/combatants/<int:combatant_id>/feature-states/<feature_key>")
    @campaign_scope_access_required("combat")
    def campaign_combat_character_feature_state(
        campaign_slug: str,
        combatant_id: int,
        feature_key: str,
    ):
        return run_combat_character_mutation(
            campaign_slug,
            combatant_id,
            anchor="combat-character-equipment",
            success_message="Feature state updated.",
            action=lambda record, expected_revision, user_id: get_character_state_service().update_feature_state(
                record,
                feature_key,
                expected_revision=expected_revision,
                enabled=request.form.get("enabled") == "1",
                updated_by_user_id=user_id,
            ),
        )

    @app.post("/campaigns/<campaign_slug>/combat/character/combatants/<int:combatant_id>/divine-avatar-forms/<form_key>/<action>")
    @campaign_scope_access_required("combat")
    def campaign_combat_character_divine_avatar_form(
        campaign_slug: str,
        combatant_id: int,
        form_key: str,
        action: str,
    ):
        normalized_avatar_action = str(action or "").strip().lower().replace("-", "_")
        avatar_action_requires_acknowledgement = normalized_avatar_action in {
            "cooldown_complete",
            "correct_end_cost",
            "end",
            "resolve_end_cost",
            "undo_last_action",
        }
        avatar_action_confirmed = request.form.get("confirmed") == "1" and (
            not avatar_action_requires_acknowledgement
            or request.form.get("destructive_acknowledgement") == "1"
        )
        avatar_correction_fields = {
            "rounds": "correction_rounds",
            "exhaustion_gained": "correction_exhaustion_gained",
            "radiant_damage_dice": "correction_radiant_damage_dice",
            "radiant_damage_applied": "correction_radiant_damage_applied",
            "reason": "correction_reason",
        }
        avatar_correction = {
            correction_key: value
            for correction_key, form_field in avatar_correction_fields.items()
            if (value := request.form.get(form_field)) is not None and str(value).strip()
        }
        return run_combat_character_mutation(
            campaign_slug,
            combatant_id,
            anchor="combat-character-divine-avatar-forms",
            success_message=divine_avatar_action_success_message(normalized_avatar_action),
            invalidate_session_live=True,
            action=lambda record, expected_revision, user_id: get_character_state_service().update_divine_avatar_form(
                record,
                form_key,
                action,
                expected_revision=expected_revision,
                confirmed=avatar_action_confirmed,
                resolution_id=request.form.get("resolution_id", ""),
                radiant_damage_applied=request.form.get("radiant_damage_applied"),
                correction=avatar_correction or None,
                proposed_state_validator=build_divine_avatar_proposed_state_validator(
                    campaign_slug,
                    record,
                    normalized_avatar_action,
                ),
                updated_by_user_id=user_id,
            ),
        )

    @app.get("/campaigns/<campaign_slug>/combat/systems-monsters/search")
    @campaign_scope_access_required("combat")
    def campaign_combat_search_systems_monsters(campaign_slug: str):
        if not can_manage_campaign_combat(campaign_slug):
            abort(403)
        if require_supported_combat_system(campaign_slug) is None:
            return jsonify(
                {
                    "results": [],
                    "message": "Combat tracker support for this campaign system is not available yet.",
                }
            )
        if not can_access_campaign_scope(campaign_slug, "systems"):
            abort(403)

        query = request.args.get("q", "").strip()
        if len(query) < 2:
            return jsonify(
                {
                    "results": [],
                    "message": "Type at least 2 letters to search the Systems monster list.",
                }
            )

        systems_service = get_systems_service()
        results = []
        for entry in systems_service.search_monster_entries_for_campaign(
            campaign_slug,
            query=query,
            limit=30,
        ):
            seed = systems_service.build_monster_combat_seed(entry)
            results.append(
                {
                    "entry_key": entry.entry_key,
                    "title": entry.title,
                    "source_id": entry.source_id,
                    "subtitle": f"HP {seed.max_hp} - Speed {seed.speed_label or f'{seed.movement_total} ft.'}",
                    "initiative_bonus": (
                        f"+{seed.initiative_bonus}"
                        if seed.initiative_bonus > 0
                        else str(seed.initiative_bonus)
                    ),
                }
            )

        if results:
            message = (
                "Showing the first 30 matching monsters."
                if len(results) == 30
                else f"Found {len(results)} matching monster{'s' if len(results) != 1 else ''}."
            )
        else:
            message = "No Systems monsters matched that search."

        return jsonify(
            {
                "results": results,
                "message": message,
            }
        )

    register_combat_basic_seeding_routes(app)

    @app.post("/campaigns/<campaign_slug>/combat/statblock-combatants")
    @campaign_scope_access_required("combat")
    def campaign_combat_add_statblock_npc(campaign_slug: str):
        if not can_manage_campaign_combat(campaign_slug):
            abort(403)
        if require_supported_combat_system(campaign_slug) is None:
            return respond_to_campaign_combat_mutation(
                campaign_slug,
                mutation_succeeded=False,
                anchor="combat-tracker",
            )
        if not can_access_campaign_scope(campaign_slug, "dm_content"):
            abort(403)

        user = get_current_user()
        if user is None:
            abort(403)

        statblock_id_raw = request.form.get("statblock_id", "").strip()
        try:
            statblock_id = int(statblock_id_raw)
        except ValueError:
            flash("Choose a valid DM Content statblock to add.", "error")
            return respond_to_campaign_combat_mutation(
                campaign_slug,
                mutation_succeeded=False,
                anchor="combat-tracker",
            )

        statblock = get_campaign_dm_content_service().get_statblock(campaign_slug, statblock_id)
        if statblock is None:
            flash("Choose a valid DM Content statblock to add.", "error")
            return respond_to_campaign_combat_mutation(
                campaign_slug,
                mutation_succeeded=False,
                anchor="combat-tracker",
            )

        resource_counter_seeds, resource_note_seeds = build_npc_resource_seeds_from_markdown(
            statblock.body_markdown,
            source_label="DM Content",
        )
        mutation_succeeded = False
        try:
            get_campaign_combat_service().add_npc_combatant(
                campaign_slug,
                display_name=request.form.get("display_name", "").strip() or statblock.title,
                turn_value=request.form.get("turn_value", "").strip() or statblock.initiative_bonus,
                initiative_bonus=statblock.initiative_bonus,
                dexterity_modifier=get_campaign_dm_content_service().get_statblock_dexterity_modifier(statblock),
                initiative_priority=request.form.get("initiative_priority"),
                current_hp=statblock.max_hp,
                max_hp=statblock.max_hp,
                temp_hp=0,
                movement_total=statblock.movement_total,
                source_kind=COMBAT_SOURCE_KIND_DM_STATBLOCK,
                source_ref=str(statblock.id),
                display_name_is_override=bool(request.form.get("display_name", "").strip()),
                turn_value_is_override=bool(request.form.get("turn_value", "").strip()),
                resource_counter_seeds=resource_counter_seeds,
                resource_note_seeds=resource_note_seeds,
                created_by_user_id=user.id,
            )
        except CampaignCombatValidationError as exc:
            flash(str(exc), "error")
        else:
            flash("NPC combatant added from DM Content.", "success")
            mutation_succeeded = True

        return respond_to_campaign_combat_mutation(
            campaign_slug,
            mutation_succeeded=mutation_succeeded,
            anchor="combat-tracker",
        )

    @app.post("/campaigns/<campaign_slug>/combat/systems-monsters")
    @campaign_scope_access_required("combat")
    def campaign_combat_add_systems_monster(campaign_slug: str):
        if not can_manage_campaign_combat(campaign_slug):
            abort(403)
        if require_supported_combat_system(campaign_slug) is None:
            return respond_to_campaign_combat_mutation(
                campaign_slug,
                mutation_succeeded=False,
                anchor="combat-tracker",
            )
        if not can_access_campaign_scope(campaign_slug, "systems"):
            abort(403)

        user = get_current_user()
        if user is None:
            abort(403)

        entry_key = request.form.get("entry_key", "").strip()
        monster_entry = get_systems_service().get_entry_for_campaign(campaign_slug, entry_key)
        if monster_entry is None or monster_entry.entry_type != "monster":
            flash("Choose a valid Systems monster to add.", "error")
            return respond_to_campaign_combat_mutation(
                campaign_slug,
                mutation_succeeded=False,
                anchor="combat-tracker",
            )

        monster_seed = get_systems_service().build_monster_combat_seed(monster_entry)
        resource_counter_seeds, resource_note_seeds = build_npc_resource_seeds_from_systems_entry(
            monster_entry,
            source_label=f"Systems {monster_entry.source_id}",
        )

        mutation_succeeded = False
        try:
            get_campaign_combat_service().add_npc_combatant(
                campaign_slug,
                display_name=request.form.get("display_name", "").strip() or monster_entry.title,
                turn_value=request.form.get("turn_value", "").strip() or monster_seed.initiative_bonus,
                initiative_bonus=monster_seed.initiative_bonus,
                dexterity_modifier=monster_seed.dexterity_modifier,
                initiative_priority=request.form.get("initiative_priority"),
                current_hp=monster_seed.max_hp,
                max_hp=monster_seed.max_hp,
                temp_hp=0,
                movement_total=monster_seed.movement_total,
                source_kind=COMBAT_SOURCE_KIND_SYSTEMS_MONSTER,
                source_ref=monster_entry.entry_key,
                display_name_is_override=bool(request.form.get("display_name", "").strip()),
                turn_value_is_override=bool(request.form.get("turn_value", "").strip()),
                resource_counter_seeds=resource_counter_seeds,
                resource_note_seeds=resource_note_seeds,
                created_by_user_id=user.id,
            )
        except CampaignCombatValidationError as exc:
            flash(str(exc), "error")
        else:
            flash(f"NPC combatant added from Systems ({monster_entry.source_id}).", "success")
            mutation_succeeded = True

        return respond_to_campaign_combat_mutation(
            campaign_slug,
            mutation_succeeded=mutation_succeeded,
            anchor="combat-tracker",
        )

    register_combat_advance_turn_route(app)

    register_combat_clear_route(app)

    register_combat_set_current_turn_route(app)

    register_combat_update_turn_value_route(app)

    @app.post("/campaigns/<campaign_slug>/combat/combatants/<int:combatant_id>/vitals")
    @campaign_scope_access_required("combat")
    def campaign_combat_update_vitals(campaign_slug: str, combatant_id: int):
        if require_supported_combat_system(campaign_slug) is None:
            return respond_to_campaign_combat_mutation(
                campaign_slug,
                mutation_succeeded=False,
                anchor=f"combatant-{combatant_id}",
            )

        combat_service = get_campaign_combat_service()
        combatant = combat_service.get_combatant(campaign_slug, combatant_id)
        if combatant is None:
            abort(404)

        user = get_current_user()
        if user is None:
            abort(403)

        if combatant.is_player_character and combatant.character_slug:
            if not can_manage_campaign_combat(campaign_slug) and combatant.character_slug not in get_owned_character_slugs(
                campaign_slug
            ):
                abort(403)
            mutation_succeeded = False
            mutation_outcome = None
            try:
                expected_revision = parse_expected_revision()
                combat_service.update_player_character_vitals(
                    campaign_slug,
                    combatant_id,
                    expected_revision=expected_revision,
                    current_hp=request.form.get("current_hp"),
                    temp_hp=request.form.get("temp_hp"),
                    hit_dice_current=parse_hit_dice_current_values(),
                    updated_by_user_id=user.id,
                )
            except CharacterStateConflictError:
                mutation_outcome = "character-revision-conflict"
                flash("This sheet changed in another session. Refresh the page and try again.", "error")
            except (CharacterStateValidationError, CampaignCombatValidationError, ValueError) as exc:
                flash(str(exc), "error")
            else:
                flash("Combat vitals updated.", "success")
                mutation_succeeded = True
            return respond_to_campaign_combat_mutation(
                campaign_slug,
                mutation_succeeded=mutation_succeeded,
                mutation_outcome=mutation_outcome,
                anchor=f"combatant-{combatant_id}",
                player_vitals_return=True,
            )

        if not can_manage_campaign_combat(campaign_slug):
            abort(403)

        mutation_succeeded = False
        mutation_outcome = None
        try:
            expected_combatant_revision = parse_expected_combatant_revision()
            combat_service.update_npc_vitals(
                campaign_slug,
                combatant_id,
                expected_revision=expected_combatant_revision,
                current_hp=request.form.get("current_hp"),
                max_hp=request.form.get("max_hp"),
                temp_hp=request.form.get("temp_hp"),
                movement_total=request.form.get("movement_total"),
                updated_by_user_id=user.id,
            )
        except CampaignCombatRevisionConflictError:
            mutation_outcome = "combatant-revision-conflict"
            flash("This combatant changed in another combat view. Refresh and try again.", "error")
        except CampaignCombatValidationError as exc:
            flash(str(exc), "error")
        else:
            flash("Combat vitals updated.", "success")
            mutation_succeeded = True

        return respond_to_campaign_combat_mutation(
            campaign_slug,
            mutation_succeeded=mutation_succeeded,
            mutation_outcome=mutation_outcome,
            anchor=f"combatant-{combatant_id}",
        )

    @app.post("/campaigns/<campaign_slug>/combat/combatants/<int:combatant_id>/resources")
    @campaign_scope_access_required("combat")
    def campaign_combat_update_resources(campaign_slug: str, combatant_id: int):
        if require_supported_combat_system(campaign_slug) is None:
            return respond_to_campaign_combat_mutation(
                campaign_slug,
                mutation_succeeded=False,
                anchor=f"combatant-{combatant_id}",
            )

        user = get_current_user()
        if user is None:
            abort(403)
        combat_service = get_campaign_combat_service()
        combatant = combat_service.get_combatant(campaign_slug, combatant_id)
        if combatant is None:
            abort(404)
        if combatant.is_player_character and combatant.character_slug:
            if not can_manage_campaign_combat(campaign_slug) and combatant.character_slug not in get_owned_character_slugs(
                campaign_slug
            ):
                abort(403)
        elif not can_manage_campaign_combat(campaign_slug):
            abort(403)

        mutation_succeeded = False
        mutation_outcome = None
        try:
            try:
                expected_combatant_revision = parse_expected_combatant_revision()
            except ValueError as exc:
                raise CampaignCombatRevisionConflictError(
                    "Invalid combatant revision. Refresh and try again."
                ) from exc
            combat_service.update_resources(
                campaign_slug,
                combatant_id,
                expected_revision=expected_combatant_revision,
                has_action=request.form.get("has_action") == "1",
                has_bonus_action=request.form.get("has_bonus_action") == "1",
                has_reaction=request.form.get("has_reaction") == "1",
                movement_remaining=request.form.get("movement_remaining"),
                updated_by_user_id=user.id,
            )
        except CampaignCombatRevisionConflictError:
            mutation_outcome = "combatant-revision-conflict"
            flash("This combatant changed in another combat view. Refresh and try again.", "error")
        except CampaignCombatValidationError as exc:
            flash(str(exc), "error")
        else:
            flash("Combat resources updated.", "success")
            mutation_succeeded = True

        return respond_to_campaign_combat_mutation(
            campaign_slug,
            mutation_succeeded=mutation_succeeded,
            mutation_outcome=mutation_outcome,
            anchor=f"combatant-{combatant_id}",
        )

    register_combat_update_player_detail_visibility_route(app)

    register_combat_condition_routes(app)

    register_combat_delete_combatant_route(app)

    register_character_routes(app)

    register_character_roster_route(
        app,
        get_repository=get_repository,
        campaign_supports_native_character_tools=campaign_supports_native_character_tools,
        campaign_supports_native_character_create=campaign_supports_native_character_create,
        native_character_create_lane=lambda value: native_character_create_lane(value),
        get_character_repository=get_character_repository,
        present_character_roster=lambda records, **kwargs: present_character_directory(records),
        can_manage_campaign_session=lambda campaign_slug: can_manage_campaign_session(
            campaign_slug
        ),
    )

    register_character_create_route(
        app,
        dependencies=CharacterCreateRouteDependencies(
            load_campaign_context=load_campaign_context,
            campaign_supports_native_character_create=(
                campaign_supports_native_character_create
            ),
            redirect_unsupported_native_character_tools=(
                redirect_unsupported_native_character_tools
            ),
            get_systems_service=get_systems_service,
            render_xianxia_character_create_page=(
                render_xianxia_character_create_page
            ),
            list_builder_campaign_page_records=list_builder_campaign_page_records,
            list_visible_character_page_records=list_visible_character_page_records,
            render_character_builder_page=render_character_builder_page,
            finalize_character_definition_for_write=(
                finalize_character_definition_for_write
            ),
            can_manage_campaign_session=lambda campaign_slug: can_manage_campaign_session(
                campaign_slug
            ),
            native_character_create_lane=lambda value: native_character_create_lane(
                value
            ),
            native_character_create_unsupported_message=lambda system: (
                native_character_create_unsupported_message(system)
            ),
            build_xianxia_character_create_context=lambda *args, **kwargs: (
                build_xianxia_character_create_context(*args, **kwargs)
            ),
            build_xianxia_character_definition=lambda *args, **kwargs: (
                build_xianxia_character_definition(*args, **kwargs)
            ),
            build_xianxia_character_initial_state=lambda *args, **kwargs: (
                build_xianxia_character_initial_state(*args, **kwargs)
            ),
            validate_character_slug=lambda value: validate_character_slug(value),
            publish_new_character=lambda *args, **kwargs: (
                character_publication_coordinator.create(*args, **kwargs)
            ),
            build_level_one_builder_context=lambda *args, **kwargs: (
                build_level_one_builder_context(*args, **kwargs)
            ),
            build_level_one_character_definition=lambda *args, **kwargs: (
                build_level_one_character_definition(*args, **kwargs)
            ),
            build_initial_state=lambda definition: build_initial_state(definition),
            get_authenticated_user=get_authenticated_user,
            get_current_auth_source=get_current_auth_source,
            get_auth_store=get_auth_store,
        ),
    )

    register_character_xianxia_manual_import_route(
        app,
        dependencies=CharacterXianxiaManualImportRouteDependencies(
            load_campaign_context=load_campaign_context,
            get_systems_service=get_systems_service,
            render_xianxia_manual_import_page=render_xianxia_manual_import_page,
            can_manage_campaign_session=lambda campaign_slug: can_manage_campaign_session(
                campaign_slug
            ),
            native_character_create_lane=lambda value: native_character_create_lane(
                value
            ),
            build_xianxia_manual_import_context=lambda **kwargs: build_xianxia_manual_import_context(
                **kwargs
            ),
            build_xianxia_manual_import_payload=lambda values: build_xianxia_manual_import_payload(
                values
            ),
            build_xianxia_manual_import_character=lambda payload, **kwargs: build_xianxia_manual_import_character(
                payload, **kwargs
            ),
            validate_character_slug=lambda character_slug: validate_character_slug(
                character_slug
            ),
            build_xianxia_manual_import_preview=lambda definition, initial_state: build_xianxia_manual_import_preview(
                definition, initial_state
            ),
            publish_new_character=lambda *args, **kwargs: (
                character_publication_coordinator.create(*args, **kwargs)
            ),
        ),
    )

    register_character_xianxia_dying_rounds_route(
        app,
        dependencies=CharacterXianxiaDyingRoundsRouteDependencies(
            load_character_context=load_character_context,
            get_character_state_service=get_character_state_service,
            parse_expected_revision=parse_expected_revision,
            render_protected_character_conflict=render_protected_character_conflict,
        ),
    )

    register_character_level_up_route(
        app,
        dependencies=CharacterLevelUpRouteDependencies(
            get_repository=get_repository,
            load_character_context=load_character_context,
            campaign_supports_native_character_advancement=(
                campaign_supports_native_character_advancement
            ),
            redirect_unsupported_native_character_tools=(
                redirect_unsupported_native_character_tools
            ),
            list_builder_campaign_page_records=list_builder_campaign_page_records,
            list_visible_character_page_records=list_visible_character_page_records,
            get_systems_service=get_systems_service,
            character_sheet_return_href=character_sheet_return_href,
            render_character_level_up_page=render_character_level_up_page,
            parse_expected_revision=parse_expected_revision,
            finalize_character_definition_for_write=(
                finalize_character_definition_for_write
            ),
            login_required=login_required,
            has_session_mode_access=lambda campaign_slug, character_slug: (
                has_session_mode_access(campaign_slug, character_slug)
            ),
            character_advancement_unsupported_message=lambda system: (
                character_advancement_unsupported_message(system)
            ),
            native_level_up_readiness=lambda *args, **kwargs: (
                native_level_up_readiness(*args, **kwargs)
            ),
            can_manage_campaign_session=lambda campaign_slug: (
                can_manage_campaign_session(campaign_slug)
            ),
            build_native_level_up_context=lambda *args, **kwargs: (
                build_native_level_up_context(*args, **kwargs)
            ),
            get_current_user=lambda: get_current_user(),
            build_native_level_up_character_definition=lambda *args, **kwargs: (
                build_native_level_up_character_definition(*args, **kwargs)
            ),
            merge_state_with_definition=lambda *args, **kwargs: (
                merge_state_with_definition(*args, **kwargs)
            ),
            character_publication_coordinator=character_publication_coordinator,
            render_protected_character_conflict=render_protected_character_conflict,
            get_auth_store=get_auth_store,
        ),
    )

    register_character_xianxia_cultivation_route(
        app,
        dependencies=CharacterXianxiaCultivationRouteDependencies(
            load_character_context=load_character_context,
            get_systems_service=get_systems_service,
            list_visible_character_page_records=(
                list_visible_character_page_records
            ),
            parse_expected_revision=parse_expected_revision,
            finalize_character_definition_for_write=(
                finalize_character_definition_for_write
            ),
            can_manage_campaign_session=lambda campaign_slug: (
                can_manage_campaign_session(campaign_slug)
            ),
            character_advancement_lane=lambda system: (
                character_advancement_lane(system)
            ),
            is_xianxia_system=lambda system: is_xianxia_system(system),
            get_current_user=lambda: get_current_user(),
            normalize_dm_player_wiki_int=lambda *args, **kwargs: (
                normalize_dm_player_wiki_int(*args, **kwargs)
            ),
            update_xianxia_insight_definition=lambda *args, **kwargs: (
                xianxia_cultivation.update_xianxia_insight_definition(
                    *args, **kwargs
                )
            ),
            update_xianxia_gathering_insight_definition=lambda *args, **kwargs: (
                xianxia_cultivation.update_xianxia_gathering_insight_definition(
                    *args, **kwargs
                )
            ),
            spend_xianxia_cultivation_energy_definition=lambda *args, **kwargs: (
                spend_xianxia_cultivation_energy_definition(*args, **kwargs)
            ),
            spend_xianxia_meditation_definition=lambda *args, **kwargs: (
                spend_xianxia_meditation_definition(*args, **kwargs)
            ),
            spend_xianxia_conditioning_definition=lambda *args, **kwargs: (
                spend_xianxia_conditioning_definition(*args, **kwargs)
            ),
            spend_xianxia_training_definition=lambda *args, **kwargs: (
                spend_xianxia_training_definition(*args, **kwargs)
            ),
            advance_xianxia_martial_art_rank_definition=lambda *args, **kwargs: (
                advance_xianxia_martial_art_rank_definition(*args, **kwargs)
            ),
            learn_xianxia_generic_technique_definition=lambda *args, **kwargs: (
                learn_xianxia_generic_technique_definition(*args, **kwargs)
            ),
            start_xianxia_realm_ascension_review_definition=(
                lambda *args, **kwargs: (
                    start_xianxia_realm_ascension_review_definition(
                        *args, **kwargs
                    )
                )
            ),
            reset_xianxia_realm_ascension_stats_definition=(
                lambda *args, **kwargs: (
                    reset_xianxia_realm_ascension_stats_definition(
                        *args, **kwargs
                    )
                )
            ),
            apply_xianxia_immortal_realm_rebuild_definition=(
                lambda *args, **kwargs: (
                    apply_xianxia_immortal_realm_rebuild_definition(
                        *args, **kwargs
                    )
                )
            ),
            apply_xianxia_divine_realm_rebuild_definition=(
                lambda *args, **kwargs: (
                    apply_xianxia_divine_realm_rebuild_definition(
                        *args, **kwargs
                    )
                )
            ),
            confirm_xianxia_realm_ascension_definition=(
                lambda *args, **kwargs: (
                    confirm_xianxia_realm_ascension_definition(*args, **kwargs)
                )
            ),
            build_managed_character_import_metadata=lambda *args, **kwargs: (
                build_managed_character_import_metadata(*args, **kwargs)
            ),
            merge_state_with_definition=lambda *args, **kwargs: (
                merge_state_with_definition(*args, **kwargs)
            ),
            present_character_detail=lambda *args, **kwargs: (
                present_character_detail(*args, **kwargs)
            ),
            list_xianxia_generic_technique_learning_options=(
                lambda *args, **kwargs: (
                    list_xianxia_generic_technique_learning_options(
                        *args, **kwargs
                    )
                )
            ),
            build_character_entry_href=lambda *args, **kwargs: (
                build_character_entry_href(*args, **kwargs)
            ),
            present_xianxia_cultivation_context=lambda *args, **kwargs: (
                xianxia_cultivation.present_xianxia_cultivation_context(
                    *args, **kwargs
                )
            ),
            character_publication_coordinator=character_publication_coordinator,
        ),
    )
    register_character_progression_repair_route(
        app,
        dependencies=CharacterProgressionRepairRouteDependencies(
            load_character_context=load_character_context,
            campaign_supports_native_character_advancement=(
                campaign_supports_native_character_advancement
            ),
            redirect_unsupported_native_character_tools=(
                redirect_unsupported_native_character_tools
            ),
            list_builder_campaign_page_records=list_builder_campaign_page_records,
            get_systems_service=get_systems_service,
            render_character_progression_repair_page=(
                render_character_progression_repair_page
            ),
            parse_expected_revision=parse_expected_revision,
            finalize_character_definition_for_write=(
                finalize_character_definition_for_write
            ),
            can_manage_campaign_session=lambda *args, **kwargs: (
                can_manage_campaign_session(*args, **kwargs)
            ),
            character_advancement_unsupported_message=lambda *args, **kwargs: (
                character_advancement_unsupported_message(*args, **kwargs)
            ),
            native_level_up_readiness=lambda *args, **kwargs: (
                native_level_up_readiness(*args, **kwargs)
            ),
            build_imported_progression_repair_context=lambda *args, **kwargs: (
                build_imported_progression_repair_context(*args, **kwargs)
            ),
            get_current_user=lambda: get_current_user(),
            apply_imported_progression_repairs=lambda *args, **kwargs: (
                apply_imported_progression_repairs(*args, **kwargs)
            ),
            merge_state_with_definition=lambda *args, **kwargs: (
                merge_state_with_definition(*args, **kwargs)
            ),
            character_publication_coordinator=character_publication_coordinator,
        ),
    )

    register_character_edit_route(
        app,
        dependencies=CharacterEditRouteDependencies(
            load_character_context=load_character_context,
            campaign_supports_native_character_tools=(
                campaign_supports_native_character_tools
            ),
            redirect_unsupported_native_character_tools=(
                redirect_unsupported_native_character_tools
            ),
            get_systems_service=get_systems_service,
            list_builder_campaign_page_records=list_builder_campaign_page_records,
            get_campaign_page_store=get_campaign_page_store,
            build_character_item_catalog=build_character_item_catalog,
            render_character_edit_page=render_character_edit_page,
            parse_expected_revision=parse_expected_revision,
            finalize_character_definition_for_write=(
                finalize_character_definition_for_write
            ),
            has_session_mode_access=lambda *args, **kwargs: has_session_mode_access(
                *args, **kwargs
            ),
            native_level_up_readiness=lambda *args, **kwargs: native_level_up_readiness(
                *args, **kwargs
            ),
            build_linked_feature_authoring_support=lambda *args, **kwargs: (
                build_linked_feature_authoring_support(*args, **kwargs)
            ),
            _build_spell_catalog=lambda *args, **kwargs: _build_spell_catalog(
                *args, **kwargs
            ),
            _list_campaign_enabled_entries=lambda *args, **kwargs: (
                _list_campaign_enabled_entries(*args, **kwargs)
            ),
            build_native_character_edit_context=lambda *args, **kwargs: (
                build_native_character_edit_context(*args, **kwargs)
            ),
            get_current_user=lambda: get_current_user(),
            apply_native_character_edits=lambda *args, **kwargs: (
                apply_native_character_edits(*args, **kwargs)
            ),
            merge_state_with_definition=lambda *args, **kwargs: (
                merge_state_with_definition(*args, **kwargs)
            ),
            character_publication_coordinator=character_publication_coordinator,
            render_protected_character_conflict=render_protected_character_conflict,
        ),
    )

    register_character_retraining_route(
        app,
        dependencies=CharacterRetrainingRouteDependencies(
            load_character_context=load_character_context,
            campaign_supports_native_character_tools=(
                campaign_supports_native_character_tools
            ),
            redirect_unsupported_native_character_tools=(
                redirect_unsupported_native_character_tools
            ),
            get_systems_service=get_systems_service,
            list_builder_campaign_page_records=list_builder_campaign_page_records,
            get_campaign_page_store=get_campaign_page_store,
            build_character_item_catalog=build_character_item_catalog,
            render_character_retraining_page=render_character_retraining_page,
            parse_expected_revision=parse_expected_revision,
            finalize_character_definition_for_write=(
                finalize_character_definition_for_write
            ),
            has_session_mode_access=lambda *args, **kwargs: has_session_mode_access(
                *args, **kwargs
            ),
            character_advancement_unsupported_message=lambda *args, **kwargs: (
                character_advancement_unsupported_message(*args, **kwargs)
            ),
            native_level_up_readiness=lambda *args, **kwargs: native_level_up_readiness(
                *args, **kwargs
            ),
            build_linked_feature_authoring_support=lambda *args, **kwargs: (
                build_linked_feature_authoring_support(*args, **kwargs)
            ),
            _build_spell_catalog=lambda *args, **kwargs: _build_spell_catalog(
                *args, **kwargs
            ),
            _list_campaign_enabled_entries=lambda *args, **kwargs: (
                _list_campaign_enabled_entries(*args, **kwargs)
            ),
            build_native_character_retraining_context=lambda *args, **kwargs: (
                build_native_character_retraining_context(*args, **kwargs)
            ),
            get_current_user=lambda: get_current_user(),
            apply_native_character_retraining=lambda *args, **kwargs: (
                apply_native_character_retraining(*args, **kwargs)
            ),
            merge_state_with_definition=lambda *args, **kwargs: (
                merge_state_with_definition(*args, **kwargs)
            ),
            character_publication_coordinator=character_publication_coordinator,
            render_protected_character_conflict=render_protected_character_conflict,
        ),
    )

    register_character_update_preview_route(
        app,
        dependencies=CharacterUpdatePreviewRouteDependencies(
            load_character_context=load_character_context,
            load_character_apply_context=load_character_apply_context,
            character_update_apply_engine=character_update_apply_engine,
            can_manage_campaign_session=lambda campaign_slug: (
                can_manage_campaign_session(campaign_slug)
            ),
            get_authenticated_user=lambda: get_authenticated_user(),
            get_current_auth_source=lambda: get_current_auth_source(),
            is_dnd_5e_system=lambda value: is_dnd_5e_system(value),
            redirect_unsupported_native_character_tools=(
                redirect_unsupported_native_character_tools
            ),
            get_systems_service=get_systems_service,
            list_builder_campaign_page_records=list_builder_campaign_page_records,
            list_visible_character_page_records=list_visible_character_page_records,
            list_enabled_systems_items=lambda systems_service, campaign_slug: (
                _list_campaign_enabled_entries(
                    systems_service,
                    campaign_slug,
                    "item",
                )
            ),
            list_enabled_systems_entries=lambda systems_service, campaign_slug, entry_type: (
                _list_campaign_enabled_entries(
                    systems_service,
                    campaign_slug,
                    entry_type,
                )
            ),
            can_access_campaign_systems_entry=lambda campaign_slug, entry_slug, *, systems_service=None: (
                can_access_campaign_systems_entry(campaign_slug, entry_slug, systems_service=systems_service)
            ),
            prepare_campaign_systems_entry_access=prepare_campaign_systems_entry_access,
            build_campaign_page_character_option=(
                build_campaign_page_character_option
            ),
            campaign_page_option_allowed=(
                _campaign_page_option_allowed_for_linked_field
            ),
            campaign_option_is_choice_bearing=(
                _campaign_option_is_choice_bearing
            ),
            systems_item_is_approved=lambda entry: (
                not is_campaign_item_mechanics_metadata(
                    dict(getattr(entry, "metadata", {}) or {})
                )
                or campaign_item_mechanics_is_approved(
                    dict(getattr(entry, "metadata", {}) or {})
                )
            ),
            character_definition_from_dict=lambda payload: (
                CharacterDefinition.from_dict(payload)
            ),
            prepare_native_derivation_foundation=(
                prepare_native_derivation_foundation
            ),
            normalize_definition_with_prepared_native_foundation=(
                normalize_definition_with_prepared_native_foundation
            ),
            merge_state_with_definition=lambda *args, **kwargs: (
                merge_state_with_definition(*args, **kwargs)
            ),
            prepare_character_update_adapters=(
                prepare_character_update_adapters
            ),
            plan_character_update=plan_character_update,
        ),
    )

    register_character_equipment_activation_repair_route(
        app,
        load_character_context=load_character_apply_context,
        can_manage_campaign_content=can_manage_campaign_content,
        get_current_auth_source=get_current_auth_source,
        get_current_user=get_current_user,
        coordinator=character_publication_coordinator,
    )

    register_character_read_route(
        app,
        render_character_page=render_character_page,
    )

    register_character_controls_assignment_routes(
        app,
        load_character_context=load_character_context,
        campaign_supports_character_controls_routes=(
            campaign_supports_character_controls_routes
        ),
        get_current_user=lambda: get_current_user(),
        get_auth_store=lambda: get_auth_store(),
        redirect_to_character_controls=redirect_to_character_controls,
    )

    register_character_controls_delete_route(
        app,
        load_character_context=load_character_context,
        campaign_supports_character_controls_routes=(
            campaign_supports_character_controls_routes
        ),
        can_manage_campaign_content=lambda campaign_slug: can_manage_campaign_content(
            campaign_slug
        ),
        get_auth_store=lambda: get_auth_store(),
        get_current_user=lambda: get_current_user(),
        delete_campaign_character_file=lambda *args, **kwargs: delete_campaign_character_file(
            *args, **kwargs
        ),
        redirect_to_character_controls=redirect_to_character_controls,
    )

    register_character_equipment_search_route(
        app,
        dependencies=CharacterEquipmentSearchRouteDependencies(
            load_character_context=load_character_context,
            get_systems_service=get_systems_service,
            format_character_systems_item_weight=(
                format_character_systems_item_weight
            ),
            has_session_mode_access=lambda campaign_slug, character_slug: (
                has_session_mode_access(campaign_slug, character_slug)
            ),
        )
    )

    register_character_spell_search_route(
        app,
        dependencies=CharacterSpellSearchRouteDependencies(
            load_character_context=load_character_context,
            project_character_spell_management_definition=project_character_spell_management_definition,
            campaign_supports_dnd5e_character_spellcasting_tools=(
                campaign_supports_dnd5e_character_spellcasting_tools
            ),
            load_character_spell_management_support=(
                load_character_spell_management_support
            ),
            has_session_mode_access=lambda campaign_slug, character_slug: (
                has_session_mode_access(campaign_slug, character_slug)
            ),
            search_character_spell_management_options=lambda *args, **kwargs: (
                search_character_spell_management_options(*args, **kwargs)
            ),
        ),
    )

    register_character_spell_mutation_routes(
        app,
        dependencies=CharacterSpellMutationRouteDependencies(
            load_character_context=load_character_context,
            campaign_supports_dnd5e_character_spellcasting_tools=(
                campaign_supports_dnd5e_character_spellcasting_tools
            ),
            redirect_unsupported_dnd5e_character_spellcasting_tools=(
                redirect_unsupported_dnd5e_character_spellcasting_tools
            ),
            load_character_spell_management_support=(
                load_character_spell_management_support
            ),
            get_systems_service=get_systems_service,
            list_visible_character_page_records=list_visible_character_page_records,
            run_character_definition_mutation=run_character_definition_mutation,
            has_session_mode_access=lambda campaign_slug, character_slug: (
                has_session_mode_access(campaign_slug, character_slug)
            ),
            apply_character_spell_management_edit=lambda *args, **kwargs: (
                apply_character_spell_management_edit(*args, **kwargs)
            ),
        ),
    )

    register_character_equipment_definition_routes(
        app,
        dependencies=CharacterEquipmentDefinitionRouteDependencies(
            build_character_item_catalog=build_character_item_catalog,
            get_systems_service=get_systems_service,
            format_character_systems_item_weight=format_character_systems_item_weight,
            build_character_systems_ref=build_character_systems_ref,
            run_character_definition_mutation=run_character_definition_mutation,
            load_campaign_context=load_campaign_context,
            list_visible_character_item_page_records=(
                list_visible_character_item_page_records
            ),
            list_visible_character_page_records=list_visible_character_page_records,
            normalize_character_page_ref=normalize_character_page_ref,
            filter_character_page_records=filter_character_page_records,
            character_items_section=CHARACTER_ITEMS_SECTION,
            apply_equipment_catalog_edit=lambda *args, **kwargs: (
                apply_equipment_catalog_edit(*args, **kwargs)
            ),
        ),
    )

    register_character_equipment_state_route(
        app,
        dependencies=CharacterEquipmentStateRouteDependencies(
            build_character_item_catalog=build_character_item_catalog,
            get_systems_service=get_systems_service,
            build_equipment_state_form_values=build_equipment_state_form_values,
            run_character_definition_mutation=run_character_definition_mutation,
            build_shared_equipment_state_update_result=lambda *args, **kwargs: (
                build_shared_equipment_state_update_result(
                    *args, campaign_page_records=equipment_state_page_records(args[0]), **kwargs
                )
            ),
        ),
    )

    register_character_feature_state_route(
        app,
        dependencies=CharacterFeatureStateRouteDependencies(
            run_character_state_mutation=run_character_state_mutation,
            get_character_state_service=get_character_state_service,
        ),
    )

    register_character_equipment_remove_route(
        app,
        dependencies=CharacterEquipmentRemoveRouteDependencies(
            build_character_item_catalog=build_character_item_catalog,
            get_systems_service=get_systems_service,
            run_character_definition_mutation=run_character_definition_mutation,
            apply_equipment_catalog_edit=lambda *args, **kwargs: (
                apply_equipment_catalog_edit(*args, **kwargs)
            ),
        ),
    )

    register_character_xianxia_dao_use_request_route(
        app,
        dependencies=CharacterXianxiaDaoUseRequestRouteDependencies(
            run_character_definition_mutation=run_character_definition_mutation,
            is_xianxia_system=lambda system: is_xianxia_system(system),
            normalize_dm_player_wiki_int=lambda *args, **kwargs: (
                normalize_dm_player_wiki_int(*args, **kwargs)
            ),
            request_xianxia_dao_immolating_use_definition=lambda *args, **kwargs: (
                request_xianxia_dao_immolating_use_definition(*args, **kwargs)
            ),
            build_managed_character_import_metadata=lambda *args, **kwargs: (
                build_managed_character_import_metadata(*args, **kwargs)
            ),
        ),
    )

    register_character_xianxia_dao_use_record_route(
        app,
        dependencies=CharacterXianxiaDaoUseRecordRouteDependencies(
            run_character_definition_mutation=run_character_definition_mutation,
            can_manage_campaign_session=lambda campaign_slug: (
                can_manage_campaign_session(campaign_slug)
            ),
            is_xianxia_system=lambda system: is_xianxia_system(system),
            normalize_dm_player_wiki_int=lambda *args, **kwargs: (
                normalize_dm_player_wiki_int(*args, **kwargs)
            ),
            record_xianxia_dao_immolating_use_definition=lambda *args, **kwargs: (
                record_xianxia_dao_immolating_use_definition(*args, **kwargs)
            ),
            build_managed_character_import_metadata=lambda *args, **kwargs: (
                build_managed_character_import_metadata(*args, **kwargs)
            ),
        ),
    )

    register_character_portrait_asset_route(
        app,
        load_character_context=load_character_context,
        build_character_portrait_context=build_character_portrait_context,
        get_campaign_asset_file=get_campaign_asset_file,
    )
    register_character_portrait_mutation_routes(
        app,
        load_character_context=load_character_context,
        parse_expected_revision=parse_expected_revision,
        validate_character_portrait_upload=validate_character_portrait_upload,
        prepare_character_portrait_definition_for_write=lambda campaign_slug, definition, *, campaign=None: (
            recover_character_equipment_links(
                definition, item_catalog=build_character_item_catalog(campaign_slug),
            )
            if campaign_supports_native_character_tools(campaign or load_campaign_context(campaign_slug))
            else definition
        ),
        redirect_to_character_mode=redirect_to_character_mode,
        has_session_mode_access=lambda *args, **kwargs: has_session_mode_access(*args, **kwargs),
        get_current_user=lambda: get_current_user(),
        validate_character_portrait_text=lambda *args, **kwargs: validate_character_portrait_text(*args, **kwargs),
        build_character_portrait_asset_ref=lambda *args, **kwargs: build_character_portrait_asset_ref(*args, **kwargs),
        update_character_portrait_profile=lambda *args, **kwargs: update_character_portrait_profile(*args, **kwargs),
        build_managed_character_import_metadata=lambda *args, **kwargs: build_managed_character_import_metadata(*args, **kwargs),
        merge_state_with_definition=lambda *args, **kwargs: merge_state_with_definition(*args, **kwargs),
        publish_character_portrait=lambda *args, **kwargs: character_publication_coordinator.update_portrait(
            *args, **kwargs
        ),
        render_protected_character_conflict=render_protected_character_conflict,
    )

    register_character_session_vitals_route(
        app,
        dependencies=CharacterSessionVitalsRouteDependencies(
            run_session_mutation=run_session_mutation,
            get_character_state_service=get_character_state_service,
            parse_hit_dice_current_values=parse_hit_dice_current_values,
        ),
    )

    register_character_session_xianxia_active_state_route(
        app,
        dependencies=CharacterSessionXianxiaActiveStateRouteDependencies(
            run_session_mutation=run_session_mutation,
            get_character_state_service=get_character_state_service,
        ),
    )

    def _xianxia_inventory_item_payload_from_form() -> dict[str, object]:
        tags = [
            tag.strip()
            for tag in request.form.get("tags", "").split(",")
            if tag.strip()
        ]
        payload: dict[str, object] = {
            "id": request.form.get("item_id", "").strip(),
            "name": request.form.get("name", "").strip(),
            "quantity": request.form.get("quantity", "1"),
            "item_nature": request.form.get("item_nature", XIANXIA_ITEM_NATURES[0]),
            "item_type": request.form.get("item_type", XIANXIA_ITEM_TYPES[-1]),
            "notes": request.form.get("notes", "").strip(),
            "tags": tags,
            "catalog_ref": request.form.get("catalog_ref", "").strip(),
        }
        systems_ref = {
            key: value
            for key, value in {
                "slug": request.form.get("systems_ref_slug", "").strip(),
                "entry_type": request.form.get("systems_ref_entry_type", "").strip(),
                "source_id": request.form.get("systems_ref_source_id", "").strip(),
            }.items()
            if value
        }
        if systems_ref:
            payload["systems_ref"] = systems_ref
        equippable_value = request.form.get("equippable", "").strip()
        if equippable_value:
            payload["equippable"] = equippable_value == "1"
        if "is_equipped" in request.form:
            payload["is_equipped"] = request.form.get("is_equipped") == "1"
        return payload

    register_character_session_resource_route(
        app,
        dependencies=CharacterSessionResourceRouteDependencies(
            run_session_mutation=run_session_mutation,
            get_character_state_service=get_character_state_service,
        ),
    )

    register_character_session_spell_slots_route(
        app,
        dependencies=CharacterSessionSpellSlotsRouteDependencies(
            admit_session_mutation=admit_session_mutation,
            campaign_supports_dnd5e_character_spellcasting_tools=(
                campaign_supports_dnd5e_character_spellcasting_tools
            ),
            redirect_unsupported_dnd5e_character_spellcasting_tools=(
                redirect_unsupported_dnd5e_character_spellcasting_tools
            ),
            run_session_mutation=run_session_mutation,
            get_character_state_service=get_character_state_service,
        ),
    )

    from .character_artificer_assignment_routes import AssignmentRouteDependencies, register_assignment_routes
    register_assignment_routes(app, dependencies=AssignmentRouteDependencies(
        load_session_character_context=load_session_character_context,
        has_session_mode_access=has_session_mode_access,
        get_character_state_service=get_character_state_service,
        present_assignment_read=present_assignment_read,
        run_session_mutation=run_session_mutation))

    register_character_session_item_action_route(
        app,
        dependencies=CharacterSessionItemActionRouteDependencies(
            load_session_character_context=load_session_character_context,
            has_session_mode_access=lambda campaign_slug, character_slug: has_session_mode_access(
                campaign_slug,
                character_slug,
            ),
            campaign_supports_dnd5e_character_spellcasting_tools=(
                campaign_supports_dnd5e_character_spellcasting_tools
            ),
            redirect_unsupported_dnd5e_character_spellcasting_tools=(
                redirect_unsupported_dnd5e_character_spellcasting_tools
            ),
            parse_item_action_slot_selection=lambda value: parse_item_action_slot_selection(
                value
            ),
            get_character_state_service=get_character_state_service,
            resolve_projected_item_use_action=resolve_projected_item_use_action,
            run_session_mutation=run_session_mutation,
        ),
    )

    register_character_session_inventory_route(
        app,
        dependencies=CharacterSessionInventoryRouteDependencies(
            can_manage_campaign_content=can_manage_campaign_content,
            is_xianxia_system=lambda system: is_xianxia_system(system),
            get_character_state_service=get_character_state_service,
            run_session_mutation=run_session_mutation,
        ),
    )

    register_character_session_xianxia_inventory_routes(
        app,
        dependencies=CharacterSessionXianxiaInventoryRouteDependencies(
            run_session_mutation=run_session_mutation,
            get_character_state_service=get_character_state_service,
            _xianxia_inventory_item_payload_from_form=(
                _xianxia_inventory_item_payload_from_form
            ),
        ),
    )
    register_character_session_currency_route(
        app,
        dependencies=CharacterSessionCurrencyRouteDependencies(
            run_session_mutation=run_session_mutation,
            get_character_state_service=get_character_state_service,
        ),
    )
    register_character_session_notes_route(
        app,
        dependencies=CharacterSessionNotesRouteDependencies(
            load_character_context=load_character_context,
            campaign_supports_character_session_routes=(
                campaign_supports_character_session_routes
            ),
            has_session_mode_access=lambda *args, **kwargs: has_session_mode_access(
                *args, **kwargs
            ),
            get_current_user=lambda *args, **kwargs: get_current_user(*args, **kwargs),
            ensure_active_session_for_session_character_mutation=(
                ensure_active_session_for_session_character_mutation
            ),
            parse_expected_revision=parse_expected_revision,
            get_character_state_service=get_character_state_service,
            is_session_character_return_requested=(
                is_session_character_return_requested
            ),
            render_session_character_page=render_session_character_page,
            render_character_page=render_character_page,
            redirect_to_character_mode=redirect_to_character_mode,
        ),
    )
    register_character_session_personal_route(
        app,
        dependencies=CharacterSessionPersonalRouteDependencies(
            load_character_context=load_character_context,
            campaign_supports_character_session_routes=(
                campaign_supports_character_session_routes
            ),
            has_session_mode_access=lambda *args, **kwargs: has_session_mode_access(
                *args, **kwargs
            ),
            get_current_user=lambda *args, **kwargs: get_current_user(*args, **kwargs),
            is_session_character_return_requested=(
                is_session_character_return_requested
            ),
            campaign_supports_native_character_tools=(
                campaign_supports_native_character_tools
            ),
            session_character_advanced_personal_edit_block_message=(
                SESSION_CHARACTER_ADVANCED_PERSONAL_EDIT_BLOCK_MESSAGE
            ),
            session_character_personal_edit_block_message=(
                SESSION_CHARACTER_PERSONAL_EDIT_BLOCK_MESSAGE
            ),
            redirect_to_campaign_session_character=(
                redirect_to_campaign_session_character
            ),
            ensure_active_session_for_session_character_mutation=(
                ensure_active_session_for_session_character_mutation
            ),
            parse_expected_revision=parse_expected_revision,
            get_character_state_service=get_character_state_service,
            render_session_character_page=render_session_character_page,
            render_character_page=render_character_page,
            redirect_to_character_mode=redirect_to_character_mode,
        ),
    )
    register_character_session_rest_route(
        app,
        dependencies=CharacterSessionRestRouteDependencies(
            load_session_character_context=load_session_character_context,
            campaign_supports_character_session_routes=(
                campaign_supports_character_session_routes
            ),
            redirect_to_character_mode=redirect_to_character_mode,
            ensure_active_session_for_session_character_mutation=(
                ensure_active_session_for_session_character_mutation
            ),
            run_session_mutation=run_session_mutation,
            get_character_state_service=get_character_state_service,
            parse_hit_dice_current_values=parse_hit_dice_current_values,
        ),
    )

    register_character_divine_avatar_route(
        app,
        dependencies=CharacterDivineAvatarRouteDependencies(
            run_character_state_mutation=run_character_state_mutation,
            get_character_state_service=get_character_state_service,
            build_proposed_state_validator=build_divine_avatar_proposed_state_validator,
        ),
    )

    from .prepared_character_runtime import install as install_prepared_character_runtime
    install_prepared_character_runtime(app)
    from .campaign_rules_settings import register_routes
    register_routes(app)
    return app
