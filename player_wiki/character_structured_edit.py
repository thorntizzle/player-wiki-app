from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .auth import has_current_structured_character_editor_access
from .character_editor import apply_native_character_edits, prepare_native_editor_inventory_note_overrides
from .character_models import CharacterDefinition, CharacterImportMetadata, CharacterRecord
from .character_reconciliation import CharacterPublicationCoordinator
from .character_service import (
    current_inventory_note_values,
    merge_state_with_definition,
    prospective_inventory_projection_state,
)
from .character_source_authority import build_reconciled_source_authority
from .character_source_repair import load_verified_manual_actions, load_verified_numeric_actions
from .character_store import CharacterStateConflictError
from .committed_publication import active, read_snapshot


EDITOR_ACCESS_CHANGED = "Character editor access changed during the save. Reload the campaign to continue."
EDITOR_SAVED = "Character details updated."


def prepare_native_edit_context(
    record: CharacterRecord,
    *,
    build_context: Callable[..., dict[str, Any]],
    form_values: dict[str, str] | None,
    campaign_page_records: list[Any],
    optionalfeature_catalog: dict[str, Any],
    spell_catalog: dict[str, Any],
    item_catalog: dict[str, Any],
    systems_service: Any,
    linked_feature_authoring: dict[str, Any],
) -> dict[str, Any]:
    state = record.state_record.state or {}
    context = build_context(
        record.definition, campaign_page_records=campaign_page_records,
        form_values=form_values, state_notes=dict(state.get("notes") or {}),
        inventory_notes=current_inventory_note_values(record.definition, state),
        optionalfeature_catalog=optionalfeature_catalog, spell_catalog=spell_catalog,
        item_catalog=item_catalog, systems_service=systems_service,
        linked_feature_authoring_support=linked_feature_authoring,
    )
    context["state_revision"] = record.state_record.revision
    return context


def prepare_structured_character_edit(
    campaign_slug: str,
    record: CharacterRecord,
    form_values: dict[str, str],
    *,
    campaign_page_records: list[Any],
    optionalfeature_catalog: dict[str, Any],
    spell_catalog: dict[str, Any],
    item_catalog: dict[str, Any],
    linked_feature_authoring: dict[str, Any],
    systems_service: Any,
    finalize_definition: Callable[[CharacterDefinition], CharacterDefinition],
) -> tuple[CharacterDefinition, CharacterImportMetadata, dict[str, Any]]:
    """Build and reconcile the full editor candidate for either transport."""
    character_slug = record.definition.character_slug
    prior_state = record.state_record.state
    revision = record.state_record.revision
    committed = active()
    note_overrides = prepare_native_editor_inventory_note_overrides(
        record.definition, prior_state or {}, form_values,
    )
    definition, metadata, quantity_overrides = apply_native_character_edits(
        campaign_slug, record.definition, record.import_metadata,
        campaign_page_records=campaign_page_records,
        form_values=form_values,
        optionalfeature_catalog=optionalfeature_catalog,
        spell_catalog=spell_catalog,
        item_catalog=item_catalog,
        systems_service=systems_service,
        linked_feature_authoring_support=linked_feature_authoring,
        state=prior_state or {},
        state_revision=revision,
        verified_manual_actions=load_verified_manual_actions(campaign_slug, character_slug) if committed else (),
        verified_numeric_actions=load_verified_numeric_actions(campaign_slug, character_slug) if committed else (),
        inventory_note_overrides=note_overrides,
    )
    definition = finalize_definition(definition)
    authority = None
    if committed:
        projection_state = prospective_inventory_projection_state(
            record.definition, definition, prior_state or {},
            inventory_quantity_overrides=quantity_overrides,
        )
        authority = build_reconciled_source_authority(
            definition=definition, state=projection_state, state_revision=revision,
            systems_service=systems_service, campaign_page_records=campaign_page_records,
            verified_manual_actions=load_verified_manual_actions(campaign_slug, character_slug),
            verified_numeric_actions=load_verified_numeric_actions(campaign_slug, character_slug),
        )
    source_type = str((record.definition.source or {}).get("source_type") or "").strip()
    removed_resource_ids = set()
    if source_type and source_type != "native_character_builder":
        original_ids = {str(row.get("id") or "").strip() for row in record.definition.resource_templates or []}
        candidate_ids = {str(row.get("id") or "").strip() for row in definition.resource_templates or []}
        removed_resource_ids = (original_ids - candidate_ids) - {""}
    state = merge_state_with_definition(
        definition, prior_state, source_authority=authority,
        inventory_quantity_overrides=quantity_overrides,
        inventory_state_overrides=note_overrides,
        removed_resource_ids=removed_resource_ids,
    )
    return definition, metadata, state


def publish_structured_character_edit(
    publisher: CharacterPublicationCoordinator,
    record: CharacterRecord,
    definition: CharacterDefinition,
    metadata: CharacterImportMetadata,
    state: dict[str, Any],
    *,
    expected_revision: int,
    actor_id: int,
) -> None:
    native_edit = (record.definition.system == "DND-5E"
                   and record.definition.source.get("source_type") == "native_character_builder")
    publisher.update(
        record, definition, metadata, state,
        expected_revision=expected_revision, updated_by_user_id=actor_id,
        audit_event_type="character_native_edited" if native_edit else None,
        audit_actor_user_id=actor_id if native_edit else None,
        audit_metadata={"source": "native_edit_confirmed"} if native_edit else None,
        require_structured_editor_access=True,
    )


def save_structured_character_edit(
    campaign_slug: str,
    record: CharacterRecord,
    form_values: dict[str, str],
    *,
    publisher: CharacterPublicationCoordinator,
    expected_revision: int,
    actor_id: int,
    notes_intent: Callable[[], dict[str, str]],
    campaign_page_records: list[Any],
    optionalfeature_catalog: dict[str, Any],
    spell_catalog: dict[str, Any],
    item_catalog: dict[str, Any],
    linked_feature_authoring: dict[str, Any],
    systems_service: Any,
    finalize_definition: Callable[[CharacterDefinition], CharacterDefinition],
) -> None:
    if expected_revision != record.state_record.revision:
        raise CharacterStateConflictError("Character state changed before the edit.")
    definition, metadata, state = prepare_structured_character_edit(
        campaign_slug, record, form_values, campaign_page_records=campaign_page_records,
        optionalfeature_catalog=optionalfeature_catalog, spell_catalog=spell_catalog,
        item_catalog=item_catalog, linked_feature_authoring=linked_feature_authoring,
        systems_service=systems_service, finalize_definition=finalize_definition,
    )
    if "physical_description_markdown" in form_values or "background_markdown" in form_values:
        state["notes"] = {**dict(state.get("notes") or {}), **notes_intent()}
    publish_structured_character_edit(
        publisher, record, definition, metadata, state,
        expected_revision=expected_revision, actor_id=actor_id,
    )


def present_structured_edit_response(
    campaign_slug: str, character_slug: str, actor_id: int, *,
    permitted: Callable[[], Any], redacted: Callable[[], Any],
) -> Any:
    """Admit protected response facts in the same committed read snapshot."""
    if not active():
        return permitted()

    @read_snapshot
    def respond():
        if has_current_structured_character_editor_access(campaign_slug, character_slug, actor_id):
            return permitted()
        return redacted()

    return respond()

