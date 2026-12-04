from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from flask import Blueprint

from .character_currency import currency_values
from .character_session_mutations import parse_session_expected_revision, read_character_json_revision


@dataclass(frozen=True)
class CharacterCurrencyApiDependencies:
    api_login_required: Callable[..., object]
    run_character_mutation: Callable[..., object]
    get_character_state_service: Callable[..., object]


def register_character_currency_api_route(
    api: Blueprint,
    *,
    dependencies: CharacterCurrencyApiDependencies,
) -> None:
    def apply_currency(record, payload, user_id):
        revision = payload.get("expected_revision")
        if type(revision) is str:
            revision = parse_session_expected_revision(revision)
        return dependencies.get_character_state_service().update_currency(
            record,
            expected_revision=read_character_json_revision(revision),
            values=currency_values(payload),
            delta=payload.get("delta"),
            updated_by_user_id=user_id,
        )

    def character_currency_update(campaign_slug: str, character_slug: str):
        return dependencies.run_character_mutation(
            campaign_slug, character_slug, apply_currency, reject_duplicate_keys=True,
        )

    api.add_url_rule(
        "/campaigns/<campaign_slug>/characters/<character_slug>/session/currency",
        endpoint="character_currency_update",
        view_func=dependencies.api_login_required(character_currency_update),
        methods=("PATCH",),
    )
