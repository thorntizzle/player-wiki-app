"""Play request identity and workspace navigation."""
from collections.abc import Iterator
from dataclasses import dataclass

from flask import has_request_context, request


def is_play_character_request() -> bool:
    return bool(has_request_context()
                and request.endpoint == "campaign_play_view"
                and request.args.get("view") == "character")


def has_play_linked_character_target() -> bool:
    return bool(has_request_context() and request.endpoint == "campaign_play_view"
                and request.method in {"GET", "HEAD"} and "combatant" in request.args
                and request.args.get("view") in {None, "", "character"})


@dataclass(frozen=True)
class PlayCombatCharacterCapability:
    character_slug: str
    combatant_id: int
    actor_id: int


def play_workspace_views(campaign) -> Iterator[str]:
    from .auth import (
        can_access_campaign_scope,
        get_auth_store,
        get_campaign_role,
        get_current_user,
    )
    from .system_policy import supports_combat_tracker

    slug = campaign.slug
    if can_access_campaign_scope(slug, "session"):
        yield "session"
        yield "character"
    else:
        user = get_current_user()
        if (user is not None and get_campaign_role(slug) == "player"
                and can_access_campaign_scope(slug, "campaign")
                and get_auth_store().list_character_assignments_for_user(user.id, campaign_slug=slug)):
            yield "character"

    if supports_combat_tracker(campaign.system):
        if can_access_campaign_scope(slug, "combat"):
            yield "combat"
        from .play_npcs import can_open_play_npcs
        if can_open_play_npcs(campaign):
            yield "npcs"


def can_open_play_workspace(campaign) -> bool:
    return next(play_workspace_views(campaign), None) is not None
