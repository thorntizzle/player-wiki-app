"""GM NPC library and selected encounter controls within Play."""
from contextvars import ContextVar
from pathlib import Path

from flask import abort, current_app, request

from ._native_read_policy import _capture_function_recipe, _function_recipe_matches
from .auth import (
    campaign_systems_search_visibilities,
    can_access_campaign_systems_entry,
    can_manage_campaign_combat,
    can_manage_campaign_dm_content,
    get_effective_campaign_systems_entry_visibility,
    get_systems_service,
)
from .campaign_dm_content_service import CampaignDMContentService
from .campaign_dm_content_store import CampaignDMContentStore
from .character_presenter import render_campaign_markdown
from .combat_models import COMBAT_SOURCE_KIND_DM_STATBLOCK, COMBAT_SOURCE_KIND_SYSTEMS_MONSTER
from .db import get_db
from .systems_service import SystemsService
from .systems_store import SystemsStore
from .system_policy import supports_combat_tracker


_NPC_SOURCE_METHODS = {
    kind: tuple((name, _capture_function_recipe(vars(kind)[name])) for name in names)
    for kind, names in (
        (CampaignDMContentService, ("get_statblock",)),
        (CampaignDMContentStore, ("get_statblock", "existing_statblock_ids", "_map_statblock")),
        (SystemsService, ("available_monster_reference_keys", "get_entry_for_campaign",
                          "get_entry_by_slug_for_campaign", "_load_entry_for_campaign",
                          "_load_entry_by_slug_for_campaign", "get_campaign_library_slug",
                          "get_campaign_library", "campaign_exists_for_read", "_get_campaign",
                          "ensure_builtin_library_seeded", "is_entry_enabled_for_campaign",
                          "get_campaign_source_state", "list_campaign_source_states",
                          "_campaign_source_state_map", "_build_campaign_source_states",
                          "_campaign_entry_override_map", "get_default_entry_visibility_for_campaign",
                          "get_durable_revision", "get_cache_context", "_combat_detail_preparation",
                          "_policy_read_cache_namespace", "_ensure_builtin_reference_entries_seeded",
                          "_ensure_xianxia_systems_entries_seeded", "_campaign_policy_inputs",
                          "_campaign_source_seed_map", "_resolve_campaign_source_state",
                          "_default_enabled_for_source", "_default_visibility_for_source",
                          "_normalize_or_default_visibility", "default_source_entry_visibility",
                          "_entry_default_visibility_for_source", "_source_catalog_entry",
                          "clamp_visibility_for_source")),
        (SystemsStore, ("monster_reference_candidates", "get_library", "get_source",
                        "list_sources", "get_campaign_enabled_source", "list_campaign_enabled_sources",
                        "_map_library", "_map_source", "_map_campaign_enabled_source",
                        "get_entry", "get_entry_by_slug", "_map_entry", "_entry_fields", "_load_json_object",
                        "get_durable_revision", "get_campaign_entry_override", "list_campaign_entry_overrides",
                        "_map_campaign_entry_override")),
    )
}
_NPC_SOURCE_FIELDS = {
    CampaignDMContentService: frozenset({"store"}),
    CampaignDMContentStore: frozenset(),
    SystemsService: frozenset({"store", "repository_store", "_character_read_view", "_combat_detail_scope"}),
    SystemsStore: frozenset(),
}
_NPC_SOURCE_DECLARATIONS = {
    kind: (kind.__mro__, tuple((base, dict(vars(base))) for base in kind.__mro__ if base is not object))
    for kind in _NPC_SOURCE_FIELDS
}
_MONSTER_ACCESS = _capture_function_recipe(can_access_campaign_systems_entry)
_MONSTER_VISIBILITY = _capture_function_recipe(get_effective_campaign_systems_entry_visibility)


def _native_source_receiver(receiver, kind):
    # The metadata path skips the ordinary record mapper. An extra receiver
    # attribute or replaced declaration can change the identity it would map.
    mro, declarations = _NPC_SOURCE_DECLARATIONS[kind]
    if type(receiver) is not kind or kind.__mro__ is not mro:
        return False
    for base, expected in declarations:
        current = vars(base)
        if len(current) != len(expected) or any(current.get(name) is not value for name, value in expected.items()):
            return False
    state = object.__getattribute__(receiver, "__dict__")
    if any(type(name) is not str for name in state) or state.keys() != _NPC_SOURCE_FIELDS[kind]:
        return False
    return all(
        _function_recipe_matches(recipe, vars(kind).get(name)) for name, recipe in _NPC_SOURCE_METHODS[kind]
    )


