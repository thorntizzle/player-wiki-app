from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from flask import Blueprint, abort

from .campaign_content_service import CampaignContentError
from .character_editor import CharacterEditValidationError
from .character_service import CharacterStateValidationError
from .character_store import CharacterStateConflictError
from .character_assets import character_portrait_profile
from .character_portrait import CharacterPortraitUpload, save_character_portrait
from .character_reconciliation import CharacterPublicationConflict


@dataclass(frozen=True)
class CharacterPortraitMutationApiDependencies:
    build_item_catalog: Callable[[str], dict[str, Any]]
    load_character_record: Callable[..., Any]
    json_error: Callable[..., Any]
    load_json_object: Callable[[], dict[str, Any]]
    validate_character_portrait_payload: Callable[[dict[str, Any]], CharacterPortraitUpload]
    serialize_updated_character: Callable[..., Any]
    has_session_mode_access: Callable[[str, str], bool]
    get_current_user: Callable[[], Any | None]
    get_repository: Callable[[], Any]


def register_character_portrait_mutation_api_routes(
    api: Blueprint,
    *,
    dependencies: CharacterPortraitMutationApiDependencies,
) -> None:
    def character_portrait_upsert(campaign_slug: str, character_slug: str):
        record = dependencies.load_character_record(campaign_slug, character_slug)
        if not dependencies.has_session_mode_access(campaign_slug, character_slug):
            return dependencies.json_error(
                "You do not have permission to update this character from this view.",
                403,
                code="forbidden",
            )

        user = dependencies.get_current_user()
        if user is None:
            return dependencies.json_error(
                "Authentication required.", 401, code="auth_required"
            )

        campaign = dependencies.get_repository().get_campaign(campaign_slug)
        if campaign is None:
            abort(404)

        try:
            payload = dependencies.load_json_object()
            expected_revision = int(payload.get("expected_revision"))
            portrait_payload = dependencies.validate_character_portrait_payload(payload)
            save_character_portrait(
                campaign,
                record,
                upload=portrait_payload,
                expected_revision=expected_revision,
                actor_id=user.id,
                build_item_catalog=dependencies.build_item_catalog,
            )
        except CharacterPublicationConflict:
            return dependencies.json_error(
                "The portrait update needs reconciliation. Its saved outcome is uncertain. Inspect the current Character before submitting again.",
                409,
                code="publication_conflict",
            )
        except CharacterStateConflictError:
            return dependencies.json_error(
                "This sheet changed in another session. Refresh and try again.",
                409,
                code="state_conflict",
            )
        except (
            CampaignContentError,
            CharacterEditValidationError,
            CharacterStateValidationError,
            TypeError,
            ValueError,
        ) as exc:
            return dependencies.json_error(
                str(exc), 400, code="validation_error"
            )

        return dependencies.serialize_updated_character(
            campaign_slug, character_slug
        )

    def character_portrait_delete(campaign_slug: str, character_slug: str):
        record = dependencies.load_character_record(campaign_slug, character_slug)
        if not dependencies.has_session_mode_access(campaign_slug, character_slug):
            return dependencies.json_error(
                "You do not have permission to update this character from this view.",
                403,
                code="forbidden",
            )

        user = dependencies.get_current_user()
        if user is None:
            return dependencies.json_error(
                "Authentication required.", 401, code="auth_required"
            )

        campaign = dependencies.get_repository().get_campaign(campaign_slug)
        if campaign is None:
            abort(404)

        if not character_portrait_profile(record.definition)["asset_ref"]:
            return dependencies.json_error(
                "That character does not currently have a portrait.",
                400,
                code="validation_error",
            )

        try:
            payload = dependencies.load_json_object()
            expected_revision = int(payload.get("expected_revision"))
            save_character_portrait(
                campaign,
                record,
                upload=None,
                expected_revision=expected_revision,
                actor_id=user.id,
                build_item_catalog=dependencies.build_item_catalog,
            )
        except CharacterPublicationConflict:
            return dependencies.json_error(
                "The portrait removal needs reconciliation. Its saved outcome is uncertain. Inspect the current Character before submitting again.",
                409,
                code="publication_conflict",
            )
        except CharacterStateConflictError:
            return dependencies.json_error(
                "This sheet changed in another session. Refresh and try again.",
                409,
                code="state_conflict",
            )
        except (
            CampaignContentError,
            CharacterEditValidationError,
            CharacterStateValidationError,
            TypeError,
            ValueError,
        ) as exc:
            return dependencies.json_error(
                str(exc), 400, code="validation_error"
            )

        return dependencies.serialize_updated_character(
            campaign_slug, character_slug
        )

    api.add_url_rule(
        "/campaigns/<campaign_slug>/characters/<character_slug>/portrait",
        endpoint="character_portrait_upsert",
        view_func=character_portrait_upsert,
        methods=("PUT",),
    )
    api.add_url_rule(
        "/campaigns/<campaign_slug>/characters/<character_slug>/portrait",
        endpoint="character_portrait_delete",
        view_func=character_portrait_delete,
        methods=("DELETE",),
    )
