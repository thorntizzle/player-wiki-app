from __future__ import annotations

import hmac
from collections.abc import Callable, Mapping
from contextlib import nullcontext
from typing import Any

from flask import current_app, request

from ._native_read_policy import _capture_function_recipe, _function_recipe_matches
from .character_builder import CharacterBuildError
from .character_mechanics_projection import (
    build_character_mechanics_projection,
    build_checked_dnd_passive_scores,
    build_dnd_passive_score_projection,
    ordinary_checked_passive_score_inputs,
    ordinary_qualified_prefix,
)
from .character_request_context import selected_character_read_context
from .character_source_reads import SourceReadConflict, phase_of
from .models import Campaign
from .auth import get_auth_store
from .repository import build_alias_index, normalize_campaign_markdown_hrefs, wiki_markdown_renderer
from .rich_text import sanitize_rich_html
from .session_models import (
    CampaignSessionRecord,
    CampaignSessionSummary,
    SessionArticleImageLabel,
    SessionArticleImageRecord,
    SessionArticleRecord,
    SessionMessageRecord,
    SESSION_ARTICLE_SOURCE_KIND_SYSTEMS,
    parse_session_article_source_ref,
    session_article_base_token,
)
from .system_policy import is_dnd_5e_system


def format_session_timestamp(value) -> str:
    return value.strftime("%Y-%m-%d %H:%M UTC")


def session_chat_entry_key(message_id: int) -> str:
    """Give an already visible live message a stable, opaque scroll key."""
    secret = current_app.secret_key
    if not secret:
        return ""
    key = secret.encode("utf-8") if isinstance(secret, str) else secret
    payload = f"cpw/session-chat-entry/v1:{message_id}".encode("ascii")
    return hmac.digest(key, payload, "sha256")[:16].hex()


def retain_session_article_draft(context, article_id: int, submitted, message: str) -> None:
    """Keep rejected native form text on its surface without rebasing its token."""
    articles = list(context.get("staged_articles") or [])
    article = next((item for item in articles if item["id"] == article_id), None)
    if article is None:
        article = {"id": article_id, "body_html": "", "source_kind": "", "draft_unavailable": True}
        articles.insert(0, article)
    for field in ("title", "body_markdown", "image_alt", "image_caption", "base_token"):
        article[field] = str(submitted.get(field) or "")
    article["draft_rejected"] = message
    context["staged_articles"] = articles


def render_session_article_html(campaign: Campaign, body_markdown: str) -> str:
    alias_index = build_alias_index(campaign)
    body_html = wiki_markdown_renderer(campaign.slug, alias_index).convert(body_markdown)
    return normalize_campaign_markdown_hrefs(sanitize_rich_html(body_html), campaign.slug)


def render_presented_session_article_body(campaign: Campaign, article: SessionArticleRecord) -> str:
    source_kind, _ = parse_session_article_source_ref(article.source_page_ref)
    if source_kind == SESSION_ARTICLE_SOURCE_KIND_SYSTEMS:
        return sanitize_rich_html(article.body_markdown)
    return render_session_article_html(campaign, article.body_markdown)


def present_session_record(session_record: CampaignSessionRecord, *, message_count: int) -> dict[str, object]:
    return {
        "id": session_record.id,
        "status": session_record.status,
        "is_active": session_record.is_active,
        "started_at_label": format_session_timestamp(session_record.started_at),
        "ended_at_label": format_session_timestamp(session_record.ended_at) if session_record.ended_at else "",
        "message_count": message_count,
    }


def present_session_articles(
    campaign: Campaign,
    articles: list[SessionArticleRecord],
    article_images: dict[int, SessionArticleImageRecord],
    *,
    image_url_builder,
    converted_pages: dict[int, object] | None = None,
    source_items: dict[int, dict[str, object]] | None = None,
    page_url_builder=None,
) -> list[dict[str, object]]:
    presented_articles: list[dict[str, object]] = []
    converted_pages = converted_pages or {}
    source_items = source_items or {}

    for article in articles:
        image = article_images.get(article.id)
        converted_page = converted_pages.get(article.id)
        converted_page_is_visible = campaign.is_page_visible(converted_page) if converted_page is not None else False
        source_item = source_items.get(article.id, {})
        source_kind, _ = parse_session_article_source_ref(article.source_page_ref)
        presented_articles.append(
            {
                "id": article.id,
                "base_token": session_article_base_token(article, image),
                "title": article.title,
                "status": article.status,
                "created_at_label": format_session_timestamp(article.created_at),
                "revealed_at_label": format_session_timestamp(article.revealed_at) if article.revealed_at else "",
                "revealed_in_session_id": article.revealed_in_session_id,
                "source_page_ref": article.source_page_ref,
                "source_kind": source_kind,
                "source_title": str(source_item.get("title") or ""),
                "source_label": str(source_item.get("label") or ""),
                "source_url": str(source_item.get("url") or ""),
                "source_action_label": str(source_item.get("action_label") or ""),
                "source_missing_message": str(source_item.get("missing_message") or ""),
                "body_markdown": article.body_markdown,
                "body_html": render_presented_session_article_body(campaign, article),
                "image_url": image_url_builder(article.id) if image is not None else "",
                "image_alt": image.alt_text if image is not None else "",
                "image_caption": image.caption if image is not None else "",
                "converted_page_title": converted_page.title if converted_page is not None else "",
                "converted_page_is_visible": converted_page_is_visible,
                "converted_page_reveal_after_session": (
                    converted_page.reveal_after_session if converted_page is not None else None
                ),
                "converted_page_url": (
                    page_url_builder(converted_page.route_slug)
                    if converted_page is not None and converted_page_is_visible and page_url_builder is not None
                    else ""
                ),
            }
        )

    return presented_articles


