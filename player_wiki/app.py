from __future__ import annotations

from .play_navigation import can_open_play_workspace, is_play_character_request

from .character_ability_inputs import require_resolved_ability_inputs
from .character_session_admission import (
    CharacterSessionAdmission, CharacterSessionAdmissionError,
    LoadedCharacterSessionContext, issue_session_admission,
    validate_loaded_context, validate_session_admission as validate_issued_session_admission,
)
from .character_session_mutations import execute_character_session_mutation, parse_session_expected_revision
from .session_projection import SessionProjectionDependencies, build_session_projection

from collections import OrderedDict, defaultdict
from contextlib import contextmanager
from functools import partial
from html import unescape
import hashlib
import hmac
import json
from pathlib import Path
import re
import sys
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
from flask.json.provider import DefaultJSONProvider

from . import auth as _wiki_auth_module
from . import repository as _wiki_repository_module
from . import models as _personal_page_models
from .admin import register_admin
from .request_lifecycle import MECHANICS_IMPACT_BROWSER_ENDPOINTS, register_request_lifecycle
from .static_assets import StaticAssetVersions
from .api import register_api
from .committed_publication import CommittedMirrorRecovery, CommittedSourceConflict, read_snapshot
from .campaign_visibility_routes import (
    campaign_control_visibility_row,
    CampaignVisibilityBrowserDependencies,
    native_visibility_recovery_renderers,
    register_campaign_visibility_browser_routes,
)
from .campaign_wiki_safety import wiki_publication_status_label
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
    get_campaign_role,
    get_authenticated_user,
    get_current_auth_source,
    get_current_user,
    get_owned_character_slugs,
    get_current_user_preferences,
    get_effective_campaign_visibility,
    get_public_campaign_entries,
    get_view_as_user,
    has_current_request_read_identity,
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
    build_level_one_builder_context,
    build_level_one_character_definition,
    normalize_definition_to_native_model,
    normalize_definition_with_prepared_native_foundation,
    prepare_native_derivation_foundation,
    resolve_weapon_wield_mode,
    weapon_wield_mode_label,
)
from .character_builder_progression import (
    build_native_level_up_context,
    build_native_level_up_character_definition,
    build_imported_progression_repair_context,
    native_level_up_readiness,
)
from .character_assets import (
    build_character_item_catalog as build_shared_character_item_catalog,
    character_portrait_profile,
    prepare_character_portrait_file,
)
from .character_editor import (
    CharacterEditValidationError,
    apply_character_spell_management_edit,
    apply_equipment_catalog_edit,
    apply_native_character_retraining,
    build_character_spell_management_context,
    build_linked_feature_authoring_support,
    build_managed_character_import_metadata,
    build_native_character_edit_context,
    build_native_character_retraining_context,
    search_character_spell_management_options,
)
from .character_path_safety import (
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
    build_dnd_session_section_navigation,
    build_session_character_sections,
    session_character_empty_state,
)
from .character_page_records import (
    list_builder_campaign_page_records as list_builder_campaign_page_records_for_store,
    list_character_source_page_records,
    list_visible_character_page_records as list_visible_character_page_records_for_store,
    materialize_dnd_character_read_page_records,
    native_character_page_source_reader,
)
from .character_request_context import selected_character_read_context
from .character_read_projection import (
    _build_session_equipment_shell_counts,
    _ordinary_session_equipment_shell_counts,
    build_character_read_projection_cache_key,
    build_dnd_character_read_shell_projection,
    build_native_notes_read_shell,
    load_cached_character_read_projection,
    native_notes_shell_observation,
    present_native_notes_read,
)
from .character_profile import ensure_profile_class_rows, profile_primary_class_ref
from .character_service import CharacterStateValidationError, build_initial_state, merge_state_with_definition
from .loading_presenter import select_campaign_loading_image_urls
from .login_throttle import LoginThrottle
from .runtime_security import sanitize_request_path, validate_production_secret
from .runtime_health import liveness_payload, readiness_payload
from .help_presenter import (
    build_campaign_browser_help_context,
    build_campaign_help_context as build_shared_campaign_help_context,
)
from .input_limits import (
    MAX_INGRESS_FILE_BYTES,
    MAX_MARKDOWN_BYTES,
    read_bounded_file,
    read_bounded_upload,
)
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
from .character_review_presenter import present_character_review
from .character_presenter import (
    XIANXIA_READ_SUBPAGE_LABELS,
    build_character_entry_href,
    format_signed,
    present_character_authoring_header,
    present_character_browser_detail,
    present_dnd_character_section,
    present_dnd_character_section_counts,
    present_character_directory,
    present_character_roster,
    present_xianxia_cultivation_character,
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
from .mechanics_impact_presenter import MECHANICS_IMPACT_BROWSER_REQUEST_TARGET_MAX_BYTES, MechanicsImpactPresenter
from .auth_store import AuthStore
from .campaign_combat_service import (
    CampaignCombatService,
    present_available_combat_character_choices,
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
    delete_campaign_character_file,
    guess_campaign_asset_media_type,
)
from .campaign_dm_content_service import CampaignDMContentService
from .campaign_dm_content_store import CampaignDMContentStore
from .campaign_page_store import CampaignPageStore
from .player_wiki_reconciliation import PlayerWikiReconciler
from .campaign_session_service import (
    CampaignSessionCloseoutAuthorizationContext,
    CampaignSessionCloseoutService,
    CampaignSessionService,
    CampaignSessionValidationError,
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
    RenderedLevelUpPreview,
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
from .character_controls_delete_routes import character_delete_review_category, register_character_controls_delete_route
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
    character_spell_manager_action_urls,
    register_character_spell_mutation_routes,
)
from .character_portrait_mutation_routes import register_character_portrait_mutation_routes
from .character_repository import CharacterRepository, ordinary_character_visibility_provider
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
    character_portrait_url,
    wants_quick_fragment,
    register_character_portrait_asset_route,
    register_character_read_route,
    register_character_roster_route,
    register_character_routes,
)
from .character_read_diagnostics import (
    measure_character_read_component,
)
from .character_state_service import CharacterStateService
from ._native_read_policy import _capture_function_recipe, _function_recipe_matches
# Bind the opt-in write contract to native declarations before app extensions.
from . import prepared_character_writes as _prepared_character_writes
from .character_store import CharacterStateConflictError, CharacterStateStore, CharacterStateUnavailableError
from .campaign_visibility import (
    CAMPAIGN_VISIBILITY_SCOPES,
    VISIBILITY_LABELS,
    build_default_campaign_visibility_by_scope,
    list_visibility_choices,
    most_private_visibility,
)
from .combat_routes import (
    register_combat_character_routes,
    register_combat_command_routes,
    register_combat_routes,
)
from .combat_character import CombatCharacterCommands, CombatCharacterReads
from .config import Config
from .combat_models import (
    COMBAT_SOURCE_KIND_CHARACTER,
    COMBAT_SOURCE_KIND_DM_STATBLOCK,
    COMBAT_SOURCE_KIND_MANUAL_NPC,
    COMBAT_SOURCE_KIND_SYSTEMS_MONSTER,
)
from .db import get_db, get_db_query_metrics
from .dm_content_routes import (
    build_dm_content_page_context,
    normalize_dm_content_subpage,
    register_dm_content_page_routes,
    register_dm_content_routes,
)
from . import auth as _systems_management_auth
from . import dm_content_routes as _systems_management_dm_routes
from . import publishing_routes as _manager_wiki_routes
from .manager_content_read import (
    dm_content_summary_providers, manager_content_document, manager_edit_recovery_active,
    manager_edit_recovery_document, native_manager_page_store,
    native_wiki_removal_builder, wiki_removal_providers,
)
from .models import section_sort_key
from .asset_delivery import resolve_campaign_asset_file
from . import play_npcs as _document_npc_routes, session_routes as _document_session_routes
from .publishing_routes import register_publishing_routes
from .session_routes import (
    register_session_routes,
    render_campaign_session_log_detail,
)
from .session_closeout_routes import (
    SessionCloseoutRouteDependencies,
    register_session_closeout_routes,
)
from . import systems_routes as _systems_document_routes
from .systems_routes import register_systems_routes
from .player_choices import build_active_player_choices, build_session_message_recipient_player_choices
from .session_article_publisher import (
    build_default_publish_options,
    find_persisted_page_for_session_article,
    find_published_page_for_session_article,
    list_published_pages_for_session_articles,
    list_section_choices,
    normalize_publish_options,
    publish_session_article,
)
from .repository import Repository, normalize_lookup, slugify
from .rich_text import safe_rich_html, wiki_article_html, wiki_article_presentation
from .repository_store import (
    RepositoryStore, _stock_wiki_graph_providers, checked_campaign_facts, combat_table_campaign_facts, manager_campaign_read,
    play_linked_repository_active, public_wiki_pages, public_wiki_read, public_wiki_search_matches,
    public_wiki_read_active, reuse_committed_campaign_facts,
)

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
        "list_visible_character_page_records_for_store", "list_character_source_page_records",
    ))
_NATIVE_CHARACTER_ITEM_CATALOG = _capture_function_recipe(build_shared_character_item_catalog)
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
    (name, _capture_function_recipe(vars(_native_session_roster_presenter)[name]))
    for name in (
        "present_character_roster", "_present_character_roster_card",
        "present_character_directory", "present_character_definition_directory",
        "profile_class_level_text", "summarize_resource_value",
        "hit_dice_summary_from_state", "build_character_mechanics_projection",
        "is_dnd_5e_system",
    )
)

_NATIVE_SESSION_PERSONAL_PROVIDERS = tuple(
    (owner, name, _capture_function_recipe(vars(owner)[name]))
    for owner, names in (
        (_native_session_roster_presenter, ("present_dnd_character_section", "_present_character_detail",
            "render_campaign_markdown", "_render_campaign_markdown_html", "build_alias_index")),
        (_wiki_repository_module, ("build_alias_index",)),
        (_personal_page_models.Campaign, ("visible_pages", "is_page_visible")),
    ) for name in names
)


def _ordinary_session_roster_projection():
    return (present_character_roster is _native_session_roster_presenter.present_character_roster
            and present_character_directory is _native_session_roster_presenter.present_character_directory
            and _native_session_roster_presenter.ordinary_numeric_roster_projection()
            and all(_function_recipe_matches(recipe, vars(_native_session_roster_presenter).get(name))
                    for name, recipe in _NATIVE_SESSION_ROSTER_RECIPES))


def _ordinary_session_character_display():
    return (present_dnd_character_section is _native_session_roster_presenter.present_dnd_character_section
            and _ordinary_session_roster_projection()
            and all(_function_recipe_matches(recipe, vars(owner).get(name))
                    for owner, name, recipe in _NATIVE_SESSION_PERSONAL_PROVIDERS)
            and _stock_wiki_graph_providers())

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

from . import campaign_rules_settings as _combat_rules_settings
from . import character_mechanics_projection as _combat_numeric_projection
from . import committed_character_publication as _combat_character_publication

_COMBAT_COMPATIBILITY_SOURCE_RECIPES = tuple(
    (module, module.__name__, name, _capture_function_recipe(vars(module)[name]))
    for module, names in (
        (_combat_numeric_projection, ("build_character_numeric_projection", "build_effective_character_values",
                                      "_ordinary_linked_numeric_catalog")),
        (_combat_character_publication, ("load_for_write", "_verified_character_pair")),
    )
    for name in names
)


from .session_models import (
    SESSION_ARTICLE_SOURCE_KIND_SYSTEMS,
    build_session_article_systems_source_ref,
    parse_session_article_source_ref,
)
from .session_presenter import (
    format_session_timestamp,
    present_session_dm_passive_score_rows,
    present_session_articles,
    present_session_log_summaries,
    present_session_messages,
    present_session_record,
    session_chat_entry_key,
)
from .session_source_presenter import (
    get_pullable_session_wiki_article_payload,
    get_pullable_session_systems_entry as get_shared_pullable_session_systems_entry,
    get_pullable_session_wiki_page_record as get_shared_pullable_session_wiki_page_record,
)
from .systems_importer import SUPPORTED_ENTRY_TYPES
from .systems_labels import (
    SYSTEMS_ENTRY_TYPE_LABELS,
    systems_entry_type_choice_labels,
    systems_entry_type_label,
    systems_entry_type_sort_key,
    systems_source_browse_intro,
)
from .systems_presenter import present_source_detail, present_systems_index, read_systems_entry_override_picker
from .systems_custom_entry_writes import custom_entry_editor_basis, custom_entry_reviewed_visibility
from .systems_access import (
    management_entry_link_access,
    read_campaign_source_browse,
    systems_book_entry_link_access,
)
from .systems_service import LICENSE_CLASS_LABELS, SystemsService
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
from .play_combat_read import CombatReadObservation, observe_combat_roster
from .live_presenter import (
    build_combat_live_view_token as build_shared_combat_live_view_token,
    build_combat_poll_settings,
    build_session_live_view_token as build_shared_session_live_view_token,
    build_session_poll_settings,
    normalize_session_subpage,
    parse_live_detail_state_token_header as parse_shared_live_detail_state_token_header,
    should_skip_selected_combatant_detail_render,
)
from .system_policy import (
    CHARACTER_ADVANCEMENT_LANE_XIANXIA_CULTIVATION,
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
    is_dnd_5e_system,
    is_xianxia_system,
    supports_native_character_advancement,
    supports_native_character_create,
    character_mechanics_paused,
    supports_native_character_tools,
)
from .version import build_public_app_metadata

SESSION_ARTICLE_FORM_MODES = {"manual", "upload", "wiki"}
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
COMBAT_AND_SESSION_COMBAT_SUMMARY = (
    "turn-by-turn movement, action economy, conditions, and turn order while the combat encounter is active"
)
SESSION_CHARACTER_PERSONAL_EDIT_BLOCK_MESSAGE = "Personal details are edited outside Session Character."
SESSION_CHARACTER_ADVANCED_PERSONAL_EDIT_BLOCK_MESSAGE = (
    "Physical description and background are edited in Advanced Editor."
)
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


def _build_character_read_header_actions(campaign, record, *, systems_service, page_records, get_spell_catalog):
    builder_pages = [row for row in page_records
                     if str(row.page.section or "").strip() in BUILDER_RELEVANT_CAMPAIGN_SECTIONS]
    readiness = native_level_up_readiness(
        systems_service, campaign.slug, record.definition, campaign_page_records=builder_pages,
    )
    linked_authoring = build_linked_feature_authoring_support(record.definition, readiness=readiness)
    can_retrain = False
    if page_records and linked_authoring.get("supported"):
        retraining = build_native_character_retraining_context(
            record.definition, campaign_page_records=page_records,
            optionalfeature_catalog={
                str(entry.slug or "").strip(): entry
                for entry in _list_campaign_enabled_entries(systems_service, campaign.slug, "optionalfeature")
                if str(entry.slug or "").strip()
            },
            spell_catalog=get_spell_catalog(),
        )
        can_retrain = bool(retraining.get("feature_rows"))
    return {
        "level_up_readiness": {
            "status": str(readiness.get("status") or "").strip(),
            "message": str(readiness.get("message") or "").strip(),
            "reasons": [str(reason or "").strip() for reason in list(readiness.get("reasons") or [])
                        if str(reason or "").strip()],
        },
        "linked_feature_authoring": {
            "supported": bool(linked_authoring.get("supported")),
            "is_imported": bool(linked_authoring.get("is_imported")),
            "message": str(linked_authoring.get("message") or "").strip(),
        },
        "can_retrain": can_retrain,
    }


_STANDALONE_PROFILE_HEADER_PROVIDERS = tuple(
    (name, _capture_function_recipe(globals()[name])) for name in (
        "_build_character_read_header_actions", "native_level_up_readiness",
        "build_linked_feature_authoring_support", "build_native_character_retraining_context",
        "_list_campaign_enabled_entries", "_build_spell_catalog",
    )
)
_STANDALONE_PORTRAIT_PROVIDERS = WeakKeyDictionary()


def _ordinary_standalone_profile_display():
    return (_ordinary_session_character_display()
            and all(_function_recipe_matches(recipe, globals().get(name))
                    for name, recipe in _STANDALONE_PROFILE_HEADER_PROVIDERS))


def ordinary_profile_portrait_provider(app, provider):
    expected = _STANDALONE_PORTRAIT_PROVIDERS.get(app)
    return expected is not None and provider is expected[0] and provider.__code__ is expected[1]


def prepare_character_read_header_actions(campaign, record, *, systems_service, page_records):
    if not _ordinary_standalone_profile_display():
        return None
    return _build_character_read_header_actions(
        campaign, record, systems_service=systems_service, page_records=page_records,
        get_spell_catalog=lambda: _build_spell_catalog(_list_campaign_enabled_entries(
            systems_service, campaign.slug, "spell")),
    )


_NATIVE_LEVEL_UP_REVIEW_READS = tuple(
    (name, _capture_function_recipe(globals()[name]))
    for name in ("native_level_up_readiness",
                 "list_builder_campaign_page_records_for_store", "list_character_source_page_records",
                 "list_visible_character_page_records_for_store", "render_template")
)
_NATIVE_LEVEL_UP_BUILDER = build_native_level_up_context
_NATIVE_LEVEL_UP_BUILDER_CODE = build_native_level_up_context.__code__
_NATIVE_LEVEL_UP_BUILDER_DEFAULTS = build_native_level_up_context.__defaults__
_NATIVE_LEVEL_UP_BUILDER_KWDEFAULTS = tuple(build_native_level_up_context.__kwdefaults__.items())


