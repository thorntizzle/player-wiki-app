from __future__ import annotations

from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass
from types import MethodType
from typing import Any

from ._native_read_policy import _capture_function_recipe, _function_recipe_matches
from .character_models import CharacterDefinition, CharacterImportMetadata, CharacterRecord
from .character_builder_constants import LEVEL_UP_CHOICE_INPUT_REGION_IDS
from .character_reconciliation import (
    CharacterPublicationCoordinator, PendingNativeLevelUpAuthority, _stock_pending_level_up_proof,
)
from .character_recorded_advancement import apply_slot_observations, manager_allowed
from .character_request_context import character_authoring_source_reads
from .character_source_authority import (
    build_reconciled_source_authority,
    native_advancement_input_target,
    prepare_native_level_up_resource_authorizations,
)
from .character_source_repair import (
    load_verified_manual_actions,
    load_verified_numeric_actions,
    prepare_native_spell_choice_audit_metadata,
    record_confirmed_native_level_up_witness,
)
from .character_spell_grants import (
    ACQUISITION_FIELD,
    TRUSTED_ACQUISITION_KEY,
    AcquisitionContext,
    resolve_acquisition_intent,
)
from .character_store import CharacterStateConflictError
from .committed_publication import active
from .models import Campaign
from .systems_service import ordinary_level_up_readback_service, reset_level_up_systems_facts


_LEVEL_UP_PUBLICATION = ContextVar("level_up_publication", default=None)
_LEVEL_UP_PROOF_FACTORY = vars(PendingNativeLevelUpAuthority)["from_proof"]
_LEVEL_UP_PROOF_FACTORY_RECIPE = _capture_function_recipe(_LEVEL_UP_PROOF_FACTORY.__func__)
_LEVEL_UP_WITNESS_RECIPE = _capture_function_recipe(record_confirmed_native_level_up_witness, allow_empty_tuple=True)
_LEVEL_UP_READBACK_AUTHORITY_RECIPE = _capture_function_recipe(build_reconciled_source_authority, allow_empty_tuple=True)


def _ordinary_level_up_readback(service):
    from . import character_source_authority
    from .character_reconstruction_authority import ordinary_reconstruction_verifier

    return (ordinary_level_up_readback_service(service)
            and ordinary_reconstruction_verifier()
            and _function_recipe_matches(_LEVEL_UP_WITNESS_RECIPE, record_confirmed_native_level_up_witness)
            and _function_recipe_matches(_LEVEL_UP_READBACK_AUTHORITY_RECIPE, build_reconciled_source_authority)
            and character_source_authority.build_reconciled_source_authority is build_reconciled_source_authority)


def _current_level_up_refresh(proof):
    """Recognize the actual stock proof and refresh issued for this call."""
    issuance = _LEVEL_UP_PUBLICATION.get()
    if issuance is None or issuance[0] is not proof or not _stock_pending_level_up_proof(proof):
        return False
    _, refresh, factory = issuance
    return (proof.refresh is refresh and type(factory) is MethodType
            and factory.__self__ is PendingNativeLevelUpAuthority
            and vars(PendingNativeLevelUpAuthority).get("from_proof") is _LEVEL_UP_PROOF_FACTORY
            and _function_recipe_matches(_LEVEL_UP_PROOF_FACTORY_RECIPE, factory.__func__))


def bind_native_level_up_intent(
    campaign_slug: str,
    record: CharacterRecord,
    form_values: dict[str, Any],
    submitted: Any,
    *,
    actor_id: int | None,
    allow_issue: bool = False,
) -> AcquisitionContext | None:
    form_values.pop(ACQUISITION_FIELD, None)
    form_values.pop(TRUSTED_ACQUISITION_KEY, None)
    if not active():
        return None
    token, context = resolve_acquisition_intent(
        submitted, campaign_slug=campaign_slug, actor_id=actor_id,
        mode="level_up", prior_record=record, allow_issue=allow_issue,
    )
    form_values[ACQUISITION_FIELD] = token
    form_values[TRUSTED_ACQUISITION_KEY] = context
    return context