def present_session_messages(
    campaign: Campaign | None,
    messages: list[SessionMessageRecord],
    articles: list[SessionArticleRecord],
    article_images: Mapping[int, SessionArticleImageRecord | SessionArticleImageLabel],
    *,
    image_url_builder,
    recipient_names: dict[int, str | None] | None = None,
) -> list[dict[str, object]]:
    article_lookup = {article.id: article for article in articles}
    presented_messages: list[dict[str, object]] = []

    for message in messages:
        article = article_lookup.get(message.article_id or -1)
        article_image = article_images.get(article.id) if article is not None else None
        recipient_label = ""
        if message.recipient_scope == "player" and message.recipient_user_id:
            if recipient_names is None:
                recipient_label = get_auth_store().get_user_display_name_for_history(message.recipient_user_id) or ""
            else:
                recipient_label = str(recipient_names.get(message.recipient_user_id) or "")
        if not recipient_label and message.recipient_user_id:
            recipient_label = f"User {message.recipient_user_id}"
        if not recipient_label and message.recipient_scope == "player":
            recipient_label = "Unknown player"
        if not recipient_label and message.recipient_scope == "dm_only":
            recipient_label = "DM"

        presented_messages.append(
            {
                "id": message.id,
                "message_type": message.message_type,
                "author_label": message.author_display_name,
                "timestamp_label": format_session_timestamp(message.created_at),
                "body_text": message.body_text,
                "recipient_scope": message.recipient_scope,
                "recipient_user_id": message.recipient_user_id,
                "recipient_label": recipient_label,
                "kind_label": (
                    "Revealed article" if message.message_type == "article_reveal" else message.message_type.title()
                ),
                "article_title": article.title if article is not None else "",
                "article_html": render_presented_session_article_body(campaign, article) if article is not None else "",
                "article_image_url": image_url_builder(article.id) if article is not None and article_image is not None else "",
                "article_image_alt": (
                    article_image.alt_text or article.title
                    if article is not None and article_image is not None
                    else ""
                ),
                "article_image_caption": article_image.caption if article_image is not None else "",
            }
        )

    return presented_messages


def present_session_log_summaries(
    summaries: list[CampaignSessionSummary],
) -> list[dict[str, object]]:
    return [
        {
            "id": summary.session.id,
            "started_at_label": format_session_timestamp(summary.session.started_at),
            "ended_at_label": format_session_timestamp(summary.session.ended_at) if summary.session.ended_at else "",
            "message_count": summary.message_count,
            "last_message_at_label": format_session_timestamp(summary.last_message_at) if summary.last_message_at else "",
        }
        for summary in summaries
    ]


def _coerce_nonnegative_int(value: object) -> int:
    try:
        return max(0, int(float(value or 0)))
    except (TypeError, ValueError):
        return 0


def _passive_score_inputs_supported(record) -> bool:
    from .character_spell_slots import spell_slot_lanes_from_spellcasting

    try:
        spell_slot_lanes_from_spellcasting(record.definition.spellcasting)
    except (TypeError, ValueError, OverflowError):
        # The ordinary recipe owns repair for malformed retained slot data.
        return False
    return True


