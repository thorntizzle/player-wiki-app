"""Request adapters for selected prepared Character presentation sections.

Call these only after ordinary route authorization and native-provider/config
admission. Prepared sheet reads use current signed mechanics. The Play
chooser can read current source identities while its prepared directory refreshes.
Permission and active Session observations belong to this request.
"""
from __future__ import annotations
from .play_navigation import is_play_character_request

import hashlib
import json
import sqlite3
from contextlib import contextmanager
from types import SimpleNamespace

from flask import abort, current_app, g, request, url_for
from werkzeug.exceptions import HTTPException

from . import auth
from .character_routes import character_portrait_url
from .character_spell_mutation_routes import character_spell_manager_action_urls
from .db import get_db
from .committed_publication import CommittedSourceConflict
from .prepared_campaign_availability import read_summary, campaign_token, character_directory
from .prepared_character_live import (overlay_metadata, overlay_section, LiveOverlayUnavailable)
from .prepared_character_store import current_token, read_section, current_live_state
from .session_presenter import present_session_record
from . import prepared_character_compiler as _full_equipment_compiler
from ._native_read_policy import _function_recipe_matches as _full_equipment_recipe_matches

_FULL_EQUIPMENT_COMPILER_NAMESPACE = vars(_full_equipment_compiler)
_FULL_EQUIPMENT_BUILDER_RECIPE = _full_equipment_compiler._FULL_EQUIPMENT_BUILDER_RECIPE


def _full_equipment_candidate(db, campaign, character):
    """Optional current full pane; no retained-pair or state-epoch exemption."""
    namespace = _FULL_EQUIPMENT_COMPILER_NAMESPACE
    if (vars(_full_equipment_compiler) is not namespace
            or not _full_equipment_recipe_matches(_FULL_EQUIPMENT_BUILDER_RECIPE,
                                                  namespace.get("_full_equipment_builder"))):
        return None
    builder = namespace["_full_equipment_builder"](current_app._get_current_object())
    if builder is None:
        return None
    helper = namespace["_full_equipment"]
    try:
        metadata, token = _metadata(db, campaign.slug, character,
            campaign_context=campaign, include_notes=False, include_note_count=True,
            required=False, consume=False)
        if metadata is None:
            return None
        envelope = helper.check_section(read_section(db, campaign.slug, character, "equipment_full"))["equipment"]
        selected = envelope["presentation"]
        if (selected["slug"] != character or selected["name"] != metadata["name"]
                or selected["state_revision"] != metadata["private_baseline_state_revision"]):
            return None
        metadata["private_equipment_avatar_variants"] = envelope["avatar_variants"]
        selected = overlay_section(selected, metadata)
        selected["portrait"] = metadata.get("portrait")
        if namespace["_full_equipment_builder"](current_app._get_current_object()) is not builder:
            return None
        return metadata, token, selected, envelope["manager"]
    except CommittedSourceConflict:
        raise
    except (helper.UnsupportedFullEquipment, LiveOverlayUnavailable,
            KeyError, TypeError, ValueError, RecursionError):
        return None


_READ_LABELS = {
    "quick": "Quick Reference", "spellcasting": "Spellcasting", "features": "Features",
    "equipment": "Equipment", "inventory": "Inventory", "personal": "Personal",
    "portrait": "Portrait", "notes": "Notes",
}
_SESSION_LABELS = {
    "overview": "Overview", "spells": "Spells", "resources": "Resources",
    "features": "Features", "equipment": "Equipment", "inventory": "Inventory",
    "abilities_skills": "Abilities and Skills", "notes": "Notes", "personal": "Personal",
}
_PREPARING = "Character preparation is pending or unavailable. Refresh after preparation finishes."
_ROSTER_VISIBLE_FIELDS = (
    "slug", "name", "class_level_text", "species", "background",
    "current_hp", "max_hp", "temp_hp", "resource_preview",
)


def _eligible(enabled, page, allowed, *, status_code=200, protected_conflict=False,
              notes_draft=None, physical_description_draft=None, background_draft=None,
              requested_confirm_rest=None, allow_long_rest=False):
    confirm_rest = (request.values.get("confirm_rest", "")
                    if requested_confirm_rest is None else requested_confirm_rest)
    return bool(enabled and request.method in {"GET", "HEAD"}
                and status_code == 200 and not protected_conflict
                and all(value is None for value in
                        (notes_draft, physical_description_draft, background_draft))
                and (not str(confirm_rest or "").strip()
                     or allow_long_rest and str(confirm_rest).strip().lower() == "long")
                and request.args.get("manage") != "1" and page in allowed)


@contextmanager
def _snapshot():
    db = get_db()
    # This adapter owns no ambient writer/source snapshot. Re-entering a
    # protected mutation response must take its original route instead.
    if db.in_transaction:
        abort(503, description=_PREPARING)
    db.execute("BEGIN")
    try:
        yield db
    finally:
        db.rollback()