def _native_source_provider(service, service_kind, store_kind):
    return (
        _native_source_receiver(service, service_kind)
        and _native_source_receiver(service.store, store_kind)
    )


def native_play_npc_sources(visible_to):
    content = current_app.extensions["campaign_dm_content_service"]
    return (
        _native_source_provider(content, CampaignDMContentService, CampaignDMContentStore)
        and (not visible_to or _native_monster_source_provider(get_systems_service()))
    )


def _native_monster_source_provider(systems):
    return (
        _function_recipe_matches(_MONSTER_ACCESS, can_access_campaign_systems_entry)
        and _function_recipe_matches(_MONSTER_VISIBILITY, get_effective_campaign_systems_entry_visibility)
        and _native_source_provider(systems, SystemsService, SystemsStore)
        and systems.repository_store is current_app.extensions.get("repository_store")
        and type(systems._combat_detail_scope) is ContextVar
        and systems._combat_detail_scope.get() is None
    )


def _npc_record_id(value):
    try:
        statblock_id = int(value)
    except (TypeError, ValueError):
        return None
    return statblock_id if 0 < statblock_id <= 2**63 - 1 else None


def _load_monster(campaign_slug, reference, systems):
    entry = systems.get_entry_for_campaign(campaign_slug, reference)
    if (entry is not None and entry.entry_type == "monster"
            and can_access_campaign_systems_entry(campaign_slug, entry.slug, systems_service=systems)):
        return entry
    return None


def combat_npc_detail_arguments(campaign_slug, combatants, *, visible_to, is_admin):
    """Map each source-backed NPC to detail arguments, or empty arguments for recovery."""
    statblocks = {}
    monsters = {}
    for row in combatants:
        if not row.is_npc:
            continue
        if row.source_kind == COMBAT_SOURCE_KIND_DM_STATBLOCK:
            statblocks[row.id] = _npc_record_id(row.source_ref)
        elif row.source_kind == COMBAT_SOURCE_KIND_SYSTEMS_MONSTER:
            monsters[row.id] = row.source_ref.strip() if len(row.source_ref) <= 512 else ""

    detail_args = {}
    if statblocks:
        content = current_app.extensions["campaign_dm_content_service"]
        ids = {key for key in statblocks.values() if key is not None}
        if _native_source_provider(content, CampaignDMContentService, CampaignDMContentStore):
            available = content.store.existing_statblock_ids(campaign_slug, ids)
        else:
            available = {key for key in ids if content.get_statblock(campaign_slug, key) is not None}
        detail_args.update(
            (row_id, {"statblock": key} if key in available else {})
            for row_id, key in statblocks.items()
        )
    if monsters:
        available = set()
        if visible_to:
            systems = get_systems_service()
            keys = {key for key in monsters.values() if key}
            if _native_monster_source_provider(systems):
                available = systems.available_monster_reference_keys(
                    campaign_slug, keys, visible_to=visible_to, is_admin=is_admin,
                )
            else:
                available = {key for key in keys if _load_monster(campaign_slug, key, systems) is not None}
        detail_args.update(
            (row_id, {"monster": key} if key in available else {})
            for row_id, key in monsters.items()
        )
    return detail_args


def can_open_play_npcs(campaign) -> bool:
    return supports_combat_tracker(campaign.system) and (
        can_manage_campaign_dm_content(campaign.slug) or can_manage_campaign_combat(campaign.slug)
    )


_PLAY_NPC_MUTATIONS = frozenset({
    "campaign_combat_set_current_turn", "campaign_combat_update_turn_value",
    "campaign_combat_update_vitals", "campaign_combat_update_resources",
    "campaign_combat_update_npc_resource", "campaign_combat_update_player_detail_visibility",
    "campaign_combat_add_condition", "campaign_combat_update_condition", "campaign_combat_delete_condition",
    "campaign_combat_delete_combatant",
})


def is_play_npc_action():
    return (request.method == "POST" and request.endpoint in _PLAY_NPC_MUTATIONS
            and request.form.get("return_view") == "play-npcs")


