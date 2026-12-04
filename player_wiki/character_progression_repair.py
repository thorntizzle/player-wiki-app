from __future__ import annotations

from collections.abc import Callable
from typing import Any

import yaml
from flask import current_app, session

from .auth import has_current_character_manager_authority
from .campaign_page_refresh import StaleCampaignRefreshPlan
from .character_builder_choices import CharacterBuildError
from .character_builder_progression import (
    ProgressionRepairDisplay, ProgressionRepairDisplayCatalogs, apply_imported_progression_repairs,
)
from .character_models import CharacterDefinition, CharacterRecord
from .character_page_records import list_visible_character_page_records
from .character_reconciliation import CharacterPublicationCoordinator, PendingReviewedSourceProof
from .character_service import merge_state_with_definition
from .character_source_repair import load_verified_manual_actions, load_verified_numeric_actions
from .character_store import CharacterStateConflictError
from .committed_publication import active, config, read_snapshot
from .models import Campaign
from .repository import load_campaign_config
from .system_policy import normalize_system_code


REPAIR_ACCESS_CHANGED = "Manager access changed during progression repair. Reload the campaign to continue."
REPAIR_SAVED = "Progression repair saved."


class ProgressionRepairAuthorityChanged(CharacterStateConflictError):
    pass


class ProgressionRepairDisplayError(CharacterBuildError):
    def __init__(self, message: str, readiness: dict[str, Any]):
        super().__init__(message)
        self.readiness = readiness


def prepare_progression_repair_context(
    campaign_slug: str,
    record: CharacterRecord,
    *,
    systems_service: Any,
    form_values: dict[str, str] | None,
    campaign_page_records: list[Any],
    build_context: Callable[..., dict[str, Any]],
    display: ProgressionRepairDisplay | None = None,
) -> dict[str, Any]:
    context = build_context(
        systems_service, campaign_slug, record.definition,
        form_values=form_values, campaign_page_records=campaign_page_records,
        **({"display": display} if display is not None else {}),
    )
    context["state_revision"] = record.state_record.revision
    return context


def prepare_progression_repair_display(
    campaign_slug: str,
    record: CharacterRecord,
    *,
    systems_service: Any,
    form_values: dict[str, str] | None,
    campaign_page_records: list[Any],
    read_readiness: Callable[..., dict[str, Any]],
    build_context: Callable[..., dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Reuse the current request's eligibility and choices for the display."""
    catalogs = ProgressionRepairDisplayCatalogs(systems_service, campaign_slug, campaign_page_records)
    readiness = read_readiness(
        systems_service, campaign_slug, record.definition,
        campaign_page_records=campaign_page_records, repair_catalogs=catalogs,
    )
    if str(readiness.get("status") or "").strip() != "repairable":
        return readiness, None
    try:
        context = prepare_progression_repair_context(
            campaign_slug, record, systems_service=systems_service, form_values=form_values,
            campaign_page_records=campaign_page_records, build_context=build_context,
            display=ProgressionRepairDisplay(catalogs, readiness),
        )
    except CharacterBuildError as exc:
        raise ProgressionRepairDisplayError(str(exc), readiness) from exc
    return readiness, context


@read_snapshot
def _has_retained_repair_authority(
    campaign_slug: str, actor_id: int, publisher: CharacterPublicationCoordinator,
) -> bool:
    # Legacy Wiki refresh is a separate operation. Admission needs only the
    # current config and database-backed credential and visibility facts.
    root = current_app.extensions["repository_store"].campaigns_dir.resolve()
    config_path = root / campaign_slug / "campaign.yaml"
    try:
        if root not in config_path.parents or config_path.resolve() != config_path:
            return False
        spec = load_campaign_config(config_path)
    except (OSError, KeyError, TypeError, ValueError, StaleCampaignRefreshPlan, yaml.YAMLError):
        return False
    if spec.slug != campaign_slug or not spec.witnesses or spec.witnesses[-1].resolved != config_path:
        return False
    return has_current_character_manager_authority(
        campaign_slug, actor_id, publisher.auth_store,
        campaign_system=normalize_system_code(spec.config.get("system")),
    )


def present_progression_repair_response(
    campaign_slug: str,
    actor_id: int,
    publisher: CharacterPublicationCoordinator,
    *,
    permitted: Callable[[], Any],
    redacted: Callable[[], Any],
) -> Any:
    """Check current authority before composing protected response details."""
    if not active():
        if not _has_retained_repair_authority(campaign_slug, actor_id, publisher):
            return redacted()

        # A retained browser renderer can refresh the Wiki. Validate again
        # after the response is composed and withhold any new deferred flash
        # if that refresh interval saw a permission change.
        prior_flashes = list(session.get("_flashes", ()))
        response = permitted()
        if _has_retained_repair_authority(campaign_slug, actor_id, publisher):
            return response
        if prior_flashes:
            session["_flashes"] = prior_flashes
        else:
            session.pop("_flashes", None)
        return redacted()

    @read_snapshot
    def respond():
        if has_current_character_manager_authority(campaign_slug, actor_id, publisher.auth_store):
            return permitted()
        return redacted()

    return respond()


def save_progression_repair(
    campaign_slug: str,
    campaign: Campaign,
    record: CharacterRecord,
    repair_context: dict[str, Any],
    form_values: dict[str, str],
    *,
    expected_revision: int,
    actor_id: int,
    finalize_definition: Callable[[CharacterDefinition], CharacterDefinition],
    publisher: CharacterPublicationCoordinator,
    candidate_readiness: Callable[[CharacterDefinition], dict[str, Any]] | None = None,
) -> tuple[CharacterDefinition, dict[str, Any] | None]:
    """Prepare and publish a manager's confirmed repair through the existing writer."""
    character_slug = record.definition.character_slug
    committed = active()
    authority_pages = list_visible_character_page_records(
        current_app.extensions["campaign_page_store"], campaign_slug, campaign,
        excluded_sections={"Sessions"},
    )
    definition, import_metadata = apply_imported_progression_repairs(
        campaign_slug, record.definition, record.import_metadata, repair_context, form_values,
        state=record.state_record.state or {}, state_revision=record.state_record.revision,
        authority_page_records=authority_pages,
        verified_manual_actions=load_verified_manual_actions(campaign_slug, character_slug) if committed else (),
        verified_numeric_actions=load_verified_numeric_actions(campaign_slug, character_slug) if committed else (),
    )
    definition = finalize_definition(definition)
    readiness = candidate_readiness(definition) if candidate_readiness is not None else None

    proof = None
    prospective_authority = None
    if committed:
        config_revision = config(campaign_slug)[0]["revision"]
        provider = publisher.numeric_authority_provider
        if not callable(provider):
            raise ValueError("Character numeric authority is unavailable.")
        prospective_authority = provider(record, definition)
    merged_state = merge_state_with_definition(
        definition, record.state_record.state, source_authority=prospective_authority,
    )
    if committed:
        def refresh_authority():
            if not has_current_character_manager_authority(campaign_slug, actor_id, publisher.auth_store):
                raise ProgressionRepairAuthorityChanged(REPAIR_ACCESS_CHANGED)
            return provider(record, definition, merged_state)

        proof = PendingReviewedSourceProof.capture(
            record, definition, merged_state, prospective_authority,
            config_revision=config_revision, refresh_numeric_authority=refresh_authority,
        )
    publisher.update(
        record, definition, import_metadata, merged_state,
        expected_revision=expected_revision, updated_by_user_id=actor_id,
        reviewed_source_proof=proof,
    )
    return definition, readiness