def _campaign(db, slug, *, required=True, include_directory=False):
    summary = read_summary(db, slug, include_directory=include_directory)
    refresh_directory = include_directory and summary is None
    if refresh_directory:
        summary = read_summary(db, slug, include_directory=False)
    if summary is None:
        if not required:
            return None
        abort(503, description=_PREPARING)
    if not summary.get("exists"):
        abort(404)
    fields = summary.get("campaign")
    if summary.get("health") != "ready" or not isinstance(fields, dict):
        if not required:
            return None
        abort(503, description=_PREPARING)
    if fields.get("slug") != slug or fields.get("system") != "DND-5E":
        if not required:
            return None
        abort(503, description=_PREPARING)
    token = campaign_token(db, slug, include_directory=include_directory)
    if token is None:
        if not required:
            return None
        abort(503, description=_PREPARING)
    if refresh_directory:
        try:
            summary["character_directory"] = character_directory(current_app, slug)
            summary["directory_schema"] = 1
        except (CommittedSourceConflict, ValueError, sqlite3.Error):
            if not required:
                return None
            abort(503, description=_PREPARING)
    consumed = getattr(g, "prepared_campaign_reads", None)
    if consumed is None:
        consumed = g.prepared_campaign_reads = []
    consumed.append((slug, token, include_directory))
    return SimpleNamespace(**{key: fields[key] for key in
        ("slug", "title", "summary", "system", "current_session")},
        _prepared_directory_schema=summary.get("directory_schema"),
        _prepared_directory=summary.get("character_directory"), _prepared_token=token)


def _directory(campaign, *, required=True):
    rows = campaign._prepared_directory
    fields = {"slug", "name", "class_level_text", "species", "background", "search_text"}
    if (type(campaign._prepared_directory_schema) is not int
            or campaign._prepared_directory_schema != 1 or type(rows) is not list or len(rows) > 50
            or any(type(row) is not dict or set(row) != fields
                   or any(type(row[key]) is not str for key in fields)
                   or not row["slug"] or not row["name"] for row in rows)
            or len({row["slug"] for row in rows}) != len(rows)):
        if not required:
            return None
        abort(503, description=_PREPARING)
    return rows


def _source_slugs(db, campaign, character=None):
    # Identity-only roster observation: no canonical JSON, record hydration or
    # source-authority proof. Missing preparation cannot hide an active source.
    query = """SELECT current.object_ref
        FROM main.committed_source_current AS current
        JOIN main.committed_source_generations AS generation
          ON generation.campaign_slug=current.campaign_slug
          AND generation.object_kind=current.object_kind
          AND generation.object_ref=current.object_ref
          AND generation.revision=current.revision
        WHERE current.campaign_slug=? AND current.object_kind='character'
          AND generation.tombstone=0 AND generation.system_code='DND-5E'"""
    parameters = [campaign]
    if character is not None:
        query += " AND current.object_ref=?"
        parameters.append(character)
    rows = db.execute(query + " ORDER BY current.object_ref LIMIT 257", parameters).fetchall()
    if len(rows) > 256:
        abort(503, description=_PREPARING)
    return [str(row[0]) for row in rows]


def _consume_character(campaign, character, token, observation):
    consumed = getattr(g, "prepared_character_reads", None)
    if consumed is None:
        consumed = g.prepared_character_reads = []
    consumed.append((campaign, character, token, observation))


