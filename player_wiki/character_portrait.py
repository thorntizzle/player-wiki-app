"""Prepare and publish Character portrait changes from the loaded sheet."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from flask import current_app

from .character_assets import (
    build_character_portrait_asset_ref,
    character_portrait_profile,
    update_character_portrait_profile,
)
from .character_builder_equipment import recover_character_equipment_links
from .character_editor import build_managed_character_import_metadata
from .character_models import CharacterRecord
from .character_reconciliation import CharacterPublicationCoordinator, PendingReviewedSourceProof
from .character_service import merge_state_with_definition
from .character_store import CharacterStateConflictError
from .committed_publication import active
from .models import Campaign
from .system_policy import supports_native_character_tools


@dataclass(frozen=True, slots=True)
class CharacterPortraitUpload:
    filename: str
    data_blob: bytes
    alt_text: str
    caption: str


def _current_coordinator() -> CharacterPublicationCoordinator:
    return current_app.extensions["character_publication_coordinator"]


def save_character_portrait(
    campaign: Campaign,
    record: CharacterRecord,
    *,
    upload: CharacterPortraitUpload | None,
    expected_revision: int,
    actor_id: int,
    build_item_catalog: Callable[[str], dict[str, Any]],
    coordinator: CharacterPublicationCoordinator | None = None,
) -> CharacterRecord:
    """Publish one upload, replacement, or removal against the loaded target."""
    prior_definition = record.definition
    campaign_slug, character_slug = prior_definition.campaign_slug, prior_definition.character_slug
    if campaign.slug != campaign_slug:
        raise CharacterStateConflictError("The Character portrait target changed.")

    if upload is None:
        if not character_portrait_profile(prior_definition)["asset_ref"]:
            raise ValueError("That character does not currently have a portrait.")
        operation_kind = "portrait_remove"
        asset_ref, asset_bytes = "", b""
        definition = update_character_portrait_profile(prior_definition)
    else:
        operation_kind = "portrait_upsert"
        asset_ref = build_character_portrait_asset_ref(character_slug, upload.filename)
        asset_bytes = upload.data_blob
        definition = update_character_portrait_profile(
            prior_definition, asset_ref=asset_ref, alt_text=upload.alt_text, caption=upload.caption,
        )

    if supports_native_character_tools(campaign.system):
        definition = recover_character_equipment_links(
            definition, item_catalog=build_item_catalog(campaign_slug),
        )
    import_metadata = build_managed_character_import_metadata(
        campaign_slug, character_slug, record.import_metadata,
    )

    config_revision = None
    authority = None
    if active():
        from .committed_character_publication import config

        config_revision = config(campaign_slug)[0]["revision"]
        provider = _current_coordinator().numeric_authority_provider
        if not callable(provider):
            raise ValueError("Character numeric authority is unavailable.")
        authority = provider(record, definition)
    state = merge_state_with_definition(
        definition, record.state_record.state, source_authority=authority,
    )
    proof = None
    if authority is not None:
        proof = PendingReviewedSourceProof.capture(
            record, definition, state, authority, config_revision=config_revision,
        )
    # Browser routes supply their factory-bound writer. The API resolves
    # its current writer only after preparation is complete.
    publisher = _current_coordinator() if coordinator is None else coordinator
    return publisher.update_portrait(
        record, definition, import_metadata, state,
        expected_revision=expected_revision, updated_by_user_id=actor_id,
        operation_kind=operation_kind, desired_asset_ref=asset_ref,
        desired_asset_bytes=asset_bytes, reviewed_source_proof=proof,
    )


