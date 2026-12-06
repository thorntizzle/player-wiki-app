from __future__ import annotations

from dataclasses import dataclass, replace
import hashlib
import json
import re
import time
import unicodedata
from typing import Any, Callable

from flask import Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request, url_for

from .auth import (
    can_access_campaign_scope,
    can_manage_campaign_combat,
    can_access_own_character,
    campaign_scope_access_required,
    get_current_user,
)
from .campaign_combat_service import (
    CampaignCombatConflictError,
    CampaignCombatRevisionConflictError,
    CampaignCombatValidationError,
)
from .campaign_combat_preset_service import (
    CampaignCombatPresetApplyConflictError,
    CampaignCombatPresetApplyOutcomeUnconfirmedError,
    CampaignCombatPresetAuthorizationError,
    CampaignCombatPresetValidationError,
    require_encounter_setup_preset_access,
)
from .campaign_combat_preset_sources import CampaignCombatPresetSourceValidationError
from .campaign_combat_preset_store import (
    CampaignCombatPresetConflictError,
    normalize_preset_name,
)
from .character_service import CharacterStateValidationError
from .character_store import CharacterStateConflictError
from .character_equipment_state import build_equipment_state_update_result as build_shared_equipment_state_update_result
from .character_mechanics_projection import parse_item_action_slot_selection
from .combat_npc_resources import build_npc_resource_seeds_from_markdown, build_npc_resource_seeds_from_systems_entry
from .combat_models import (
    COMBAT_SOURCE_KIND_CHARACTER,
    COMBAT_SOURCE_KIND_DM_STATBLOCK,
    COMBAT_SOURCE_KIND_MANUAL_NPC,
    COMBAT_SOURCE_KIND_SYSTEMS_MONSTER,
    COMBAT_SOURCE_KINDS,
)
from .combat_preset_models import CampaignCombatPresetEntryInput
from .divine_avatar_forms import divine_avatar_action_success_message
from .system_policy import DND5E_CHARACTER_SPELLCASTING_TOOLS_UNSUPPORTED_MESSAGE
from .live_presenter import (
    build_unchanged_live_payload,
    should_short_circuit_live_response,
    should_skip_selected_combatant_detail_render,
)


combat = Blueprint("combat", __name__)


_PRESET_PAGE_SIZE = 25
_MAX_PRESET_PAGE = 1000
_MAX_PRESET_ROWS = 50
_MAX_PRESET_EXPANDED = 50
_MAX_PRESET_BODY_BYTES = 256 * 1024
_SQLITE_MIN_INTEGER = -(2**63)
_SQLITE_MAX_INTEGER = 2**63 - 1
_ENTRY_FIELD_RE = re.compile(
    r"^entry_(?P<index>0|[1-9][0-9]*)_(?P<field>id|source_kind|source_ref|quantity|"
    r"turn_value|initiative_priority|custom_name|initiative_bonus|dexterity_modifier|"
    r"max_hp|movement_total)$"
)
_PRESET_TOP_FIELDS = frozenset(
    {
        "_csrf_token",
        "intent",
        "name",
        "expected_revision",
        "review_digest",
        "entry_count",
        "search_row",
        "search_query",
    }
)
_SOURCE_LABELS = {
    COMBAT_SOURCE_KIND_CHARACTER: "Character",
    COMBAT_SOURCE_KIND_DM_STATBLOCK: "DM Content statblock",
    COMBAT_SOURCE_KIND_SYSTEMS_MONSTER: "Systems monster",
    COMBAT_SOURCE_KIND_MANUAL_NPC: "Manual NPC",
}
_STATUS_LABELS = {
    "current": "Current",
    "source_changed": "Source changed",
    "source_disabled": "Source disabled",
    "entry_disabled": "Entry disabled",
    "missing_or_inaccessible": "Missing or inaccessible",
}


class _PresetReviewError(ValueError):
    def __init__(self, message: str, statuses: list[dict[str, str]]) -> None:
        super().__init__(message)
        self.statuses = statuses


@dataclass(frozen=True)
class CombatRouteDependencies:
    build_campaign_combat_page_context: Callable[..., dict[str, object]]
    player_combat_handoff_url: Callable[..., str | None]
    parse_requested_combatant_id: Callable[..., int | None]
    build_combat_live_metadata: Callable[..., dict[str, object]]
    build_campaign_combat_live_state: Callable[..., dict[str, object]]
    build_live_json_response: Callable[..., Any]
    normalize_combat_dm_view: Callable[[str], str]
    build_campaign_combat_dm_status_context: Callable[..., dict[str, object]]
    build_campaign_combat_dm_live_state: Callable[..., dict[str, object]]
    build_campaign_combat_status_context: Callable[..., dict[str, object]]
    build_campaign_combat_status_live_state: Callable[..., dict[str, object]]
    parse_live_detail_state_token_header: Callable[[], str]
    require_supported_combat_system: Callable[[str], Any]
    get_campaign_combat_service: Callable[[], Any]
    respond_to_campaign_combat_mutation: Callable[..., Any]
    parse_expected_combatant_revision: Callable[[], int | None]
    normalize_combat_return_view: Callable[[str], str]
    get_requested_combatant_id_from_values: Callable[[], int | None]


def _dependencies() -> CombatRouteDependencies:
    return current_app.extensions["combat_route_dependencies"]


def _preset_service():
    return current_app.extensions["campaign_combat_preset_service"]


def _bounded_integer(
    value: Any,
    label: str,
    *,
    minimum: int = _SQLITE_MIN_INTEGER,
    maximum: int = _SQLITE_MAX_INTEGER,
    optional: bool = False,
) -> int | None:
    text = str(value or "").strip()
    if optional and not text:
        return None
    if not text or not text.lstrip("+-").isdecimal():
        raise ValueError(f"Enter a valid {label}.")
    parsed = int(text)
    if parsed < minimum or parsed > maximum:
        raise ValueError(f"Enter a valid {label}.")
    return parsed


def _bounded_nfkc_name(value: Any, label: str) -> str:
    normalized = unicodedata.normalize("NFKC", str(value or "")).strip()
    if not normalized or len(normalized.encode("utf-8")) > 320:
        raise ValueError(f"Enter a {label} no longer than 320 UTF-8 bytes.")
    return normalized


def _empty_preset_row() -> dict[str, str]:
    return {
        "id": "",
        "source_kind": COMBAT_SOURCE_KIND_MANUAL_NPC,
        "source_ref": "",
        "quantity": "1",
        "turn_value": "",
        "initiative_priority": "1",
        "custom_name": "",
        "initiative_bonus": "0",
        "dexterity_modifier": "0",
        "max_hp": "0",
        "movement_total": "30",
    }


def _draft_from_preset(preset: Any) -> dict[str, Any]:
    return {
        "name": preset.name,
        "expected_revision": str(preset.revision),
        "rows": [
            {
                "id": str(entry.id),
                "source_kind": entry.source_kind,
                "source_ref": entry.source_ref,
                "quantity": str(entry.quantity),
                "turn_value": "" if entry.turn_value is None else str(entry.turn_value),
                "initiative_priority": str(entry.initiative_priority),
                "custom_name": entry.custom_name,
                "initiative_bonus": (
                    "" if entry.initiative_bonus is None else str(entry.initiative_bonus)
                ),
                "dexterity_modifier": (
                    "" if entry.dexterity_modifier is None else str(entry.dexterity_modifier)
                ),
                "max_hp": "" if entry.max_hp is None else str(entry.max_hp),
                "movement_total": (
                    "" if entry.movement_total is None else str(entry.movement_total)
                ),
            }
            for entry in preset.entries
        ],
    }


def _parse_raw_preset_draft() -> dict[str, Any]:
    if request.content_length is not None and request.content_length > _MAX_PRESET_BODY_BYTES:
        abort(413)
    for key in request.form:
        if len(request.form.getlist(key)) != 1:
            raise ValueError("Submit each saved encounter field only once.")
        match = _ENTRY_FIELD_RE.fullmatch(key)
        if key not in _PRESET_TOP_FIELDS and match is None:
            raise ValueError("The saved encounter form contains an unknown field.")

    count = _bounded_integer(
        request.form.get("entry_count", ""),
        "entry count",
        minimum=0,
        maximum=_MAX_PRESET_ROWS,
    )
    assert count is not None
    seen_indices: set[int] = set()
    for key in request.form:
        match = _ENTRY_FIELD_RE.fullmatch(key)
        if match is None:
            continue
        index = int(match.group("index"))
        if index >= count:
            raise ValueError("The saved encounter form contains an unexpected row.")
        seen_indices.add(index)
    if count and seen_indices != set(range(count)):
        raise ValueError("The saved encounter form is missing a row.")

    rows: list[dict[str, str]] = []
    for index in range(count):
        row = {
            field: request.form.get(f"entry_{index}_{field}", "")
            for field in (
                "id",
                "source_kind",
                "source_ref",
                "quantity",
                "turn_value",
                "initiative_priority",
                "custom_name",
                "initiative_bonus",
                "dexterity_modifier",
                "max_hp",
                "movement_total",
            )
        }
        rows.append(row)
    return {
        "name": request.form.get("name", ""),
        "expected_revision": request.form.get("expected_revision", ""),
        "review_digest": request.form.get("review_digest", ""),
        "rows": rows,
        "search_row": request.form.get("search_row", ""),
        "search_query": request.form.get("search_query", ""),
    }