def build_native_session_roster_cards(campaign, records, *, enabled,
                                     selected_character_slug=None,
                                     requested_subpage=None, requested_confirm_rest=None,
                                     notes_draft=None, physical_description_draft=None,
                                     background_draft=None):
    """Optionally replace visible native chooser cards, never native selection.

    The caller already authorized these records. Only the nine fields rendered
    by this chooser are compiled by the native roster recipe; omitted native
    authority/warning/hit-dice fields are not consumed here. No retained source
    authority identity becomes a current request authority.
    """
    page = str(request.args.get("page", "") if requested_subpage is None
               else requested_subpage).strip().lower() or "overview"
    if page == "inventory":
        from .prepared_character_runtime import participating_native_roster_request
        if not participating_native_roster_request(campaign.slug, selected_character_slug):
            return {}
        access = getattr(g, "prepared_roster_access_observation", None)
    else:
        access = getattr(g, "prepared_access_observation", None)
    if (not _eligible(enabled, page, {"equipment", "inventory"},
            requested_confirm_rest=requested_confirm_rest, notes_draft=notes_draft,
            physical_description_draft=physical_description_draft,
            background_draft=background_draft)
            or not is_play_character_request()
            or not current_app.config.get("PREPARED_CHARACTER_READS")
            or not getattr(g, "prepared_native_admitted", False)
            or campaign.slug not in current_app.config.get("PREPARED_CHARACTER_CAMPAIGNS", ())
            or getattr(campaign, "system", None) != "DND-5E"
            or not access or access[0] != campaign.slug):
        return {}
    configured = current_app.config.get("PREPARED_CHARACTER_SLUGS", ())
    if not configured or selected_character_slug and selected_character_slug not in configured:
        return {}
    db = get_db()
    # Optional reuse cannot acquire, roll back or reject an ambient native
    # transaction. No prepared observation has been consumed at this point.
    if db.in_transaction:
        return {}
    from .character_presenter import present_character_directory
    from .prepared_character_live import _same

    identities = present_character_directory(records)
    cards = {}
    with _snapshot() as db:
        for record, identity in zip(records, identities):
            definition = record.definition
            slug = definition.character_slug
            if (slug not in configured or definition.campaign_slug != campaign.slug
                    or definition.system != "DND-5E" or definition.status != "active"
                    or record.state_record.campaign_slug != campaign.slug
                    or record.state_record.character_slug != slug
                    or type(record.committed_revision) is not int
                    or type(record.state_record.revision) is not int):
                continue
            # Source/live acquisition owns its conflicts and fatal outcomes.
            # Only detached display validation/overlay may decline a card.
            metadata = read_section(db, campaign.slug, slug, "metadata")
            token = current_token(db, campaign.slug, slug)
            live = current_live_state(db, campaign.slug, slug, strict=True)
            try:
                if (type(metadata) is not dict or token is None or live is None
                        or metadata.get("campaign_slug") != campaign.slug
                        or metadata.get("character_slug") != slug
                        or metadata.get("system") != definition.system
                        or metadata.get("status") != definition.status
                        or metadata.get("name") != definition.name
                        or type(metadata.get("committed_revision")) is not int
                        or metadata["committed_revision"] != record.committed_revision
                        or live["revision"] != record.state_record.revision
                        or not _same(live["state"], record.state_record.state)):
                    continue
                observation = (live["epoch"], live["revision"])
                item = overlay_metadata(metadata, live["state"], live["revision"], observation)
                roster = item.get("roster")
                if (type(roster) is not dict
                        or any(field not in roster for field in _ROSTER_VISIBLE_FIELDS)
                        or any(type(roster.get(field)) is not str or roster[field] != identity[field]
                               for field in _ROSTER_VISIBLE_FIELDS[:5])
                        or any(type(roster[field]) is not int or roster[field] < 0
                               for field in ("current_hp", "temp_hp"))
                        or type(roster["max_hp"]) not in (int, str)
                        or type(roster["resource_preview"]) is not list
                        or len(roster["resource_preview"]) > 3
                        or any(type(row) is not dict or set(row) != {"label", "value"}
                               or any(type(row[key]) is not str for key in ("label", "value"))
                               for row in roster["resource_preview"])):
                    continue
                card = {**identity, **{field: roster[field] for field in _ROSTER_VISIBLE_FIELDS}}
            except (LiveOverlayUnavailable, KeyError, TypeError, ValueError, RecursionError):
                # Unsupported display data declines before consumption. Source
                # conflicts/fatal handles and native producers are never caught.
                continue
            _consume_character(campaign.slug, slug, token, observation)
            cards[slug] = card
    return cards


def _metadata(db, campaign, character, *, campaign_context, include_notes=True,
              include_note_count=False, required=True, consume=True, _dependency=None):
    # Only Equipment and full Inventory supply this after paired signatures,
    # explicit source/nonstate basis and complete restored-state proof. This
    # does not admit the retained version for any other selected section.
    metadata = read_section(db, campaign, character, "metadata") if _dependency is None else _dependency[0]
    token = current_token(db, campaign, character) if _dependency is None else _dependency[1]
    if (not isinstance(metadata, dict) or token is None
            or metadata.get("campaign_slug") != campaign
            or metadata.get("character_slug") != character
            or type(metadata.get("state_revision")) is not int
            or type(metadata.get("status")) is not str
            or not isinstance(metadata.get("shell"), dict)):
        if not required:
            return None, None
        abort(503, description=_PREPARING)
    if not required and metadata["status"] != "active":
        abort(404)
    live = current_live_state(db, campaign, character) if _dependency is None else _dependency[2]
    if live is None:
        raise LiveOverlayUnavailable()
    observation = (live["epoch"], live["revision"])
    metadata = overlay_metadata(metadata, live["state"], live["revision"], observation)
    if include_notes or include_note_count:
        from .prepared_character_notes import render_live_notes
        try:
            markdown, html, count = render_live_notes(campaign_context, metadata.get("notes_live_model"), live["state"])
            counts = metadata.get("section_counts")
            if type(counts) is not dict:
                raise ValueError("Unsupported prepared Notes counts")
            counts["notes"] = count
            if include_notes:
                metadata["private_live_notes"] = {"player_notes_markdown": markdown, "player_notes_html": html}
        except (TypeError, ValueError, KeyError, RecursionError):
            raise LiveOverlayUnavailable() from None
    if consume:
        _consume_character(campaign, character, token, observation)
    # Every consumed roster state participates in the fresh closing check.
    return metadata, token