def _encounter_context(campaign_slug, combatant_ref, *, include_source_notes):
    from .play_combat_read import _combat_read_view, play_combat_editor_fields

    context = {}
    if not can_manage_campaign_combat(campaign_slug):
        return context, None
    service = current_app.extensions["campaign_combat_service"]
    combatant_id = _npc_record_id(combatant_ref)
    with _combat_read_view(get_db()):
        npcs = [row for row in service.list_combatants(campaign_slug) if row.is_npc]
        context["play_npc_encounter"] = npcs
        selected = next((row for row in npcs if row.id == combatant_id), None)
        if selected is None:
            return context, None
        tracker = service.get_tracker(campaign_slug)
        ids = [selected.id]
        conditions = service.list_conditions_by_combatant(campaign_slug, combatant_ids=ids)
        counters = service.list_resource_counters_by_combatant(campaign_slug, combatant_ids=ids)
        notes = service.list_resource_notes_by_combatant(campaign_slug, combatant_ids=ids) if include_source_notes else {}
        context.update(
            play_npc_controls={
                **play_combat_editor_fields(selected, conditions.get(selected.id, ())),
                "id": selected.id, "name": selected.display_name, "turn_value": selected.turn_value,
                "current": selected.id == tracker.current_combatant_id,
                "hp": selected.current_hp, "max_hp": selected.max_hp, "temp_hp": selected.temp_hp,
            },
            play_npc_revision=tracker.revision,
            play_npc_counters=counters.get(selected.id, ()),
            play_npc_notes=notes.get(selected.id, ()),
        )
    return context, selected


def build_play_npc_context(campaign):
    """Build the authorized library, or return None for an unavailable detail."""
    if not can_open_play_npcs(campaign):
        abort(404)
    campaign_slug = campaign.slug
    library_access = can_manage_campaign_dm_content(campaign_slug)
    query = request.args.get("q", "").strip()[:100]
    statblock_ref = request.args.get("statblock")
    monster_ref = request.args.get("monster")
    combatant_ref = request.args.get("combatant")
    if sum(value is not None for value in (statblock_ref, monster_ref, combatant_ref)) > 1:
        abort(404)
    if not library_access and any(key in request.args for key in ("q", "statblock", "monster")):
        return None
    encounter, selected = _encounter_context(campaign_slug, combatant_ref, include_source_notes=library_access)
    encounter["play_npc_library_access"] = library_access
    if combatant_ref is not None and selected is None:
        return None
    if not library_access:
        return encounter
    content = current_app.extensions["campaign_dm_content_service"]
    if selected is not None:
        if selected.source_kind == COMBAT_SOURCE_KIND_DM_STATBLOCK:
            statblock_ref = selected.source_ref
        elif selected.source_kind == COMBAT_SOURCE_KIND_SYSTEMS_MONSTER:
            monster_ref = selected.source_ref

    details = None
    if statblock_ref is not None:
        statblock_id = _npc_record_id(statblock_ref)
        statblock = (content.get_statblock(campaign_slug, statblock_id)
                     if statblock_id is not None else None)
        if statblock is not None:
            source_stats = (
                ("Armor class", statblock.armor_class),
                ("Max HP", statblock.max_hp),
                ("Speed", statblock.speed_text),
                ("Initiative", f"{statblock.initiative_bonus:+d}"),
            )
            details = {
                "title": statblock.title,
                "subtitle": statblock.subsection,
                "source_stats": [(label, value) for label, value in source_stats if value is not None and value != ""],
                "body_html": render_campaign_markdown(campaign, statblock.body_markdown),
            }

    visibilities = campaign_systems_search_visibilities(campaign_slug) if query or monster_ref is not None else ()
    if monster_ref is not None:
        if monster_ref and len(monster_ref) <= 512 and visibilities:
            from .systems_importer import Dnd5eSystemsImporter

            systems = get_systems_service()
            entry = _load_monster(campaign_slug, monster_ref, systems)
            if entry is not None:
                # The shared D&D formatter only reads the admitted record. No import files are needed.
                renderer = Dnd5eSystemsImporter(store=systems.store, systems_service=systems, data_root=Path())
                details = {"title": entry.title, "subtitle": f"Systems · {entry.source_id}",
                           "body_html": renderer.render_stored_monster_reference(entry)}

    if details is None and (statblock_ref is not None or monster_ref is not None) and selected is None:
        return None
    encounter["play_npc_detail"] = details
    if selected is not None:
        encounter["play_npc_source_unavailable"] = details is None and (statblock_ref is not None or monster_ref is not None)
        if details is None:
            encounter["play_npc_notes"] = ()
        return encounter

    return {
        **encounter,
        "play_npc_query": query,
        "play_npc_statblocks": content.list_statblock_summaries(campaign_slug, query=query),
        "play_npc_monsters": get_systems_service().search_entries_for_campaign(
            campaign_slug, query=query, entry_type="monster", limit=24, visible_to=visibilities,
        ) if query and visibilities else (),
    }
