from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from flask import request

from .auth import campaign_scope_access_required
from .character_session_mutations import apply_inventory_mutation


@dataclass(frozen=True)
class CharacterSessionInventoryRouteDependencies:
    is_xianxia_system: Callable[..., bool]
    get_character_state_service: Callable[..., object]
    run_session_mutation: Callable[..., object]
    can_manage_campaign_content: Callable[..., bool]


def register_character_session_inventory_route(
    app: Any,
    *,
    dependencies: CharacterSessionInventoryRouteDependencies,
) -> None:
    def character_session_inventory(
        campaign_slug: str,
        character_slug: str,
        item_id: str,
    ):
        def update_inventory(record, expected_revision, user_id):
            return apply_inventory_mutation(
                record, item_id, request.form, campaign_slug=campaign_slug,
                expected_revision=expected_revision, user_id=user_id,
                get_character_state_service=dependencies.get_character_state_service,
                can_manage_campaign_content=dependencies.can_manage_campaign_content,
                is_xianxia_system=dependencies.is_xianxia_system, html=True,
            )

        return dependencies.run_session_mutation(
            campaign_slug,
            character_slug,
            anchor="session-inventory",
            success_message=("Recorded the choice of 10 instead of the attack d20 and spent one item use. Resolve modifiers and the hit at the table."
                if request.form.get("operation") == "item_attack_d20" else
                "Recorded the reaction and spent one item use. Resolve the trigger and turn effects at the table."
                if request.form.get("operation") == "item_triggered_reaction" else "Inventory updated."),
            action=update_inventory,
        )

    scope_required = campaign_scope_access_required("characters", own_character=True)
    app.add_url_rule(
        "/campaigns/<campaign_slug>/characters/<character_slug>/session/inventory/<item_id>",
        endpoint="character_session_inventory",
        view_func=scope_required(character_session_inventory),
        methods=("POST",),
    )