def _equipment_candidate(db, campaign, character, identity):
    """Decline only before consuming a selected Equipment display.

    No producer or authority is entered here. Authentication, inactive targets,
    and source conflicts keep their normal outcomes. Prior observations remain
    in the closing-freshness lists even when this optional pane declines.
    """
    from .prepared_character_equipment import (check_section, UnsupportedEquipment,
                                               overlay_dependency_manager)
    try:
        metadata, token = _metadata(db, campaign.slug, character,
            campaign_context=campaign, include_notes=False, include_note_count=True,
            required=False, consume=False)
        dependency = False
        if metadata is None:
            from .prepared_character_store import (read_equipment_dependency_pair,
                                                    equipment_observation_basis)
            pair = read_equipment_dependency_pair(db, campaign.slug, character)
            if pair is None:
                return None
            original_metadata, raw_equipment, current = pair
            envelope = check_section(raw_equipment)
            live = current_live_state(db, campaign.slug, character, strict=True)
            if live is None:
                return None
            manager = overlay_dependency_manager(envelope, live["state"],
                equipment_observation_basis(db, campaign.slug, character),
                campaign=campaign.slug, character=character)
            metadata, token = _metadata(db, campaign.slug, character,
                campaign_context=campaign, include_notes=False, include_note_count=True,
                required=False, consume=False, _dependency=(original_metadata, current, live))
            if metadata is None:
                return None
            dependency = True
        else:
            envelope = check_section(read_section(db, campaign.slug, character, "equipment"))
            manager = envelope["manager"]
        if metadata["status"] != "active":
            abort(404)
        if metadata.get("name") != identity["name"]:
            return None
        selected = envelope["presentation"]
        if (selected["slug"] != character or selected["name"] != metadata["name"]
                or selected["state_revision"] != metadata["private_baseline_state_revision"]):
            return None
        metadata["private_equipment_avatar_variants"] = envelope["avatar_variants"]
        selected = overlay_section(selected, metadata)
        selected["portrait"] = metadata.get("portrait")
        if dependency:
            g.prepared_equipment_dependency_admitted = True
        return metadata, token, selected, manager
    except CommittedSourceConflict:
        # This ValueError subclass belongs to source admission, not an optional
        # Equipment display decline followed by native rendering.
        raise
    except (UnsupportedEquipment, LiveOverlayUnavailable, KeyError, TypeError, ValueError, RecursionError):
        return None


def _inventory_candidate(db, campaign, character, identity):
    """Decline an optional pane before consuming its selected observation."""
    from .prepared_character_inventory import (
        UnsupportedInventory, check_section, overlay, native_policy,
    )
    if not native_policy():
        return None
    try:
        metadata, token = _metadata(db, campaign.slug, character,
            campaign_context=campaign, include_notes=False, include_note_count=True,
            required=False, consume=False)
        if metadata is None:
            return None
        envelope = check_section(read_section(db, campaign.slug, character, "inventory"))
        selected = envelope["presentation"]
        if (metadata.get("name") != identity["name"]
                or selected["slug"] != character or selected["name"] != metadata["name"]
                or selected["state_revision"] != metadata["private_baseline_state_revision"]):
            return None
        selected = overlay(envelope, metadata)
        selected["portrait"] = metadata.get("portrait")
        return metadata, token, selected
    except CommittedSourceConflict:
        raise
    except (UnsupportedInventory, LiveOverlayUnavailable, KeyError, TypeError, ValueError, RecursionError):
        return None


def _selected(db, campaign, character, metadata, section):
    if metadata.get("status") != "active":
        abort(404)
    selected = read_section(db, campaign, character, section)
    if not isinstance(selected, dict):
        abort(503, description=_PREPARING)
    if section == "issues":
        selected = {
            **dict(metadata.get("header") or {}),
            "slug": character, "name": metadata["name"],
            "state_revision": metadata["state_revision"], "prepared_issues": selected,
        }
    elif (selected.get("slug") != character
          or selected.get("state_revision") != metadata["private_baseline_state_revision"]):
        abort(503, description=_PREPARING)
    for key in ("death_save_summary", "divine_avatar_forms_state"):
        selected.setdefault(key, metadata.get("shell", {}).get(key))
    selected["portrait"] = metadata.get("portrait")
    return selected if section == "issues" else overlay_section(selected, metadata)


