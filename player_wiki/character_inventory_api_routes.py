from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from flask import Blueprint, request

from .character_session_mutations import apply_inventory_mutation


@dataclass(frozen=True)
class CharacterInventoryApiDependencies:
    api_login_required: Callable[..., object]
    run_character_mutation: Callable[..., object]
    is_xianxia_system: Callable[..., object]
    get_character_state_service: Callable[..., object]
    can_manage_campaign_content: Callable[..., bool]


def register_character_inventory_api_route(
    api: Blueprint,
    *,
    dependencies: CharacterInventoryApiDependencies,
) -> None:
    def character_inventory_update(
        campaign_slug: str,
        character_slug: str,
        item_id: str,
    ):
        def update_inventory(record, payload, user_id):
            return apply_inventory_mutation(
                record, item_id, payload, campaign_slug=campaign_slug,
                expected_revision=payload.get("expected_revision"), user_id=user_id,
                get_character_state_service=dependencies.get_character_state_service,
                can_manage_campaign_content=dependencies.can_manage_campaign_content,
                is_xianxia_system=dependencies.is_xianxia_system,
                raw_json=request.get_data(cache=True),
            )

        return dependencies.run_character_mutation(
            campaign_slug,
            character_slug,
            update_inventory,
        )

    api.add_url_rule(
        "/campaigns/<campaign_slug>/characters/<character_slug>/session/inventory/<item_id>",
        endpoint="character_inventory_update",
        view_func=dependencies.api_login_required(character_inventory_update),
        methods=("PATCH",),
    )
