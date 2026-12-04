from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from flask import Blueprint

from .character_session_mutations import read_character_edit_text


PERSONAL_TEXT_FIELDS = ("physical_description_markdown", "background_markdown")


def personal_edit_values(payload: dict) -> dict[str, str]:
    values = {
        field: read_character_edit_text(payload, field)
        for field in PERSONAL_TEXT_FIELDS if field in payload
    }
    if not values:
        raise ValueError("Supply a Personal field to edit.")
    return values


@dataclass(frozen=True)
class CharacterPersonalApiDependencies:
    api_campaign_scope_access_required: Callable[..., object]
    api_login_required: Callable[..., object]
    run_character_mutation: Callable[..., object]
    get_character_state_service: Callable[..., object]


def register_character_personal_api_route(
    api: Blueprint,
    *,
    dependencies: CharacterPersonalApiDependencies,
) -> None:
    def character_personal_update(campaign_slug: str, character_slug: str):
        return dependencies.run_character_mutation(
            campaign_slug,
            character_slug,
            lambda record, payload, user_id: dependencies.get_character_state_service().update_personal_details(
                record,
                expected_revision=int(payload.get("expected_revision")),
                updated_by_user_id=user_id,
                **personal_edit_values(payload),
            ),
        )

    api.add_url_rule(
        "/campaigns/<campaign_slug>/characters/<character_slug>/session/personal",
        endpoint="character_personal_update",
        view_func=dependencies.api_campaign_scope_access_required("characters", own_character=True)(
            dependencies.api_login_required(character_personal_update)
        ),
        methods=("PATCH",),
    )