def prepare_native_level_up_context(
    campaign_slug: str,
    character_slug: str,
    record: CharacterRecord,
    form_values: dict[str, Any],
    *,
    systems_service: Any,
    campaign_page_records: list[Any],
    authority_page_records: list[Any],
    build_context: Callable[..., dict[str, Any]],
    preview_readiness: dict[str, Any] | None = None,
    preview_regions: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    state = record.state_record
    observe_actions = preview_regions is None or not LEVEL_UP_CHOICE_INPUT_REGION_IDS.isdisjoint(preview_regions)
    context = build_context(
        systems_service, campaign_slug, record.definition, form_values,
        campaign_page_records=campaign_page_records,
        authority_page_records=authority_page_records,
        state=state.state or {}, state_revision=state.revision,
        verified_manual_actions=load_verified_manual_actions(campaign_slug, character_slug) if observe_actions and active() else (),
        verified_numeric_actions=load_verified_numeric_actions(campaign_slug, character_slug) if observe_actions and active() else (),
        allow_recorded_advancement=manager_allowed(campaign_slug),
        preview_readiness=preview_readiness,
        **({"preview_regions": preview_regions} if preview_regions is not None else {}),
    )
    context["state_revision"] = state.revision
    return context


@dataclass(frozen=True, slots=True)
class NativeLevelUpSaveOperations:
    build_definition: Callable[..., tuple[CharacterDefinition, CharacterImportMetadata, int]]
    finalize_definition: Callable[[CharacterDefinition], CharacterDefinition]
    merge_state: Callable[..., dict[str, Any]]
    get_systems_service: Callable[[], Any]
    list_visible_pages: Callable[[str, Campaign], list[Any]]
    load_reserved_campaign: Callable[[], Campaign]
    load_committed_character: Callable[[], tuple[Campaign, CharacterRecord]]
    get_auth_store: Callable[[], Any]
    publisher: CharacterPublicationCoordinator
    allow_combined_readback: bool = False


def save_native_level_up(
    campaign_slug: str,
    character_slug: str,
    record: CharacterRecord,
    level_up_context: dict[str, Any],
    form_values: dict[str, Any],
    *,
    expected_revision: int,
    actor_id: int,
    recorded_request: bool,
    acquisition_context: AcquisitionContext | None,
    authority_page_records: list[Any],
    operations: NativeLevelUpSaveOperations,
) -> tuple[CharacterDefinition, bool]:
    """Derive, publish and confirm one advancement through the existing writer."""
    reset_level_up_systems_facts(campaign_slug)
    definition, import_metadata, hp_gain = (
        operations.build_definition(
            campaign_slug,
            record.definition,
            level_up_context,
            form_values,
            current_import_metadata=record.import_metadata,
            state=record.state_record.state or {},
            state_revision=record.state_record.revision,
            verified_manual_actions=(load_verified_manual_actions(campaign_slug, character_slug)
                                     if active() else ()),
            verified_numeric_actions=(load_verified_numeric_actions(campaign_slug, character_slug)
                                      if active() else ()),
            authority_page_records=authority_page_records,
        )
    )
    definition = operations.finalize_definition(definition)
    if active():
        manual_witnesses = load_verified_manual_actions(campaign_slug, character_slug)
        numeric_witnesses = load_verified_numeric_actions(campaign_slug, character_slug)
        systems_service = operations.get_systems_service()

        def prior_choice_authority():
            with character_authoring_source_reads(campaign_slug, systems_service):
                return build_reconciled_source_authority(
                    definition=record.definition, state=record.state_record.state or {},
                    state_revision=record.state_record.revision,
                    systems_service=systems_service,
                    campaign_page_records=authority_page_records,
                    verified_manual_actions=manual_witnesses,
                    verified_numeric_actions=numeric_witnesses,
                )

        with character_authoring_source_reads(campaign_slug, systems_service):
            definition, new_markers, source_bases, simulated_witnesses, source_digest, authority_state = (
                prepare_native_level_up_resource_authorizations(
                    prior_definition=record.definition, candidate_definition=definition,
                    prior_state=record.state_record.state or {},
                    state_revision=record.state_record.revision,
                    systems_service=operations.get_systems_service(),
                    campaign_page_records=authority_page_records,
                    verified_manual_actions=manual_witnesses,
                    verified_numeric_actions=numeric_witnesses,
                    advancement_intent=level_up_context.get("_validated_native_advancement"),
                )
            )
            prospective_authority = build_reconciled_source_authority(
                definition=definition, state=authority_state,
                state_revision=record.state_record.revision,
                systems_service=operations.get_systems_service(),
                campaign_page_records=authority_page_records,
                verified_manual_actions=manual_witnesses,
                verified_numeric_actions=simulated_witnesses,
            )
        merged_state = operations.merge_state(
            definition,
            record.state_record.state,
            source_authority=prospective_authority,
            hp_delta=0 if recorded_request else hp_gain,
        )
        if recorded_request:
            merged_state = apply_slot_observations(record.state_record.state, merged_state,
                level_up_context.get("_recorded_slot_observations", ()))

        def refresh_pending_authority():
            if recorded_request and not manager_allowed(campaign_slug):
                raise CharacterStateConflictError("Manager authority changed before recording advancement.")
            fresh_campaign = operations.load_reserved_campaign()
            return build_reconciled_source_authority(
                definition=definition, state=authority_state,
                state_revision=record.state_record.revision,
                systems_service=operations.get_systems_service(),
                campaign_page_records=operations.list_visible_pages(
                    campaign_slug, fresh_campaign),
                verified_manual_actions=load_verified_manual_actions(campaign_slug, character_slug),
                verified_numeric_actions=(load_verified_numeric_actions(campaign_slug, character_slug)
                                          + tuple(witness for witness in simulated_witnesses
                                                  if witness not in numeric_witnesses)),
            )

        def prepare_pending_audit():
            return prepare_native_spell_choice_audit_metadata(
                record, definition, merged_state, actor_id=actor_id,
                markers=new_markers, source_snapshot_digest=source_digest,
                source_basis_digests=source_bases, event_type="character_native_leveled",
                systems_service=operations.get_systems_service(),
                campaign_page_records=authority_page_records,
                acquisition_context=acquisition_context,
                advancement_intent=level_up_context.get("_validated_native_advancement"),
            )

        proof_factory = PendingNativeLevelUpAuthority.from_proof if new_markers else None
        pending_authority = (
            proof_factory(
                prior_record=record, definition=definition, desired_state=merged_state,
                authority=prospective_authority, markers=new_markers,
                refresh=refresh_pending_authority,
                prior_authority_loader=prior_choice_authority,
                advancement_intent=level_up_context.get("_validated_native_advancement"),
                actor_id=actor_id, systems_service=operations.get_systems_service(),
                campaign_page_records=authority_page_records,
                prepare_audit=prepare_pending_audit,
            ) if new_markers else None
        )
    else:
        new_markers = ()
        pending_authority = None
        merged_state = operations.merge_state(
            definition, record.state_record.state, hp_delta=0 if recorded_request else hp_gain,
        )
    issuance = (pending_authority, refresh_pending_authority, proof_factory) if pending_authority is not None else None
    token = _LEVEL_UP_PUBLICATION.set(issuance)
    reset_level_up_systems_facts(campaign_slug, suspend=True)
    try:
        operations.publisher.update(
            record,
            definition,
            import_metadata,
            merged_state,
            expected_revision=expected_revision,
            updated_by_user_id=actor_id,
            operation_kind="interactive_update",
            pending_numeric_authority=pending_authority,
        )
    finally:
        reset_level_up_systems_facts(campaign_slug, suspend=True)
        _LEVEL_UP_PUBLICATION.reset(token)
    resource_witness_confirmed = not new_markers
    if new_markers:
        reset_level_up_systems_facts(campaign_slug)
        try:
            readback_campaign, readback = operations.load_committed_character()
            readback_pages = operations.list_visible_pages(campaign_slug, readback_campaign)
            readback_numeric_witnesses = numeric_witnesses + tuple(
                witness for witness in simulated_witnesses
                if native_advancement_input_target(
                    witness.get("authorization", {}).get("target_kind"),
                    witness.get("authorization", {}).get("target_id", ""),
                    witness.get("authorization", {}).get("metric"))
                and witness not in numeric_witnesses)
            readback_systems = operations.get_systems_service()
            combined_readback = operations.allow_combined_readback and _ordinary_level_up_readback(readback_systems)
            sources_match = combined_readback
            if not combined_readback:
                current_source = build_reconciled_source_authority(
                    definition=readback.definition, state=readback.state_record.state or {},
                    state_revision=readback.state_record.revision, systems_service=readback_systems,
                    campaign_page_records=readback_pages,
                    verified_manual_actions=manual_witnesses,
                    verified_numeric_actions=readback_numeric_witnesses,
                )
                sources_match = (current_source.source_snapshot_digest == source_digest
                    and all(current_source.numeric_basis_digest(target_id) == basis
                            for target_id, basis in source_bases.items()))
            if sources_match:
                resource_witness_confirmed = record_confirmed_native_level_up_witness(
                    expected_definition=definition, readback_record=readback,
                    markers=new_markers, prior_revision=record.state_record.revision,
                    source_snapshot_digest=source_digest,
                    source_basis_digests=source_bases, actor_id=actor_id,
                    auth_store=operations.get_auth_store(),
                    prior_definition=record.definition,
                    prior_record=record,
                    systems_service=readback_systems if combined_readback else operations.get_systems_service(),
                    campaign_page_records=readback_pages,
                    verified_manual_actions=manual_witnesses,
                    verified_numeric_actions=readback_numeric_witnesses,
                    advancement_intent=level_up_context.get("_validated_native_advancement"),
                    acquisition_context=acquisition_context,
                    **({"_verify_committed_sources": True} if combined_readback else {}),
                )
        except Exception:
            resource_witness_confirmed = False
        finally:
            reset_level_up_systems_facts(campaign_slug, suspend=True)
    return definition, resource_witness_confirmed
