from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Mapping
from typing import Any


def build_campaign_lookup(repository: Any) -> dict[str, str]:
    return {campaign.slug: campaign.title for campaign in repository.campaigns.values()}


def list_campaign_choices(repository: Any) -> list[dict[str, str]]:
    return [
        {"slug": campaign.slug, "title": campaign.title}
        for campaign in sorted(repository.campaigns.values(), key=lambda item: item.title.lower())
    ]


def list_character_choices(
    repository: Any,
    character_repository: Any,
    *,
    campaign_slugs: set[str] | None = None,
    assigned_slugs: Mapping[str, set[str]] | None = None,
) -> list[dict[str, str]]:
    choices: list[dict[str, str]] = []
    for campaign in sorted(repository.campaigns.values(), key=lambda item: item.title.lower()):
        if campaign_slugs is not None and campaign.slug not in campaign_slugs:
            continue
        if assigned_slugs is not None and campaign.slug not in assigned_slugs:
            continue
        slugs = assigned_slugs[campaign.slug] if assigned_slugs is not None else None
        names = character_repository.read_visible_character_names(campaign.slug, character_slugs=slugs)
        for slug, name in names.items():
            choices.append(
                {
                    "campaign_slug": campaign.slug,
                    "character_slug": slug,
                    "label": f"{campaign.title} | {name}",
                    "value": f"{campaign.slug}::{slug}",
                }
            )
    return choices


def build_character_assignment_label_lookup(character_choices: list[dict[str, str]]) -> dict[str, str]:
    return {
        str(choice.get("value") or ""): str(choice.get("label") or "").strip()
        for choice in character_choices
        if str(choice.get("value") or "").strip()
    }


def get_assignment_character_label(assignment: Any, assignment_label_lookup: Mapping[str, str] | None = None) -> str:
    assignment_label_lookup = assignment_label_lookup or {}
    assignment_ref = f"{assignment.campaign_slug}::{assignment.character_slug}"
    choice_label = assignment_label_lookup.get(assignment_ref, "").strip()
    if choice_label:
        _campaign_prefix, separator, character_label = choice_label.partition(" | ")
        return character_label.strip() if separator else choice_label
    return str(assignment.character_slug)


def format_assignment_summary(
    assignment: Any,
    campaign_lookup: Mapping[str, str],
    assignment_label_lookup: Mapping[str, str] | None = None,
) -> str:
    campaign_title = campaign_lookup.get(assignment.campaign_slug, assignment.campaign_slug)
    return f"{campaign_title} | {get_assignment_character_label(assignment, assignment_label_lookup)}"


def get_membership_form_defaults(
    args: Mapping[str, Any],
    store: Any,
    user_id: int,
    campaigns: list[dict[str, str]],
) -> dict[str, str]:
    requested_campaign_slug = str(args.get("edit_membership_campaign_slug", "") or "").strip()
    if requested_campaign_slug:
        membership = store.get_membership(user_id, requested_campaign_slug, statuses=None)
        if membership is not None:
            return {
                "campaign_slug": membership.campaign_slug,
                "role": membership.role,
                "status": membership.status,
            }

    default_campaign_slug = campaigns[0]["slug"] if campaigns else ""
    return {
        "campaign_slug": default_campaign_slug,
        "role": "player",
        "status": "active",
    }


def get_assignment_form_defaults(
    args: Mapping[str, Any],
    character_choices: list[dict[str, str]],
    *,
    default_to_first: bool = True,
) -> dict[str, str]:
    requested_campaign_slug = str(args.get("edit_assignment_campaign_slug", "") or "").strip()
    requested_character_slug = str(args.get("edit_assignment_character_slug", "") or "").strip()
    requested_ref = ""
    if requested_campaign_slug and requested_character_slug:
        requested_ref = f"{requested_campaign_slug}::{requested_character_slug}"

    available_refs = {item["value"] for item in character_choices}
    if requested_ref and requested_ref in available_refs:
        return {"character_ref": requested_ref}

    default_ref = character_choices[0]["value"] if default_to_first and character_choices else ""
    return {"character_ref": default_ref}


def get_invite_form_defaults(campaigns: list[dict[str, str]]) -> dict[str, str]:
    default_campaign_slug = campaigns[0]["slug"] if campaigns else ""
    return {
        "user_type": "player" if campaigns else "admin",
        "campaign_slug": default_campaign_slug,
    }


def build_user_reference_payload(
    user_id: int | None,
    display_name: str | None,
    email: str | None,
    *,
    href: str,
    flask_href: str | None = None,
) -> dict[str, str] | None:
    if user_id is None:
        return None
    if email is None:
        if display_name is None:
            return None
        payload = {"label": display_name, "meta": f"Account ID {user_id}", "href": ""}
        if flask_href is not None:
            payload["flask_href"] = ""
        return payload

    label = display_name or email
    payload = {
        "label": label,
        "meta": email if display_name and display_name != email else "",
        "href": href,
    }
    if flask_href is not None:
        payload["flask_href"] = flask_href
    return payload


def build_user_card_summaries(
    store: Any,
    users: list[Any],
    repository: Any,
    character_repository: Any,
    *,
    build_links: Callable[[Any], Mapping[str, str]] | None = None,
) -> list[dict[str, Any]]:
    memberships_by_user, assignments_by_user = store.list_admin_user_relationships(
        [user.id for user in users],
    )
    assigned_slugs: dict[str, set[str]] = defaultdict(set)
    for assignments in assignments_by_user.values():
        for assignment in assignments:
            assigned_slugs[assignment.campaign_slug].add(assignment.character_slug)
    assignment_label_lookup = build_character_assignment_label_lookup(
        list_character_choices(repository, character_repository, assigned_slugs=assigned_slugs),
    )
    campaign_lookup = build_campaign_lookup(repository)
    user_cards: list[dict[str, Any]] = []
    for user in users:
        memberships = memberships_by_user.get(user.id, [])
        assignments = assignments_by_user.get(user.id, [])
        card: dict[str, Any] = {
            "id": user.id,
            "email": user.email,
            "display_name": user.display_name,
            "status": user.status,
            "is_admin": user.is_admin,
            "membership_summary": [
                f"{campaign_lookup.get(membership.campaign_slug, membership.campaign_slug)}"
                f" | {membership.role} ({membership.status})"
                for membership in memberships
            ],
            "assignment_summary": [
                format_assignment_summary(assignment, campaign_lookup, assignment_label_lookup)
                for assignment in assignments
            ],
        }
        if build_links is not None:
            card.update(dict(build_links(user)))
        user_cards.append(card)

    return sorted(user_cards, key=lambda item: item["email"])