def _full_inventory_candidate(db, campaign, character):
    """Use only current data or a fully proved selected-display dependency."""
    from .app import _native_full_inventory_manager_builder
    from .prepared_character_inventory_full import (
        check_section, check_manager, overlay, UnsupportedFullInventory,
    )
    if _native_full_inventory_manager_builder(current_app._get_current_object()) is None:
        return None
    include_external_choices = auth.can_manage_campaign_content(campaign.slug)
    try:
        metadata, token = _metadata(db, campaign.slug, character,
            campaign_context=campaign, include_notes=False, include_note_count=True,
            required=False, consume=False)
        dependency = False
        if metadata is None:
            from .prepared_character_store import (read_inventory_dependency_pair,
                                                    equipment_observation_basis)
            from .prepared_character_inventory_dependency import overlay_dependency
            pair = read_inventory_dependency_pair(db, campaign.slug, character)
            if pair is None:
                return None
            original_metadata, raw_full_inventory, current = pair
            live = current_live_state(db, campaign.slug, character, strict=True)
            if live is None:
                return None
            envelope = overlay_dependency(
                original_metadata.get("inventory_quantity_dependency"),
                check_section(raw_full_inventory), live["state"],
                equipment_observation_basis(db, campaign.slug, character),
                campaign=campaign.slug, character=character)
            metadata, token = _metadata(db, campaign.slug, character,
                campaign_context=campaign, include_notes=False, include_note_count=True,
                required=False, consume=False, _dependency=(original_metadata, current, live))
            if metadata is None:
                return None
            dependency = True
        else:
            envelope = check_section(read_section(db, campaign.slug, character, "inventory_full"))
        selected = envelope["inventory"]["presentation"]
        if (selected["slug"] != character or selected["name"] != metadata["name"]
                or selected["state_revision"] != metadata["private_baseline_state_revision"]):
            return None
        selected = overlay(envelope, metadata, include_external_choices=include_external_choices)
        selected["portrait"] = metadata.get("portrait")
        manager = check_manager(envelope["manager"])
        manager["search_url"] = url_for("character_equipment_systems_item_search",
            campaign_slug=campaign.slug, character_slug=character)
        if dependency:
            g.prepared_inventory_quantity_dependency_admitted = True
        return metadata, token, selected, manager
    except CommittedSourceConflict:
        raise
    except (UnsupportedFullInventory, LiveOverlayUnavailable, KeyError, TypeError, ValueError, RecursionError):
        return None


def _links(labels, endpoint, campaign, character, page, *, session=False, mode=None, counts=None):
    links = []
    for slug, label in labels.items():
        kwargs = {"campaign_slug": campaign, "page": slug}
        kwargs["character" if session else "character_slug"] = character
        if session:
            kwargs["view"] = "character"
        else:
            kwargs["mode"] = mode
        links.append({"slug": slug, "label": label,
                      "count": int((counts or {}).get(slug, 0)),
                      "href": url_for(endpoint, **kwargs), "is_active": slug == page})
    return links


def _prepared_spell_manager(character, *, campaign_slug, character_slug, can_edit):
    """Detach native capability data from fresh viewer permission."""
    manager = character.pop("prepared_spell_manager", None) if character else None
    if manager:
        manager.update(character_spell_manager_action_urls(campaign_slug, character_slug))
        for section in manager["sections"]:
            section["can_manage"] = bool(can_edit and section.get("can_manage"))
    return manager


def _attach_portrait_url(character, campaign_slug, character_slug):
    portrait = character.get("portrait") if character else None
    if portrait:
        character["portrait"] = {**portrait, "url": character_portrait_url(campaign_slug, character_slug)}


def _rest_preview(db, campaign, character, metadata, state, *, record=None):
    """Read the signed rest capability in the caller's existing snapshot."""
    from .prepared_character_rest import native_rest_policies, preview_rest_plan
    from .prepared_character_writes import _configuration, _native_policies, _digest
    service = current_app.extensions.get("character_state_service")
    if (_configuration(campaign, character) is None or not _native_policies(service)
            or not native_rest_policies(service) or type(metadata) is not dict
            or metadata.get("campaign_slug") != campaign
            or metadata.get("character_slug") != character
            or metadata.get("status") != "active"):
        return None
    certificate = read_section(db, campaign, character, "write_constraints")
    if record is not None and (type(certificate) is not dict
            or certificate.get("definition_digest") != _digest(record.definition.to_dict())
            or metadata.get("committed_revision") != record.committed_revision):
        return None
    return preview_rest_plan(metadata.get("rest_plan"), certificate, state, "long")


def build_rest_preview(record, rest_type):
    """Optional API preview; route visibility/session authorization runs first."""
    from .character_models import CharacterRecord
    from .prepared_character_runtime import participating_request
    if (type(record) is not CharacterRecord or rest_type != "long"
            or request.endpoint != "api.character_rest_preview"
            or not participating_request(record.definition.campaign_slug,
                                         record.definition.character_slug)
            or get_db().in_transaction):
        return None
    campaign, character = record.definition.campaign_slug, record.definition.character_slug
    with _snapshot() as db:
        metadata = read_section(db, campaign, character, "metadata")
        token = current_token(db, campaign, character)
        live = current_live_state(db, campaign, character)
        if (token is None or live is None
                or live["revision"] != record.state_record.revision
                or live["state"] != record.state_record.state):
            return None
        preview = _rest_preview(db, campaign, character, metadata, live["state"], record=record)
        if preview is None:
            return None
        consumed = getattr(g, "prepared_character_reads", None)
        if consumed is None:
            consumed = g.prepared_character_reads = []
        consumed.append((campaign, character, token, (live["epoch"], live["revision"])))
        return preview


