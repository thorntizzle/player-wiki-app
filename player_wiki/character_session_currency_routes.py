from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from flask import request

from .auth import campaign_scope_access_required
from .character_currency import CURRENCY_FIELDS, currency_values


@dataclass(frozen=True)
class CharacterSessionCurrencyRouteDependencies:
    run_session_mutation: Callable[..., object]
    get_character_state_service: Callable[..., object]


def register_character_session_currency_route(
    app: Any,
    *,
    dependencies: CharacterSessionCurrencyRouteDependencies,
) -> None:
    def apply_currency(record, expected_revision, user_id):
        form = request.form
        if any(len(form.getlist(key)) > 1 for key in (*CURRENCY_FIELDS, "delta", "expected_revision")):
            raise ValueError("Submit each currency field once.")
        return dependencies.get_character_state_service().update_currency(
            record,
            expected_revision=expected_revision,
            values=currency_values(form),
            delta=form.get("delta"),
            updated_by_user_id=user_id,
        )

    def character_session_currency(campaign_slug: str, character_slug: str):
        return dependencies.run_session_mutation(
            campaign_slug,
            character_slug,
            anchor="session-currency",
            success_message="Currency updated.",
            action=apply_currency,
        )

    scope_required = campaign_scope_access_required("characters", own_character=True)
    app.add_url_rule(
        "/campaigns/<campaign_slug>/characters/<character_slug>/session/currency",
        endpoint="character_session_currency",
        view_func=scope_required(character_session_currency),
        methods=("POST",),
    )
