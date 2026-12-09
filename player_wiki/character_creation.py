from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .auth import has_current_character_manager_authority
from .character_builder import CharacterBuildError
from .character_models import CharacterDefinition, CharacterImportMetadata, CharacterRecord
from .character_request_context import character_authoring_source_reads
from .character_source_repair import (
    SourceRepairError,
    prepare_native_creation_authorizations,
    record_confirmed_native_creation_witness,
)
from .character_spell_grants import AcquisitionContext
from .character_store import publication_source_write_transaction


@dataclass(frozen=True, slots=True)
class PreparedDnd5eCreation:
    definition: CharacterDefinition
    import_metadata: CharacterImportMetadata
    initial_state: dict[str, Any]
    markers: tuple[dict[str, Any], ...]
    source_basis_digests: dict[str, str]
    source_snapshot_digest: str
    acquisition_context: AcquisitionContext | None


@dataclass(frozen=True, slots=True)
class Dnd5eCreationSources:
    campaign_slug: str
    get_systems_service: Callable[[], Any]
    list_visible_pages: Callable[..., list[Any]]
    reload_authorized_campaign: Callable[[], Any | None]

    def load(self, campaign: Any) -> tuple[Any, list[Any]]:
        return self.get_systems_service(), self.list_visible_pages(self.campaign_slug, campaign)

    def reload(self) -> tuple[Any, list[Any]]:
        campaign = self.reload_authorized_campaign()
        if campaign is None:
            raise SourceRepairError("Manager authorization changed after creation.")
        return self.load(campaign)


def build_dnd5e_creation_candidate(
    campaign_slug: str,
    builder_context: dict[str, Any],
    values: dict[str, Any],
    *,
    build_definition: Callable[..., tuple[CharacterDefinition, CharacterImportMetadata]],
    finalize_definition: Callable[[CharacterDefinition], CharacterDefinition],
) -> tuple[CharacterDefinition, CharacterImportMetadata]:
    if not (
        builder_context.get("class_options")
        and builder_context.get("species_options")
        and builder_context.get("background_options")
    ):
        raise CharacterBuildError(
            "The native character builder needs a supported base class plus enabled Systems species and backgrounds first."
        )
    definition, import_metadata = build_definition(campaign_slug, builder_context, values)
    return finalize_definition(definition), import_metadata


def prepare_dnd5e_creation(
    definition: CharacterDefinition,
    import_metadata: CharacterImportMetadata,
    initial_state: dict[str, Any],
    *,
    load_source_context: Callable[[], tuple[Any, list[Any]]],
    acquisition_context: AcquisitionContext | None,
) -> PreparedDnd5eCreation:
    """Prepare proof from the proposed Character and its initial state."""
    try:
        systems_service, page_records = load_source_context()
        with character_authoring_source_reads(definition.campaign_slug, systems_service):
            definition, markers, basis_digests, source_digest = prepare_native_creation_authorizations(
                definition, initial_state,
                systems_service=systems_service,
                campaign_page_records=page_records,
                acquisition_context=acquisition_context,
            )
    except SourceRepairError:
        from .committed_publication import active

        if active():
            raise
        # An offline creation without proof cannot claim a verified baseline.
        markers, basis_digests, source_digest = (), {}, ""
    return PreparedDnd5eCreation(
        definition, import_metadata, initial_state, markers, basis_digests, source_digest, acquisition_context,
    )


def confirm_dnd5e_creation(
    prepared: PreparedDnd5eCreation,
    record: CharacterRecord,
    *,
    load_current_source_context: Callable[[], tuple[Any, list[Any]]],
    actor_id: int,
    get_auth_store: Callable[[], Any],
) -> bool:
    """Confirm the existing publication with fresh authority and audit readback."""
    if not prepared.markers:
        return False
    try:
        with publication_source_write_transaction():
            auth_store = get_auth_store()
            if not has_current_character_manager_authority(prepared.definition.campaign_slug, actor_id, auth_store):
                return False
            if not record_confirmed_native_creation_witness(
                expected_definition=prepared.definition,
                initial_state=prepared.initial_state,
                readback_record=record,
                markers=prepared.markers,
                source_basis_digests=prepared.source_basis_digests,
                source_snapshot_digest=prepared.source_snapshot_digest,
                load_current_source_context=load_current_source_context,
                actor_id=actor_id,
                auth_store=auth_store,
                acquisition_context=prepared.acquisition_context,
            ):
                raise SourceRepairError("Native creation baseline did not confirm.")
        return True
    except Exception:
        # The publication already committed. Report an unverified baseline.
        return False


def publish_dnd5e_creation(
    prepared: PreparedDnd5eCreation,
    *,
    publish: Callable[..., CharacterRecord],
    sources: Dnd5eCreationSources,
    actor_id: int,
    get_auth_store: Callable[[], Any],
) -> tuple[CharacterRecord, bool]:
    """Save the prepared Character, then attempt its independent confirmation."""
    record = publish(
        prepared.definition, prepared.import_metadata, prepared.initial_state,
        updated_by_user_id=actor_id,
    )
    witnessed = confirm_dnd5e_creation(
        prepared, record, load_current_source_context=sources.reload,
        actor_id=actor_id, get_auth_store=get_auth_store,
    )
    return record, witnessed