def _management(campaign, character, page, *, session=False):
    can_edit = auth.has_session_mode_access(campaign, character)
    can_repair = auth.can_manage_campaign_content(campaign)
    return {
        "prepared_character_view": True,
        "prepared_character_manager_href": (
            url_for("campaign_play_view", view="character", campaign_slug=campaign,
                    character=character, page=page, manage="1") if session else
            url_for("character_read_view", campaign_slug=campaign,
                    character_slug=character, page=page, manage="1")
        ) if can_edit else "",
        "prepared_character_repair_href": url_for(
            "character_read_view", campaign_slug=campaign, character_slug=character,
            page="controls", manage="1") if can_repair else "",
    }


def build_character_context(campaign_slug, character_slug, *, enabled,
                            requested_subpage=None, force_session_mode=False,
                            status_code=200, protected_conflict=False, notes_draft=None,
                            physical_description_draft=None, background_draft=None):
    """Return character_read.html kwargs, or None for a legacy-only request."""
    page = str(request.values.get("page", "") if requested_subpage is None
               else requested_subpage).strip().lower() or "quick"
    # The existing prepared character context presents read-mode controls.
    # Preserve the legacy Notes session-mode form/draft behavior separately.
    if page == "notes" and (force_session_mode or request.values.get("mode", "").strip().lower() == "session"):
        return None
    if page == "equipment" and (force_session_mode
            or request.values.get("mode", "").strip().lower() not in {"", "read"}
            or request.values.get("confirm_rest", "").strip()):
        return None
    if not _eligible(enabled, page, {"quick", "features", "spellcasting", "issues", "notes", "inventory", "equipment"},
                     status_code=status_code, protected_conflict=protected_conflict,
                     notes_draft=notes_draft, physical_description_draft=physical_description_draft,
                     background_draft=background_draft, allow_long_rest=True):
        return None
    if page == "inventory" and request.values.get("confirm_rest", "").strip():
        return None
    can_edit = auth.has_session_mode_access(campaign_slug, character_slug)
    requested_mode = request.values.get("mode", "").strip().lower()
    confirm_rest = request.values.get("confirm_rest", "").strip().lower()
    rest_preview = None
    inventory_manager = None
    equipment_manager = None
    with _snapshot() as db:
        campaign = _campaign(db, campaign_slug, required=page not in {"inventory", "equipment"})
        if campaign is None:
            return None
        if character_slug not in _source_slugs(db, campaign_slug, character_slug):
            abort(404)
        if page == "inventory":
            candidate = _full_inventory_candidate(db, campaign, character_slug)
            if candidate is None:
                return None
            metadata, _token, character, inventory_manager = candidate
            _consume_character(campaign_slug, character_slug, _token, tuple(metadata["_live_observation"]))
        elif page == "equipment":
            candidate = _full_equipment_candidate(db, campaign, character_slug)
            if candidate is None:
                return None
            metadata, _token, character, equipment_manager = candidate
            _consume_character(campaign_slug, character_slug, _token, tuple(metadata["_live_observation"]))
            g.prepared_full_equipment_admitted = True
        else:
            metadata, _token = _metadata(db, campaign_slug, character_slug, campaign_context=campaign)
        include_spells = bool(metadata.get("shell", {}).get("include_spellcasting"))
        if page == "spellcasting" and not include_spells:
            page = "quick"
        if page not in {"inventory", "equipment"}:
            character = _selected(db, campaign_slug, character_slug, metadata, page)
        if can_edit and (force_session_mode or requested_mode == "session") and confirm_rest == "long":
            rest_preview = _rest_preview(db, campaign_slug, character_slug,
                                         metadata, metadata["private_live_state"])
            if rest_preview is None:
                raise LiveOverlayUnavailable()
    _attach_portrait_url(character, campaign_slug, character_slug)
    labels = {key: value for key, value in _READ_LABELS.items()
              if key != "spellcasting" or include_spells}
    if can_edit:
        labels["controls"] = "Controls"
    labels["issues"] = "Issues (" + str(int(metadata.get("issue_count", 0))) + ")"
    readiness = metadata.get("level_up_readiness") if can_edit else None
    requested_mode = request.values.get("mode", "").strip().lower()
    return {
        "campaign": campaign, "character": character, "character_subpage": page,
        "character_subpages": _links(labels, "character_read_view", campaign_slug,
            character_slug, page, mode="session" if requested_mode == "session" and can_edit else None),
        "active_nav": "characters", "native_character_tools_supported": True,
        "can_use_session_mode": can_edit, "is_session_mode": False,
        "can_preview_character_update": auth.can_manage_campaign_session(campaign_slug),
        "can_repair_equipment_activation": auth.can_manage_campaign_content(campaign_slug),
        "can_level_up": bool(can_edit and readiness and readiness.get("status") == "ready"),
        "can_prepare_level_up": bool(auth.can_manage_campaign_session(campaign_slug)
            and readiness and readiness.get("status") == "repairable"),
        "can_use_xianxia_cultivation": False, "can_retrain": False,
        "level_up_readiness": readiness, "linked_feature_authoring_message": "",
        "rest_preview": rest_preview,
        "character_controls": None, "inventory_manager": inventory_manager if can_edit else None,
        "equipment_state_manager": equipment_manager, "spell_manager": _prepared_spell_manager(
            character, campaign_slug=campaign_slug, character_slug=character_slug, can_edit=can_edit),
        **_management(campaign_slug, character_slug, page),
    }