def _allows_selected_full_level_up_review():
    # This builder's stock keyword defaults include empty tuples.
    if (build_native_level_up_context is not _NATIVE_LEVEL_UP_BUILDER
            or build_native_level_up_context.__code__ is not _NATIVE_LEVEL_UP_BUILDER_CODE
            or build_native_level_up_context.__defaults__ is not _NATIVE_LEVEL_UP_BUILDER_DEFAULTS):
        return False
    defaults = build_native_level_up_context.__kwdefaults__
    return (type(defaults) is dict and len(defaults) == len(_NATIVE_LEVEL_UP_BUILDER_KWDEFAULTS)
            and all(type(name) is str for name in defaults)
            and all(name in defaults and defaults[name] is value
                    for name, value in _NATIVE_LEVEL_UP_BUILDER_KWDEFAULTS)
            and all(_function_recipe_matches(recipe, globals().get(name))
                    for name, recipe in _NATIVE_LEVEL_UP_REVIEW_READS))

_SOURCE_HEALTH_COLLECTION_METHODS = tuple(
    (kind, tuple((name, _capture_function_recipe(vars(kind)[name])) for name in methods))
    for kind, methods in (
        (CharacterRepository, ("list_source_health_consumers", "resolve_source_health_character_targets",
                               "overlay_source_health_character_fingerprints", "source_health_inventory_epoch")),
        (CampaignPageStore, ("list_source_health_mechanics_consumers", "resolve_source_health_page_targets")),
        (CampaignCombatStore, ("list_source_health_consumers",)),
        (CampaignCombatPresetStore, ("list_source_health_consumers",)),
        (CampaignDMContentStore, ("resolve_source_health_statblock_targets", "_map_statblock")),
        (CampaignCombatPresetSourceResolver, ("overlay_source_health_fingerprints", "build_character_source_version",
            "_character_snapshot", "_load_dm_statblocks", "_load_systems_entries_for_source_health")),
        (CharacterStateStore, ("get_state", "_map_state", "list_reconciliation_protected_slugs")),
        (CharacterStateService, ("current_authority",)),
        (SystemsService, ("resolve_source_health_targets",)),
        (SystemsStore, ("resolve_source_health_targets", "_map_entry")),
        (SourceHealthService, ("build_report", "collect_in_snapshot", "_build_report", "_load_cursor_state",
                               "_report_window", "_read_character_epoch")),
        (SourceHealthBrowserCursorCodec, ("encode", "decode")),
    )
)
_SOURCE_HEALTH_ACCESS_PROVIDER = SystemsService.build_source_health_access_context
_SOURCE_HEALTH_ACCESS_CODE = _SOURCE_HEALTH_ACCESS_PROVIDER.__code__
_SOURCE_HEALTH_CHARACTER_SNAPSHOT = CharacterRepository._committed_character_snapshot
_SOURCE_HEALTH_CHARACTER_SNAPSHOT_CODE = _SOURCE_HEALTH_CHARACTER_SNAPSHOT.__code__
_SOURCE_HEALTH_CHARACTER_SNAPSHOT_BODY = _capture_function_recipe(_SOURCE_HEALTH_CHARACTER_SNAPSHOT.__wrapped__)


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
            "entry_type": str(data.get("custom_entry_type") or ("" if entry is not None else "rule")),
            "visibility": str(data.get("custom_entry_visibility") or ("" if entry is not None else "players")),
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


def xianxia_read_subpage_context(definition) -> dict[str, object] | None:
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



_SYSTEMS_MANAGEMENT_DM_RENDERER = _capture_function_recipe(build_dm_content_page_context)
_MANAGER_WIKI_BROWSER_PROVIDERS = tuple(
    (module, name, _capture_function_recipe(vars(module)[name]))
    for module, names in (
        (_systems_management_dm_routes, ("render_template", "list_campaign_page_files", "dm_player_wiki_search_text",
                                         "build_dm_player_wiki_page_summary",
                                         "can_manage_campaign_content", "can_manage_campaign_session",
                                         "can_manage_campaign_systems", "can_manage_campaign_dm_content")),
        (_manager_wiki_routes, ("render_template", "_get_repository", "_load_campaign", "_get_page_record",
                                "_build_dm_content_context", "get_campaign_page_file", "can_manage_campaign_content")),
    )
    for name in names
)
_MANAGER_WIKI_EDIT_RECORD = _manager_wiki_routes._get_edit_page_record
_MANAGER_WIKI_EDIT_BODY = _capture_function_recipe(_MANAGER_WIKI_EDIT_RECORD.__wrapped__)
_MANAGER_WIKI_RECOVERY_PROVIDERS = tuple(
    (name, _capture_function_recipe(vars(_manager_wiki_routes)[name]))
    for name in ("_render_wiki_edit_recovery", "can_access_campaign_scope", "can_manage_campaign_session", "flash", "make_response")
)
_VISIBILITY_RECOVERY_PROVIDERS = tuple(
    (name, _capture_function_recipe(globals()[name]))
    for name in ("can_manage_campaign_visibility", "get_current_user", "get_auth_store",
                 "build_default_campaign_visibility_by_scope", "campaign_control_visibility_row", "most_private_visibility")
)
_DOCUMENT_HELP_RENDERER = _capture_function_recipe(build_campaign_browser_help_context)
_DOCUMENT_MEDIA_SELECTOR = _capture_function_recipe(select_campaign_loading_image_urls)
_DOCUMENT_ASSET_RESOLVER = _capture_function_recipe(resolve_campaign_asset_file)
_GLOBAL_WIKI_PROVIDERS = tuple(
    (name, _capture_function_recipe(globals()[name]))
    for name in ("can_access_campaign_scope", "can_access_campaign_systems_entry", "campaign_systems_search_visibilities",
                 "get_current_user", "jsonify", "render_template")
)
_GLOBAL_WIKI_ROUTE_AUTH_PROVIDERS = tuple(
    (name, _capture_function_recipe(vars(_wiki_auth_module)[name]))
    for name in ("can_access_campaign_route_scope", "access_decision", "campaign_integrity_unavailable_response",
                 "abort", "redirect", "url_for")
)
_GLOBAL_WIKI_JSON = tuple(
    (name, _capture_function_recipe(getattr(DefaultJSONProvider, name)))
    for name in ("response", "_prepare_response_obj", "dumps", "default")
)
_GLOBAL_WIKI_PAGE_SEARCH = _capture_function_recipe(CampaignPageStore.search_page_records)
_GLOBAL_WIKI_PREVIEW_BODY = _capture_function_recipe(Repository.get_page_body_html)
_GLOBAL_WIKI_PREVIEW_RENDERERS = tuple(
    (name, _capture_function_recipe(vars(_wiki_repository_module)[name]))
    for name in ("load_page_content", "render_page_content", "render_campaign_page_markdown")
)
_GLOBAL_WIKI_ARTICLE_FILTER = _capture_function_recipe(wiki_article_html)
_SETUP_VIEW_NORMALIZER = _capture_function_recipe(normalize_combat_dm_view)
_DOCUMENT_NPC_RENDERER = _capture_function_recipe(_document_npc_routes.build_play_npc_context)
_DOCUMENT_PLAY_NAVIGATION = tuple((name, _capture_function_recipe(vars(_document_session_routes)[name]))
    for name in ("_play_allowed_views", "play_workspace_views", "play_shell_context"))
_SESSION_NAVIGATION_ROSTER = tuple((name, _capture_function_recipe(vars(CharacterRepository)[name]))
    for name in ("list_visible_characters", "list_characters"))
_SESSION_NAVIGATION_ASSIGNMENTS = tuple((name, _capture_function_recipe(vars(AuthStore)[name]))
    for name in ("list_character_assignments_for_user", "get_character_assignment"))
_SESSION_NAVIGATION_POLICY = tuple((name, _capture_function_recipe(globals()[name]))
    for name in ("get_owned_character_slugs", "has_session_mode_access", "can_access_campaign_scope", "get_campaign_role"))
_BROWSER_CHARACTER_ACCESS = tuple(
    (name, _capture_function_recipe(vars(_wiki_auth_module)[name]))
    for name in ("has_session_mode_access", "can_access_campaign_scope", "can_access_own_character",
                 "can_manage_campaign_session", "can_manage_campaign_content", "get_campaign_role",
                 "get_current_user", "get_auth_store")
)


def _ordinary_prepared_browser_access(app, repository):
    return (
        app.extensions.get("character_repository") is repository
        and ordinary_character_visibility_provider(repository)
        and all(globals().get(name) is vars(_wiki_auth_module).get(name)
                and _function_recipe_matches(recipe, globals().get(name))
                for name, recipe in _BROWSER_CHARACTER_ACCESS)
        and all(sys.modules.get(module_name) is module
                and _function_recipe_matches(recipe, vars(module).get(name))
                for module, module_name, name, recipe in _COMBAT_COMPATIBILITY_SOURCE_RECIPES
                if module is _combat_character_publication)
    )


_SESSION_DOCUMENT_PROJECTION = tuple((name, _capture_function_recipe(globals()[name]))
    for name in ("build_session_projection", "present_session_messages", "present_session_articles",
                 "present_session_record", "present_session_log_summaries"))
_SESSION_CHAT_ACTOR_INPUTS = tuple((name, _capture_function_recipe(globals()[name]))
    for name in ("get_current_user_preferences", "can_manage_campaign_session", "can_post_campaign_session_messages"))
_SESSION_ACTION_READS = tuple((kind, name, _capture_function_recipe(vars(kind)[name]))
    for kind in (CampaignSessionService, CampaignSessionStore)
    for name in ("get_active_session", "get_article", "get_live_revision"))
_SESSION_CLOSEOUT_AUTHORITY = tuple((name, _capture_function_recipe(globals()[name])) for name in (
    "can_manage_campaign_content", "can_manage_campaign_session", "can_access_campaign_scope",
    "can_manage_campaign_combat", "can_manage_campaign_dm_content", "supports_combat_tracker",
    "get_authenticated_user", "get_view_as_user", "get_current_auth_source",
))
_SESSION_CLOSEOUT_READS = tuple(
    (kind, tuple((name, _capture_function_recipe(getattr(kind, name))) for name in names))
    for kind, names in (
        (CampaignSessionCloseoutService, ("get_closeout", "list_summaries", "_authorize",
                                         "_parse_positive_int", "_validate_closeout_shape")),
        (CampaignSessionService, ("get_session_log",)),
        (CampaignSessionStore, ("get_session", "get_closeout", "list_closeout_summaries", "_map_session",
                                "_map_closeout", "_map_closeout_item", "_map_closeout_summary")),
    )
)
_NATIVE_SPELLCASTING_READS = tuple((name, _capture_function_recipe(globals()[name])) for name in (
    "build_dnd_character_read_shell_projection", "present_dnd_character_section",
    "build_character_mechanics_projection", "build_character_spell_management_context",
    "_list_campaign_enabled_entries", "_build_spell_catalog", "materialize_dnd_character_read_page_records",
))
_NATIVE_SPELLCASTING_DETAIL = _capture_function_recipe(_native_session_roster_presenter._present_character_detail)
_NATIVE_SPELLCASTING_READ_CONTEXT = selected_character_read_context
_SYSTEMS_MANAGEMENT_DM_READS = tuple(
    (kind, tuple((name, _capture_function_recipe(vars(kind)[name])) for name in names))
    for kind, names in (
        (CampaignDMContentService, ("count_statblocks", "count_condition_definitions")),
        (CampaignDMContentStore, ("count_statblocks", "count_condition_definitions")),
        (CampaignSessionService, ("count_staged_articles",)),
        (CampaignSessionStore, ("count_staged_articles",)),
    )
)
_SYSTEMS_DOCUMENT_AUTHORITY = tuple((name, _capture_function_recipe(globals()[name])) for name in (
    "can_access_campaign_scope", "can_access_campaign_systems_entry", "can_access_campaign_systems_source",
    "can_manage_campaign_systems", "can_manage_campaign_content", "can_manage_campaign_combat",
    "can_manage_campaign_dm_content", "get_campaign_role", "get_current_user",
))
_SYSTEMS_REVIEW_PROVIDERS = tuple(
    (kind, tuple((name, _capture_function_recipe(vars(kind)[name])) for name in methods))
    for kind, methods in (
        (MechanicsImpactPresenter, ("access_context", "present_queue", "load_review", "present_review")),
        (MechanicsImpactKernel, ("access_context", "_context", "list_queue_for_context", "review",
                                 "_list_affected_consumers_resolved", "_preview_resolved")),
        (MechanicsImpactCursorCodec, ("encode", "decode")),
        (CharacterRepository, ("list_source_health_consumers",)),
        (CampaignPageStore, ("list_source_health_mechanics_consumers",)),
        (CampaignCombatStore, ("list_source_health_consumers",)),
        (CampaignCombatPresetStore, ("list_source_health_consumers",)),
    )
)
_SYSTEMS_REVIEW_ROUTES = tuple((name, _capture_function_recipe(vars(_systems_document_routes)[name])) for name in (
    "_mechanics_presenter", "_mechanics_browser_admission", "_render_mechanics_browser_response",
    "parse_mechanics_impact_queue_query", "parse_mechanics_impact_detail_query", "render_changed_mechanics_review",
))
_SYSTEMS_DOCUMENT_ROUTE_PROVIDERS = tuple(
    (name, _capture_function_recipe(vars(_systems_document_routes)[name]))
    for name in ("_dependencies", "parse_source_category_page", "render_template")
)
_SYSTEMS_DOCUMENT_VIEWS = {
    name: (view, view.__code__, _capture_function_recipe(getattr(view, "__wrapped__", view)))
    for name in _systems_document_routes.SYSTEMS_DOCUMENT_ENDPOINTS
    for view in (vars(_systems_document_routes)[name],)
}


