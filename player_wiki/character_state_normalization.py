"""Explicit legacy shape repair, separate from reads and counter arithmetic."""
from __future__ import annotations

from copy import deepcopy
import json


_NORMALIZATION_PREVIEW = object()


def is_read_only_normalization_preview(connection):
    from flask import has_request_context

    return (not has_request_context() and not connection.in_transaction
            and connection.execute("PRAGMA query_only").fetchone()[0] == 1)


def native_normalization_phase(phase):
    """One explicit operator phase, never an actor or HTTP admission."""
    from flask import has_request_context
    from .character_source_reads import SourceReadPhase, SourceReadOwner

    return (not has_request_context() and type(phase) is SourceReadPhase
            and type(phase.owner) is SourceReadOwner
            and phase.purpose == "state-normalization"
            and ((phase.owner._reserved and getattr(phase.owner, "_state_action", False) is True)
                 or (not phase.owner._reserved
                     and getattr(phase.owner, "_normalization_preview", None) is _NORMALIZATION_PREVIEW)))


def missing_inventory_defaults(state):
    """Count only missing native inventory wield-mode defaults; never coerce."""
    if type(state) is not dict:
        raise ValueError("The inventory state needs separate manager review.")
    rows = state.get("inventory")
    if rows is None:
        return 0
    if type(rows) is not list or any(type(row) is not dict for row in rows):
        raise ValueError("The inventory state needs separate manager review.")
    return sum("weapon_wield_mode" not in row for row in rows)


def with_inventory_defaults(state):
    """Produce the exact proposed shape change without touching caller state."""
    count = missing_inventory_defaults(state)
    proposed = deepcopy(state)
    for row in proposed.get("inventory") or []:
        if "weapon_wield_mode" not in row:
            row["weapon_wield_mode"] = ""
    return proposed, count


def identical_json(left, right):
    """Compare full JSON types and values; bool/int and int/float differ."""
    return json.dumps(left, sort_keys=True, allow_nan=False, separators=(",", ":")) == json.dumps(
        right, sort_keys=True, allow_nan=False, separators=(",", ":"))


def normalize_current_inventory_defaults(state_service, record, *, expected_revision, apply):
    """Issue genuine native facts for an operator preview or reserved apply.

    The read-only preview uses an owned snapshot. A confirmed apply uses the
    committed preimage protected by the public service's writer reservation.
    No request actor is invented and no general authority callback is cached.
    """
    from flask import current_app, has_request_context
    from .db import get_db
    from .prepared_character_compiler import _native_services, _native_record
    from .prepared_character_writes import _native_policies
    from .character_source_reads import SourceReadOwner, native_character_source_context
    from .character_request_context import QualifiedCharacterContext
    from .character_mechanics_projection import build_character_numeric_projection
    from .character_source_authority import SourceAuthority
    from .character_service import validate_state
    from .character_store import CharacterStateConflictError

    app = current_app._get_current_object()
    repository, service = _native_services(app)
    if (has_request_context() or state_service is not app.extensions.get("character_state_service")
            or state_service.state_store is not repository.state_store
            or state_service.authority_provider is not app.extensions.get("_native_character_state_authority_provider")
            or not _native_policies(state_service)):
        raise ValueError("State normalization requires the native operator context.")
    _native_record(record)
    proposed, count = with_inventory_defaults(record.state_record.state)
    connection = get_db()
    campaign_slug = record.definition.campaign_slug
    character_slug = record.definition.character_slug
    if not apply and is_read_only_normalization_preview(connection):
        owner = SourceReadOwner.owned(connection, campaign_slug, character_slug)
        owner._normalization_preview = _NORMALIZATION_PREVIEW
    else:
        owner = SourceReadOwner._after_state_action_reserve(connection, campaign_slug, character_slug)
    try:
        with native_character_source_context(record, source_read_owner=owner,
                systems_service=service, purpose="state-normalization") as (phase, reader, pages, _owner):
            if phase is None:
                raise ValueError("Current normalization sources are unavailable.")
            phase._qualified_context = QualifiedCharacterContext(phase, preparation=True)
            projection = build_character_numeric_projection(campaign=phase.campaign(),
                definition=record.definition, state=record.state_record.state,
                state_revision=record.state_record.revision,
                systems_service=reader, campaign_page_records=pages)
            authority = projection.get("source_authority")
            if (type(authority) is not SourceAuthority or not authority.identity
                    or authority.state_revision != record.state_record.revision
                    or any(row.get("code") in {"read_time_projection_failed", "transient_mechanics_projection_failed"}
                           for row in projection.get("projection_warnings", []))):
                raise ValueError("Current normalization authority is unavailable.")
            validated = validate_state(record.definition, proposed, source_authority=authority,
                                       previous_state=record.state_record.state)
            if not identical_json(validated, proposed):
                raise ValueError("Additional state repair is required; normalization changed nothing.")
        # Exiting the phase repeats the source proof and invalidates its views.
        # Apply still holds its reservation before the first write.
        result = record.state_record
        if apply and count:
            if not _native_policies(state_service):
                raise CharacterStateConflictError("Native normalization policy changed before saving.")
            owner.before_state_write()
            result = repository.state_store.replace_state(record.definition, proposed,
                expected_revision=expected_revision, source_authority=authority,
                previous_state=record.state_record.state, commit=False)
            if not identical_json(result.state, proposed):
                raise CharacterStateConflictError("State normalization did not preserve the reviewed change.")
        return {"normalization": "inventory_wield_defaults_v1", "changed_rows": count,
                "applied": bool(apply and count), "revision": result.revision}
    finally:
        owner.close()
