from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from .character_models import CharacterStateRecord
from .character_service import CharacterStateValidationError
from .character_store import CharacterStateConflictError
from .character_session_admission import CharacterSessionAdmission, validate_session_admission


@dataclass(frozen=True, slots=True)
class CharacterSessionMutationOutcome:
    kind: str
    response: Any = None
    error: Exception | None = None
    saved_state: CharacterStateRecord | None = None


def parse_session_expected_revision(raw_value: str) -> int:
    raw_value = raw_value.strip()
    if not raw_value:
        raise ValueError("Missing sheet revision. Refresh the page and try again.")
    return int(raw_value)


def read_character_json_revision(value: Any) -> int:
    if type(value) is not int or value < 0:
        raise ValueError("Supply the current integer sheet revision.")
    return value


def read_character_edit_text(payload: dict[str, Any], field: str) -> str:
    value = payload.get(field)
    if type(value) is not str:
        raise ValueError(f"{field} requires text. Send an empty string to clear it.")
    return value


def read_character_edit_flag(payload: dict[str, Any], field: str, *, default: bool | None = None) -> bool:
    value = payload.get(field, default)
    if type(value) is not bool:
        raise ValueError(f"{field} must be a JSON boolean.")
    return value


def apply_inventory_mutation(
    record, item_id: str, payload, *,
    campaign_slug: str, expected_revision: Any, user_id: int,
    get_character_state_service: Callable[..., Any],
    can_manage_campaign_content: Callable[[str], bool],
    is_xianxia_system: Callable[[str], bool],
    html: bool = False,
    raw_json: bytes | None = None,
) -> CharacterStateRecord:
    """Apply the admitted Inventory action with its existing request decoder."""
    from flask import abort
    from . import character_item_actions as actions
    from . import character_item_casting as casting
    from . import character_item_prepared as prepared

    operation = payload.get("operation")
    if html:
        operations = payload.getlist("operation")
    else:
        actions.validate_json_dispatch(payload, raw_json)
        operations = (operation,)
    if actions.OPERATION in operations:
        confirmed = actions.request_confirmation(payload, html=html, raw_json=raw_json)
        return get_character_state_service().use_item_action(
            record, item_id, expected_revision=expected_revision,
            confirm_attack=confirmed, updated_by_user_id=user_id,
        )
    if actions.REACTION_OPERATION in operations:
        values = actions.reaction_values(payload, html=html, raw_json=raw_json)
        return get_character_state_service().use_item_action(
            record, item_id, expected_revision=expected_revision,
            reaction_values=values, updated_by_user_id=user_id,
        )
    if any(type(value) is str and value in prepared.OPERATIONS for value in operations):
        values = prepared.request_values(payload, html=html, raw_json=raw_json)
        manager = can_manage_campaign_content(campaign_slug)
        if operation == "prepared_observe" and not manager:
            abort(403)
        return get_character_state_service().prepared_item_action(
            record, item_id, operation=operation, expected_revision=expected_revision,
            values=values, manager_authorized=manager, updated_by_user_id=user_id,
        )
    if type(operation) is str and operation in casting.OPERATIONS:
        manager = can_manage_campaign_content(campaign_slug)
        if operation in {"storage_initialize", "storage_external"} and not manager:
            abort(403)
        return get_character_state_service().item_spell_action(
            record, item_id, operation=operation,
            expected_revision=int(expected_revision), updated_by_user_id=user_id,
            values=casting.request_values(payload, html=html), manager_authorized=manager,
        )
    if operation == "item_uses":
        confirm = payload.get("confirm_unrecorded") == "yes" if html else payload.get("confirm_unrecorded") is True
        manager = can_manage_campaign_content(campaign_slug)
        if confirm and not manager:
            abort(403)
        return get_character_state_service().update_item_uses(
            record, item_id, expected_revision=int(expected_revision),
            current=payload.get("current"), confirm_unrecorded=confirm,
            manager_authorized=manager, updated_by_user_id=user_id,
        )
    if operation not in (None, "", "quantity"):
        raise ValueError("Choose a supported inventory operation.")
    if is_xianxia_system(record.definition.system):
        update_quantity = get_character_state_service().update_xianxia_inventory_quantity
    else:
        update_quantity = get_character_state_service().update_inventory_quantity
    return update_quantity(
        record, item_id, expected_revision=int(expected_revision),
        quantity=payload.get("quantity"), delta=payload.get("delta"),
        updated_by_user_id=user_id,
    )


def execute_character_session_mutation(
    campaign_slug: str, character_slug: str, *,
    admission: CharacterSessionAdmission, request_identity: object,
    user_id: int | None, issuance_state: Any, raw_expected_revision: str,
    active_session_decision: Callable[[], Any], action: Callable[..., Any],
) -> CharacterSessionMutationOutcome:
    """Consume, decide, validate, dispatch once, and classify known outcomes.

    Access and HTTP responses remain adapter responsibilities. Unexpected
    exceptions propagate: a persistence or commit failure proves neither a
    rollback nor safe replay. The action owns persistence and any atomic
    side effects. The adapter owns HTTP response construction.
    """
    _, record = validate_session_admission(
        admission, campaign_slug, character_slug,
        request_identity=request_identity, user_id=user_id,
        issuance_state=issuance_state, consume=True,
    )
    inactive_response = active_session_decision()
    if inactive_response is not None:
        return CharacterSessionMutationOutcome("inactive", response=inactive_response)
    try:
        expected_revision = parse_session_expected_revision(raw_expected_revision)
        saved_state = action(record, expected_revision, user_id)
    except CharacterStateConflictError as exc:
        return CharacterSessionMutationOutcome("conflict", error=exc)
    except (CharacterStateValidationError, ValueError) as exc:
        return CharacterSessionMutationOutcome("invalid", error=exc)
    return CharacterSessionMutationOutcome(
        "success", saved_state=(saved_state if type(saved_state) is CharacterStateRecord else None),
    )