def _parse_preset_entries(
    draft: dict[str, Any],
    *,
    loaded_preset: Any | None,
) -> tuple[str, tuple[CampaignCombatPresetEntryInput, ...]]:
    normalized_name = _bounded_nfkc_name(draft.get("name"), "saved encounter name")
    try:
        normalized_name, name_key = normalize_preset_name(normalized_name)
    except (TypeError, ValueError) as exc:
        raise ValueError("Enter a valid saved encounter name.") from exc
    if len(name_key.encode("utf-8")) > 512:
        raise ValueError("Enter a valid saved encounter name.")

    loaded_by_id = {
        entry.id: entry for entry in (loaded_preset.entries if loaded_preset is not None else ())
    }
    retained_ids: set[int] = set()
    parsed: list[CampaignCombatPresetEntryInput] = []
    expanded = 0
    for position, row in enumerate(draft["rows"]):
        source_kind = str(row.get("source_kind") or "").strip()
        if source_kind not in COMBAT_SOURCE_KINDS:
            raise ValueError(f"Choose a valid source type for row {position + 1}.")
        retained_id = _bounded_integer(
            row.get("id"), "retained row ID", minimum=1, optional=True
        )
        if retained_id is not None:
            if loaded_preset is None or retained_id not in loaded_by_id or retained_id in retained_ids:
                raise ValueError(f"Row {position + 1} has an invalid retained row ID.")
            retained_ids.add(retained_id)
        quantity = _bounded_integer(
            row.get("quantity"), "quantity", minimum=1, maximum=50
        )
        assert quantity is not None
        expanded += quantity
        if expanded > _MAX_PRESET_EXPANDED:
            raise ValueError("A saved encounter may expand to at most 50 combatants.")
        turn_value = _bounded_integer(row.get("turn_value"), "turn value", optional=True)
        priority = _bounded_integer(
            row.get("initiative_priority"), "initiative priority", minimum=1
        )
        assert priority is not None
        source_ref = str(row.get("source_ref") or "").strip()
        if len(source_ref.encode("utf-8")) > 512:
            raise ValueError(f"Row {position + 1} has an invalid source reference.")

        if source_kind == COMBAT_SOURCE_KIND_MANUAL_NPC:
            custom_name = _bounded_nfkc_name(
                row.get("custom_name"), f"name for row {position + 1}"
            )
            initiative_bonus = _bounded_integer(row.get("initiative_bonus"), "initiative bonus")
            dexterity_modifier = _bounded_integer(
                row.get("dexterity_modifier"), "Dexterity modifier"
            )
            max_hp = _bounded_integer(row.get("max_hp"), "max HP", minimum=0)
            movement_total = _bounded_integer(
                row.get("movement_total"), "movement", minimum=0
            )
            entry = CampaignCombatPresetEntryInput(
                id=retained_id,
                source_kind=source_kind,
                quantity=quantity,
                turn_value=turn_value,
                initiative_priority=priority,
                custom_name=custom_name,
                initiative_bonus=initiative_bonus,
                dexterity_modifier=dexterity_modifier,
                max_hp=max_hp,
                movement_total=movement_total,
            )
        else:
            if not source_ref:
                raise ValueError(f"Choose an exact source reference for row {position + 1}.")
            entry = CampaignCombatPresetEntryInput(
                id=retained_id,
                source_kind=source_kind,
                source_ref=source_ref,
                quantity=quantity,
                turn_value=turn_value,
                initiative_priority=priority,
            )
        parsed.append(entry)
    return normalized_name, tuple(parsed)