def build_session_context(campaign_slug, *, enabled, session_service,
                          selected_character_slug=None, requested_subpage=None,
                          requested_confirm_rest=None, notes_draft=None,
                          physical_description_draft=None, background_draft=None):
    """Return existing Session Character context without loading source records."""
    page = str(request.args.get("page", "") if requested_subpage is None
               else requested_subpage).strip().lower() or "overview"
    if not _eligible(enabled, page, {"overview", "features", "spells", "issues", "resources", "notes", "equipment", "inventory"},
                     requested_confirm_rest=requested_confirm_rest, notes_draft=notes_draft,
                     physical_description_draft=physical_description_draft,
                     background_draft=background_draft, allow_long_rest=True):
        return None
    confirm_rest = str(request.args.get("confirm_rest", "") if requested_confirm_rest is None
                       else requested_confirm_rest).strip().lower()
    # Rest confirmation remains on its existing native Equipment surface.
    if page in {"equipment", "inventory"} and confirm_rest:
        return None
    rest_preview = None
    can_manage = auth.can_manage_campaign_session(campaign_slug)
    can_view_workspace = auth.can_access_campaign_scope(campaign_slug, "session")
    role = auth.get_campaign_role(campaign_slug)
    user = auth.get_current_user()
    assignments = auth.get_auth_store().list_character_assignments_for_user(
        user.id, campaign_slug=campaign_slug) if user is not None else []
    owned = frozenset(item.character_slug for item in assignments)
    requested = str(request.args.get("character", "") if selected_character_slug is None
                    else selected_character_slug).strip()
    close_requested = selected_character_slug is None and can_manage and request.args.get("closed") == "1"
    with _snapshot() as db:
        campaign = _campaign(db, campaign_slug, required=page not in {"equipment", "inventory"},
                             include_directory=True)
        if campaign is None:
            return None
        directory = _directory(campaign, required=page not in {"equipment", "inventory"})
        if directory is None:
            return None
        identities = {row["slug"]: row for row in directory
                      if can_manage or row["slug"] in owned}
        if requested and requested not in identities:
            abort(403)
        selected = "" if close_requested else requested or next(
            (slug for slug in identities if slug in owned), "")
        equipment_candidate = None
        equipment_manager = None
        inventory_candidate = None
        if page == "inventory":
            if not selected:
                return None
            inventory_candidate = _inventory_candidate(db, campaign, selected, identities[selected])
            if inventory_candidate is None:
                return None
        if selected and page == "equipment":
            equipment_candidate = _equipment_candidate(db, campaign, selected, identities[selected])
            if equipment_candidate is None:
                return None
        roster = {}
        for slug, identity_card in identities.items():
            if slug == selected:
                if equipment_candidate is not None:
                    item, token, _equipment_character, equipment_manager = equipment_candidate
                    _consume_character(campaign_slug, slug, token, tuple(item["_live_observation"]))
                elif inventory_candidate is not None:
                    item, token, _inventory_character = inventory_candidate
                    _consume_character(campaign_slug, slug, token, tuple(item["_live_observation"]))
                else:
                    item, token = _metadata(db, campaign_slug, slug, campaign_context=campaign)
                if item.get("status") != "active" or item.get("name") != identity_card["name"]:
                    abort(503, description=_PREPARING)
                roster[slug] = (item, token)
            else:
                try:
                    item, token = _metadata(db, campaign_slug, slug, campaign_context=campaign,
                                            include_notes=False)
                    if item.get("status") != "active" or item.get("name") != identity_card["name"]:
                        item, token = None, None
                except HTTPException as exc:
                    if exc.code != 503:
                        raise
                    item, token = None, None
                except LiveOverlayUnavailable:
                    item, token = None, None
                roster[slug] = (item, token)
        character = None
        metadata = None
        if selected:
            metadata, token = roster[selected]
            include_spells = bool(metadata.get("shell", {}).get("include_spellcasting"))
            if page == "spells" and not include_spells:
                page = "overview"
            section = {"overview": "session_overview", "spells": "session_spells"}.get(page, page)
            character = (inventory_candidate[2] if inventory_candidate is not None
                         else equipment_candidate[2] if equipment_candidate is not None
                         else _selected(db, campaign_slug, selected, metadata, section))
            if confirm_rest == "long":
                rest_preview = _rest_preview(db, campaign_slug, selected,
                                             metadata, metadata["private_live_state"])
                if rest_preview is None:
                    raise LiveOverlayUnavailable()
    active_record = session_service.get_active_session(campaign_slug)
    active_session = None
    if active_record is not None and can_view_workspace:
        count = session_service.count_visible_messages(active_record.id,
            viewer_user_id=int(user.id if user else 0) or None, can_manage_session=can_manage)
        active_session = present_session_record(active_record, message_count=count)
    editing = bool(selected and active_record is not None and
                   (can_manage or (role == "player" and selected in owned)))
    can_view_full = bool(selected and (auth.can_access_campaign_scope(campaign_slug, "characters")
                        or auth.can_access_own_character(campaign_slug, selected)))
    cards = [{**identities[slug], **(dict(item.get("roster") or {}) if item else {}),
              "slug": slug, "name": identities[slug]["name"],
              "details_pending": item is None, "is_selected": slug == selected,
              "href": url_for("campaign_play_view", view="character", campaign_slug=campaign_slug, character=slug)}
             for slug, (item, _token) in roster.items()]
    links = []
    if selected:
        counts = dict(metadata.get("section_counts") or {})
        counts["equipment"] = int(counts.get("equipment", 0)) + int(metadata.get("equipment_state_row_count", 0))
        if page == "equipment":
            counts["personal"] = int(counts.get("personal", 0)) + int(bool(metadata.get("portrait")))
        labels = {key: value for key, value in _SESSION_LABELS.items()
                  if key != "spells" or include_spells}
        labels["issues"] = "Issues"
        links = _links(labels, "campaign_play_view", campaign_slug,
                       selected, page, session=True, counts=counts)
    _attach_portrait_url(character, campaign_slug, selected)

    def surface_url(**extra):
        return url_for("campaign_play_view", view="character", campaign_slug=campaign_slug,
                       character=selected or None, page=page if selected else None, **extra)
    access = (int(getattr(getattr(g, "authenticated_user", None), "id", 0) or 0),
              int(getattr(user, "id", 0) or 0), str(getattr(g, "current_auth_source", "") or ""),
              role or "", can_manage, editing, tuple(sorted(roster)))
    identity = {"character": selected, "page": page if selected else "",
                "state_revision": metadata["state_revision"] if selected else 0,
                "active_session_id": int(active_record.id) if active_record is not None else 0,
                "projection": hashlib.sha256(json.dumps([campaign._prepared_token,
                    [(slug, item["_live_observation"] if item else "pending", baseline)
                     for slug, (item, baseline) in sorted(roster.items())]],
                    sort_keys=True, separators=(",", ":")).encode()).hexdigest(),
                "access": hashlib.sha256(repr(access).encode()).hexdigest() if selected else ""}
    read_page = {"overview": "quick", "spells": "spellcasting", "resources": "quick"}.get(page, page)
    read_anchor = {"overview": "#character-quick-overview",
                   "resources": "#character-quick-resources"}.get(page, "")
    editor_href = url_for("character_edit_view", campaign_slug=campaign_slug,
                          character_slug=selected) if selected else ""
    return {
        "campaign": campaign, "active_session": active_session,
        "active_session_id": active_record.id if active_record is not None else None,
        "can_manage_session": can_manage, "can_view_session_workspace": can_view_workspace,
        "session_subpage": "character", "show_session_character_tab": bool(roster),
        "session_character_switch_href": surface_url() if roster else "",
        "session_character_fragment_href": surface_url(fragment="1") if roster else "",
        "session_character_cards": cards, "session_character_can_close": bool(can_manage and selected),
        "session_character_close_href": url_for("campaign_play_view", view="character",
            campaign_slug=campaign_slug, closed="1") if can_manage and selected else "",
        "session_character_empty_state_title": "No character is open" if roster else "No assigned character",
        "session_character_empty_state_message": "Choose a character to open its sheet." if roster else
            "Ask the DM or an admin to assign an active character to this account.",
        "character": character, "character_subpage": page, "character_subpages": links,
        "equipment_state_manager": equipment_manager, "spell_manager": _prepared_spell_manager(
            character, campaign_slug=campaign_slug, character_slug=selected, can_edit=editing),
        "inventory_manager": None,
        "character_controls": None, "native_character_tools_supported": True,
        "can_use_session_mode": editing, "is_session_mode": editing,
        "rest_preview": rest_preview if editing else None, "session_character_editing_enabled": editing,
        "session_personal_edit_block_message": "Physical description and background are edited in Advanced Editor." if editing else "",
        "session_personal_edit_block_href": editor_href if editing else "",
        "session_personal_edit_block_action_label": "Open Advanced Editor" if editing else "",
        "session_return_view": "session-character", "session_surface_return_url": surface_url() if selected else "",
        "session_surface_short_rest_url": surface_url(confirm_rest="short") if selected else "",
        "session_surface_long_rest_url": surface_url(confirm_rest="long") if selected else "",
        "can_view_full_character_sheet": can_view_full,
        "full_character_sheet_url": url_for("character_read_view", campaign_slug=campaign_slug,
            character_slug=selected, page=read_page) + read_anchor if can_view_full else "",
        "session_character_response_identity": identity, "active_nav": "session",
        **(_management(campaign_slug, selected, page, session=True) if selected else {}),
    }