def create_app(*, database_path: Path | None = None) -> Flask:
    app = Flask(__name__)
    app.config.from_object(Config)
    if database_path is not None:
        app.config["DB_PATH"] = database_path
    validate_production_secret(app.config["APP_ENV"], app.config.get("SECRET_KEY"))
    app.jinja_env.filters["safe_rich_html"] = safe_rich_html
    app.jinja_env.filters["wiki_article_html"] = wiki_article_html
    app.jinja_env.filters["wiki_article_presentation"] = wiki_article_presentation
    app.jinja_env.filters["session_chat_entry_key"] = session_chat_entry_key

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
        from .committed_publication import session_closeout_read_request, session_management_action_request

        campaign = None
        if ((session_closeout_read_request(requested_campaign_slug) and native_closeout_manager_read())
                or session_management_action_request(requested_campaign_slug, {"campaign_session_closeout_open"})):
            if native_play_combat_campaign_repository():
                campaign = checked_campaign_facts(repository_store, requested_campaign_slug)
        if campaign is None:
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

    closeout_authorization_code = build_campaign_session_closeout_authorization_context.__code__
    campaign_session_closeout_service = CampaignSessionCloseoutService(
        campaign_session_store,
        auth_store,
        authorization_adapter=build_campaign_session_closeout_authorization_context,
    )

    def native_closeout_manager_read():
        from .auth import native_current_read_authority

        return (not app.url_default_functions and native_current_read_authority()
                and all(_function_recipe_matches(recipe, globals().get(name))
                        for name, recipe in _SESSION_CLOSEOUT_AUTHORITY)
                and campaign_session_closeout_service.store is campaign_session_store
                and campaign_session_service.store is campaign_session_store
                and campaign_session_closeout_service._authorization_adapter
                    is build_campaign_session_closeout_authorization_context
                and build_campaign_session_closeout_authorization_context.__code__ is closeout_authorization_code
                and all(type(provider) is kind
                        and not {"__getattr__", "__getattribute__"} & vars(kind).keys()
                        and all(name not in vars(provider) and _function_recipe_matches(recipe, getattr(kind, name, None))
                                for name, recipe in recipes)
                        for provider, (kind, recipes) in zip(
                            (campaign_session_closeout_service, campaign_session_service, campaign_session_store),
                            _SESSION_CLOSEOUT_READS, strict=True,
                        )))

    campaign_combat_service = CampaignCombatService(
        campaign_combat_store,
        character_repository,
        character_state_service,
        session_revision_callback=campaign_session_service.bump_live_state_revision,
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
        from .auth import native_current_read_authority
        from .committed_publication import active, encounter_setup_read_request

        campaign = (combat_table_campaign_facts(repository_store, requested_campaign_slug)
                    if native_play_combat_campaign_repository() else None)
        if (campaign is None and encounter_setup_read_request(requested_campaign_slug)
                and request.args.get("preset_mode") != "apply"
                and native_document_campaign_consumer()
                and get_repository is native_wiki_repository
                and app.extensions.get("repository_store") is repository_store):
            campaign = get_document_campaign(requested_campaign_slug)
        elif campaign is None:
            campaign = repository_store.get().get_campaign(requested_campaign_slug)
        actor = get_authenticated_user()
        authority_current = True
        if (has_request_context() and request.endpoint == "campaign_combat_preset_apply"
                and get_db().in_transaction and active() and native_current_read_authority()):
            clear_campaign_visibility_cache(requested_campaign_slug)
            authority_current = has_current_request_read_identity()
        return CampaignCombatPresetAuthorizationContext(
            campaign_slug=campaign.slug if campaign is not None else "",
            actor_user_id=actor.id if actor is not None else None,
            can_manage_combat=authority_current and can_manage_campaign_combat(requested_campaign_slug),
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
    committed_mirror_recovery = CommittedMirrorRecovery(app.config["CAMPAIGNS_DIR"])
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
    static_assets = StaticAssetVersions(app)
    register_request_lifecycle(
        app,
        committed_mirror_recovery=committed_mirror_recovery,
        player_wiki_reconciler=player_wiki_reconciler,
        static_assets=static_assets,
    )


    register_auth(app)
    register_admin(app)
    register_api(app)

    def _build_campaign_loading_media_urls(campaign_slug: str) -> list[str]:
        campaign_slug = str(campaign_slug or "").strip()
        if not campaign_slug:
            return []

        from .committed_publication import (
            character_authoring_post_request, character_browser_campaign_request,
            document_campaign_request, encounter_setup_read_request,
        )

        if character_browser_campaign_request(campaign_slug) or character_authoring_post_request(campaign_slug):
            campaign = get_character_browser_campaign(campaign_slug, linked=False)
        elif (document_campaign_request(campaign_slug) and get_campaign_asset_file is native_loading_asset_file
              and (not encounter_setup_read_request(campaign_slug) or native_document_campaign_consumer())
              and _function_recipe_matches(_DOCUMENT_MEDIA_SELECTOR, select_campaign_loading_image_urls)
              and _function_recipe_matches(_DOCUMENT_ASSET_RESOLVER, resolve_campaign_asset_file)):
            campaign = get_document_campaign(campaign_slug, with_pages=True)
        else:
            campaign = get_systems_browser_campaign(campaign_slug)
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


    def get_repository() -> Repository:
        return repository_store.get()

    native_wiki_repository = get_repository

    def get_systems_browser_campaign(campaign_slug: str):
        if (get_repository is native_wiki_repository
                and app.extensions.get("repository_store") is repository_store):
            return repository_store.get_systems_browser_campaign(campaign_slug)
        return get_repository().get_campaign(campaign_slug)

    def get_character_browser_campaign(campaign_slug: str, *, linked: bool = True):
        if (get_repository is native_wiki_repository
                and app.extensions.get("repository_store") is repository_store):
            return repository_store.get_character_browser_campaign(campaign_slug, linked=linked)
        return get_repository().get_campaign(campaign_slug)

    def get_document_campaign(campaign_slug: str, *, with_pages=False, linked=False):
        if (get_repository is native_wiki_repository
                and app.extensions.get("repository_store") is repository_store):
            return repository_store.get_document_campaign(campaign_slug, with_pages=with_pages, linked=linked)
        return get_repository().get_campaign(campaign_slug)

    def get_campaign_page_store() -> CampaignPageStore:
        return campaign_page_store

    def list_builder_campaign_page_records(campaign_slug: str, campaign, *, page_store=None) -> list[object]:
        return list_builder_campaign_page_records_for_store(
            get_campaign_page_store() if page_store is None else page_store,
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

    from .committed_publication import (
        active as committed_source_active, read_snapshot as source_health_read_snapshot,
        reuse_source_health_activation,
    )

    def source_health_stock_read():
        return (has_request_context() and request.endpoint == "campaign_source_health_view"
                and request.method in {"GET", "HEAD"} and committed_source_active())

    @source_health_read_snapshot
    def in_source_health_read(callback, campaign_slug, *, require_native=False, **kwargs):
        with reuse_source_health_activation(campaign_slug) as pinned:
            with reuse_committed_campaign_facts(repository_store, campaign_slug) as native:
                if require_native and not (pinned and native):
                    return None
                return callback(campaign_slug, **kwargs)

    def project_source_health_access(campaign_slug: str, campaign):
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

    def build_source_health_access_context(campaign_slug: str):
        campaign = (repository_store.get_campaign_access_facts(campaign_slug)
                    if source_health_stock_read() else get_repository().get_campaign(campaign_slug))
        return project_source_health_access(campaign_slug, campaign)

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
    source_health_inventory = tuple(source_health_service._adapters_by_id.items())
    source_health_callbacks = (source_health_service._authorize, source_health_service._resolver,
        source_health_service._character_resolver, source_health_service._character_fingerprint_resolver,
        source_health_service._fingerprint_resolver, source_health_service._character_epoch_reader)
    preset_health_sources = (
        "character_authority_provider", "_dm_statblock_batch_loader", "_systems_entry_batch_loader",
        "character_repository", "dm_content_service", "systems_service",
    )
    native_preset_health_sources = tuple(getattr(campaign_combat_preset_source_resolver, name)
                                         for name in preset_health_sources)

    def source_health_native_collection():
        current_callbacks = (source_health_service._authorize, source_health_service._resolver,
            source_health_service._character_resolver, source_health_service._character_fingerprint_resolver,
            source_health_service._fingerprint_resolver, source_health_service._character_epoch_reader)
        adapters = source_health_service._adapters_by_id
        return (
            type(adapters) is dict and len(adapters) == len(source_health_inventory)
            and all(adapters.get(name) is provider for name, provider in source_health_inventory)
            and all(current is ordinary for current, ordinary in zip(current_callbacks, source_health_callbacks, strict=True))
            and source_health_service._cursor_codec is source_health_browser_cursor_codec
            and character_repository.state_store is character_state_store
            and "_committed_character_snapshot" not in vars(character_repository)
            and vars(CharacterRepository).get("_committed_character_snapshot") is _SOURCE_HEALTH_CHARACTER_SNAPSHOT
            and _SOURCE_HEALTH_CHARACTER_SNAPSHOT.__code__ is _SOURCE_HEALTH_CHARACTER_SNAPSHOT_CODE
            and _function_recipe_matches(_SOURCE_HEALTH_CHARACTER_SNAPSHOT_BODY,
                _SOURCE_HEALTH_CHARACTER_SNAPSHOT.__closure__[0].cell_contents)
            and character_state_service.state_store is character_state_store
            and character_state_service.authority_provider is current_character_numeric_authority
            and campaign_dm_content_service.store is campaign_dm_content_store
            and systems_service.store is systems_store
            and all(getattr(campaign_combat_preset_source_resolver, name) is provider
                    for name, provider in zip(preset_health_sources, native_preset_health_sources, strict=True))
            and "build_source_health_access_context" not in vars(systems_service)
            and vars(SystemsService).get("build_source_health_access_context") is _SOURCE_HEALTH_ACCESS_PROVIDER
            and _SOURCE_HEALTH_ACCESS_PROVIDER.__code__ is _SOURCE_HEALTH_ACCESS_CODE
            and all(
                type(receiver) is kind
                and all(name not in vars(receiver) and _function_recipe_matches(recipe, vars(kind).get(name))
                        for name, recipe in methods)
                for receiver, (kind, methods) in zip((character_repository, campaign_page_store,
                    campaign_combat_store, campaign_combat_preset_store, campaign_dm_content_store,
                    campaign_combat_preset_source_resolver, character_state_store, character_state_service,
                    systems_service, systems_store, source_health_service, source_health_browser_cursor_codec),
                    _SOURCE_HEALTH_COLLECTION_METHODS, strict=True)
            )
        )

    def read_source_health_snapshot_context(campaign_slug: str):
        facts = repository_store.get_campaign_access_facts(campaign_slug)
        return build_source_health_snapshot_context(campaign_slug, facts)

    def build_source_health_snapshot_context(campaign_slug: str, campaign):
        # The middleware identity is request-local. Re-read the narrow account
        # and membership rows so collection cannot publish after access loss.
        real = get_authenticated_user()
        effective = get_current_user()
        viewed = get_view_as_user()
        if real is None or effective is None or campaign is None or not has_current_request_read_identity():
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
        access = project_source_health_access(campaign_slug, campaign)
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

    def authorize_source_health_snapshot(campaign_slug: str):
        if source_health_stock_read():
            return in_source_health_read(read_source_health_snapshot_context, campaign_slug)
        campaign = get_repository().get_campaign(campaign_slug)
        return build_source_health_snapshot_context(campaign_slug, campaign)

    def build_source_health_report(campaign_slug: str, *, continuation: str):
        if source_health_stock_read():
            return in_source_health_read(source_health_service.build_report, campaign_slug, continuation=continuation)
        return source_health_service.build_report(campaign_slug, continuation=continuation)

    def collect_source_health_reports(campaign_slug, build_report, read_pages):
        from .committed_publication import _snapshot_connection_supported
        from .db import get_db

        if (build_report is not build_source_health_report or not source_health_stock_read()
                or not source_health_native_collection()):
            return read_pages(build_report), None
        connection = get_db()
        if connection.in_transaction or not _snapshot_connection_supported(connection):
            return read_pages(build_report), None
        version = connection.execute("PRAGMA main.data_version").fetchone()[0]
        changes = connection.total_changes

        def source_current():
            return (get_db() is connection and not connection.in_transaction
                    and _snapshot_connection_supported(connection) and connection.total_changes == changes
                    and connection.execute("PRAGMA main.data_version").fetchone()[0] == version)

        def collect_pinned(slug):
            if get_db() is not connection:
                raise SourceHealthSnapshotUnavailable()
            return source_health_service.collect_in_snapshot(slug, read_pages)

        rows = in_source_health_read(collect_pinned, campaign_slug, require_native=True)
        if rows is None:
            return read_pages(build_report), None
        return rows, source_current

    source_health_snapshot_service = SourceHealthSnapshotService(
        signing_key=hmac.new(
            str(app.config["SECRET_KEY"]).encode("utf-8"),
            b"campaign-player-wiki/source-health-snapshot/v1", hashlib.sha256,
        ).digest(),
        authorize=authorize_source_health_snapshot,
        build_report=build_source_health_report,
        validate_continuation=source_health_browser_cursor_codec.decode_for_campaign,
        query_count=lambda: int(get_db_query_metrics()["query_count"]),
        character_epoch_reader=character_repository.source_health_inventory_epoch,
        read_collection=collect_source_health_reports,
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
        saved_encounters_url = (
            url_for(
                "campaign_combat_dm_view",
                campaign_slug=campaign.slug,
                view="controls",
                _anchor="saved-encounters",
            )
            if presented_report["findings"]
            and supports_combat_tracker(campaign.system)
            and can_manage_campaign_combat(campaign.slug)
            else None
        )
        response = make_response(
            render_template(
                "source_health.html",
                campaign=campaign,
                report=presented_report,
                saved_encounters_url=saved_encounters_url,
                can_manage_source_policy=(bool(presented_report["findings"])
                                          and can_manage_campaign_systems(campaign.slug)),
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

    native_loading_asset_file = get_campaign_asset_file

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

    def campaign_global_search_copy(campaign_slug: str) -> dict[str, str]:
        can_search_wiki = can_access_campaign_scope(campaign_slug, "wiki")
        can_search_systems = can_access_campaign_scope(campaign_slug, "systems")
        if can_search_wiki and can_search_systems:
            target = "wiki or Systems"
            empty_message = "No matches. Try a different title or keyword."
        elif can_search_wiki:
            target = "the Wiki" if get_current_user() else "the public wiki"
            empty_message = f"No matches in {target}."
        elif can_search_systems:
            target = "Systems"
            empty_message = "No matches in Systems."
        else:
            unavailable = "Search is unavailable with your current access."
            return {"label": "", "short_message": unavailable, "empty_message": unavailable}
        return {
            "label": f"Search {target}",
            "short_message": f"Enter at least 2 characters to search {target}.",
            "empty_message": empty_message,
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
            page_matches = public_wiki_search_matches(campaign, normalized_query, limit=max(limit, 1))
            if page_matches is None:
                page_records = get_campaign_page_store().search_page_records(
                    campaign.slug, normalized_query, limit=max(limit, 1), include_body=False,
                    current_session=campaign.current_session,
                )
                page_matches = ((record.page_ref, record.page) for record in page_records)
            for page_ref, page in page_matches:
                if not campaign.is_page_visible(page):
                    continue
                context_parts = [page.section]
                if page.subsection:
                    context_parts.append(page.subsection)
                subtitle = " / ".join(part for part in context_parts if part)
                results.append(
                    {
                        "result_id": f"wiki:{page_ref}",
                        "kind": "wiki",
                        "kind_label": "Wiki",
                        "title": page.title,
                        "subtitle": subtitle,
                        "select_label": (
                            f"{page.title} - Wiki - {subtitle}"
                            if subtitle
                            else f"{page.title} - Wiki"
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
            campaign = get_character_browser_campaign(campaign_slug)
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

    def native_document_campaign_consumer():
        if request.endpoint == "campaign_help_view":
            return _function_recipe_matches(_DOCUMENT_HELP_RENDERER, build_campaign_browser_help_context)
        if request.endpoint in {"campaign_combat_dm_view", "campaign_combat_dm_live_state"}:
            dependencies = app.extensions.get("combat_route_dependencies")
            return (getattr(dependencies, "normalize_combat_dm_view", None) is normalize_combat_dm_view
                    and _function_recipe_matches(_SETUP_VIEW_NORMALIZER, normalize_combat_dm_view)
                    and getattr(dependencies, "require_supported_combat_system", None) is require_supported_combat_system
                    and getattr(dependencies, "build_campaign_combat_page_context", None) is build_campaign_combat_page_context
                    and getattr(dependencies, "build_campaign_combat_dm_live_state", None) is build_campaign_combat_dm_live_state)
        if request.endpoint != "campaign_play_view":
            return True
        return (all(_function_recipe_matches(recipe, vars(_document_session_routes).get(name))
                    for name, recipe in _DOCUMENT_PLAY_NAVIGATION)
                and (request.args.get("view") != "npcs"
                     or _function_recipe_matches(_DOCUMENT_NPC_RENDERER, _document_npc_routes.build_play_npc_context)))

    app.extensions["_native_encounter_setup_consumer"] = native_document_campaign_consumer

    def load_campaign_context(campaign_slug: str):
        from .committed_publication import (
            character_authoring_post_request, character_browser_campaign_request, document_campaign_request,
            session_management_action_request,
        )

        if character_browser_campaign_request(campaign_slug) or character_authoring_post_request(campaign_slug):
            campaign = get_character_browser_campaign(campaign_slug)
        elif document_campaign_request(campaign_slug) and native_document_campaign_consumer():
            linked = (request.endpoint in {"campaign_session_view", "campaign_session_dm_view"}
                      or session_management_action_request(campaign_slug))
            if request.endpoint == "campaign_play_view":
                pane = request.args.get("view")
                linked = pane in {None, "", "session"} or (pane == "npcs" and any(
                    name in request.args for name in ("statblock", "monster", "combatant")
                ))
            campaign = get_document_campaign(campaign_slug, linked=linked)
        else:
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
            "delete_review_category": (
                character_delete_review_category(campaign_slug, character_slug, user.id)
                if can_delete_character and user is not None else None
            ),
            "current_user_is_owner": bool(user and assignment and assignment.user_id == user.id),
            "player_choices": player_choices,
        }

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
        return list_character_source_page_records(
            get_campaign_page_store(), campaign_slug, campaign,
            visible_page_reader=list_visible_character_page_records_for_store,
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
            project_systems = phase.systems_view() if phase is not None else (
                systems if systems is not unsupplied else get_systems_service()
            )
            if phase is not None:
                sections = None
                if (phase.purpose == "ordinary-state-action" and has_request_context()
                        and request.endpoint in {"character_session_notes", "character_session_vitals"}):
                    # The numeric recipe keeps these sections and blank legacy
                    # sections. The phase still observes the full page basis.
                    sections = {CAMPAIGN_MECHANICS_SECTION, CAMPAIGN_ITEMS_SECTION, "Spells", ""}
                page_records = phase.character_pages(sections=sections)
            elif page_store is not unsupplied:
                page_records = list_visible_character_page_records_for_store(
                    page_store, campaign.slug, campaign, include_body=True, excluded_sections={"Sessions"},
                )
            else:
                page_records = list_visible_character_page_records(campaign.slug, campaign)
            projection = build_character_numeric_projection(
                campaign=campaign,
                definition=definition,
                state=state,
                state_revision=state_revision,
                systems_service=project_systems,
                campaign_page_records=page_records,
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
        from contextlib import nullcontext
        from .character_request_context import _checked_hp_bindings, has_state_action_observation
        from .committed_publication import active, combat_read_proof, reuse_combat_character_projection
        from .db import get_db
        from .play_combat_read import is_play_combat_board_action
        from .repository_store import _stock_wiki_graph_providers

        if not active():
            return None
        campaign_slug = record.definition.campaign_slug
        character_slug = record.definition.character_slug
        current = character_repository.get_combat_seed_character(campaign_slug, character_slug)

        def load_authority_campaign():
            campaign = repository_store.get().get_campaign(campaign_slug)
            if campaign is None:
                raise ValueError("Character numeric authority is unavailable.")
            return campaign

        native_advance = (has_request_context() and request.endpoint == "campaign_combat_advance_turn"
                          and _checked_hp_bindings(character_state_service,
                                                  app.extensions.get("_native_checked_hp_authority_recipe")))
        observe = (native_advance and is_play_combat_board_action()
                   and not has_state_action_observation(character_state_service))
        lazy_campaign = observe and native_play_combat_campaign_repository() and _stock_wiki_graph_providers()
        campaign = None if lazy_campaign else load_authority_campaign()
        if current is None:
            raise ValueError("Character numeric authority is unavailable.")
        if (current.state_record.revision != record.state_record.revision
                or current.state_record.state != record.state_record.state
                or current.definition.to_dict() != record.definition.to_dict()):
            raise ValueError("Character changed before this state action. Refresh and try again.")
        def build_authority():
            return prospective_character_numeric_authority(
                campaign if campaign is not None else load_authority_campaign(),
                current.definition, current.state_record.state,
                current.state_record.revision, state_action_record=current,
            )

        proof = nullcontext()
        snapshot = None
        if native_advance:
            connection = get_db()
            if observe:
                from .combat_observation_cache import before_combat_read

                snapshot = before_combat_read(connection)
            proof = combat_read_proof(connection, snapshot, reserved=True)
        with proof:
            if snapshot is not None and active():
                return reuse_combat_character_projection(
                    current, build_authority, source_is_native=play_combat_poll_sources_native,
                )
            return build_authority()


    def native_play_combat_character_inputs(connection, repository, service):
        from .character_request_context import _checked_hp_bindings
        from .committed_publication import _snapshot_connection_supported

        return (repository is character_repository
                and repository.state_store is character_state_store
                and type(character_state_store) is CharacterStateStore
                and all(name not in vars(character_state_store)
                        and _function_recipe_matches(recipe, vars(CharacterStateStore).get(name))
                        for name, recipe in _NATIVE_PLAY_STATE_READ_RECIPES)
                and _snapshot_connection_supported(connection)
                and _checked_hp_bindings(service, checked_hp_recipe))

    def native_play_combat_campaign_repository():
        from .repository_store import _ordinary_wiki_store

        return (get_repository is native_wiki_repository
                and app.extensions.get("repository_store") is repository_store
                and _ordinary_wiki_store(repository_store))

    def load_play_combat_character_pair(connection, campaign_slug, character_slug, *, linked):
        """Load one Character and its numeric authority inside the Play read."""
        from .character_source_reads import SourceReadConflict
        from .committed_publication import active, reuse_combat_character_projection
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
        if (not native_play_combat_character_inputs(connection, repository, service)
                or (linked and ("get_committed_play_combat_seed_character" in vars(repository)
                    or not _function_recipe_matches(_NATIVE_PLAY_LINKED_SEED_RECIPE,
                        vars(CharacterRepository).get("get_committed_play_combat_seed_character"))))
                or not is_dnd_5e_system(record.definition.system)):
            return record, service.current_authority(record)
        if not active(connection):
            raise SourceReadConflict("Play Character lost committed source authority.")

        if linked and play_combat_poll_sources_native(connection, linked=True):
            from .character_combat_facts import read_linked_display

            display = read_linked_display(connection, record)
            if display is not None:
                return record, display

        def load_authority_campaign():
            campaign = repository_store.get().get_campaign(campaign_slug)
            if campaign is None:
                raise ValueError("Character numeric authority is unavailable.")
            return campaign

        # Configured providers still own their campaign lookup on every read.
        campaign = None if not linked and native_play_combat_campaign_repository() else load_authority_campaign()

        def build_authority():
            value = prospective_character_numeric_authority(
                campaign if campaign is not None else load_authority_campaign(),
                record.definition, record.state_record.state,
                record.state_record.revision, state_action_record=record,
            )
            if (value is None or value.state_revision != record.state_record.revision
                    or not getattr(value, "identity", "")):
                raise ValueError("Character numeric authority changed. Refresh before saving.")
            return value

        authority = build_authority() if linked else reuse_combat_character_projection(
            record, build_authority, source_is_native=play_combat_poll_sources_native,
        )
        return record, authority

    play_combat_pair_body = load_play_combat_character_pair.__code__

    def play_combat_poll_sources_native(connection, *, linked=False):
        from .committed_character_publication import _can_reuse_verified_pair
        from .committed_publication import COMBAT_COMPATIBILITY_ROSTER_READS, encounter_setup_read_request

        if (app.extensions.get("_play_combat_poll_sources_native") is not play_combat_poll_sources_native
                or app.extensions.get("_play_combat_character_read_pair") is not load_play_combat_character_pair
                or load_play_combat_character_pair.__code__ is not play_combat_pair_body
                or not native_play_combat_character_inputs(
                    connection, app.extensions["character_repository"], app.extensions["character_state_service"])
                or not native_play_combat_campaign_repository()
                or not _can_reuse_verified_pair(connection)):
            return False
        if not linked and (not has_request_context() or (request.endpoint not in COMBAT_COMPATIBILITY_ROSTER_READS
                and not encounter_setup_read_request((request.view_args or {}).get("campaign_slug")))):
            return True

        return (all(sys.modules.get(module_name) is module
                    and _function_recipe_matches(recipe, vars(module).get(name))
                    for module, module_name, name, recipe in _COMBAT_COMPATIBILITY_SOURCE_RECIPES)
                and _combat_rules_settings.ordinary_rules_binding()
                and systems_service.repository_store is repository_store
                and _combat_numeric_projection._ordinary_linked_numeric_catalog(systems_service)
                and native_character_page_source_reader(
                    get_campaign_page_store(), source_reader=list_character_source_page_records,
                    visible_reader=list_visible_character_page_records_for_store))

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
         get_systems_service, get_campaign_page_store, list_visible_character_page_records,
         list_character_source_page_records),
        ((character_repository, CharacterRepository,
          ("get_combat_seed_character", "_load_character", "is_character_visible")),
         (repository_store, RepositoryStore, ("get", "refresh_from_database"))),
        systems_service=systems_service, page_store=campaign_page_store,
        native_provider_methods=_NATIVE_CHECKED_HP_PROVIDER_METHODS,
    )
    app.extensions["_native_checked_hp_authority_recipe"] = checked_hp_recipe
    app.extensions["_play_combat_character_read_pair"] = load_play_combat_character_pair
    app.extensions["_play_combat_poll_sources_native"] = play_combat_poll_sources_native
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
        equipment_read_phase=None,
    ) -> dict[str, object]:
        from .committed_publication import active

        page_store = get_campaign_page_store()
        if active():
            from .campaign_page_store import ordinary_equipment_page_phase

            if (ordinary_equipment_page_phase(equipment_read_phase, campaign_slug)
                    and CHARACTER_ITEMS_SECTION == CAMPAIGN_ITEMS_SECTION
                    and _function_recipe_matches(_NATIVE_CHARACTER_ITEM_CATALOG, build_shared_character_item_catalog)):
                current_records = equipment_read_phase.page_records(
                    include_body=True, sections={CHARACTER_ITEMS_SECTION},
                )
            else:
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
        page_store=None,
    ):
        """Use the shared current read projection while retaining raw custody."""
        from .committed_publication import active
        from .character_spell_grants import has_native_grants
        if not active() and not has_native_grants(record.definition):
            return {"definition": record.definition, "spell_metric_presentations": {}, "source_authority": None}
        if page_store is None:
            pages = list_visible_character_page_records(campaign_slug, campaign)
        else:
            pages = list_character_source_page_records(
                page_store, campaign_slug, campaign,
                visible_page_reader=list_visible_character_page_records_for_store,
            )
        projection = build_character_mechanics_projection(
            campaign=campaign,
            definition=record.definition,
            state=record.state_record.state or {},
            state_revision=record.state_record.revision,
            systems_service=systems_service or get_systems_service(),
            campaign_page_records=pages,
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

    def build_character_spell_manager_display(
        campaign_slug: str,
        campaign,
        record,
        *,
        spell_catalog: dict[str, object] | None = None,
        selected_class_rows: list[dict[str, object]] | None = None,
        systems_service=None,
        page_store=None,
    ) -> dict[str, object] | None:
        management_projection = character_spell_management_projection(
            campaign_slug, campaign, record, systems_service=systems_service, page_store=page_store,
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

        return {**manager, "sections": sections}

    def build_character_spell_manager_context(
        campaign_slug: str, campaign, record, *, spell_catalog=None, selected_class_rows=None,
        systems_service=None, page_store=None,
    ) -> dict[str, object] | None:
        manager = build_character_spell_manager_display(
            campaign_slug, campaign, record, spell_catalog=spell_catalog,
            selected_class_rows=selected_class_rows, systems_service=systems_service, page_store=page_store,
        )
        if manager is not None:
            manager.update(character_spell_manager_action_urls(campaign_slug, record.definition.character_slug))
        return manager

    app.extensions["prepared_character_spell_manager_builder"] = build_character_spell_manager_display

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

    def build_character_portrait_display(campaign, definition) -> dict[str, str] | None:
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
            "alt": str(portrait["alt_text"]),
            "caption": str(portrait["caption"]),
        }

    def build_character_portrait_context(campaign, definition) -> dict[str, str] | None:
        portrait = build_character_portrait_display(campaign, definition)
        if portrait is not None:
            portrait["url"] = character_portrait_url(campaign.slug, definition.character_slug)
        return portrait

    app.extensions["prepared_character_portrait_builder"] = build_character_portrait_display
    _STANDALONE_PORTRAIT_PROVIDERS[app] = (build_character_portrait_display, build_character_portrait_display.__code__)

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
        after_rest: bool = False,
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
                after_rest=after_rest,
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
            xianxia_read=xianxia_read_subpage_context(record.definition),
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
        after_rest: bool = False,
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
            xianxia_read=xianxia_read_subpage_context(record.definition),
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
        if after_rest:
            route_values["refresh_after_rest"] = "1"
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
            statblock_query = (
                request.args.get("statblock_q", "").strip()
                if normalized_subpage == "statblocks" and has_request_context()
                and request.endpoint == "campaign_dm_content_update_statblock"
                else ""
            )
            return redirect(
                url_for(
                    "campaign_dm_content_subpage_view",
                    campaign_slug=campaign_slug,
                    dm_content_subpage=normalized_subpage,
                    article_mode=article_mode or None,
                    statblock_q=statblock_query or None,
                    _anchor="dm-content-statblocks" if statblock_query else anchor,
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
    ):
        response = jsonify(payload)
        return attach_live_response_diagnostics(
            response,
            view_name=view_name,
            changed=changed,
            live_revision=live_revision,
            state_check_ms=state_check_ms,
            render_ms=render_ms,
        )

    def build_combat_live_metadata(
        campaign_slug: str,
        combat_subpage: str,
        *,
        selected_combatant_id: int | None = None,
        combat_dm_view: str | None = None,
    ) -> dict[str, object]:
        combat_service = get_campaign_combat_service()
        observation = observe_combat_roster(campaign_slug, combat_service)
        if selected_combatant_id is None:
            selected_combatant_id = parse_requested_combatant_id()
        can_manage_combat = can_manage_campaign_combat(campaign_slug)
        owned_character_slugs = (
            frozenset() if can_manage_combat else frozenset(get_owned_character_slugs(campaign_slug))
        )
        return {
            "combat_observation": observation,
            "live_revision": observation.tracker.revision,
            "owned_character_slugs": owned_character_slugs,
            "live_view_token": build_shared_combat_live_view_token(
                campaign_slug,
                combat_subpage,
                selected_combatant_id=selected_combatant_id,
                combat_dm_view=combat_dm_view,
                can_manage_combat=can_manage_combat,
                owned_character_slugs=owned_character_slugs,
                normalize_combat_dm_view=normalize_combat_dm_view,
                combat_source_token=observation.source_token,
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
        return parse_session_expected_revision(request.form.get("expected_revision", ""))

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

    def list_session_accessible_character_records(campaign_slug: str, *, narrow_navigation=False,
                                                  character_slugs: set[str] | None = None):
        repository = get_character_repository()
        store = get_auth_store() if narrow_navigation else None
        if character_slugs is not None:
            records = repository.list_visible_characters(
                campaign_slug, omit_held=True, character_slugs=character_slugs,
            )
        elif (narrow_navigation and get_campaign_role(campaign_slug) == "player"
                and type(repository) is CharacterRepository and type(store) is AuthStore
                and all(name not in vars(repository) and _function_recipe_matches(recipe, vars(CharacterRepository).get(name))
                        for name, recipe in _SESSION_NAVIGATION_ROSTER)
                and all(name not in vars(store) and _function_recipe_matches(recipe, vars(AuthStore).get(name))
                        for name, recipe in _SESSION_NAVIGATION_ASSIGNMENTS)
                and all(_function_recipe_matches(recipe, globals().get(name))
                        for name, recipe in _SESSION_NAVIGATION_POLICY)
                and committed_source_active()):
            records = repository.list_visible_characters(
                campaign_slug, omit_held=True, character_slugs=get_owned_character_slugs(campaign_slug),
            )
        else:
            records = repository.list_visible_characters(campaign_slug, omit_held=True)
        return [
            record
            for record in records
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

    def require_supported_combat_system(campaign_slug: str):
        campaign = (combat_table_campaign_facts(repository_store, campaign_slug)
                    if native_play_combat_campaign_repository() else None)
        if campaign is None:
            campaign = load_campaign_context(campaign_slug)
        if not supports_combat_tracker(campaign.system):
            flash(
                f"Combat tracker support for {campaign.system or 'this system'} is not available yet.",
                "error",
            )
            return None
        return campaign

    def supports_compact_play_advance(campaign_slug, check_ruleset):
        if check_ruleset is not require_supported_combat_system or not native_play_combat_campaign_repository():
            return False
        campaign = repository_store.get_compact_advance_campaign(campaign_slug)
        return campaign is not None and supports_combat_tracker(campaign.system)

    app.extensions["_supports_compact_play_advance"] = supports_compact_play_advance

    def can_check_play_poll_campaign_in_snapshot(check_ruleset):
        return (check_ruleset is require_supported_combat_system
                and native_play_combat_campaign_repository() and committed_source_active())

    app.extensions["_can_check_play_poll_campaign_in_snapshot"] = can_check_play_poll_campaign_in_snapshot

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
        recovery_draft_incomplete: bool = False,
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
        form_drafts_incomplete = recovery_draft_incomplete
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
        # Recheck access before choosing a current comparison or draft-only
        # recovery for requests using the prepared Notes writer.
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
        if getattr(g, "character_note_conflict", False):
            return None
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
        from .prepared_character_reader import PreparedDisplayUnavailable, build_character_context
        from .prepared_character_live import LiveOverlayUnavailable
        try:
            prepared_context = build_character_context(campaign_slug, character_slug,
                enabled=(participating_request(campaign_slug)
                    and (request.values.get("page", "").strip().lower() != "inventory"
                         or _native_full_inventory_manager_builder(app) is not None)
                    and _ordinary_standalone_profile_display()
                    and _ordinary_prepared_browser_access(app, get_character_repository())
                    and (request.args.get("page", "").strip().lower() != "portrait"
                         or ordinary_profile_portrait_provider(app, app.extensions.get("prepared_character_portrait_builder")))),
                force_session_mode=force_session_mode, status_code=status_code,
                protected_conflict=protected_conflict, notes_draft=notes_draft,
                physical_description_draft=physical_description_draft,
                background_draft=background_draft,
                build_controls=(build_character_controls_context
                    if request.args.get("page", "").strip().lower() == "controls" and get_auth_store() is auth_store else None))
        except (PreparedDisplayUnavailable, LiveOverlayUnavailable):
            prepared_context = None
        if prepared_context is not None:
            return render_character_read_response(status_code, quick_fragment_eligible=True, **prepared_context)
        campaign, record = load_character_context(campaign_slug, character_slug)
        if not campaign_supports_character_read_routes(campaign):
            abort(404)
        native_character_tools_supported = campaign_supports_native_character_tools(campaign)
        dnd5e_spellcasting_tools_supported = campaign_supports_dnd5e_character_spellcasting_tools(campaign)
        has_sheet_access = (
            has_session_mode_access(campaign_slug, character_slug)
            and campaign_supports_character_session_routes(campaign)
        )
        mechanics_paused = character_mechanics_paused(campaign.system)
        can_use_session_mode = has_sheet_access and not mechanics_paused
        can_manage_character = can_manage_campaign_session(campaign_slug)
        requested_mode = request.values.get("mode", "").strip().lower()
        requested_session_mode = requested_mode == "session"
        requested_character_subpage = request.values.get("page", "").strip().lower()
        scoped_dnd_read = bool(
            is_dnd_5e_system(getattr(campaign, "system", ""))
            and is_dnd_5e_system(getattr(record.definition, "system", ""))
        )
        from .committed_publication import character_browser_campaign_request, character_equipment_read_request
        from .systems_access import _uses_native_index_providers

        selected_systems_service = get_systems_service()
        selected_page_store = get_campaign_page_store()
        selected_section_read = (
            requested_character_subpage in {"equipment", "features", "notes"}
            and request.endpoint == "character_read_view"
            and character_browser_campaign_request(campaign_slug)
        )
        spellcasting_read = (scoped_dnd_read and dnd5e_spellcasting_tools_supported
            and requested_character_subpage == "spellcasting" and request.endpoint == "character_read_view"
            and character_browser_campaign_request(campaign_slug)
            and selected_character_read_context is _NATIVE_SPELLCASTING_READ_CONTEXT
            and all(_function_recipe_matches(recipe, globals().get(name)) for name, recipe in _NATIVE_SPELLCASTING_READS)
            and _function_recipe_matches(_NATIVE_SPELLCASTING_DETAIL, _native_session_roster_presenter._present_character_detail)
            and _uses_native_index_providers(selected_systems_service)
            and native_character_page_source_reader(
                selected_page_store, source_reader=list_character_source_page_records,
                visible_reader=list_visible_character_page_records_for_store,
            ))
        with native_notes_shell_observation() as notes_shell, selected_character_read_context(
            record, campaign=campaign, systems_service=selected_systems_service,
            page_store=selected_page_store,
            enabled=(scoped_dnd_read and (requested_character_subpage in {"", "quick", "inventory"}
                or selected_section_read or spellcasting_read)
                and request.method in {"GET", "HEAD"} and status_code == 200
                and not protected_conflict and notes_draft is None
                and physical_description_draft is None and background_draft is None
                and request.values.get("confirm_rest", "").strip().lower() not in {"short", "long"}),
            require_seeded_catalog=spellcasting_read,
            **({"retry_on_basis_change": True} if request.endpoint == "character_read_view"
                and selected_character_read_context is _NATIVE_SPELLCASTING_READ_CONTEXT else {}),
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
                has_sheet_access and campaign_supports_character_controls_routes(campaign)
            )
            shell_projection: dict[str, object] = {}
            include_spellcasting_subpage = False
            available_character_subpages: dict[str, str] = {}
            character_subpage = ""
            xianxia_navigation = xianxia_read_subpage_context(record.definition)
            if xianxia_navigation is not None:
                available_character_subpages = get_character_read_subpage_labels(
                    include_controls=include_controls_subpage, xianxia_read=xianxia_navigation,
                )
                character_subpage = normalize_character_read_subpage(
                    requested_character_subpage,
                    include_controls=include_controls_subpage, xianxia_read=xianxia_navigation,
                )
            elif scoped_dnd_read:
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
                    if requested_character_subpage == "notes":
                        return build_native_notes_read_shell(
                            campaign, record, systems_service=read_systems_service, page_store=read_page_store,
                            campaign_page_records=shell_campaign_page_records,
                            effective_visibility=character_read_effective_visibility,
                            build_shell=build_dnd_character_read_shell_projection, staged=notes_shell,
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
                        from .character_source_reads import phase_of

                        phase = None
                        if (character_equipment_read_request(campaign_slug)
                                and native_character_page_source_reader(
                                    selected_page_store, source_reader=list_character_source_page_records,
                                    visible_reader=list_visible_character_page_records_for_store)):
                            phase = phase_of(read_page_store)
                        shared_item_catalog = build_character_item_catalog(
                            campaign_slug,
                            campaign_page_records=campaign_page_records,
                            equipment_read_phase=phase,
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
                    return _build_character_read_header_actions(
                        campaign, record, systems_service=read_systems_service,
                        page_records=visible_campaign_page_manifest, get_spell_catalog=get_read_spell_catalog,
                    )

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
                if scoped_dnd_read and character_subpage == "notes" and notes_shell:
                    return present_native_notes_read(
                        campaign, record, systems_service=read_systems_service,
                        campaign_page_records=campaign_page_records,
                        build_section=present_dnd_character_section, staged=notes_shell,
                    )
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
                    else present_character_browser_detail(
                        campaign,
                        record,
                        include_player_notes_section=not is_session_mode,
                        systems_service=read_systems_service,
                        campaign_page_records=campaign_page_records,
                        xianxia_read_section=character_subpage if xianxia_navigation is not None else None,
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
            if not scoped_dnd_read and xianxia_navigation is None:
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
                phased = spellcasting_read and read_systems_service is not selected_systems_service
                spell_catalog = get_read_spell_catalog()
                with measure_character_read_component("managers"):
                    spell_manager = build_character_spell_manager_context(
                        campaign_slug,
                        campaign,
                        record,
                        spell_catalog=spell_catalog,
                        systems_service=read_systems_service if phased else None,
                        page_store=read_page_store if phased else None,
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
                if mechanics_paused:
                    character_controls["can_delete_character"] = False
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
            from .systems_service import PhaseCharacterReadSystemsService

            return render_character_read_response(
                status_code,
                quick_fragment_eligible=type(read_systems_service) is PhaseCharacterReadSystemsService,
                campaign=campaign,
                character=character,
                character_subpage=character_subpage,
                character_subpages=character_subpages,
                active_nav="characters",
                can_use_session_mode=can_use_session_mode,
                character_mechanics_paused=mechanics_paused,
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
                rest_preview=rest_preview,
                character_controls=character_controls,
                inventory_manager=inventory_manager,
                equipment_state_manager=equipment_state_manager,
                spell_manager=spell_manager,
            )

    def render_character_read_response(status_code, *, quick_fragment_eligible, **context):
        quick_fragment = (
            quick_fragment_eligible and status_code == 200 and context["character_subpage"] == "quick"
            and context["can_use_session_mode"] and wants_quick_fragment()
        )
        with measure_character_read_component("template"), quick_fragment_render(quick_fragment):
            rendered = render_template(
                "character_read.html",
                character_read_layout="_character_quick_fragment_base.html" if quick_fragment else "base.html",
                **context,
            )
        if quick_fragment:
            return rendered, status_code, {
                QUICK_FRAGMENT_HEADER: QUICK_FRAGMENT_VERSION,
                "Cache-Control": "private, no-store",
            }
        return rendered, status_code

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

    def load_character_authoring_header(
        campaign_slug: str, character_slug: str, campaign_page_records: list[object] | None,
    ):
        campaign, record = load_character_context(campaign_slug, character_slug)
        if campaign_page_records is None:
            campaign_page_records = list_visible_character_page_records(campaign_slug, campaign)
        character = present_character_authoring_header(
            campaign, record, systems_service=get_systems_service(),
            campaign_page_records=campaign_page_records,
        )
        return campaign, character

    def render_character_edit_page(
        campaign_slug: str,
        character_slug: str,
        edit_context: dict[str, object],
        *,
        campaign_page_records: list[object] | None = None,
        status_code: int = 200,
    ):
        campaign, character = load_character_authoring_header(
            campaign_slug, character_slug, campaign_page_records,
        )
        return (
            render_template(
                "character_edit.html",
                campaign=campaign,
                character=character,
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
        campaign, character = load_character_authoring_header(
            campaign_slug, character_slug, campaign_page_records,
        )
        return (
            render_template(
                "character_retraining.html",
                campaign=campaign,
                character=character,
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
        requested_regions: tuple[str, ...] | None = None,
    ):
        campaign = load_campaign_context(campaign_slug)
        is_live_preview = requested_regions is not None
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
        if is_live_preview:
            return RenderedLevelUpPreview(response, (time.perf_counter() - render_started_at) * 1000)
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
            flash(success_message, "success")

        return redirect_to_character_mode(campaign_slug, character_slug, anchor=anchor)

    def run_session_mutation(
        campaign_slug: str,
        character_slug: str,
        *,
        anchor: str,
        success_message: str,
        action,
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
            committed = g.pop("character_vitals_committed_result", None)
            saved = outcome.saved_state
            if (outcome.kind == "success" and request.endpoint == "character_session_vitals"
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
                    and resource_commit[2] is saved is resource_basis[0]):
                delta_response = ordinary_resource_save_response(saved, resource_commit, resource_basis[1], user)
                if delta_response is not None:
                    return delta_response
            if (outcome.kind == "success" and request.endpoint == "character_session_resource"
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
            campaign_slug, character_slug, anchor=anchor,
            after_rest=outcome.kind == "success" and request.endpoint == "character_session_rest",
            **admission_kwargs,
        )
        inventory_commit = g.pop("character_inventory_committed_result", None)
        saved = outcome.saved_state
        if (outcome.kind == "success" and request.endpoint == "character_session_inventory"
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

    def build_session_passive_score_rows(campaign, records):
        page_store = get_campaign_page_store()
        return present_session_dm_passive_score_rows(
            campaign, records, systems_service=get_systems_service(),
            load_campaign_page_records=lambda: list_character_source_page_records(
                page_store, campaign.slug, campaign,
                visible_page_reader=list_visible_character_page_records_for_store,
            ),
            page_store=page_store if native_character_page_source_reader(
                page_store, source_reader=list_character_source_page_records,
                visible_reader=list_visible_character_page_records_for_store,
            ) else None,
            checked_passive_scores=True,
        )

    @read_snapshot
    def current_session_passive_score_cards(campaign_slug: str, cards):
        clear_campaign_visibility_cache(campaign_slug)
        if not has_current_request_read_identity() or not can_manage_campaign_session(campaign_slug):
            abort(403)
        records = list_session_accessible_character_records(campaign_slug, character_slugs=set(cards))
        return {record.definition.character_slug: cards[record.definition.character_slug]
                for record in records if record.definition.character_slug in cards
                and is_dnd_5e_system(record.definition.system)}

    def read_session_passive_score_cards(campaign_slug: str, character_slugs: tuple[str, ...], batch: bool):
        campaign = load_campaign_context(campaign_slug)
        if not is_dnd_5e_system(campaign.system):
            return {}
        records = [record for record in list_session_accessible_character_records(
            campaign_slug, character_slugs=set(character_slugs),
        ) if record.definition.character_slug in character_slugs and is_dnd_5e_system(record.definition.system)]
        rows = build_session_passive_score_rows(campaign, records)
        cards = {record.definition.character_slug: row for record, row in zip(records, rows, strict=True)}
        if batch and cards:
            # End all Character phases before reading current access for the group.
            if get_db().in_transaction:
                abort(403)
            return current_session_passive_score_cards(campaign_slug, cards)
        return cards

    def build_campaign_session_page_context(
        campaign_slug: str,
        *,
        session_subpage: str = "session",
        session_dm_view: str | None = None,
        panel_scope: str = "full_document",
        include_character_navigation: bool = True,
        initial_session_document: bool = False,
        staged_article_ids: tuple[int, ...] | None = None,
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
            **({"staged_article_ids": staged_article_ids} if staged_article_ids is not None else {}),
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
            list_session_accessible_character_records(campaign_slug, narrow_navigation=initial_session_document)
            if include_character_navigation
            and (build_full_document or initial_session_document or (can_manage_session and scoped_dm_view == "tools"))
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
        passive_score_records = [
            record for record in accessible_session_character_records if is_dnd_5e_system(record.definition.system)
        ] if show_session_dm_passive_scores else []
        passive_scores_loaded = show_session_dm_passive_scores and request.args.get("passive_scores") == "1"

        return {
            "campaign": campaign,
            "active_session": active_session,
            "active_session_id": active_session_record.id if active_session_record is not None else None,
            "session_messages": session_messages,
            "session_chat_has_older": projection["session_chat_has_older"],
            "staged_articles": staged_articles,
            "revealed_articles": revealed_articles,
            "session_logs": session_logs,
            "can_manage_session": can_manage_session,
            "can_post_messages": can_post_messages,
            "chat_is_open": active_session is not None,
            "session_article_form_mode": session_article_form_mode,
            "session_message_recipient_player_choices": (
                build_session_message_recipient_player_choices(
                    campaign_slug, get_auth_store(), get_character_repository(),
                )
                if build_player_panel and (
                    request.method not in {"GET", "HEAD"} or (can_post_messages and active_session_record is not None)
                )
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
            "session_dm_passive_score_records": passive_score_records,
            "session_dm_passive_scores_loaded": passive_scores_loaded,
            "session_dm_passive_scores": (
                build_session_passive_score_rows(campaign, passive_score_records) if passive_scores_loaded else []
            ),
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

        from .committed_publication import document_campaign_request
        from .session_manager_poll import _manager_readers

        dependencies = app.extensions.get("session_route_dependencies")
        initial_session_document = (
            panel_scope == "full_document"
            and document_campaign_request(campaign_slug)
            and request.endpoint in {"campaign_session_view", "campaign_session_dm_view"}
            and getattr(dependencies, "build_campaign_session_shell_context", None) is build_campaign_session_shell_context
            and all(_function_recipe_matches(recipe, globals().get(name))
                    for name, recipe in _SESSION_DOCUMENT_PROJECTION)
            and _manager_readers(dependencies) is campaign_session_service
        )
        if initial_session_document:
            panel_scope = f"dm:{dm_view}" if normalized_active_pane == "dm" else "session_fragment"
        session_context = build_campaign_session_page_context(
            campaign_slug,
            session_subpage=(
                "dm"
                if normalized_active_pane == "dm"
                else "session"
            ),
            session_dm_view=(dm_view if normalized_active_pane == "dm" else None),
            panel_scope=panel_scope,
            initial_session_document=initial_session_document,
        )
        session_context["session_shell_active_pane"] = normalized_active_pane
        session_context["session_dm_view"] = dm_view
        session_context["session_panes_deferred"] = initial_session_document
        session_context["session_player_panel_loaded"] = not initial_session_document or normalized_active_pane == "session"
        session_context["session_player_fragment_href"] = url_for(
            "campaign_session_view",
            campaign_slug=campaign_slug,
            fragment="1",
        )
        session_context["session_dm_panel_loaded"] = not initial_session_document or normalized_active_pane == "dm"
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
        from .prepared_character_reader import PreparedDisplayUnavailable, build_session_context
        from .prepared_character_live import LiveOverlayUnavailable
        prepared_page = (requested_subpage or request.args.get("page", "")).strip().lower()
        prepared_access = g.get("prepared_access_observation")
        try:
            explicit_comparison = request.args.get("compare") == "1"
            ordinary_display = (participating_request(campaign_slug)
                                and _ordinary_session_character_display()
                                and _ordinary_prepared_browser_access(app, get_character_repository()))
            prepared_context = build_session_context(campaign_slug,
                enabled=(ordinary_display
                    and (prepared_page != "inventory"
                         or (_native_inventory_read_policy()
                             and all(globals().get(name) is recipe
                                     for name, recipe in _NATIVE_SESSION_INVENTORY_ALIASES)))
                    and (prepared_page != "personal"
                         or (prepared_access and prepared_access[0] == campaign_slug))),
                session_service=get_campaign_session_service(),
                selected_character_slug=selected_character_slug,
                requested_subpage=requested_subpage, requested_confirm_rest=requested_confirm_rest,
                notes_draft=notes_draft, physical_description_draft=physical_description_draft,
                background_draft=background_draft, allow_currency_dependency=explicit_comparison and ordinary_display)
        except (PreparedDisplayUnavailable, LiveOverlayUnavailable):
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
            accessible_records = character_repository.list_visible_characters(campaign_slug, omit_held=True)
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
        compare_characters = bool(can_manage_session and selected_character_slug and len(accessible_records) > 1
                                  and request.args.get("compare") == "1")

        with measure_character_read_component("session-roster"):
            if compare_characters:
                from .prepared_character_reader import build_native_session_roster_cards
                prepared_roster = build_native_session_roster_cards(
                    campaign, accessible_records,
                    enabled=_ordinary_session_roster_projection(),
                    requested_confirm_rest=requested_confirm_rest,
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
                else:
                    session_roster = present_roster_with_current_context(accessible_records, campaign)
                g.session_roster_prepared_cards = len(prepared_roster)
                g.session_roster_native_cards = len(accessible_records) - len(prepared_roster)
            else:
                session_roster = present_character_directory(accessible_records)
            session_roster_projection_identity = [(card["slug"], card["name"]) for card in session_roster]
            if compare_characters:
                session_roster_projection_identity = (
                    [{field: card[field] for field in (
                        "slug", "name", "class_level_text", "species", "background",
                        "current_hp", "max_hp", "temp_hp", "resource_preview",
                    )} for card in session_roster],
                    tuple(getattr(g, "prepared_character_reads", ())),
                )
            session_character_cards = []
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

        mechanics_paused = character_mechanics_paused(campaign.system)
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
                **({"retry_on_basis_change": True} if request.endpoint == "campaign_play_view"
                    and selected_character_read_context is _NATIVE_SPELLCASTING_READ_CONTEXT else {}),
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
                    not mechanics_paused
                    and active_session_record is not None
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
                            ).strip().lower()) in {
                                "", "overview", "notes", "features", "spells", "resources",
                                "personal", "abilities_skills", "equipment", "inventory",
                            }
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
                            elif combined_subpage == "equipment":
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
                    requested_page = requested_subpage if requested_subpage is not None else request.args.get("page", "")
                    xianxia_navigation = xianxia_read_subpage_context(record.definition)
                    if xianxia_navigation is not None:
                        character_subpage = normalize_session_character_subpage(
                            requested_page, xianxia_read=xianxia_navigation,
                        )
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
                        character = present_character_browser_detail(
                            campaign,
                            record,
                            include_player_notes_section=True,
                            systems_service=character_systems_service,
                            campaign_page_records=character_campaign_page_records,
                            xianxia_read_section=character_subpage if xianxia_navigation is not None else None,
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
                    if xianxia_navigation is None:
                        character_subpage = normalize_session_character_subpage(
                            requested_page, include_spellcasting=include_spellcasting_subpage,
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
                    "projection": hashlib.sha256(repr((character_projection_identity,
                                                        session_roster_projection_identity)).encode("utf-8")).hexdigest(),
                    "access": hashlib.sha256(
                        repr(access_identity_payload).encode("utf-8")
                    ).hexdigest(),
                }

        else:
            (
                session_character_empty_state_title,
                session_character_empty_state_message,
            ) = session_character_empty_state(
                role=campaign_role,
                can_manage_session=can_manage_session,
                has_accessible_characters=bool(accessible_records),
            )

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
            "session_character_compare_open": compare_characters,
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
            "character_mechanics_paused": mechanics_paused,
            "character_subpage": character_subpage,
            "character_subpages": character_subpages,
            "equipment_state_manager": equipment_state_manager,
            "spell_manager": spell_manager,
            "inventory_manager": None,
            "character_controls": None,
            "native_character_tools_supported": native_character_tools_supported,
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
        if getattr(g, "character_note_conflict", False) and not context["session_character_editing_enabled"]:
            return render_protected_character_conflict(
                campaign_slug, character_slug, notes_draft=notes_draft,
                session_surface=True, show_unprotected=True,
                recovery_message="Your note was not saved. Keep your draft and open Notes again when editing is available.",
            )
        # The native producer above already preserved drafts, status and current
        # selection. Decorate it; never issue a second Character read on failure.
        shell_context = build_campaign_session_shell_context(
            campaign_slug, active_pane="character", character_context=context,
        )
        from .session_routes import play_shell_context
        return render_template("play.html", **play_shell_context(
            shell_context, pane="character")), status_code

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

    def build_campaign_combat_page_context(
        campaign_slug: str,
        *,
        include_control_choices: bool = False,
        combat_subpage: str = "combat",
        selected_combatant_id: int | None = None,
        combat_observation: CombatReadObservation | None = None,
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

        if combat_system_supported:
            combat_service = get_campaign_combat_service()
            dm_content_service = get_campaign_dm_content_service()
            combat_observation = combat_observation or observe_combat_roster(campaign_slug, combat_service)
            combatants = combat_observation.combatants
            combatant_ids = [combatant.id for combatant in combatants]
            tracker = combat_observation.tracker
            character_records_by_slug = combat_observation.character_records
            conditions_by_combatant = combat_service.list_conditions_by_combatant(
                campaign_slug, combatant_ids=combatant_ids,
            )

            if owned_character_slugs is None:
                owned_character_slugs = frozenset(get_owned_character_slugs(campaign_slug))
            tracker_view = present_combat_tracker(
                tracker,
                combatants,
                conditions_by_combatant,
                combat_service.list_resource_counters_by_combatant(campaign_slug, combatant_ids=combatant_ids),
                combat_service.list_resource_notes_by_combatant(campaign_slug, combatant_ids=combatant_ids),
                character_records_by_slug=character_records_by_slug,
                character_snapshots=combat_observation.character_snapshots,
                owned_character_slugs=owned_character_slugs,
                can_manage_combat=can_manage_combat,
            )

            if can_manage_combat and include_control_choices:
                available_character_choices = present_available_combat_character_choices(combat_service, campaign_slug)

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
        accessible_combat_character_rows = combat_character_reads.list_accessible_combat_character_rows(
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
            selected_target = combat_character_reads.resolve_combat_character_target(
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
                    player_workspace_detail_context = combat_character_reads.build_combat_character_detail_context(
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
            combat_source_token=combat_observation.source_token if combat_observation is not None else "",
        )
        selected_combat_character_row = next(
            (
                row
                for row in accessible_combat_character_rows
                if row["combatant_record"].id == selected_combatant_id
            ),
            None,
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
            "combat_return_view": "dm" if combat_subpage == "dm" else "combat",
            "show_clear_tracker_in_summary": combat_subpage != "dm",
            "selected_combatant": selected_combatant,
            "selected_combatant_id": selected_combatant_id,
            "requested_combatant_id": requested_combatant_id,
            "combat_tracker_display_combatants": combat_tracker_display_combatants,
            "combat_tracker_section_title": combat_tracker_section_title,
            "combat_tracker_section_meta": combat_tracker_section_meta,
            "selected_combatant_source_label": (
                str(selected_combatant.get("source_label") or "").strip()
                if isinstance(selected_combatant, dict)
                else ""
            ),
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
            controls_dm_route_values = build_combat_route_values(
                campaign_slug,
                selected_combatant_id=resolved_selected_combatant_id,
            )
            controls_dm_route_values["view"] = "controls"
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
                combat_character_reads.build_combat_character_detail_context(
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
        combat_observation: CombatReadObservation | None = None,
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
            combat_observation=combat_observation,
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
        combat_observation: CombatReadObservation | None = None,
    ) -> dict[str, object]:
        context = build_campaign_combat_status_context(
            campaign_slug,
            selected_combatant_id=selected_combatant_id,
            combat_observation=combat_observation,
            strict_selected_combatant=False,
        )
        resolved_selected_combatant_id = context["selected_combatant_id"]
        selected_combatant = context["selected_combatant"]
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
                "combat_dm_live_url": dm_live_urls["live_url"],
                "combat_poll_active_interval_ms": dm_poll_settings["active_interval_ms"],
                "combat_poll_idle_interval_ms": dm_poll_settings["idle_interval_ms"],
                "combat_poll_idle_threshold_ms": dm_poll_settings["idle_threshold_ms"],
            }
        )
        context["show_clear_tracker_in_summary"] = False
        return context

    def build_campaign_visibility_control_context(campaign_slug: str) -> dict[str, object]:
        campaign = load_campaign_context(campaign_slug)
        user = get_current_user()
        include_private = bool(user and user.is_admin)
        defaults = build_default_campaign_visibility_by_scope(campaign.system)
        configured = {
            setting.scope: setting.visibility
            for setting in get_auth_store().list_campaign_visibility_settings(campaign_slug)
        }
        selected = {**defaults, **configured}
        campaign_floor = selected["campaign"]
        visibility_rows = [
            campaign_control_visibility_row(
                scope, configured.get(scope, ""), defaults[scope],
                most_private_visibility(campaign_floor, selected[scope]), campaign_floor,
                include_private=include_private,
            )
            for scope in CAMPAIGN_VISIBILITY_SCOPES
        ]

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
        override_fields = request.form if systems_entry_override_validation_active else request.args
        catalog, entry_override_picker = read_systems_entry_override_picker(
            campaign,
            systems_service,
            query=override_fields.get("entry_q", ""),
            source_id=override_fields.get("entry_source", ""),
            entry_key=override_fields.get("entry_key", "").strip(),
        )
        selected_override = entry_override_picker["selected"]
        if systems_entry_override_validation_active and selected_override is not None:
            visibility = request.form.get("visibility_override", "")
            allowed_visibilities = {"", "public", "players", "dm"}
            if include_private:
                allowed_visibilities.add("private")
            if visibility in allowed_visibilities:
                selected_override["visibility"] = visibility
            enablement = request.form.get("is_enabled_override", "")
            if enablement in {"", "enabled", "disabled"}:
                selected_override["enablement"] = enablement
        source_states = catalog.source_states
        source_policy_library = source_states[0].source.library_slug if source_states else ""
        if policy is not None and source_policy_library and policy.library_slug != source_policy_library:
            policy = None
        source_rows = []
        for state in source_states:
            entry_count = catalog.source_entry_counts[state.source.source_id]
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

        library_slug = policy.library_slug if policy is not None else systems_service.get_campaign_library_slug(campaign_slug)
        can_link_entry = management_entry_link_access(campaign, can_access_campaign_systems_entry)
        entry_override_rows = []
        for override, entry, source_label in catalog.entry_overrides:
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
                    "entry_title": entry.title,
                    "entry_type_label": systems_entry_type_label(entry.entry_type),
                    "entry_href": (
                        url_for(
                            "campaign_systems_entry_detail",
                            campaign_slug=campaign.slug,
                            entry_slug=entry.slug,
                        )
                        if can_link_entry(entry.slug)
                        else ""
                    ),
                    "source_label": source_label,
                    "visibility_label": visibility_label,
                    "enablement_label": enablement_label,
                }
            )

        custom_entry_source_rows = []
        custom_entry_count = 0
        for state, title, entries in catalog.custom_sources:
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
                            if can_link_entry(entry.slug)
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
                    "title": title,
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

        custom_entry_basis = ""
        if custom_systems_edit_entry is not None:
            custom_systems_edit_entry = catalog.owned_entries.get(custom_systems_edit_entry.entry_key)
            if custom_systems_edit_entry is None:
                abort(404)
            edit_override = next((override for override, entry, _ in catalog.entry_overrides
                if entry.entry_key == custom_systems_edit_entry.entry_key), None)
            source_state = next((state for state, _, _ in catalog.custom_sources
                if state.source.source_id == custom_systems_edit_entry.source_id), None)
            custom_entry_form_visibility = custom_entry_reviewed_visibility(
                systems_service, custom_systems_edit_entry, edit_override, source_state,
            )
            custom_entry_basis = custom_entry_editor_basis(
                campaign_slug, user, custom_systems_edit_entry, edit_override, source_state,
            )
        else:
            custom_entry_form_visibility = systems_service.get_custom_campaign_entry_default_visibility(campaign_slug)

        import_run_rows = []
        for import_run in catalog.import_runs:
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
                "entry_count": catalog.source_entry_counts[state.source.source_id],
            }
            for state in catalog.import_sources
        ]
        saved_custom_entry_form = build_dm_custom_systems_entry_form(
            entry=custom_systems_edit_entry, visibility=custom_entry_form_visibility,
        )

        return {
            "campaign": campaign,
            "systems_library": library_slug if policy is not None else "",
            "source_policy_library": source_policy_library,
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
            "entry_override_picker": entry_override_picker,
            "entry_override_rows": entry_override_rows,
            "entry_override_count": len(entry_override_rows),
            "systems_entry_overrides_open": bool(
                entry_override_rows
                or selected_override
                or entry_override_picker["searched"]
                or entry_override_picker["selection_missing"]
                or systems_entry_override_validation_active
            ),
            "custom_entry_source_rows": custom_entry_source_rows,
            "custom_entry_count": custom_entry_count,
            "custom_systems_edit_entry": custom_systems_edit_entry,
            "custom_systems_entry_basis": custom_entry_basis,
            "custom_systems_entry_saved_form": saved_custom_entry_form,
            "custom_systems_entry_form": build_dm_custom_systems_entry_form(
                entry=custom_systems_edit_entry,
                form_data=custom_systems_entry_form_data,
                visibility=custom_entry_form_visibility,
            ) if custom_systems_entry_form_data else saved_custom_entry_form,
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

    def build_campaign_systems_index_context(
        campaign_slug: str,
        *,
        query: str = "",
        reference_query: str = "",
    ) -> dict[str, object]:
        campaign = get_systems_browser_campaign(campaign_slug)
        if not campaign:
            abort(404)
        index = present_systems_index(
            campaign_slug, systems_service=get_systems_service(),
            query=query, reference_query=reference_query,
        )
        source_cards = [
            {
                "source_id": card.state.source.source_id,
                "title": card.state.source.title,
                "license_class_label": LICENSE_CLASS_LABELS.get(
                    card.state.source.license_class,
                    card.state.source.license_class.replace("_", " ").title(),
                ),
                "entry_count": card.visible_entry_count,
                "default_visibility_label": VISIBILITY_LABELS[card.state.default_visibility],
                "has_rules_reference_entries": card.has_reference_entries,
                "rules_reference_search_scope": card.reference_scope,
            }
            for card in index.cards
        ]
        return {
            "campaign": campaign,
            "query": index.query,
            "reference_query": index.reference_query,
            "source_cards": source_cards,
            "search_results": [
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
                for entry in index.search_results
            ],
            "rules_reference_results": index.reference_results,
            "has_rules_reference_search": index.has_global_reference_search,
            "source_scoped_rules_reference_sources": [
                {"source_id": card.state.source.source_id, "title": card.state.source.title}
                for card in index.source_only_cards
            ],
            "can_manage_systems": index.can_manage,
            "active_nav": "systems",
        }

    def build_campaign_systems_source_context(
        campaign_slug: str,
        source_id: str,
        *,
        reference_query: str = "",
    ) -> dict[str, object]:
        systems_service = get_systems_service()
        rules_reference_query = reference_query.strip()
        browse = read_campaign_source_browse(
            campaign_slug, source_id, systems_service=systems_service,
            include_books=True, include_reference_types=True, reference_query=rules_reference_query,
            include_campaign=True,
        )
        if browse is None:
            abort(404)
        state = browse.state
        presentation = present_source_detail(
            browse, systems_service=systems_service, show_book_policy=bool(browse.enabled_counts.get("book")),
        )
        groups = presentation.groups
        return {
            "campaign": browse.campaign,
            "source_state": state,
            "source_browse_intro": systems_source_browse_intro(state.source.library_slug),
            "entry_groups": groups.visible,
            "book_entries": browse.entries,
            "book_visibility_policy_note": presentation.book_policy_note,
            "has_rules_reference_search": presentation.has_reference_search,
            "rules_reference_search_meta": presentation.reference_search_meta,
            "rules_reference_scope_note": presentation.reference_scope_note,
            "reference_query": rules_reference_query,
            "rules_reference_results": presentation.reference_results,
            "entry_count": groups.entry_count,
            "browsable_entry_count": groups.browsable_entry_count,
            "hidden_entry_count": groups.hidden_entry_count,
            "hidden_entry_types": groups.hidden_entry_types,
            "can_manage_systems": browse.can_manage,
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
        page: int = 1,
    ) -> dict[str, object]:
        systems_service = get_systems_service()
        normalized_entry_type = (entry_type or "").strip().lower()
        if not normalized_entry_type:
            abort(404)
        normalized_query = query.strip()
        browse = read_campaign_source_browse(
            campaign_slug, source_id, systems_service=systems_service,
            entry_type=normalized_entry_type, query=normalized_query, include_campaign=True, page=page,
        )
        if browse is None or not browse.counts.get(normalized_entry_type):
            abort(404)
        state = browse.state
        entry_count = browse.counts[normalized_entry_type]
        entries = browse.entries
        return {
            "campaign": browse.campaign,
            "source_state": state,
            "entry_type": normalized_entry_type,
            "entry_type_label": systems_entry_type_label(normalized_entry_type),
            "entries": entries,
            "query": normalized_query,
            "entry_count": entry_count,
            "filtered_entry_count": browse.filtered_entry_count,
            "pagination": browse.pagination,
            "can_manage_systems": browse.can_manage,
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
        management_kind = (
            systems_service.classify_management_entry(campaign_slug, entry)
            if can_manage_campaign_systems(campaign_slug) else None
        )
        entry_source_link_available = bool(
            can_access_campaign_systems_source(campaign_slug, entry.source_id)
        )
        category = (
            read_campaign_source_browse(
                campaign_slug, entry.source_id, systems_service=systems_service,
                entry_type=entry.entry_type, count_only=True,
            )
            if entry_source_link_available else None
        )
        entry_category_link_available = bool(category and category.counts.get(entry.entry_type))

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
            can_read_link = systems_book_entry_link_access(
                campaign_slug, systems_service, can_access_campaign_systems_entry,
            )
            related_race_entries = [
                candidate
                for candidate in systems_service.build_related_races_for_entry(campaign_slug, entry)
                if can_read_link(candidate.slug)
            ]
            related_feat_entries = [
                candidate
                for candidate in systems_service.build_related_feats_for_entry(campaign_slug, entry)
                if can_read_link(candidate.slug)
            ]
            related_item_entries = [
                candidate
                for candidate in systems_service.build_related_items_for_entry(campaign_slug, entry)
                if can_read_link(candidate.slug)
            ]
            related_monster_entries = [
                candidate
                for candidate in systems_service.build_related_monsters_for_entry(campaign_slug, entry)
                if can_read_link(candidate.slug)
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
                        if can_read_link(candidate.slug)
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
                            if can_read_link(candidate.slug)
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
            "can_manage_systems": management_kind is not None,
            "is_campaign_custom_entry": management_kind == "custom",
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
        prepared_player_chat: dict[str, object] | None = None,
    ) -> dict[str, object]:
        normalized_session_subpage = normalize_session_subpage(session_subpage)
        if prepared_player_chat is not None:
            active_session_id = prepared_player_chat["active_session_id"]
            return {
                "changed": True,
                "live_revision": live_revision,
                "live_view_token": live_view_token,
                "active_session_id": active_session_id,
                "manager_state_token": build_session_manager_state_token(
                    active_session_id=active_session_id, staged_articles=[], revealed_articles=[], session_logs=[],
                ),
                "status_html": render_template("_session_status_card.html", **prepared_player_chat),
                "chat_html": render_template("_session_chat_card.html", **prepared_player_chat),
            }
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
        combat_observation: CombatReadObservation | None = None,
        owned_character_slugs: frozenset[str] | None = None,
    ) -> dict[str, object]:
        context = build_campaign_combat_page_context(
            campaign_slug,
            combat_subpage="combat",
            selected_combatant_id=selected_combatant_id,
            combat_observation=combat_observation,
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
        combat_observation: CombatReadObservation | None = None,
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
                combat_observation=combat_observation,
            )
        else:
            context = context or build_campaign_combat_dm_status_context(
                campaign_slug,
                selected_combatant_id=selected_combatant_id,
                combat_observation=combat_observation,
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

    def build_campaign_combat_status_live_state(
        campaign_slug: str,
        *,
        include_flash: bool = False,
        mutation_succeeded: bool | None = None,
        selected_combatant_id: int | None = None,
        live_revision: int | None = None,
        live_view_token: str | None = None,
        combat_observation: CombatReadObservation | None = None,
        include_selected_detail: bool = True,
        context: dict[str, object] | None = None,
    ) -> dict[str, object]:
        context = (
            context
            if context is not None
            else build_campaign_combat_status_context(
                campaign_slug,
                selected_combatant_id=selected_combatant_id,
                combat_observation=combat_observation,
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

    def build_session_action_receipt(campaign_slug, receipt, *, anchor):
        from sqlite3 import OperationalError
        from .auth import native_current_read_authority
        from .committed_publication import active, session_management_action_request, _snapshot_connection_supported
        from .session_manager_poll import _manager_readers

        session_id, article_id = receipt
        panel = "tools" if article_id is None else "staged"
        endpoint = "campaign_session_start" if article_id is None else "campaign_session_reveal_article"
        if (type(session_id) is not int or session_id <= 0
                or not session_management_action_request(campaign_slug, {endpoint})
                or request.headers.get("X-Session-Action-Receipt") != panel
                or get_current_auth_source() != "browser_session" or not native_current_read_authority()
                or not native_play_combat_campaign_repository()
                or not all(_function_recipe_matches(recipe, globals().get(name))
                           for name, recipe in (*_SESSION_DOCUMENT_PROJECTION, *_SESSION_CHAT_ACTOR_INPUTS))
                or not all(_function_recipe_matches(recipe, vars(kind).get(name))
                           for kind, name, recipe in _SESSION_ACTION_READS)):
            return None
        service = _manager_readers(app.extensions["session_route_dependencies"])
        connection = get_db()
        if service is None or connection.in_transaction or not _snapshot_connection_supported(connection):
            return None

        @read_snapshot
        def read():
            if not active(connection):
                return None
            clear_campaign_visibility_cache(campaign_slug)
            if not has_current_request_read_identity() or not can_manage_campaign_session(campaign_slug):
                abort(403)
            current = service.get_active_session(campaign_slug)
            if current is None or current.id != session_id:
                return None
            if article_id is not None:
                article = service.get_article(campaign_slug, article_id)
                if article is None or not article.is_revealed or article.revealed_in_session_id != session_id:
                    return None
            context = build_campaign_session_page_context(
                campaign_slug, session_subpage="dm", panel_scope=f"dm:{panel}", include_character_navigation=False,
            )
            fragment_key, template = (
                ("controls_html", "_session_status_controls_card.html") if panel == "tools"
                else ("staged_articles_html", "_session_staged_articles_card.html")
            )
            return {
                "ok": True, "changed": True, "active_session_id": session_id,
                "live_revision": context["session_live_revision"], "live_view_token": context["session_live_view_token"],
                # A fragment has no receipt for the manager's other panes.
                "manager_projection_token": "", "anchor": anchor,
                "status_html": render_template("_session_status_card.html", **context),
                fragment_key: render_template(template, **context),
            }

        prior = connection.execute("PRAGMA query_only").fetchone()[0]
        try:
            connection.execute("PRAGMA query_only = ON")
            payload = read()
        except OperationalError as error:
            if "readonly" not in str(error).lower():
                raise
            payload = None
        finally:
            connection.execute(f"PRAGMA query_only = {prior}")
        if payload is not None:
            payload["flash_html"] = render_flash_stack_html()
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
            manager_action_receipt = g.pop("session_manager_action_receipt", None)
            if mutation_succeeded and redirect_to_dm and manager_action_receipt is not None:
                receipt = build_session_action_receipt(campaign_slug, manager_action_receipt, anchor=anchor)
                if receipt is not None:
                    return jsonify(receipt)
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

        from .play_combat_read import is_play_combat_board_action
        if is_play_combat_board_action() and can_manage_campaign_combat(campaign_slug):
            if is_async_request():
                from .combat_routes import build_play_combat_board_payload
                response = jsonify(
                    **build_play_combat_board_payload(campaign_slug),
                    ok=mutation_succeeded, flash_html=render_flash_stack_html(),
                )
                response.headers["Cache-Control"] = "private, no-store"
                if mutation_outcome:
                    response.status_code = 409
                return with_mutation_outcome(response)
            return redirect(url_for("campaign_play_view", campaign_slug=campaign_slug, view="combat",
                                    _anchor="combat-summary" if anchor == "combat-tracker" else anchor), code=303)

        from .play_npcs import is_play_npc_action
        if is_play_npc_action() and can_manage_campaign_combat(campaign_slug):
            target_id = (request.view_args or {}).get("combatant_id") or fallback_combatant_id
            if request.endpoint in {"campaign_combat_update_condition", "campaign_combat_delete_condition"}:
                # Successful condition writes supply their actual owner, not the posted selection.
                owner = re.fullmatch(r"combatant-(\d+)", anchor or "")
                target_id = int(owner[1]) if owner else parse_requested_combatant_id(raw_value=request.form.get("combatant", ""))
            if request.endpoint == "campaign_combat_delete_combatant" and mutation_succeeded:
                target_id = None
            section = {
                "campaign_combat_update_player_detail_visibility": "play-npc-visibility",
                "campaign_combat_update_npc_resource": "play-npc-resources",
                "campaign_combat_add_condition": "play-npc-conditions",
                "campaign_combat_update_condition": "play-npc-conditions",
                "campaign_combat_delete_condition": "play-npc-conditions",
            }.get(request.endpoint, "play-npc-controls")
            return with_mutation_outcome(redirect(url_for(
                "campaign_play_view", campaign_slug=campaign_slug, view="npcs", combatant=target_id,
                _anchor=section if target_id is not None else None,
            ), code=303))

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
                payload = combat_character_reads.build_campaign_combat_character_live_state(
                    campaign_slug,
                )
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
        existing_page_status = ""
        existing_page_url = ""
        existing_page_edit_url = ""
        if existing_page is not None:
            is_visible = campaign.is_page_visible(existing_page)
            existing_page_status = wiki_publication_status_label(existing_page, is_visible=is_visible)
            if is_visible and can_access_campaign_scope(campaign_slug, "wiki"):
                existing_page_url = url_for(
                    "page_view", campaign_slug=campaign_slug, page_slug=existing_page.route_slug
                )
            if (
                not is_visible
                and not existing_page.is_deprecated_wiki_overview
                and can_access_campaign_scope(campaign_slug, "dm_content")
                and can_manage_campaign_content(campaign_slug)
            ):
                record = find_persisted_page_for_session_article(
                    campaign_slug, article_id, page_store=get_campaign_page_store()
                )
                if record is not None and record.page.route_slug == existing_page.route_slug:
                    existing_page_edit_url = url_for(
                        "campaign_dm_content_edit_player_wiki_page",
                        campaign_slug=campaign_slug,
                        page_ref=record.page_ref,
                        _anchor="dm-content-player-wiki-editor",
                    )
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
            "existing_page_status": existing_page_status,
            "existing_page_url": existing_page_url,
            "existing_page_edit_url": existing_page_edit_url,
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
            if request.endpoint in MECHANICS_IMPACT_BROWSER_ENDPOINTS:
                return []
            from .committed_publication import dm_content_recovery_read_request, manager_edit_recovery_request

            slug = (request.view_args or {}).get("campaign_slug")
            if (dm_content_recovery_read_request(slug)
                    and (not manager_edit_recovery_request(slug) or manager_edit_recovery_active(slug))):
                return []
            if g.get("committed_play_linked_attempt") and not play_linked_repository_active():
                # An error document must not start a second campaign observation.
                return []
            if g.get("committed_public_wiki_attempt") and not public_wiki_read_active(repository_store):
                # An error template rendered after the read closes has no selected graph.
                return []
            if (
                is_play_character_request()
                and request.args.get("fragment") == "1"
            ):
                return []
            view_args = request.view_args or {}
            campaign_slug = str(view_args.get("campaign_slug", "")).strip()
            return _build_campaign_loading_media_urls(campaign_slug)

        return {
            "slugify": slugify,
            "can_open_play_workspace": can_open_play_workspace,
            "campaign_global_search_copy": campaign_global_search_copy,
            "app_version": app.config["APP_VERSION"],
            "stylesheet_url": static_assets.stylesheet_url,
            "static_asset_url": static_assets.url,
            "present_character_review": present_character_review,
            "build_app_loading_media_urls": _build_loading_media_urls,
        }


    @app.get("/healthz")
    def health():
        return jsonify({"status": "ok", "app": build_public_app_metadata(app.config)})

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
        catalog = (
            repository_store.get_campaign_catalog() if get_repository is native_wiki_repository else get_repository()
        )
        if user is None:
            public_entries = get_public_campaign_entries(catalog)
            if len(public_entries) == 1:
                return redirect(url_for("campaign_view", campaign_slug=public_entries[0].campaign.slug))
            return redirect(url_for("campaign_picker"))

        campaign_entries = get_accessible_campaign_entries(catalog)
        if len(campaign_entries) == 1:
            return redirect(
                url_for("campaign_view", campaign_slug=campaign_entries[0].campaign.slug)
            )
        return redirect(url_for("campaign_picker"))

    @app.get("/campaigns/<campaign_slug>")
    @public_wiki_read(lambda: get_repository is native_wiki_repository)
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
        latest_session_label = ""
        if can_view_wiki:
            pages = public_wiki_pages(repository, campaign_slug, query)
            grouped_pages_map: dict[str, list] = defaultdict(list)
            for page in pages:
                grouped_pages_map[page.section].append(page)
            grouped_pages = dict(sorted(grouped_pages_map.items(), key=lambda item: section_sort_key(item[0])))
            result_count = len(pages)
            if not query:
                latest_session_summary = repository.get_latest_session_summary_page(campaign_slug)
                if latest_session_summary and latest_session_summary.reveal_after_session > 0:
                    session_number = latest_session_summary.reveal_after_session
                    if not re.search(
                        rf"\bsession\s+(?:#\s*)?0*{session_number}\b",
                        latest_session_summary.title,
                        re.IGNORECASE,
                    ):
                        latest_session_label = f"Session {session_number}"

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
            latest_session_label=latest_session_label,
            can_view_wiki=can_view_wiki,
            own_character_links=own_character_links,
            wiki_visibility=get_effective_campaign_visibility(campaign_slug, "wiki"),
            active_nav="wiki",
        )

    wiki_search_dispatch = {}
    wiki_search_context_processors = tuple(app.template_context_processors[None])

    def native_global_wiki_view():
        from .auth import native_current_read_authority
        from .systems_access import native_systems_document_catalog

        preview = request.endpoint == "campaign_global_search_preview"
        if preview:
            if not request.args.get("result_id", "").strip().startswith("wiki:"):
                return False
        elif len(request.args.get("q", "").strip()) < 2:
            return False
        view = app.view_functions.get(request.endpoint)
        body = getattr(view, "__wrapped__", None)
        declared = getattr(body, "__wrapped__", None)
        if (app.url_default_functions or get_repository is not native_wiki_repository
                or app.extensions.get("repository_store") is not repository_store
                or view is None or body is None or declared is None
                or wiki_search_dispatch.get(request.endpoint) != (view, view.__code__, body, body.__code__, declared, declared.__code__)
                or type(app.json) is not DefaultJSONProvider
                or not all(name not in vars(app.json)
                           and _function_recipe_matches(recipe, getattr(DefaultJSONProvider, name, None))
                           for name, recipe in _GLOBAL_WIKI_JSON)
                or not all(_function_recipe_matches(recipe, globals().get(name)) for name, recipe in _GLOBAL_WIKI_PROVIDERS)
                or not all(_function_recipe_matches(recipe, vars(_wiki_auth_module).get(name))
                           for name, recipe in _GLOBAL_WIKI_ROUTE_AUTH_PROVIDERS)
                or not native_current_read_authority()):
            return False
        store = get_campaign_page_store()
        if not native_manager_page_store(store):
            return False
        if preview:
            return (tuple(app.template_context_processors[None]) == wiki_search_context_processors
                    and _function_recipe_matches(_GLOBAL_WIKI_PREVIEW_BODY, vars(Repository).get("get_page_body_html"))
                    and all(_function_recipe_matches(recipe, vars(_wiki_repository_module).get(name))
                            for name, recipe in _GLOBAL_WIKI_PREVIEW_RENDERERS)
                    and _function_recipe_matches(_GLOBAL_WIKI_ARTICLE_FILTER, app.jinja_env.filters.get("wiki_article_html"))
                    and get_campaign_asset_file is native_loading_asset_file
                    and _function_recipe_matches(_DOCUMENT_ASSET_RESOLVER, resolve_campaign_asset_file))
        return ("search_page_records" not in vars(store)
                and _function_recipe_matches(_GLOBAL_WIKI_PAGE_SEARCH, vars(CampaignPageStore).get("search_page_records"))
                and get_systems_service() is app.extensions.get("systems_service")
                and systems_service.repository_store is repository_store
                and native_systems_document_catalog(systems_service))

    def prepare_global_wiki_view(campaign_slug, connection):
        from .systems_access import systems_management_catalog_prepared

        if not has_current_request_read_identity():
            abort(403)
        return (request.endpoint == "campaign_global_search_preview"
                or not can_access_campaign_scope(campaign_slug, "systems")
                or systems_management_catalog_prepared(campaign_slug, connection))

    @app.get("/campaigns/<campaign_slug>/global-search")
    @public_wiki_read(native_global_wiki_view, prepare=prepare_global_wiki_view)
    @campaign_scope_access_required("campaign")
    def campaign_global_search(campaign_slug: str):
        query = request.args.get("q", "").strip()
        if len(query) < 2:
            return jsonify(
                {
                    "results": [],
                    "message": campaign_global_search_copy(campaign_slug)["short_message"],
                }
            )

        results = build_campaign_global_search_results(campaign_slug, query, limit=30)
        message = (
            "Showing the first 30 matching references."
            if len(results) == 30
            else (
                f"Found {len(results)} matching reference{'s' if len(results) != 1 else ''}."
                if results
                else campaign_global_search_copy(campaign_slug)["empty_message"]
            )
        )
        return jsonify({"results": results, "message": message})

    @app.get("/campaigns/<campaign_slug>/global-search/preview")
    @public_wiki_read(native_global_wiki_view, prepare=prepare_global_wiki_view)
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

    for endpoint in ("campaign_global_search", "campaign_global_search_preview"):
        view = app.view_functions[endpoint]
        body = view.__wrapped__
        declared = body.__wrapped__
        wiki_search_dispatch[endpoint] = (view, view.__code__, body, body.__code__, declared, declared.__code__)

    @app.get("/campaigns/<campaign_slug>/help")
    @campaign_scope_access_required("campaign")
    def campaign_help_view(campaign_slug: str):
        context = build_campaign_browser_help_context(campaign_slug, campaign=load_campaign_context(campaign_slug))
        return render_template("campaign_help.html", **context)

    combat_character_reads = CombatCharacterReads(
        get_owned_character_slugs=get_owned_character_slugs,
        get_systems_service=get_systems_service,
        get_campaign_page_store=get_campaign_page_store,
        build_character_equipment_state_context=build_character_equipment_state_context,
        get_campaign_session_service=get_campaign_session_service,
        can_access_session_character_surface=can_access_session_character_surface,
        build_campaign_combat_page_context=build_campaign_combat_page_context,
        build_selected_combatant_state_token=build_selected_combatant_state_token,
        build_campaign_combat_status_context=build_campaign_combat_status_context,
        load_campaign_context=load_campaign_context,
        get_campaign_combat_service=get_campaign_combat_service,
        get_character_repository=get_character_repository,
        normalize_combat_dm_view=normalize_combat_dm_view,
    )
    combat_character_commands = CombatCharacterCommands(
        get_campaign_combat_service=get_campaign_combat_service,
        get_owned_character_slugs=get_owned_character_slugs,
        get_character_repository=get_character_repository,
        parse_expected_revision=parse_expected_revision,
        get_campaign_session_service=get_campaign_session_service,
        is_async_request=is_async_request,
        respond_to_campaign_combat_mutation=respond_to_campaign_combat_mutation,
        redirect_to_campaign_combat_character=redirect_to_campaign_combat_character,
        character_publication_coordinator=character_publication_coordinator,
        render_protected_character_conflict=render_protected_character_conflict,
    )
    def uses_native_chat_campaign(dependencies):
        return (get_repository is native_wiki_repository
                and app.extensions.get("repository_store") is repository_store
                and dependencies.load_campaign_context is load_campaign_context
                and dependencies.get_campaign_session_service is get_campaign_session_service
                and dependencies.build_campaign_session_live_state is build_campaign_session_live_state
                and all(_function_recipe_matches(recipe, globals().get(name))
                        for name, recipe in (*_SESSION_DOCUMENT_PROJECTION, *_SESSION_CHAT_ACTOR_INPUTS)))

    app.extensions["_native_session_chat_campaign"] = uses_native_chat_campaign
    register_session_routes(
        app,
        build_campaign_session_shell_context=build_campaign_session_shell_context,
        read_session_passive_score_cards=read_session_passive_score_cards,
        build_play_combat_character_context=combat_character_reads.build_play_combat_character_context,
        build_committed_play_combat_character_context=combat_character_reads.build_committed_play_combat_character_context,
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
        read_campaign=partial(manager_campaign_read, qualified=native_closeout_manager_read),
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
    def read_campaign_dm_staged_document(campaign_slug: str):
        from .committed_publication import dm_content_campaign_read_request, dm_content_recovery_read_request
        from .session_staged_read import native_session_article_connection

        recovery = dm_content_recovery_read_request(campaign_slug)
        if (not (recovery or dm_content_campaign_read_request(campaign_slug))
                or not all(_function_recipe_matches(recipe, globals().get(name))
                           for name, recipe in _SESSION_DOCUMENT_PROJECTION)):
            return None
        service = get_campaign_session_service()
        connection = native_session_article_connection(service)
        if connection is None or (recovery and connection.in_transaction):
            return None
        headers = service.store.list_staged_article_headers(campaign_slug)
        selected = (request.view_args["article_id"] if recovery
                    else request.args.get("staged_article", type=int))
        if not any(header.id == selected for header in headers):
            if "staged_article" in request.args and not recovery:
                abort(404)
            selected = None
        context = build_campaign_session_page_context(
            campaign_slug, session_subpage="dm", panel_scope="dm:staged",
            include_character_navigation=False, staged_article_ids=() if selected is None else (selected,),
        )
        if not context["can_manage_session"]:
            return None
        details = {article["id"]: article for article in context["staged_articles"]}
        if not recovery and selected is not None and selected not in details:
            abort(404)
        context["staged_articles"] = list(details.values()) if recovery else [
            dict(details[header.id], opened_from_queue=True) if header.id in details else {
                "id": header.id, "title": header.title, "created_at_label": format_session_timestamp(header.created_at),
                "queue_header": True,
            }
            for header in headers
        ]
        if recovery:
            context["staged_recovery_count"] = len(headers)
        context["staged_selected_article_id"] = selected
        return context

    build_campaign_dm_content_page_context = partial(
        build_dm_content_page_context,
        load_campaign_context=load_campaign_context,
        get_campaign_dm_content_service=get_campaign_dm_content_service,
        build_campaign_systems_control_context=build_campaign_systems_control_context,
        get_systems_service=get_systems_service,
        get_campaign_page_store=get_campaign_page_store,
        get_campaign_session_service=get_campaign_session_service,
        get_character_repository=get_character_repository,
        build_campaign_session_page_context=build_campaign_session_page_context,
        read_staged_article_document=read_campaign_dm_staged_document,
        normalize_session_article_form_mode=normalize_session_article_form_mode,
    )

    def native_systems_management_renderer(endpoint):
        if (can_access_campaign_systems_entry is not _systems_management_auth.can_access_campaign_systems_entry
                or can_manage_campaign_systems is not _systems_management_auth.can_manage_campaign_systems
                or get_repository is not native_wiki_repository
                or get_current_user is not _systems_management_auth.get_current_user):
            return False
        if endpoint != "campaign_dm_content_subpage_view":
            return True
        if (not _function_recipe_matches(_SYSTEMS_MANAGEMENT_DM_RENDERER, build_campaign_dm_content_page_context.func)
                or _systems_management_dm_routes.can_manage_campaign_systems is not can_manage_campaign_systems
                or _systems_management_dm_routes.normalize_dm_content_subpage is not normalize_dm_content_subpage):
            return False
        return all(
            type(receiver) is kind and not {"__getattr__", "__getattribute__"} & vars(kind).keys()
            and all(name not in vars(receiver) and _function_recipe_matches(recipe, vars(kind).get(name))
                    for name, recipe in methods)
            for receiver, (kind, methods) in zip(
                (campaign_dm_content_service, campaign_dm_content_service.store,
                 campaign_session_service, campaign_session_service.store),
                _SYSTEMS_MANAGEMENT_DM_READS,
            )
        )

    app.extensions["_systems_management_native_sources"] = (
        systems_service, repository_store, native_systems_management_renderer,
    )

    manager_wiki_context_inputs = build_campaign_dm_content_page_context.keywords.copy()

    def native_manager_wiki_document():
        from .committed_publication import manager_content_read_request, manager_edit_recovery_request

        slug = (request.view_args or {}).get("campaign_slug")
        if not (manager_content_read_request(slug) or manager_edit_recovery_request(slug)):
            return True
        return (get_repository is native_wiki_repository
                and app.extensions.get("repository_store") is repository_store
                and app.extensions.get("publishing_dm_content_context_builder") is build_campaign_dm_content_page_context
                and build_campaign_dm_content_page_context.keywords == manager_wiki_context_inputs
                and _function_recipe_matches(_SYSTEMS_MANAGEMENT_DM_RENDERER, build_campaign_dm_content_page_context.func)
                and _manager_wiki_routes._get_edit_page_record is _MANAGER_WIKI_EDIT_RECORD
                and _function_recipe_matches(_MANAGER_WIKI_EDIT_BODY, _MANAGER_WIKI_EDIT_RECORD.__wrapped__)
                and all(_function_recipe_matches(recipe, vars(module).get(name))
                        for module, name, recipe in _MANAGER_WIKI_BROWSER_PROVIDERS)
                and native_manager_page_store(get_campaign_page_store())
                and native_wiki_removal_builder(_systems_management_dm_routes.build_dm_player_wiki_removal_safety_index)
                and dm_content_summary_providers() and wiki_removal_providers())

    read_manager_wiki_document = partial(manager_content_document, qualified=native_manager_wiki_document)
    manager_recovery_dispatch = {}
    manager_context_processors = tuple(app.template_context_processors[None])

    def read_manager_edit_recovery(view, *, native_providers):
        def qualified():
            handler = app.view_functions.get(request.endpoint)
            body = getattr(handler, "__wrapped__", None)
            return (handler is not None and body is not None
                    and manager_recovery_dispatch.get(request.endpoint) == (handler, handler.__code__, body, body.__code__)
                    and not request.blueprints
                    and tuple(app.template_context_processors[None]) == manager_context_processors
                    and native_providers())

        return manager_edit_recovery_document(view, qualified=qualified)

    def native_wiki_edit_recovery():
        return (native_manager_wiki_document()
                and all(_function_recipe_matches(recipe, vars(_manager_wiki_routes).get(name))
                        for name, recipe in _MANAGER_WIKI_RECOVERY_PROVIDERS))

    register_publishing_routes(
        app,
        read_edit=read_manager_wiki_document,
        read_recovery=partial(read_manager_edit_recovery, native_providers=native_wiki_edit_recovery),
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
        read_campaign=manager_campaign_read,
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

    mechanics_authorize_code = build_mechanics_impact_access_context.__code__
    mechanics_cursor = mechanics_impact_kernel._cursor_codec
    mechanics_clock = mechanics_impact_kernel._clock
    mechanics_clock_code = mechanics_clock.__code__
    systems_document_callbacks = {
        name: (callback, callback.__code__) for name, callback in (
            ("load_campaign", load_campaign_context), ("get_service", get_systems_service),
            ("build_entry_context", build_campaign_systems_entry_context),
        )
    }
    mechanics_owner_callbacks = {
        name: (callback, callback.__code__)
        for name, callback in mechanics_impact_kernel._inventory_adapters.items()
    }

    def native_systems_document_read():
        from .auth import native_current_read_authority
        from .systems_access import native_systems_document_catalog

        endpoint = request.endpoint
        dispatch, dispatch_code = systems_document_dispatch[endpoint]
        view, view_code, body = _SYSTEMS_DOCUMENT_VIEWS[endpoint]
        if (app.url_default_functions or get_repository is not native_wiki_repository
                or app.view_functions.get(endpoint) is not dispatch or dispatch.__code__ is not dispatch_code
                or dispatch.__wrapped__ is not view or vars(_systems_document_routes).get(endpoint) is not view
                or view.__code__ is not view_code
                or not _function_recipe_matches(body, getattr(view, "__wrapped__", view))
                or not all(_function_recipe_matches(recipe, vars(_systems_document_routes).get(name))
                           for name, recipe in _SYSTEMS_DOCUMENT_ROUTE_PROVIDERS)
                or app.extensions.get("systems_route_dependencies") is not systems_document_dependencies
                or any(getattr(systems_document_dependencies, name) is not callback or callback.__code__ is not code
                       for name, (callback, code) in systems_document_callbacks.items())
                or app.extensions.get("systems_service") is not systems_service
                or systems_service.repository_store is not repository_store
                or systems_service.store is not systems_store
                or not native_systems_document_catalog(systems_service) or not native_current_read_authority()
                or not all(_function_recipe_matches(recipe, globals().get(name))
                           for name, recipe in _SYSTEMS_DOCUMENT_AUTHORITY)):
            return False
        if endpoint == "campaign_systems_entry_detail":
            return True
        # Selected Character previews retain their separately owned read.
        if (len(request.query_string) > MECHANICS_IMPACT_BROWSER_REQUEST_TARGET_MAX_BYTES
                or "preview" in request.args or "character" in request.args):
            return False
        return (app.extensions.get("mechanics_impact_presenter") is mechanics_impact_presenter
                and app.extensions.get("mechanics_impact_kernel") is mechanics_impact_kernel
                and mechanics_impact_presenter.kernel is mechanics_impact_kernel
                and mechanics_impact_kernel.store is systems_store
                and mechanics_impact_kernel.systems_service is systems_service
                and mechanics_impact_kernel._cursor_codec is mechanics_cursor
                and mechanics_impact_kernel._clock is mechanics_clock and mechanics_clock.__code__ is mechanics_clock_code
                and mechanics_impact_kernel._authorize is build_mechanics_impact_access_context
                and build_mechanics_impact_access_context.__code__ is mechanics_authorize_code
                and all(_function_recipe_matches(recipe, vars(_systems_document_routes).get(name))
                        for name, recipe in _SYSTEMS_REVIEW_ROUTES)
                and type(mechanics_impact_kernel._inventory_adapters) is dict
                and mechanics_impact_kernel._inventory_adapters.keys() == mechanics_owner_callbacks.keys()
                and all(mechanics_impact_kernel._inventory_adapters[name] is callback and callback.__code__ is code
                        for name, (callback, code) in mechanics_owner_callbacks.items())
                and all(type(provider) is kind and not {"__getattr__", "__getattribute__"} & vars(kind).keys()
                        and all(name not in vars(provider) and _function_recipe_matches(recipe, vars(kind).get(name))
                                for name, recipe in methods)
                        for provider, (kind, methods) in zip(
                            (mechanics_impact_presenter, mechanics_impact_kernel, mechanics_cursor, character_repository,
                             campaign_page_store, campaign_combat_store, campaign_combat_preset_store),
                            _SYSTEMS_REVIEW_PROVIDERS, strict=True,
                        )))

    register_systems_routes(
        app,
        read_campaign=partial(manager_campaign_read, qualified=native_systems_document_read),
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
    systems_document_dependencies = app.extensions["systems_route_dependencies"]
    systems_document_dispatch = {
        name: (app.view_functions[name], app.view_functions[name].__code__) for name in _SYSTEMS_DOCUMENT_VIEWS
    }

    def native_visibility_edit_recovery():
        return (get_repository is native_wiki_repository
                and app.extensions.get("repository_store") is repository_store
                and native_visibility_recovery_renderers()
                and all(_function_recipe_matches(recipe, globals().get(name))
                        for name, recipe in _VISIBILITY_RECOVERY_PROVIDERS))

    register_campaign_visibility_browser_routes(
        app,
        read_campaign=manager_campaign_read,
        read_recovery=partial(read_manager_edit_recovery, native_providers=native_visibility_edit_recovery),
        dependencies=CampaignVisibilityBrowserDependencies(
            login_required=login_required,
            load_campaign_context=load_campaign_context,
            can_manage_campaign_visibility=can_manage_campaign_visibility,
            build_campaign_visibility_control_context=build_campaign_visibility_control_context,
            get_current_user=get_current_user,
            campaign_visibility_scopes=CAMPAIGN_VISIBILITY_SCOPES,
        ),
    )
    from .committed_publication import VISIBILITY_EDIT_RECOVERY_ENDPOINT, WIKI_EDIT_RECOVERY_ENDPOINTS

    for endpoint in (*WIKI_EDIT_RECOVERY_ENDPOINTS, VISIBILITY_EDIT_RECOVERY_ENDPOINT):
        handler = app.view_functions[endpoint]
        body = handler.__wrapped__
        manager_recovery_dispatch[endpoint] = (handler, handler.__code__, body, body.__code__)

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
    @manager_campaign_read
    def campaign_systems_control_panel_view(campaign_slug: str):
        load_campaign_context(campaign_slug)
        if not can_manage_campaign_systems(campaign_slug):
            abort(403)
        context = build_campaign_systems_control_context(campaign_slug)
        return render_template("campaign_systems_control_panel.html", **context)

    register_dm_content_page_routes(
        app,
        build_campaign_dm_content_page_context=build_campaign_dm_content_page_context,
        create_session_article_from_request=create_session_article_from_request,
        update_session_article_from_request=update_session_article_from_request,
        get_campaign_session_service=get_campaign_session_service,
        redirect_to_campaign_dm_content=redirect_to_campaign_dm_content,
        normalize_session_article_form_mode=normalize_session_article_form_mode,
        read_campaign=read_manager_wiki_document,
    )

    from .prepared_dm_status import bind_renderers as bind_prepared_dm_renderers
    bind_prepared_dm_renderers(app, build_campaign_combat_dm_live_state, build_live_json_response)
    register_combat_routes(
        app,
        build_campaign_combat_page_context=build_campaign_combat_page_context,
        player_combat_handoff_url=player_combat_handoff_url,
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

    register_combat_character_routes(
        app,
        parse_requested_combatant_id=parse_requested_combatant_id,
        build_campaign_combat_character_context=combat_character_reads.build_campaign_combat_character_context,
        require_explicit_combat_character_target_access=combat_character_reads.require_explicit_combat_character_target_access,
        build_combat_live_metadata=build_combat_live_metadata,
        build_live_json_response=build_live_json_response,
        build_campaign_combat_character_live_state=combat_character_reads.build_campaign_combat_character_live_state,
        run_combat_character_mutation=combat_character_commands.run_combat_character_mutation,
        get_character_state_service=get_character_state_service,
        load_campaign_context=load_campaign_context,
        campaign_supports_dnd5e_character_spellcasting_tools=campaign_supports_dnd5e_character_spellcasting_tools,
        resolve_projected_item_use_action=resolve_projected_item_use_action,
        build_equipment_state_form_values=build_equipment_state_form_values,
        run_combat_character_equipment_mutation=combat_character_commands.run_combat_character_equipment_mutation,
        get_systems_service=get_systems_service,
        build_character_item_catalog=build_character_item_catalog,
        equipment_state_page_records=equipment_state_page_records,
        build_divine_avatar_proposed_state_validator=build_divine_avatar_proposed_state_validator,
    )

    register_combat_command_routes(
        app,
        require_supported_combat_system=require_supported_combat_system,
        respond_to_campaign_combat_mutation=respond_to_campaign_combat_mutation,
        get_campaign_combat_service=get_campaign_combat_service,
        get_campaign_dm_content_service=get_campaign_dm_content_service,
        get_systems_service=get_systems_service,
        get_owned_character_slugs=get_owned_character_slugs,
        parse_expected_revision=parse_expected_revision,
        parse_expected_combatant_revision=parse_expected_combatant_revision,
        parse_hit_dice_current_values=parse_hit_dice_current_values,
    )

    register_character_routes(app)

    def get_character_roster_campaign(campaign_slug, repository_provider):
        if repository_provider is native_wiki_repository:
            return get_character_browser_campaign(campaign_slug, linked=False)
        return repository_provider().get_campaign(campaign_slug)

    register_character_roster_route(
        app,
        get_repository=get_repository,
        get_campaign=get_character_roster_campaign,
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
            load_campaign_context=load_campaign_context,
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
            get_campaign_page_store=get_campaign_page_store,
            character_sheet_return_href=character_sheet_return_href,
            render_character_level_up_page=render_character_level_up_page,
            attach_live_response_diagnostics=attach_live_response_diagnostics,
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
            allows_selected_full_review=_allows_selected_full_level_up_review,
            allow_combined_readback=True,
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
            present_cultivation_character=lambda *args, **kwargs: (
                present_xianxia_cultivation_character(*args, **kwargs)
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
            render_protected_character_conflict=render_protected_character_conflict,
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
            ordinary_review_authority_provider=character_publication_coordinator.numeric_authority_provider,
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
        load_character_campaign_context=load_character_campaign_context,
        get_character_repository=get_character_repository,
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
        build_item_catalog=build_character_item_catalog,
        coordinator=character_publication_coordinator,
        redirect_to_character_mode=redirect_to_character_mode,
        has_session_mode_access=lambda *args, **kwargs: has_session_mode_access(*args, **kwargs),
        get_current_user=lambda: get_current_user(),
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

    from .campaign_rules_settings import register_routes
    register_routes(app)
    return app
