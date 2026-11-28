"""Canonical Play Character request identity; no actor or model cache."""
from flask import has_request_context, request


def is_play_character_request() -> bool:
    return bool(has_request_context()
                and request.endpoint == "campaign_play_view"
                and request.args.get("view") == "character")


def has_play_linked_character_target() -> bool:
    return bool(has_request_context() and request.endpoint == "campaign_play_view"
                and request.method in {"GET", "HEAD"} and "combatant" in request.args
                and request.args.get("view") in {None, "", "character"})


from dataclasses import dataclass


@dataclass(frozen=True)
class PlayCombatCharacterCapability:
    character_slug: str
    combatant_id: int
    actor_id: int


def combat_navigation_href(campaign):
    """Presentation only; each destination retains its native authorization."""
    from flask import url_for
    from .auth import can_manage_campaign_combat
    from .system_policy import supports_combat_tracker
    if supports_combat_tracker(campaign.system) and not can_manage_campaign_combat(campaign.slug):
        return url_for("campaign_play_view", campaign_slug=campaign.slug, view="combat")
    # Preserve native manager entry and the unsupported-system placeholder.
    return url_for("campaign_combat_view", campaign_slug=campaign.slug)