def _project_session_passive_scores(
    campaign, record, *, systems_service, load_campaign_page_records, page_store, checked_passive_scores,
):
    if page_store is not None:
        from .committed_publication import session_passive_score_read_request

        versioned = (not checked_passive_scores and session_passive_score_read_request(campaign.slug)
                     and request.endpoint == "api.session_state")
        prepared = None
        try:
            with selected_character_read_context(
                record, campaign=campaign, systems_service=systems_service, page_store=page_store, enabled=True,
            ) as (read_systems, _read_pages):
                phase = phase_of(read_systems)
                if phase is not None:
                    checked = checked_passive_scores and _passive_score_inputs_supported(record)
                    if checked and ordinary_prepared_score_recipe():
                        from .prepared_session_scores import read_ready
                        prepared = read_ready(phase, record)
                    elif versioned and ordinary_versioned_passive_score_recipe():
                        from .prepared_character_api import read_versioned_ready
                        prepared = read_versioned_ready(phase, record)
                    if prepared is None:
                        from .committed_source_store import session_score_history_mappings

                        project = build_checked_dnd_passive_scores if checked else build_dnd_passive_score_projection
                        with session_score_history_mappings(phase) if versioned else nullcontext():
                            return project(
                                campaign, record, systems_service=read_systems,
                                campaign_page_records=phase.character_pages(sections={"Mechanics", "Items", "Spells"}),
                            )
            if prepared is not None:
                if versioned:
                    from .prepared_character_api import closing_versioned_input_current as current
                else:
                    from .prepared_session_scores import closing_input_current as current
                row, evidence = prepared
                if not current(campaign.slug, record.definition.character_slug, evidence):
                    raise SourceReadConflict("Prepared passive score inputs changed before response.")
                return {"prepared_score_row": row}
        except SourceReadConflict as exc:
            raise CharacterBuildError("Current passive scores could not be verified.") from exc
    return build_character_mechanics_projection(
        campaign=campaign, definition=record.definition, state=record.state_record.state,
        state_revision=record.state_record.revision, systems_service=systems_service,
        campaign_page_records=load_campaign_page_records(),
    )


def present_session_dm_passive_score_rows(
    campaign: Campaign,
    records: list[Any],
    *,
    systems_service: object,
    load_campaign_page_records: Callable[[], list[object]],
    page_store: object | None = None,
    checked_passive_scores: bool = False,
) -> list[dict[str, object]]:
    if not is_dnd_5e_system(campaign.system):
        return []

    campaign_page_records = None

    def fallback_pages():
        nonlocal campaign_page_records
        if campaign_page_records is None:
            campaign_page_records = load_campaign_page_records()
        return campaign_page_records

    rows: list[dict[str, object]] = []
    for record in records:
        if not is_dnd_5e_system(record.definition.system):
            continue
        try:
            projection = _project_session_passive_scores(
                campaign, record, systems_service=systems_service,
                load_campaign_page_records=fallback_pages, page_store=page_store,
                checked_passive_scores=checked_passive_scores,
            )
        except (CharacterBuildError, TypeError, ValueError):
            rows.append({
                "name": record.definition.name,
                "passive_perception": "NEEDS REPAIR",
                "passive_insight": "NEEDS REPAIR",
                "passive_investigation": "NEEDS REPAIR",
                "source_authority_identity": "",
                "projection_warnings": [{
                    "code": "source_authority_unavailable",
                    "message": "Current Character source authority is unavailable.",
                }],
            })
            continue

        row = projection.get("prepared_score_row")
        rows.append(row if row is not None else _passive_score_row(
            record, projection, checked_passive_scores=checked_passive_scores))
    return rows


def _passive_score_row(record, projection, *, checked_passive_scores):
    projected_definition = projection.get("definition")
    stat_values = dict(getattr(projected_definition, "stats", {}) or {})
    raw_stats = dict(record.definition.stats or {})
    authority = projection.get("source_authority")

    def passive_label(key: str) -> str:
        value = stat_values.get(key)
        status = authority.field_status(f"stats.{key}") if authority is not None else None
        if value is not None and (status is None or status.is_effective):
            return str(_coerce_nonnegative_int(value))
        raw = raw_stats.get(key)
        return f"Raw {raw} · NEEDS REPAIR" if raw is not None else "NEEDS REPAIR"

    return {
        "name": record.definition.name,
        "passive_perception": passive_label("passive_perception"),
        "passive_insight": passive_label("passive_insight"),
        "passive_investigation": passive_label("passive_investigation"),
        "source_authority_identity": (authority.identity
                                      if authority is not None and not checked_passive_scores else ""),
        "projection_warnings": [dict(warning) for warning in projection.get("projection_warnings") or []
                                if isinstance(warning, dict)],
    }


_CHECKED_SCORE_RECIPES = tuple((function.__name__, _capture_function_recipe(function)) for function in (
    build_checked_dnd_passive_scores, _passive_score_inputs_supported, _passive_score_row,
))
_VERSIONED_SCORE_RECIPES = tuple((function.__name__, _capture_function_recipe(function)) for function in (
    build_dnd_passive_score_projection, build_character_mechanics_projection,
    _passive_score_inputs_supported, _passive_score_row,
))


def ordinary_prepared_score_recipe():
    """Decline when the executing native score recipe is configured differently."""
    return (ordinary_checked_passive_score_inputs()
            and all(_function_recipe_matches(recipe, globals().get(name)) for name, recipe in _CHECKED_SCORE_RECIPES))


def ordinary_versioned_passive_score_recipe():
    return (ordinary_qualified_prefix()
            and all(_function_recipe_matches(recipe, globals().get(name)) for name, recipe in _VERSIONED_SCORE_RECIPES))