def _review_preset_entries(
    campaign_slug: str,
    draft: dict[str, Any],
    *,
    loaded_preset: Any | None,
) -> tuple[str, tuple[CampaignCombatPresetEntryInput, ...], list[dict[str, str]], str]:
    name, entries = _parse_preset_entries(draft, loaded_preset=loaded_preset)
    loaded_by_id = {
        entry.id: entry for entry in (loaded_preset.entries if loaded_preset is not None else ())
    }
    inspection_inputs = []
    retained_source_positions: set[int] = set()
    for position, entry in enumerate(entries):
        loaded = loaded_by_id.get(entry.id)
        if (
            entry.source_kind != COMBAT_SOURCE_KIND_MANUAL_NPC
            and loaded is not None
            and loaded.source_kind == entry.source_kind
            and loaded.source_ref == entry.source_ref
        ):
            retained_source_positions.add(position)
            inspection_inputs.append(
                replace(
                    entry,
                    source_version=loaded.source_version,
                    version_scheme=loaded.version_scheme,
                )
            )
        elif entry.source_kind != COMBAT_SOURCE_KIND_MANUAL_NPC:
            inspection_inputs.append(
                replace(
                    entry,
                    source_version="0" * 64,
                    version_scheme="combat-seed-v1-sha256",
                )
            )
        else:
            inspection_inputs.append(entry)

    service = _preset_service()
    inspections = service.inspect_entries(campaign_slug, tuple(inspection_inputs))
    statuses = []
    for position, (entry, inspection) in enumerate(zip(entries, inspections, strict=True)):
        status = inspection.status
        if position not in retained_source_positions and status == "source_changed":
            status = "current"
        statuses.append(
            {
                "status": status,
                "label": _STATUS_LABELS.get(status, "Unavailable"),
                "source_label": _SOURCE_LABELS[entry.source_kind],
            }
        )
    blocked_statuses = {"source_disabled", "entry_disabled", "missing_or_inaccessible"}
    if any(row["status"] in blocked_statuses for row in statuses):
        raise _PresetReviewError(
            "Replace or remove unavailable sources before review.",
            statuses,
        )
    prepared = service.source_resolver.prepare_entries_for_save(campaign_slug, entries)

    revision = loaded_preset.revision if loaded_preset is not None else None
    digest_payload = {
        "name": name,
        "revision": revision,
        "rows": [
            {
                "id": entry.id,
                "position": position,
                "source_kind": entry.source_kind,
                "source_ref": entry.source_ref,
                "quantity": entry.quantity,
                "turn_value": entry.turn_value,
                "initiative_priority": entry.initiative_priority,
                "custom_name": entry.custom_name,
                "initiative_bonus": entry.initiative_bonus,
                "dexterity_modifier": entry.dexterity_modifier,
                "max_hp": entry.max_hp,
                "movement_total": entry.movement_total,
                "source_version": entry.source_version,
                "version_scheme": entry.version_scheme,
            }
            for position, entry in enumerate(prepared)
        ],
        "version": "preset-review-v1",
    }
    digest = hashlib.sha256(
        json.dumps(
            digest_payload,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()
    return name, prepared, statuses, digest


def _preset_url(
    campaign_slug: str,
    *,
    combatant_id: int | None = None,
    preset: str | int | None = None,
    preset_mode: str = "",
    preset_page: int | None = None,
    anchor: bool = True,
) -> str:
    values: dict[str, Any] = {"campaign_slug": campaign_slug, "view": "controls"}
    if combatant_id is not None:
        values["combatant"] = combatant_id
    if preset is not None:
        values["preset"] = preset
    if preset_mode:
        values["preset_mode"] = preset_mode
    if preset_page is not None and preset_page != 1:
        values["preset_page"] = preset_page
    url = url_for("campaign_combat_dm_view", **values)
    return f"{url}#saved-encounters" if anchor else url


def _safe_source_choice_maps(context: dict[str, Any]) -> dict[str, dict[str, str]]:
    return {
        COMBAT_SOURCE_KIND_CHARACTER: {
            str(choice.get("slug") or ""): str(choice.get("name") or "")
            for choice in list(context.get("available_character_choices") or [])
        },
        COMBAT_SOURCE_KIND_DM_STATBLOCK: {
            str(choice.get("id") or ""): str(choice.get("title") or "")
            for choice in list(context.get("available_statblock_choices") or [])
        },
    }


def _present_preset_rows(
    entries: Any,
    *,
    statuses: Any,
    choice_maps: dict[str, dict[str, str]],
) -> list[dict[str, Any]]:
    presented = []
    for position, (entry, status_row) in enumerate(zip(entries, statuses, strict=True)):
        safe_label = (
            entry.custom_name
            if entry.source_kind == COMBAT_SOURCE_KIND_MANUAL_NPC
            else choice_maps.get(entry.source_kind, {}).get(entry.source_ref, "")
        )
        presented.append(
            {
                "position": position + 1,
                "entry": entry,
                "source_label": _SOURCE_LABELS[entry.source_kind],
                "safe_label": safe_label,
                "status": status_row["status"] if isinstance(status_row, dict) else status_row.status,
                "status_label": (
                    status_row["label"]
                    if isinstance(status_row, dict)
                    else _STATUS_LABELS.get(status_row.status, "Unavailable")
                ),
                "setup_label": (
                    "Custom setup"
                    if entry.source_kind == COMBAT_SOURCE_KIND_MANUAL_NPC
                    else "Derived from source when saved"
                ),
            }
        )
    return presented


def _build_preset_browser(
    campaign_slug: str,
    context: dict[str, Any],
    *,
    page: int = 1,
    mode: str = "list",
    selected: Any | None = None,
    draft: dict[str, Any] | None = None,
    review_entries: Any = (),
    review_statuses: Any = (),
    review_digest: str = "",
    draft_statuses: list[dict[str, str]] | None = None,
    errors: list[str] | None = None,
    conflict: bool = False,
    search_results: list[dict[str, str]] | None = None,
    apply_review: Any | None = None,
) -> dict[str, Any]:
    service = _preset_service()
    rows = service.list_presets(
        campaign_slug,
        limit=_PRESET_PAGE_SIZE + 1,
        offset=(page - 1) * _PRESET_PAGE_SIZE,
    )
    has_next = len(rows) > _PRESET_PAGE_SIZE
    rows = rows[:_PRESET_PAGE_SIZE]
    combatant_id = context.get("requested_combatant_id")
    choice_maps = _safe_source_choice_maps(context)
    selected_rows: list[dict[str, Any]] = []
    if selected is not None and mode == "detail":
        try:
            inspected = service.inspect_entries(campaign_slug, selected.entries)
        except (CampaignCombatPresetAuthorizationError, CampaignCombatPresetValidationError):
            inspected = tuple(
                type("Inspection", (), {"status": "missing_or_inaccessible"})()
                for _entry in selected.entries
            )
        selected_rows = _present_preset_rows(
            selected.entries,
            statuses=inspected,
            choice_maps=choice_maps,
        )
    review_rows = _present_preset_rows(
        review_entries,
        statuses=review_statuses,
        choice_maps=choice_maps,
    ) if review_entries else []
    return {
        "mode": mode,
        "page": page,
        "presets": rows,
        "has_previous": page > 1,
        "has_next": has_next,
        "previous_url": _preset_url(
            campaign_slug, combatant_id=combatant_id, preset_page=page - 1
        ) if page > 1 else "",
        "next_url": _preset_url(
            campaign_slug, combatant_id=combatant_id, preset_page=page + 1
        ) if has_next else "",
        "list_url": _preset_url(campaign_slug, combatant_id=combatant_id),
        "new_url": _preset_url(campaign_slug, combatant_id=combatant_id, preset="new"),
        "selected": selected,
        "selected_rows": selected_rows,
        "draft": draft,
        "review_rows": review_rows,
        "review_digest": review_digest,
        "review_expanded_count": sum(entry.quantity for entry in review_entries),
        "draft_statuses": draft_statuses or [],
        "errors": errors or [],
        "conflict": conflict,
        "search_results": search_results or [],
        "character_choices": list(context.get("available_character_choices") or []),
        "statblock_choices": list(context.get("available_statblock_choices") or []),
        "create_action": url_for(
            "campaign_combat_preset_collection",
            campaign_slug=campaign_slug,
            combatant=combatant_id,
        ),
        "update_action": (
            url_for(
                "campaign_combat_preset_item",
                campaign_slug=campaign_slug,
                preset_id=selected.id,
                combatant=combatant_id,
            )
            if selected is not None
            else ""
        ),
        "detail_url": (
            _preset_url(campaign_slug, combatant_id=combatant_id, preset=selected.id)
            if selected is not None
            else ""
        ),
        "edit_url": (
            _preset_url(
                campaign_slug,
                combatant_id=combatant_id,
                preset=selected.id,
                preset_mode="edit",
            )
            if selected is not None
            else ""
        ),
        "delete_action": (
            url_for(
                "campaign_combat_preset_delete",
                campaign_slug=campaign_slug,
                preset_id=selected.id,
                combatant=combatant_id,
            )
            if selected is not None
            else ""
        ),
        "combatant_id": combatant_id,
        "source_labels": _SOURCE_LABELS,
        "apply_review": apply_review,
        "apply_action": (
            url_for(
                "campaign_combat_preset_apply",
                campaign_slug=campaign_slug,
                preset_id=selected.id,
                combatant=combatant_id,
            )
            if selected is not None
            else ""
        ),
        "apply_review_url": (
            _preset_url(
                campaign_slug,
                combatant_id=combatant_id,
                preset=selected.id,
                preset_mode="apply",
            )
            if selected is not None
            else ""
        ),
    }


def _render_preset_controls_document(
    campaign_slug: str,
    *,
    status: int = 200,
    **browser_options: Any,
):
    dependencies = _dependencies()
    context = dependencies.build_campaign_combat_page_context(
        campaign_slug,
        include_control_choices=True,
        combat_subpage="dm",
        combat_dm_view="controls",
    )
    context["combat_preset_browser"] = _build_preset_browser(
        campaign_slug,
        context,
        **browser_options,
    )
    return render_template("combat_dm.html", **context), status


def _require_preset_route_access(campaign_slug: str) -> None:
    if not can_manage_campaign_combat(campaign_slug):
        abort(403)
    if _dependencies().require_supported_combat_system(campaign_slug) is None:
        abort(404)
    try:
        _preset_service().list_presets(campaign_slug, limit=1, offset=0)
    except CampaignCombatPresetAuthorizationError:
        abort(403)


def _load_selected_preset(campaign_slug: str, preset_id: int):
    try:
        selected = _preset_service().get_preset(campaign_slug, preset_id)
    except (CampaignCombatPresetAuthorizationError, CampaignCombatPresetValidationError):
        abort(404)
    if selected is None:
        abort(404)
    return selected


def _redirect_retired_encounter_status(campaign_slug: str, combatant_id: int | None, *, strict_target: bool = False):
    dependencies = _dependencies()
    combatant = (
        dependencies.get_campaign_combat_service().get_combatant(campaign_slug, combatant_id)
        if combatant_id is not None and 0 < combatant_id <= _SQLITE_MAX_INTEGER
        else None
    )
    if strict_target and combatant_id is not None and combatant is None:
        abort(404)
    if dependencies.require_supported_combat_system(campaign_slug) is None:
        return redirect(url_for("campaign_combat_dm_view", campaign_slug=campaign_slug, view="controls"))
    if combatant is not None and combatant.is_npc:
        return redirect(url_for("campaign_play_view", campaign_slug=campaign_slug, view="npcs",
                                combatant=combatant.id, _anchor="play-npcs-heading"))
    if combatant is not None and combatant.is_player_character and combatant.character_slug:
        return redirect(url_for("campaign_play_view", campaign_slug=campaign_slug, view="character",
                                combatant=combatant.id, character=combatant.character_slug, page="overview"))
    return redirect(url_for("campaign_play_view", campaign_slug=campaign_slug, view="combat",
                            _anchor=f"combatant-{combatant.id}" if combatant is not None else None))


@campaign_scope_access_required("combat")
def campaign_combat_view(campaign_slug: str):
    dependencies = _dependencies()
    if can_manage_campaign_combat(campaign_slug):
        return _redirect_retired_encounter_status(campaign_slug, dependencies.parse_requested_combatant_id())
    destination = dependencies.player_combat_handoff_url(
        campaign_slug, combatant_id=dependencies.parse_requested_combatant_id())
    if destination is not None:
        return redirect(destination)
    context = dependencies.build_campaign_combat_page_context(
        campaign_slug,
        combat_subpage="combat",
    )
    return render_template("combat.html", **context)


def build_play_combat_reference(campaign_slug: str) -> dict[str, object]:
    from .play_combat_read import build_play_combat_read
    return build_play_combat_read(campaign_slug)

def build_play_combat_board_payload(campaign_slug: str) -> dict[str, object]:
    context = build_play_combat_reference(campaign_slug)
    return {"changed": True, **context["play_combat_metadata"],
            "can_manage": context["play_combat_manager"],
            "html": render_template("_play_combat_reference.html", **context)}


def campaign_play_combat_reference(campaign_slug: str):
    from .committed_publication import CommittedSourceConflict
    from .play_combat_read import admit_play_combat_route, native_play_combat_poll_scope, poll_play_combat_read

    dependencies = _dependencies()
    is_poll = request.args.get("poll") == "1"
    check_ruleset = dependencies.require_supported_combat_system
    can_defer = current_app.extensions.get("_can_check_play_poll_campaign_in_snapshot")
    try:
        native_ruleset = bool(is_poll and can_defer and can_defer(check_ruleset))
    except CommittedSourceConflict:
        # The ordinary scope gate owns committed-source integrity responses.
        native_ruleset = False
    check_route_access = native_ruleset and native_play_combat_poll_scope(campaign_slug)
    if not check_route_access:
        denial = admit_play_combat_route(campaign_slug=campaign_slug)
        if denial is not None:
            return denial
    if not native_ruleset and check_ruleset(campaign_slug) is None:
        abort(404)
    state_check_started_at = time.perf_counter()
    if is_poll:
        receipt, context = poll_play_combat_read(
            campaign_slug, request.headers, check_route_access=check_route_access,
        )
    else:
        context = build_play_combat_reference(campaign_slug)
    state_check_ms = (time.perf_counter() - state_check_started_at) * 1000
    changed = context is not None
    html = None
    render_ms = 0.0
    if changed:
        render_started_at = time.perf_counter()
        html = render_template("_play_combat_reference.html", **context)
        render_ms = (time.perf_counter() - render_started_at) * 1000
    if is_poll:
        response = dependencies.build_live_json_response(
            {"changed": changed, "live_revision": receipt.revision,
             "live_view_token": receipt.token, "html": html, "can_manage": receipt.manager},
            view_name="play-combat", changed=changed,
            live_revision=receipt.revision,
            state_check_ms=state_check_ms, render_ms=render_ms,
        )
    else:
        from flask import make_response
        response = make_response(html)
    response.headers["Cache-Control"] = "no-store"
    return response


@campaign_scope_access_required("combat")
def campaign_combat_live_state(campaign_slug: str):
    dependencies = _dependencies()
    state_check_started_at = time.perf_counter()
    live_metadata = dependencies.build_combat_live_metadata(campaign_slug, "combat")
    state_check_ms = (time.perf_counter() - state_check_started_at) * 1000
    if request.headers.get("X-Play-Combat-Handoff") == "1":
        destination = dependencies.player_combat_handoff_url(
            campaign_slug, combatant_id=dependencies.parse_requested_combatant_id())
        if destination is not None:
            # Explicit protocol handoff; cached unnegotiated clients keep the old schema.
            return dependencies.build_live_json_response(
                {"changed": True, "live_revision": live_metadata["live_revision"],
                 "live_view_token": live_metadata["live_view_token"], "navigation_url": destination},
                view_name="combat", changed=True,
                live_revision=int(live_metadata["live_revision"] or 0),
                state_check_ms=state_check_ms, render_ms=0.0)
    if should_short_circuit_live_response(
        request.headers,
        live_revision=int(live_metadata["live_revision"] or 0),
        live_view_token=str(live_metadata["live_view_token"] or ""),
    ):
        return dependencies.build_live_json_response(
            build_unchanged_live_payload(
                live_revision=int(live_metadata["live_revision"] or 0),
                live_view_token=str(live_metadata["live_view_token"] or ""),
            ),
            view_name="combat",
            changed=False,
            live_revision=int(live_metadata["live_revision"] or 0),
            state_check_ms=state_check_ms,
            render_ms=0.0,
        )

    render_started_at = time.perf_counter()
    payload = dependencies.build_campaign_combat_live_state(
        campaign_slug,
        requested_detail_state_token=dependencies.parse_live_detail_state_token_header(),
        live_revision=int(live_metadata["live_revision"] or 0),
        live_view_token=str(live_metadata["live_view_token"] or ""),
        selected_combatant_id=dependencies.parse_requested_combatant_id(),
        combat_observation=live_metadata["combat_observation"],
        owned_character_slugs=live_metadata.get("owned_character_slugs"),
    )
    render_ms = (time.perf_counter() - render_started_at) * 1000
    return dependencies.build_live_json_response(
        payload,
        view_name="combat",
        changed=True,
        live_revision=int(live_metadata["live_revision"] or 0),
        state_check_ms=state_check_ms,
        render_ms=render_ms,
    )


@campaign_scope_access_required("combat")
def campaign_combat_dm_view(campaign_slug: str):
    if not can_manage_campaign_combat(campaign_slug):
        abort(403)
    dependencies = _dependencies()
    combat_dm_view = dependencies.normalize_combat_dm_view(request.values.get("view", ""))
    if combat_dm_view == "controls":
        from .committed_publication import encounter_setup_read_request

        if dependencies.require_supported_combat_system(campaign_slug) is None:
            context = dependencies.build_campaign_combat_page_context(
                campaign_slug,
                include_control_choices=True,
                combat_subpage="dm",
                combat_dm_view=combat_dm_view,
            )
            return render_template("combat_dm.html", **context)
        try:
            service = _preset_service()
            stock_setup = current_app.extensions.get("_native_encounter_setup_consumer")
            if (encounter_setup_read_request(campaign_slug)
                    and request.args.get("preset_page", "1") == "1"
                    and "preset" not in request.args and not request.args.get("preset_mode")
                    and stock_setup is not None and stock_setup()):
                require_encounter_setup_preset_access(service, campaign_slug)
            else:
                service.list_presets(campaign_slug, limit=1, offset=0)
        except CampaignCombatPresetAuthorizationError:
            abort(403)
        context = dependencies.build_campaign_combat_page_context(
            campaign_slug,
            include_control_choices=True,
            combat_subpage="dm",
            combat_dm_view=combat_dm_view,
        )
        page_text = request.args.get("preset_page", "1")
        try:
            page = _bounded_integer(
                page_text,
                "saved encounter page",
                minimum=1,
                maximum=_MAX_PRESET_PAGE,
            )
        except ValueError as exc:
            context["combat_preset_browser"] = _build_preset_browser(
                campaign_slug,
                context,
                errors=[str(exc)],
            )
            return render_template("combat_dm.html", **context), 400
        assert page is not None

        selector = request.args.get("preset")
        selector_mode = request.args.get("preset_mode", "")
        if selector is None:
            if selector_mode:
                abort(404)
            context["combat_preset_browser"] = _build_preset_browser(
                campaign_slug,
                context,
                page=page,
            )
        elif selector == "new" and not selector_mode:
            context["combat_preset_browser"] = _build_preset_browser(
                campaign_slug,
                context,
                page=page,
                mode="edit",
                draft={"name": "", "expected_revision": "", "rows": [_empty_preset_row()]},
            )
        else:
            if not selector.isdecimal() or selector.startswith("0"):
                abort(404)
            preset_id = int(selector)
            if preset_id < 1 or preset_id > _SQLITE_MAX_INTEGER:
                abort(404)
            selected = _load_selected_preset(campaign_slug, preset_id)
            if selector_mode not in {"", "edit", "apply"}:
                abort(404)
            if selector_mode == "apply":
                try:
                    apply_review = _preset_service().review_preset_apply(
                        campaign_slug,
                        selected.id,
                    )
                except CampaignCombatPresetAuthorizationError:
                    abort(403)
                except CampaignCombatPresetApplyConflictError:
                    context["combat_preset_browser"] = _build_preset_browser(
                        campaign_slug,
                        context,
                        page=page,
                        mode="apply_blocked",
                        selected=selected,
                        errors=[
                            "This saved encounter changed or was removed. Open the saved encounter and review the additions again."
                        ],
                        conflict=True,
                    )
                    return render_template("combat_dm.html", **context), 409
                except CampaignCombatPresetValidationError as exc:
                    context["combat_preset_browser"] = _build_preset_browser(
                        campaign_slug,
                        context,
                        page=page,
                        mode="apply_blocked",
                        selected=selected,
                        errors=[str(exc)],
                    )
                    return render_template("combat_dm.html", **context), 400
                context["combat_preset_browser"] = _build_preset_browser(
                    campaign_slug,
                    context,
                    page=page,
                    mode="apply",
                    selected=selected,
                    apply_review=apply_review,
                )
            else:
                context["combat_preset_browser"] = _build_preset_browser(
                    campaign_slug,
                    context,
                    page=page,
                    mode="edit" if selector_mode == "edit" else "detail",
                    selected=selected,
                    draft=_draft_from_preset(selected) if selector_mode == "edit" else None,
                )
        return render_template("combat_dm.html", **context)
    return _redirect_retired_encounter_status(campaign_slug, dependencies.parse_requested_combatant_id())


def _preset_draft_response(campaign_slug: str, preset_id: int | None):
    _require_preset_route_access(campaign_slug)
    loaded = _load_selected_preset(campaign_slug, preset_id) if preset_id is not None else None
    try:
        draft = _parse_raw_preset_draft()
    except ValueError as exc:
        fallback = {
            "name": request.form.get("name", ""),
            "expected_revision": request.form.get("expected_revision", ""),
            "rows": [],
        }
        return _render_preset_controls_document(
            campaign_slug,
            status=400,
            mode="edit",
            selected=loaded,
            draft=fallback,
            errors=[str(exc)],
        )

    intent = request.form.get("intent", "").strip()
    if intent not in {
        "add_entry",
        "back_to_edit",
        "remove_entry",
        "move_up",
        "move_down",
        "search_source",
        "review",
        "save",
    }:
        return _render_preset_controls_document(
            campaign_slug,
            status=400,
            mode="edit",
            selected=loaded,
            draft=draft,
            errors=["Choose a valid saved encounter action."],
        )

    if loaded is not None:
        try:
            expected = _bounded_integer(
                draft.get("expected_revision"), "expected revision", minimum=1
            )
        except ValueError as exc:
            return _render_preset_controls_document(
                campaign_slug,
                status=400,
                mode="edit",
                selected=loaded,
                draft=draft,
                errors=[str(exc)],
            )
        if expected != loaded.revision:
            return _render_preset_controls_document(
                campaign_slug,
                status=409,
                mode="edit",
                selected=loaded,
                draft=draft,
                errors=["This saved encounter changed elsewhere. Refresh it, then review again."],
                conflict=True,
            )

    if intent == "back_to_edit":
        return _render_preset_controls_document(
            campaign_slug,
            mode="edit",
            selected=loaded,
            draft=draft,
        )

    row_text = request.args.get("row", "")
    if intent in {"remove_entry", "move_up", "move_down"}:
        try:
            row_index = _bounded_integer(
                row_text,
                "row position",
                minimum=0,
                maximum=max(0, len(draft["rows"]) - 1),
            )
        except ValueError as exc:
            return _render_preset_controls_document(
                campaign_slug,
                status=400,
                mode="edit",
                selected=loaded,
                draft=draft,
                errors=[str(exc)],
            )
        assert row_index is not None
        if intent == "remove_entry":
            draft["rows"].pop(row_index)
        elif intent == "move_up" and row_index > 0:
            draft["rows"][row_index - 1], draft["rows"][row_index] = (
                draft["rows"][row_index],
                draft["rows"][row_index - 1],
            )
        elif intent == "move_down" and row_index + 1 < len(draft["rows"]):
            draft["rows"][row_index + 1], draft["rows"][row_index] = (
                draft["rows"][row_index],
                draft["rows"][row_index + 1],
            )
        return _render_preset_controls_document(
            campaign_slug,
            mode="edit",
            selected=loaded,
            draft=draft,
        )

    if intent == "add_entry":
        if len(draft["rows"]) >= _MAX_PRESET_ROWS:
            return _render_preset_controls_document(
                campaign_slug,
                status=400,
                mode="edit",
                selected=loaded,
                draft=draft,
                errors=["A saved encounter may contain at most 50 rows."],
            )
        draft["rows"].append(_empty_preset_row())
        return _render_preset_controls_document(
            campaign_slug,
            mode="edit",
            selected=loaded,
            draft=draft,
        )

    if intent == "search_source":
        try:
            search_row = _bounded_integer(
                draft.get("search_row"),
                "search row",
                minimum=0,
                maximum=max(0, len(draft["rows"]) - 1),
            )
            assert search_row is not None
            query = unicodedata.normalize("NFKC", str(draft.get("search_query") or "")).strip()
            if not 2 <= len(query) <= 100 or len(query.encode("utf-8")) > 320:
                raise ValueError("Enter 2 to 100 characters (at most 320 UTF-8 bytes) to search.")
            if draft["rows"][search_row].get("source_kind") != COMBAT_SOURCE_KIND_SYSTEMS_MONSTER:
                raise ValueError("Choose a Systems monster row to search.")
            systems_service = current_app.extensions["systems_service"]
            search_results = [
                {
                    "source_ref": entry.entry_key,
                    "label": entry.title,
                    "source_id": entry.source_id,
                }
                for entry in systems_service.search_monster_entries_for_campaign(
                    campaign_slug,
                    query=query,
                    limit=30,
                )[:30]
            ]
        except ValueError as exc:
            return _render_preset_controls_document(
                campaign_slug,
                status=400,
                mode="edit",
                selected=loaded,
                draft=draft,
                errors=[str(exc)],
            )
        draft["search_row"] = str(search_row)
        draft["search_query"] = query
        return _render_preset_controls_document(
            campaign_slug,
            mode="edit",
            selected=loaded,
            draft=draft,
            search_results=search_results,
        )

    try:
        name, prepared, statuses, digest = _review_preset_entries(
            campaign_slug,
            draft,
            loaded_preset=loaded,
        )
    except CampaignCombatPresetAuthorizationError:
        abort(403)
    except _PresetReviewError as exc:
        return _render_preset_controls_document(
            campaign_slug,
            status=400,
            mode="edit",
            selected=loaded,
            draft=draft,
            draft_statuses=exc.statuses,
            errors=[str(exc)],
        )
    except (ValueError, CampaignCombatPresetValidationError, CampaignCombatPresetSourceValidationError):
        return _render_preset_controls_document(
            campaign_slug,
            status=400,
            mode="edit",
            selected=loaded,
            draft=draft,
            errors=["Review the highlighted saved encounter fields and unavailable sources."],
        )

    draft["name"] = name
    if intent == "review":
        return _render_preset_controls_document(
            campaign_slug,
            mode="review",
            selected=loaded,
            draft=draft,
            review_entries=prepared,
            review_statuses=statuses,
            review_digest=digest,
        )

    submitted_digest = str(draft.get("review_digest") or "")
    if submitted_digest != digest:
        return _render_preset_controls_document(
            campaign_slug,
            status=409,
            mode="edit",
            selected=loaded,
            draft=draft,
            errors=["Review this draft again before saving; its reviewed values or sources changed."],
            conflict=True,
        )
    service = _preset_service()
    try:
        if loaded is None:
            saved = service.create_preset(campaign_slug, name=name, entries=prepared)
        else:
            saved = service.update_preset(
                campaign_slug,
                loaded.id,
                expected_revision=loaded.revision,
                name=name,
                entries=prepared,
            )
    except CampaignCombatPresetAuthorizationError:
        abort(403)
    except CampaignCombatPresetConflictError:
        return _render_preset_controls_document(
            campaign_slug,
            status=409,
            mode="edit",
            selected=loaded,
            draft=draft,
            errors=["This saved encounter conflicts with a current name or revision. Refresh and review again."],
            conflict=True,
        )
    except CampaignCombatPresetValidationError:
        return _render_preset_controls_document(
            campaign_slug,
            status=400,
            mode="edit",
            selected=loaded,
            draft=draft,
            errors=["Review the saved encounter fields and sources before saving."],
        )
    combatant_id = _dependencies().get_requested_combatant_id_from_values()
    return redirect(
        _preset_url(campaign_slug, combatant_id=combatant_id, preset=saved.id),
        code=303,
    )


@campaign_scope_access_required("combat")
def campaign_combat_preset_collection(campaign_slug: str):
    return _preset_draft_response(campaign_slug, None)


@campaign_scope_access_required("combat")
def campaign_combat_preset_item(campaign_slug: str, preset_id: int):
    return _preset_draft_response(campaign_slug, preset_id)


@campaign_scope_access_required("combat")
def campaign_combat_preset_delete(campaign_slug: str, preset_id: int):
    _require_preset_route_access(campaign_slug)
    if request.content_length is not None and request.content_length > _MAX_PRESET_BODY_BYTES:
        abort(413)
    if any(len(request.form.getlist(key)) != 1 for key in request.form) or set(
        request.form
    ) - {"_csrf_token", "expected_revision"}:
        return _render_preset_controls_document(
            campaign_slug,
            status=400,
            errors=["The delete form contains an unknown field."],
        )
    try:
        expected_revision = _bounded_integer(
            request.form.get("expected_revision"), "expected revision", minimum=1
        )
        assert expected_revision is not None
        _preset_service().delete_preset(
            campaign_slug,
            preset_id,
            expected_revision=expected_revision,
        )
    except CampaignCombatPresetAuthorizationError:
        abort(403)
    except (ValueError, CampaignCombatPresetValidationError):
        return _render_preset_controls_document(
            campaign_slug,
            status=400,
            errors=["Enter a valid saved encounter revision."],
        )
    except CampaignCombatPresetConflictError:
        return _render_preset_controls_document(
            campaign_slug,
            status=409,
            errors=["This saved encounter changed or was removed. Refresh before trying again."],
            conflict=True,
        )
    combatant_id = _dependencies().get_requested_combatant_id_from_values()
    return redirect(_preset_url(campaign_slug, combatant_id=combatant_id), code=303)


@campaign_scope_access_required("combat")
def campaign_combat_preset_apply(campaign_slug: str, preset_id: int):
    _require_preset_route_access(campaign_slug)
    selected = _load_selected_preset(campaign_slug, preset_id)
    if request.content_length is not None and request.content_length > _MAX_PRESET_BODY_BYTES:
        abort(413)
    if any(len(request.form.getlist(key)) != 1 for key in request.form) or set(
        request.form
    ) - {"_csrf_token", "confirmation_digest"}:
        return _render_preset_controls_document(
            campaign_slug,
            status=400,
            mode="apply_blocked",
            selected=selected,
            errors=[
                "The addition request is invalid. Open the saved encounter and review the additions again."
            ],
        )
    try:
        receipt = _preset_service().apply_preset(
            campaign_slug,
            preset_id,
            confirmation_digest=request.form.get("confirmation_digest", ""),
        )
    except CampaignCombatPresetAuthorizationError:
        abort(403)
    except CampaignCombatPresetApplyOutcomeUnconfirmedError:
        return _render_preset_controls_document(
            campaign_slug,
            status=503,
            mode="apply_unconfirmed",
            selected=selected,
            errors=[
                "The additions could not be confirmed. Check Combat for the combatants and their resources. Review the additions again only if they are missing."
            ],
        )
    except CampaignCombatPresetApplyConflictError:
        return _render_preset_controls_document(
            campaign_slug,
            status=409,
            mode="apply_blocked",
            selected=selected,
            errors=[
                "The saved encounter, Combat, a source, or a Character changed. Check Combat before reviewing the additions again."
            ],
            conflict=True,
        )
    except (CampaignCombatPresetValidationError, CampaignCombatConflictError):
        return _render_preset_controls_document(
            campaign_slug,
            status=400,
            mode="apply_blocked",
            selected=selected,
            errors=[
                "CPW could not add this saved encounter. Check Combat before reviewing the additions again."
            ],
        )
    count = receipt.created_combatant_count
    combatant_label = "combatant" if count == 1 else "combatants"
    flash(f"Added {count} {combatant_label} from {receipt.preset_name}.", "success")
    combatant_id = _dependencies().get_requested_combatant_id_from_values()
    return redirect(
        _preset_url(
            campaign_slug,
            combatant_id=combatant_id,
            preset=receipt.preset_id,
        ),
        code=303,
    )


@campaign_scope_access_required("combat")
def campaign_combat_dm_live_state(campaign_slug: str):
    if not can_manage_campaign_combat(campaign_slug):
        abort(403)
    dependencies = _dependencies()
    selected_combatant_id = dependencies.parse_requested_combatant_id()
    combat_dm_view = dependencies.normalize_combat_dm_view(request.values.get("view", ""))
    requested_detail_state_token = dependencies.parse_live_detail_state_token_header()
    compatibility_reason = None
    if request.method == "GET" and combat_dm_view == "status":
        from .prepared_dm_status import poll as prepared_poll, requested as prepared_requested
        if prepared_requested(campaign_slug):
            response, compatibility_reason = prepared_poll(
                campaign_slug, dependencies, selected_combatant_id, requested_detail_state_token,
            )
            if response is not None:
                return response
    def compatible(response):
        if compatibility_reason is not None:
            response.headers["X-Combat-Prepared-Status"] = "fallback-" + compatibility_reason
        return response

    state_check_started_at = time.perf_counter()
    live_metadata = dependencies.build_combat_live_metadata(
        campaign_slug,
        "dm",
        selected_combatant_id=selected_combatant_id,
        combat_dm_view=combat_dm_view,
    )
    state_check_ms = (time.perf_counter() - state_check_started_at) * 1000
    if should_short_circuit_live_response(
        request.headers,
        live_revision=int(live_metadata["live_revision"] or 0),
        live_view_token=str(live_metadata["live_view_token"] or ""),
    ):
        return compatible(dependencies.build_live_json_response(
            build_unchanged_live_payload(
                live_revision=int(live_metadata["live_revision"] or 0),
                live_view_token=str(live_metadata["live_view_token"] or ""),
            ),
            view_name="combat-dm",
            changed=False,
            live_revision=int(live_metadata["live_revision"] or 0),
            state_check_ms=state_check_ms,
            render_ms=0.0,
        ))

    render_started_at = time.perf_counter()
    include_selected_detail = True
    dm_status_context = None
    if combat_dm_view == "status":
        dm_status_context = dependencies.build_campaign_combat_dm_status_context(
            campaign_slug,
            selected_combatant_id=selected_combatant_id,
            combat_observation=live_metadata["combat_observation"],
        )
        include_selected_detail = not should_skip_selected_combatant_detail_render(
            requested_detail_state_token=requested_detail_state_token,
            selected_detail_state_token=str(dm_status_context["combat_status_state_token"] or ""),
        )
    payload = dependencies.build_campaign_combat_dm_live_state(
        campaign_slug,
        selected_combatant_id=selected_combatant_id,
        combat_dm_view=combat_dm_view,
        live_revision=int(live_metadata["live_revision"] or 0),
        live_view_token=str(live_metadata["live_view_token"] or ""),
        combat_observation=live_metadata["combat_observation"],
        include_selected_detail=include_selected_detail,
        context=dm_status_context,
    )
    render_ms = (time.perf_counter() - render_started_at) * 1000
    return compatible(dependencies.build_live_json_response(
        payload,
        view_name="combat-dm",
        changed=True,
        live_revision=int(live_metadata["live_revision"] or 0),
        state_check_ms=state_check_ms,
        render_ms=render_ms,
    ))


@campaign_scope_access_required("combat")
def campaign_combat_status_view(campaign_slug: str):
    if not can_manage_campaign_combat(campaign_slug):
        abort(403)
    dependencies = _dependencies()
    return _redirect_retired_encounter_status(
        campaign_slug, dependencies.parse_requested_combatant_id(strict=True), strict_target=True,
    )


@campaign_scope_access_required("combat")
def campaign_combat_status_live_state(campaign_slug: str):
    if not can_manage_campaign_combat(campaign_slug):
        abort(403)
    dependencies = _dependencies()
    selected_combatant_id = dependencies.parse_requested_combatant_id()
    requested_detail_state_token = dependencies.parse_live_detail_state_token_header()
    state_check_started_at = time.perf_counter()
    live_metadata = dependencies.build_combat_live_metadata(
        campaign_slug,
        "status",
        selected_combatant_id=selected_combatant_id,
    )
    state_check_ms = (time.perf_counter() - state_check_started_at) * 1000
    if should_short_circuit_live_response(
        request.headers,
        live_revision=int(live_metadata["live_revision"] or 0),
        live_view_token=str(live_metadata["live_view_token"] or ""),
    ):
        return dependencies.build_live_json_response(
            build_unchanged_live_payload(
                live_revision=int(live_metadata["live_revision"] or 0),
                live_view_token=str(live_metadata["live_view_token"] or ""),
            ),
            view_name="combat-status",
            changed=False,
            live_revision=int(live_metadata["live_revision"] or 0),
            state_check_ms=state_check_ms,
            render_ms=0.0,
        )

    render_started_at = time.perf_counter()
    status_context = dependencies.build_campaign_combat_status_context(
        campaign_slug,
        selected_combatant_id=selected_combatant_id,
        combat_observation=live_metadata["combat_observation"],
        strict_selected_combatant=False,
    )
    include_selected_detail = not should_skip_selected_combatant_detail_render(
        requested_detail_state_token=requested_detail_state_token,
        selected_detail_state_token=str(status_context["combat_status_state_token"] or ""),
    )
    payload = dependencies.build_campaign_combat_status_live_state(
        campaign_slug,
        selected_combatant_id=selected_combatant_id,
        live_revision=int(live_metadata["live_revision"] or 0),
        live_view_token=str(live_metadata["live_view_token"] or ""),
        combat_observation=live_metadata["combat_observation"],
        include_selected_detail=include_selected_detail,
        context=status_context,
    )
    render_ms = (time.perf_counter() - render_started_at) * 1000
    return dependencies.build_live_json_response(
        payload,
        view_name="combat-status",
        changed=True,
        live_revision=int(live_metadata["live_revision"] or 0),
        state_check_ms=state_check_ms,
        render_ms=render_ms,
    )


@campaign_scope_access_required("combat")
def campaign_combat_add_player(campaign_slug: str):
    if not can_manage_campaign_combat(campaign_slug):
        abort(403)
    dependencies = _dependencies()
    if dependencies.require_supported_combat_system(campaign_slug) is None:
        return dependencies.respond_to_campaign_combat_mutation(
            campaign_slug,
            mutation_succeeded=False,
            anchor="combat-tracker",
        )

    user = get_current_user()
    if user is None:
        abort(403)

    mutation_succeeded = False
    try:
        dependencies.get_campaign_combat_service().add_player_character(
            campaign_slug,
            character_slug=request.form.get("character_slug", ""),
            turn_value=request.form.get("turn_value"),
            initiative_priority=request.form.get("initiative_priority"),
            created_by_user_id=user.id,
        )
    except CampaignCombatValidationError as exc:
        flash(str(exc), "error")
    else:
        flash("Player character added to the combat tracker.", "success")
        mutation_succeeded = True

    return dependencies.respond_to_campaign_combat_mutation(
        campaign_slug,
        mutation_succeeded=mutation_succeeded,
        anchor="combat-tracker",
    )


@campaign_scope_access_required("combat")
def campaign_combat_add_npc(campaign_slug: str):
    if not can_manage_campaign_combat(campaign_slug):
        abort(403)
    dependencies = _dependencies()
    if dependencies.require_supported_combat_system(campaign_slug) is None:
        return dependencies.respond_to_campaign_combat_mutation(
            campaign_slug,
            mutation_succeeded=False,
            anchor="combat-tracker",
        )

    user = get_current_user()
    if user is None:
        abort(403)

    mutation_succeeded = False
    try:
        dependencies.get_campaign_combat_service().add_npc_combatant(
            campaign_slug,
            display_name=request.form.get("display_name", ""),
            turn_value=request.form.get("turn_value"),
            dexterity_modifier=request.form.get("dexterity_modifier"),
            initiative_priority=request.form.get("initiative_priority"),
            current_hp=request.form.get("current_hp"),
            max_hp=request.form.get("max_hp"),
            temp_hp=request.form.get("temp_hp"),
            movement_total=request.form.get("movement_total"),
            created_by_user_id=user.id,
        )
    except CampaignCombatValidationError as exc:
        flash(str(exc), "error")
    else:
        flash("NPC combatant added to the combat tracker.", "success")
        mutation_succeeded = True

    return dependencies.respond_to_campaign_combat_mutation(
        campaign_slug,
        mutation_succeeded=mutation_succeeded,
        anchor="combat-tracker",
    )


@campaign_scope_access_required("combat")
def campaign_combat_advance_turn(campaign_slug: str):
    if not can_manage_campaign_combat(campaign_slug):
        abort(403)
    dependencies = _dependencies()
    check_ruleset = dependencies.require_supported_combat_system
    compact_check = current_app.extensions.get("_supports_compact_play_advance")
    if not (compact_check and compact_check(campaign_slug, check_ruleset)) and check_ruleset(campaign_slug) is None:
        return dependencies.respond_to_campaign_combat_mutation(
            campaign_slug,
            mutation_succeeded=False,
            anchor="combat-summary",
        )

    user = get_current_user()
    if user is None:
        abort(403)

    from .prepared_dm_status import DisplayedOrderConflict, ORDER_FIELD
    from .play_combat_read import is_play_combat_board_action
    mutation_succeeded = False
    mutation_outcome = None
    try:
        arguments = {"updated_by_user_id": user.id}
        if is_play_combat_board_action():
            try:
                arguments["expected_tracker_revision"] = _bounded_integer(
                    request.form.get("expected_tracker_revision"), "tracker revision", minimum=0,
                )
            except ValueError as exc:
                raise CampaignCombatRevisionConflictError("Refresh Combat before advancing.") from exc
        elif ORDER_FIELD in request.form:
            arguments["displayed_order"] = request.form[ORDER_FIELD]
        dependencies.get_campaign_combat_service().advance_turn(campaign_slug, **arguments)
    except CampaignCombatRevisionConflictError as exc:
        mutation_outcome = "combatant-revision-conflict"
        flash(str(exc), "error")
    except DisplayedOrderConflict as exc:
        from flask import jsonify
        response = jsonify(ok=False, error=str(exc))
        response.status_code = 409
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["X-Live-Mutation-Outcome"] = "combatant-revision-conflict"
        return response
    except CampaignCombatValidationError as exc:
        flash(str(exc), "error")
    else:
        flash("Advanced turn order.", "success")
        mutation_succeeded = True

    return dependencies.respond_to_campaign_combat_mutation(
        campaign_slug,
        mutation_succeeded=mutation_succeeded,
        mutation_outcome=mutation_outcome,
        anchor="combat-summary",
        ignore_requested_combatant_for_dm=(
            dependencies.normalize_combat_return_view(request.values.get("combat_view", "")) == "dm"
            and request.values.get("view", "").strip().lower() != "status"
        ),
    )


@campaign_scope_access_required("combat")
def campaign_combat_clear(campaign_slug: str):
    if not can_manage_campaign_combat(campaign_slug):
        abort(403)
    dependencies = _dependencies()
    if dependencies.require_supported_combat_system(campaign_slug) is None:
        return dependencies.respond_to_campaign_combat_mutation(
            campaign_slug,
            mutation_succeeded=False,
            anchor="combat-summary",
        )

    user = get_current_user()
    if user is None:
        abort(403)

    mutation_succeeded = False
    try:
        dependencies.get_campaign_combat_service().clear_tracker(
            campaign_slug,
            updated_by_user_id=user.id,
        )
    except CampaignCombatValidationError as exc:
        flash(str(exc), "error")
    else:
        flash("Combat tracker cleared.", "success")
        mutation_succeeded = True

    return dependencies.respond_to_campaign_combat_mutation(
        campaign_slug,
        mutation_succeeded=mutation_succeeded,
        anchor="combat-summary",
    )


@campaign_scope_access_required("combat")
def campaign_combat_set_current_turn(campaign_slug: str, combatant_id: int):
    if not can_manage_campaign_combat(campaign_slug):
        abort(403)
    dependencies = _dependencies()
    if dependencies.require_supported_combat_system(campaign_slug) is None:
        return dependencies.respond_to_campaign_combat_mutation(
            campaign_slug,
            mutation_succeeded=False,
            anchor="combat-tracker",
        )

    user = get_current_user()
    if user is None:
        abort(403)

    from .play_combat_read import is_play_combat_board_action
    from .play_npcs import is_play_npc_action
    mutation_succeeded = False
    mutation_outcome = None
    try:
        arguments = {"updated_by_user_id": user.id}
        if is_play_combat_board_action() or is_play_npc_action():
            revisions = request.form.getlist("expected_tracker_revision")
            try:
                arguments["expected_tracker_revision"] = _bounded_integer(
                    revisions[0] if len(revisions) == 1 else None, "tracker revision", minimum=0,
                )
            except ValueError as exc:
                raise CampaignCombatRevisionConflictError("Refresh Combat before selecting a combatant.") from exc
        dependencies.get_campaign_combat_service().set_current_turn(
            campaign_slug,
            combatant_id,
            **arguments,
        )
    except CampaignCombatRevisionConflictError as exc:
        mutation_outcome = "combatant-revision-conflict"
        flash(str(exc), "error")
    except CampaignCombatValidationError as exc:
        flash(str(exc), "error")
    else:
        flash("Current turn updated.", "success")
        mutation_succeeded = True

    return dependencies.respond_to_campaign_combat_mutation(
        campaign_slug,
        mutation_succeeded=mutation_succeeded,
        mutation_outcome=mutation_outcome,
        anchor=f"combatant-{combatant_id}",
    )


@campaign_scope_access_required("combat")
def campaign_combat_update_turn_value(campaign_slug: str, combatant_id: int):
    if not can_manage_campaign_combat(campaign_slug):
        abort(403)
    dependencies = _dependencies()
    if dependencies.require_supported_combat_system(campaign_slug) is None:
        return dependencies.respond_to_campaign_combat_mutation(
            campaign_slug,
            mutation_succeeded=False,
            anchor=f"combatant-{combatant_id}",
        )

    user = get_current_user()
    if user is None:
        abort(403)

    mutation_succeeded = False
    mutation_outcome = None
    try:
        expected_combatant_revision = dependencies.parse_expected_combatant_revision()
        dependencies.get_campaign_combat_service().update_turn_value(
            campaign_slug,
            combatant_id,
            expected_revision=expected_combatant_revision,
            turn_value=request.form.get("turn_value"),
            initiative_priority=request.form.get("initiative_priority"),
            updated_by_user_id=user.id,
        )
    except CampaignCombatRevisionConflictError:
        mutation_outcome = "combatant-revision-conflict"
        flash("This combatant changed in another combat view. Refresh and try again.", "error")
    except CampaignCombatValidationError as exc:
        flash(str(exc), "error")
    else:
        flash("Turn value saved.", "success")
        mutation_succeeded = True

    return dependencies.respond_to_campaign_combat_mutation(
        campaign_slug,
        mutation_succeeded=mutation_succeeded,
        mutation_outcome=mutation_outcome,
        anchor=f"combatant-{combatant_id}",
    )


def _npc_resource_anchor(combatant_id: int, resource_key: str) -> str:
    normalized_key = re.sub(r"[^a-z0-9_-]+", "-", resource_key.strip().lower()).strip("-")
    return f"combat-npc-resource-{combatant_id}-{normalized_key or 'resource'}"


@campaign_scope_access_required("combat")
def campaign_combat_update_npc_resource(campaign_slug: str, combatant_id: int):
    if not can_manage_campaign_combat(campaign_slug):
        abort(403)
    dependencies = _dependencies()
    resource_key = request.form.get("resource_key", "").strip()
    anchor = _npc_resource_anchor(combatant_id, resource_key)
    if dependencies.require_supported_combat_system(campaign_slug) is None:
        return dependencies.respond_to_campaign_combat_mutation(
            campaign_slug,
            mutation_succeeded=False,
            anchor=anchor,
            fallback_combatant_id=combatant_id,
        )

    user = get_current_user()
    if user is None:
        abort(403)

    combat_service = dependencies.get_campaign_combat_service()
    if combat_service.get_combatant(campaign_slug, combatant_id) is None:
        abort(404)

    mutation_succeeded = False
    mutation_outcome = None
    try:
        expected_combatant_revision = _bounded_integer(
            request.form.get("expected_combatant_revision"),
            "combatant revision",
            minimum=0,
        )
        current_value = _bounded_integer(
            request.form.get("current_value"),
            "NPC resource current value",
            minimum=0,
        )
        combat_service.update_npc_resource_counters(
            campaign_slug,
            combatant_id,
            expected_revision=expected_combatant_revision,
            counter_values=[
                {
                    "resource_key": resource_key,
                    "current_value": current_value,
                }
            ],
            updated_by_user_id=user.id,
        )
    except CampaignCombatRevisionConflictError:
        mutation_outcome = "combatant-revision-conflict"
        flash("This combatant changed in another combat view. Refresh and try again.", "error")
    except (CampaignCombatValidationError, ValueError) as exc:
        flash(str(exc), "error")
    else:
        flash("NPC resource updated.", "success")
        mutation_succeeded = True

    return dependencies.respond_to_campaign_combat_mutation(
        campaign_slug,
        mutation_succeeded=mutation_succeeded,
        mutation_outcome=mutation_outcome,
        anchor=anchor,
        fallback_combatant_id=combatant_id,
    )


@campaign_scope_access_required("combat")
def campaign_combat_update_player_detail_visibility(campaign_slug: str, combatant_id: int):
    if not can_manage_campaign_combat(campaign_slug):
        abort(403)
    dependencies = _dependencies()
    if dependencies.require_supported_combat_system(campaign_slug) is None:
        return dependencies.respond_to_campaign_combat_mutation(
            campaign_slug,
            mutation_succeeded=False,
            anchor=f"combatant-{combatant_id}",
        )

    user = get_current_user()
    if user is None:
        abort(403)

    mutation_succeeded = False
    mutation_outcome = None
    try:
        expected_combatant_revision = dependencies.parse_expected_combatant_revision()
        dependencies.get_campaign_combat_service().update_player_detail_visibility(
            campaign_slug,
            combatant_id,
            expected_revision=expected_combatant_revision,
            player_detail_visible=request.form.get("player_detail_visible") == "1",
            updated_by_user_id=user.id,
        )
    except CampaignCombatRevisionConflictError:
        mutation_outcome = "combatant-revision-conflict"
        flash("This combatant changed in another combat view. Refresh and try again.", "error")
    except CampaignCombatValidationError as exc:
        flash(str(exc), "error")
    else:
        flash("Player-facing NPC detail updated.", "success")
        mutation_succeeded = True

    return dependencies.respond_to_campaign_combat_mutation(
        campaign_slug,
        mutation_succeeded=mutation_succeeded,
        mutation_outcome=mutation_outcome,
        anchor=f"combatant-{combatant_id}",
    )


@campaign_scope_access_required("combat")
def campaign_combat_add_condition(campaign_slug: str, combatant_id: int):
    if not can_manage_campaign_combat(campaign_slug):
        abort(403)
    dependencies = _dependencies()
    if dependencies.require_supported_combat_system(campaign_slug) is None:
        return dependencies.respond_to_campaign_combat_mutation(
            campaign_slug,
            mutation_succeeded=False,
            anchor=f"combatant-{combatant_id}",
        )

    user = get_current_user()
    if user is None:
        abort(403)

    from .play_combat_read import is_play_combat_board_action
    from .play_npcs import is_play_npc_action
    mutation_succeeded = False
    mutation_outcome = None
    try:
        arguments = {
            "name": request.form.get("condition_name", ""),
            "duration_text": request.form.get("duration_text", ""),
            "created_by_user_id": user.id,
        }
        if is_play_combat_board_action() or is_play_npc_action():
            try:
                arguments["expected_tracker_revision"] = _bounded_integer(
                    request.form.get("expected_tracker_revision"), "tracker revision", minimum=0,
                )
            except ValueError as exc:
                raise CampaignCombatRevisionConflictError("Refresh Combat before adding a condition.") from exc
        dependencies.get_campaign_combat_service().add_condition(campaign_slug, combatant_id, **arguments)
    except CampaignCombatRevisionConflictError as exc:
        mutation_outcome = "tracker-revision-conflict"
        flash(str(exc), "error")
    except CampaignCombatValidationError as exc:
        flash(str(exc), "error")
    else:
        flash("Condition added.", "success")
        mutation_succeeded = True

    return dependencies.respond_to_campaign_combat_mutation(
        campaign_slug,
        mutation_succeeded=mutation_succeeded,
        mutation_outcome=mutation_outcome,
        anchor=f"combatant-{combatant_id}",
    )


@campaign_scope_access_required("combat")
def campaign_combat_delete_condition(campaign_slug: str, condition_id: int):
    if not can_manage_campaign_combat(campaign_slug):
        abort(403)
    dependencies = _dependencies()
    if dependencies.require_supported_combat_system(campaign_slug) is None:
        return dependencies.respond_to_campaign_combat_mutation(
            campaign_slug,
            mutation_succeeded=False,
            anchor="combat-tracker",
        )

    try:
        deleted_condition = dependencies.get_campaign_combat_service().delete_condition(
            campaign_slug,
            condition_id,
        )
    except CampaignCombatValidationError as exc:
        flash(str(exc), "error")
        return dependencies.respond_to_campaign_combat_mutation(
            campaign_slug,
            mutation_succeeded=False,
            anchor="combat-tracker",
        )

    flash("Condition removed.", "success")
    return dependencies.respond_to_campaign_combat_mutation(
        campaign_slug,
        mutation_succeeded=True,
        anchor=f"combatant-{deleted_condition.combatant_id}",
    )


@campaign_scope_access_required("combat")
def campaign_combat_update_condition(campaign_slug: str, condition_id: int):
    if not can_manage_campaign_combat(campaign_slug):
        abort(403)
    dependencies = _dependencies()
    if dependencies.require_supported_combat_system(campaign_slug) is None:
        return dependencies.respond_to_campaign_combat_mutation(
            campaign_slug,
            mutation_succeeded=False,
            anchor="combat-tracker",
        )

    user = get_current_user()
    if user is None:
        abort(403)

    mutation_succeeded = False
    combatant_id = dependencies.get_requested_combatant_id_from_values()
    try:
        updated_condition = dependencies.get_campaign_combat_service().update_condition(
            campaign_slug,
            condition_id,
            name=request.form.get("condition_name", ""),
            duration_text=request.form.get("duration_text", ""),
            updated_by_user_id=user.id,
        )
        combatant_id = updated_condition.combatant_id
    except CampaignCombatValidationError as exc:
        flash(str(exc), "error")
    else:
        flash("Condition updated.", "success")
        mutation_succeeded = True

    return dependencies.respond_to_campaign_combat_mutation(
        campaign_slug,
        mutation_succeeded=mutation_succeeded,
        anchor=f"combatant-{combatant_id}" if combatant_id is not None else "combat-tracker",
    )


@campaign_scope_access_required("combat")
def campaign_combat_delete_combatant(campaign_slug: str, combatant_id: int):
    if not can_manage_campaign_combat(campaign_slug):
        abort(403)
    dependencies = _dependencies()
    if dependencies.require_supported_combat_system(campaign_slug) is None:
        return dependencies.respond_to_campaign_combat_mutation(
            campaign_slug,
            mutation_succeeded=False,
            anchor="combat-tracker",
        )

    mutation_succeeded = False
    try:
        deleted_combatant = dependencies.get_campaign_combat_service().delete_combatant(
            campaign_slug,
            combatant_id,
        )
    except CampaignCombatValidationError as exc:
        flash(str(exc), "error")
    else:
        flash(f"Removed {deleted_combatant.display_name} from the combat tracker.", "success")
        mutation_succeeded = True

    return dependencies.respond_to_campaign_combat_mutation(
        campaign_slug,
        mutation_succeeded=mutation_succeeded,
        anchor="combat-tracker",
    )


@combat.record_once
def _register_legacy_endpoints(state: Any) -> None:
    registrations = (
        (
            "/campaigns/<campaign_slug>/combat",
            "campaign_combat_view",
            campaign_combat_view,
        ),
        ("/campaigns/<campaign_slug>/play/combat-reference", "campaign_play_combat_reference", campaign_play_combat_reference),
        (
            "/campaigns/<campaign_slug>/combat/live-state",
            "campaign_combat_live_state",
            campaign_combat_live_state,
        ),
        (
            "/campaigns/<campaign_slug>/combat/dm",
            "campaign_combat_dm_view",
            campaign_combat_dm_view,
        ),
        (
            "/campaigns/<campaign_slug>/combat/dm/live-state",
            "campaign_combat_dm_live_state",
            campaign_combat_dm_live_state,
        ),
        (
            "/campaigns/<campaign_slug>/combat/status",
            "campaign_combat_status_view",
            campaign_combat_status_view,
        ),
        (
            "/campaigns/<campaign_slug>/combat/status/live-state",
            "campaign_combat_status_live_state",
            campaign_combat_status_live_state,
        ),
    )
    for rule, endpoint, view_func in registrations:
        state.app.add_url_rule(
            rule,
            endpoint=endpoint,
            view_func=view_func,
            methods=("GET",),
        )


@combat.record_once
def _register_preset_endpoints(state: Any) -> None:
    preset_registrations = (
        (
            "/campaigns/<campaign_slug>/combat/presets",
            "campaign_combat_preset_collection",
            campaign_combat_preset_collection,
        ),
        (
            "/campaigns/<campaign_slug>/combat/presets/<int:preset_id>",
            "campaign_combat_preset_item",
            campaign_combat_preset_item,
        ),
        (
            "/campaigns/<campaign_slug>/combat/presets/<int:preset_id>/delete",
            "campaign_combat_preset_delete",
            campaign_combat_preset_delete,
        ),
        (
            "/campaigns/<campaign_slug>/combat/presets/<int:preset_id>/apply",
            "campaign_combat_preset_apply",
            campaign_combat_preset_apply,
        ),
    )
    for rule, endpoint, view_func in preset_registrations:
        state.app.add_url_rule(
            rule,
            endpoint=endpoint,
            view_func=view_func,
            methods=("POST",),
        )


@combat.record_once
def _register_npc_resource_endpoint(state: Any) -> None:
    state.app.add_url_rule(
        "/campaigns/<campaign_slug>/combat/combatants/<int:combatant_id>/npc-resources",
        endpoint="campaign_combat_update_npc_resource",
        view_func=campaign_combat_update_npc_resource,
        methods=("POST",),
    )


def register_combat_basic_seeding_routes(app: Any) -> None:
    registrations = (
        (
            "/campaigns/<campaign_slug>/combat/player-combatants",
            "campaign_combat_add_player",
            campaign_combat_add_player,
        ),
        (
            "/campaigns/<campaign_slug>/combat/npc-combatants",
            "campaign_combat_add_npc",
            campaign_combat_add_npc,
        ),
    )
    for rule, endpoint, view_func in registrations:
        app.add_url_rule(
            rule,
            endpoint=endpoint,
            view_func=view_func,
            methods=("POST",),
        )


def register_combat_advance_turn_route(app: Any) -> None:
    app.add_url_rule(
        "/campaigns/<campaign_slug>/combat/advance-turn",
        endpoint="campaign_combat_advance_turn",
        view_func=campaign_combat_advance_turn,
        methods=("POST",),
    )


def register_combat_clear_route(app: Any) -> None:
    app.add_url_rule(
        "/campaigns/<campaign_slug>/combat/clear",
        endpoint="campaign_combat_clear",
        view_func=campaign_combat_clear,
        methods=("POST",),
    )


def register_combat_set_current_turn_route(app: Any) -> None:
    app.add_url_rule(
        "/campaigns/<campaign_slug>/combat/combatants/<int:combatant_id>/set-current",
        endpoint="campaign_combat_set_current_turn",
        view_func=campaign_combat_set_current_turn,
        methods=("POST",),
    )


def register_combat_update_turn_value_route(app: Any) -> None:
    app.add_url_rule(
        "/campaigns/<campaign_slug>/combat/combatants/<int:combatant_id>/turn",
        endpoint="campaign_combat_update_turn_value",
        view_func=campaign_combat_update_turn_value,
        methods=("POST",),
    )


def register_combat_update_player_detail_visibility_route(app: Any) -> None:
    app.add_url_rule(
        "/campaigns/<campaign_slug>/combat/combatants/<int:combatant_id>/player-detail-visibility",
        endpoint="campaign_combat_update_player_detail_visibility",
        view_func=campaign_combat_update_player_detail_visibility,
        methods=("POST",),
    )


def register_combat_condition_routes(app: Any) -> None:
    registrations = (
        (
            "/campaigns/<campaign_slug>/combat/combatants/<int:combatant_id>/conditions",
            "campaign_combat_add_condition",
            campaign_combat_add_condition,
        ),
        (
            "/campaigns/<campaign_slug>/combat/conditions/<int:condition_id>/delete",
            "campaign_combat_delete_condition",
            campaign_combat_delete_condition,
        ),
        (
            "/campaigns/<campaign_slug>/combat/conditions/<int:condition_id>",
            "campaign_combat_update_condition",
            campaign_combat_update_condition,
        ),
    )
    for rule, endpoint, view_func in registrations:
        app.add_url_rule(
            rule,
            endpoint=endpoint,
            view_func=view_func,
            methods=("POST",),
        )


def register_combat_delete_combatant_route(app: Any) -> None:
    app.add_url_rule(
        "/campaigns/<campaign_slug>/combat/combatants/<int:combatant_id>/delete",
        endpoint="campaign_combat_delete_combatant",
        view_func=campaign_combat_delete_combatant,
        methods=("POST",),
    )


def register_combat_routes(
    app: Any,
    *,
    build_campaign_combat_page_context: Callable[..., dict[str, object]],
    player_combat_handoff_url: Callable[..., str | None],
    parse_requested_combatant_id: Callable[..., int | None],
    build_combat_live_metadata: Callable[..., dict[str, object]],
    build_campaign_combat_live_state: Callable[..., dict[str, object]],
    build_live_json_response: Callable[..., Any],
    normalize_combat_dm_view: Callable[[str], str],
    build_campaign_combat_dm_status_context: Callable[..., dict[str, object]],
    build_campaign_combat_dm_live_state: Callable[..., dict[str, object]],
    build_campaign_combat_status_context: Callable[..., dict[str, object]],
    build_campaign_combat_status_live_state: Callable[..., dict[str, object]],
    parse_live_detail_state_token_header: Callable[[], str],
    require_supported_combat_system: Callable[[str], Any],
    get_campaign_combat_service: Callable[[], Any],
    respond_to_campaign_combat_mutation: Callable[..., Any],
    parse_expected_combatant_revision: Callable[[], int | None],
    normalize_combat_return_view: Callable[[str], str],
    get_requested_combatant_id_from_values: Callable[[], int | None],
) -> None:
    app.extensions["combat_route_dependencies"] = CombatRouteDependencies(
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
    app.register_blueprint(combat)


def register_combat_command_routes(
    app: Any,
    *,
    require_supported_combat_system: Callable[..., Any],
    respond_to_campaign_combat_mutation: Callable[..., Any],
    get_campaign_combat_service: Callable[..., Any],
    get_campaign_dm_content_service: Callable[..., Any],
    get_systems_service: Callable[..., Any],
    get_owned_character_slugs: Callable[..., Any],
    parse_expected_revision: Callable[..., Any],
    parse_expected_combatant_revision: Callable[..., Any],
    parse_hit_dice_current_values: Callable[..., Any],
) -> None:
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

def register_combat_character_routes(
    app,
    *,
    parse_requested_combatant_id: Callable[..., Any],
    build_campaign_combat_character_context: Callable[..., Any],
    require_explicit_combat_character_target_access: Callable[..., Any],
    build_combat_live_metadata: Callable[..., Any],
    build_live_json_response: Callable[..., Any],
    build_campaign_combat_character_live_state: Callable[..., Any],
    run_combat_character_mutation: Callable[..., Any],
    get_character_state_service: Callable[..., Any],
    load_campaign_context: Callable[..., Any],
    campaign_supports_dnd5e_character_spellcasting_tools: Callable[..., Any],
    resolve_projected_item_use_action: Callable[..., Any],
    build_equipment_state_form_values: Callable[..., Any],
    run_combat_character_equipment_mutation: Callable[..., Any],
    get_systems_service: Callable[..., Any],
    build_character_item_catalog: Callable[..., Any],
    equipment_state_page_records: Callable[..., Any],
    build_divine_avatar_proposed_state_validator: Callable[..., Any],
) -> None:
    @app.get("/campaigns/<campaign_slug>/combat/character")
    @campaign_scope_access_required("combat")
    def campaign_combat_character_view(campaign_slug: str):
        requested_combatant_id = parse_requested_combatant_id()
        if can_manage_campaign_combat(campaign_slug):
            return _redirect_retired_encounter_status(campaign_slug, requested_combatant_id, strict_target=True)
        context = build_campaign_combat_character_context(campaign_slug)
        return render_template("combat_character.html", **context)

    @app.get("/campaigns/<campaign_slug>/combat/character/live-state")
    @campaign_scope_access_required("combat")
    def campaign_combat_character_live_state(campaign_slug: str):
        require_explicit_combat_character_target_access(campaign_slug)
        state_check_started_at = time.perf_counter()
        live_metadata = build_combat_live_metadata(campaign_slug, "character")
        state_check_ms = (time.perf_counter() - state_check_started_at) * 1000
        if should_short_circuit_live_response(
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
                state_check_ms=state_check_ms,
                render_ms=0.0,
            )

        render_started_at = time.perf_counter()
        payload = build_campaign_combat_character_live_state(
            campaign_slug,
            live_revision=int(live_metadata["live_revision"] or 0),
            live_view_token=str(live_metadata["live_view_token"] or ""),
            combat_observation=live_metadata["combat_observation"],
        )
        render_ms = (time.perf_counter() - render_started_at) * 1000
        return build_live_json_response(
            payload,
            view_name="combat-character",
            changed=True,
            live_revision=int(live_metadata["live_revision"] or 0),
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

        return run_combat_character_equipment_mutation(
            campaign_slug,
            combatant_id,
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
